from __future__ import annotations

from ingest.clients import IngestError
from ingest.records import message_row, source_row, tag_rows, transcript_row
from ingest.transform import assess_transcript
from ingest.validate import check_downloaded, hashes_match, validate_commit, validate_prepare


def prepare_ingest(payload: dict, io) -> tuple[dict, int]:
    prepared, error = validate_prepare(payload if isinstance(payload, dict) else {})
    if error or prepared is None:
        return {"error": error or "invalid request"}, 400
    try:
        signed_url = io.signed_upload_url(prepared.storage_path)
    except IngestError as exc:
        return {"error": str(exc)}, exc.status
    return {
        "filename": prepared.filename,
        "byte_size": prepared.byte_size,
        "content_type": prepared.content_type,
        "sha256": prepared.sha256,
        "encoding": prepared.encoding,
        "storage_path": prepared.storage_path,
        "signed_url": signed_url,
    }, 200


def commit_ingest(payload: dict, io) -> tuple[dict, int]:
    commit, error = validate_commit(payload if isinstance(payload, dict) else {})
    if error or commit is None:
        return {"error": error or "invalid request"}, 400
    try:
        return _commit(commit, io)
    except IngestError as exc:
        return {"error": str(exc)}, exc.status


def _commit(commit, io) -> tuple[dict, int]:
    existing = io.fetch_source(commit.sha256)
    if existing and existing.get("status") == "loaded" and existing.get("transcript"):
        graph = {
            "ok": True,
            "reused": True,
            "url": existing.get("graph_url"),
            "name": existing.get("graph_name"),
        }
        transcript = existing.get("transcript") or {}
        message = _upsert_message(
            io,
            filename=existing.get("filename") or commit.filename,
            sha256=commit.sha256,
            text=transcript.get("text") or "",
        )
        return _loaded_body(existing, graph, reused=True, message=message), 200

    data = io.download(commit.storage_path)
    if data is None:
        return {"error": "uploaded object was not found"}, 404
    size_error = check_downloaded(data)
    if size_error:
        return {"error": size_error}, 400
    if not hashes_match(commit.sha256, data):
        return {"error": "sha256 mismatch"}, 400

    saved = io.upsert_source(
        source_row(
            sha256=commit.sha256,
            filename=commit.filename,
            encoding=commit.encoding,
            byte_size=len(data),
            content_type=commit.content_type,
            storage_path=commit.storage_path,
            status="pending",
        )
    )
    source_id = saved["id"]
    transcript = io.transcribe(data, commit.filename, commit.content_type)
    ok, reason, confidence = assess_transcript(transcript)
    if not ok:
        io.mark_rejected(source_id, reason or "transcription rejected", confidence)
        return {
            "source_id": source_id,
            "sha256": commit.sha256,
            "status": "rejected",
            "rejection_reason": reason,
            "confidence": confidence,
        }, 422

    text = transcript.get("text", "").strip()
    tags = io.tag(text)
    language = transcript.get("language")
    if not isinstance(language, str):
        language = None
    model = io.transcribe_model if hasattr(io, "transcribe_model") else "whisper-1"
    graph = io.write_graph(
        {
            "hash": commit.sha256,
            "encoding": commit.encoding,
            "bytes": len(data),
            "filename": commit.filename,
            "text": text,
            "language": language,
            "confidence": confidence,
            "model": model,
            "tags": tags,
        }
    )
    io.save_success(
        source_id,
        transcript_row(
            source_id=source_id,
            text=text,
            language=language,
            model=model,
            confidence=confidence,
        ),
        tag_rows(source_id, tags),
        confidence,
        graph,
    )
    message = _upsert_message(io, filename=commit.filename, sha256=commit.sha256, text=text)
    return {
        "source_id": source_id,
        "sha256": commit.sha256,
        "status": "loaded",
        "transcript": text,
        "language": language,
        "confidence": confidence,
        "tags": tags,
        "graph": graph,
        "message": _message_view(message),
        "reused": False,
    }, 200


def _upsert_message(io, *, filename: str, sha256: str, text: str) -> dict | None:
    if not hasattr(io, "upsert_message") or not text.strip():
        return None
    return io.upsert_message(message_row(sha256=sha256, filename=filename, text=text))


def _message_view(row: dict | None) -> dict | None:
    if not row:
        return None
    return {
        "id": row.get("id"),
        "channel": row.get("channel"),
        "contact_name": row.get("contact_name"),
        "from_addr": row.get("from_addr"),
        "contact_notion_url": row.get("contact_notion_url"),
        "external_id": row.get("external_id"),
    }


def _graph_record(commit, existing: dict) -> dict:
    transcript = existing.get("transcript") or {}
    return {
        "hash": commit.sha256,
        "encoding": existing.get("encoding") or commit.encoding,
        "bytes": existing.get("byte_size") or 0,
        "filename": existing.get("filename") or commit.filename,
        "text": transcript.get("text") or "",
        "language": transcript.get("language"),
        "confidence": transcript.get("confidence"),
        "model": transcript.get("model") or "whisper-1",
        "tags": existing.get("tags") or {},
    }


def _loaded_body(existing: dict, graph: dict, reused: bool, message: dict | None = None) -> dict:
    transcript = existing.get("transcript") or {}
    return {
        "source_id": existing.get("id"),
        "sha256": existing.get("sha256"),
        "status": "loaded",
        "transcript": transcript.get("text"),
        "language": transcript.get("language"),
        "confidence": transcript.get("confidence"),
        "tags": existing.get("tags") or {},
        "graph": graph,
        "message": _message_view(message),
        "reused": reused,
    }
