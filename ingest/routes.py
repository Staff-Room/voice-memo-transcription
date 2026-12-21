from __future__ import annotations

from functools import wraps

from flask import current_app, jsonify, make_response, redirect, render_template, request

import hmac
import os

from ingest.auth import COOKIE_NAME, cookie_ok, cookie_secure, password_configured, password_ok, request_ok, session_token
from ingest.clients import HttpIngestIO, IngestError
from ingest.service import commit_ingest, prepare_ingest


def register_ingest_routes(app) -> None:
    @app.get("/")
    def upload_page():
        resp = make_response(
            render_template(
                "upload.html",
                error=None,
                signed_in=request_ok(request),
            )
        )
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.post("/login")
    def login():
        if not password_configured():
            return render_template(
                "upload.html",
                error="Upload password is not configured.",
                signed_in=False,
            ), 503
        if not password_ok(request.form.get("password", "")):
            return render_template(
                "upload.html",
                error="That password is wrong.",
                signed_in=False,
            ), 401
        resp = make_response(redirect("/"))
        token = session_token()
        resp.set_cookie(
            COOKIE_NAME,
            token or "",
            httponly=True,
            samesite="Lax",
            secure=cookie_secure(request),
            path="/",
            max_age=60 * 60 * 12,
        )
        return resp

    @app.post("/logout")
    def logout():
        resp = make_response(redirect("/"))
        resp.delete_cookie(COOKIE_NAME, path="/")
        return resp

    @app.post("/api/ingest/prepare")
    @ingest_required
    def prepare():
        io, failure = _io()
        if failure is not None:
            return failure
        body, status = prepare_ingest(request.get_json(silent=True) or {}, io)
        return jsonify(body), status

    @app.post("/api/ingest/commit")
    @ingest_required
    def commit():
        io, failure = _io()
        if failure is not None:
            return failure
        body, status = commit_ingest(request.get_json(silent=True) or {}, io)
        return jsonify(body), status

    @app.post("/api/messages/mark-processed")
    def mark_processed():
        expected = os.getenv("GRAPH_SYNC_SECRET")
        provided = request.headers.get("X-Graph-Sync-Secret", "")
        if not expected:
            return jsonify({"error": "graph sync is not configured"}), 503
        if not hmac.compare_digest(provided, expected):
            return jsonify({"error": "unauthorized"}), 401
        payload = request.get_json(silent=True) or {}
        message_id = payload.get("id")
        if not isinstance(message_id, str) or not message_id:
            return jsonify({"error": "id is required"}), 400
        io, failure = _io()
        if failure is not None:
            return failure
        try:
            io.mark_message_processed(message_id)
        except IngestError as exc:
            return jsonify({"error": str(exc)}), exc.status
        return jsonify({"id": message_id, "status": "processed"})


def ingest_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not cookie_ok(request.cookies.get(COOKIE_NAME)):
            return jsonify({"error": "unauthorized"}), 401
        return fn(*args, **kwargs)

    return wrapper


def _io():
    configured = current_app.config.get("INGEST_IO")
    if configured is not None:
        return configured, None
    try:
        return HttpIngestIO.from_env(), None
    except IngestError as exc:
        return None, (jsonify({"error": str(exc)}), exc.status)
