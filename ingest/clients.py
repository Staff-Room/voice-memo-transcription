from __future__ import annotations

import json
import os
import re
from urllib.parse import quote, urlencode

import httpx

from ingest.records import group_tags
from ingest.transform import graph_statements, normalize_tags

BUCKET = "audio-ingest"
TAG_SYSTEM = (
    "You tag a transcript for a personal knowledge graph. "
    "Return a JSON object with keys people, ideas, projects, and tasks. "
    "Each value is an array of short strings. "
    "people are names of humans mentioned. "
    "ideas are concepts worth keeping. "
    "projects are named efforts. "
    "tasks are concrete next actions. "
    "Use empty arrays when nothing fits."
)


class IngestError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


_SECRET_KEY = re.compile(r"sk-[A-Za-z0-9-]{20,}")


def upstream_error_message(status_code: int, body: str) -> str:
    """Use the provider's error text. Fall back to the status code."""
    message = ""
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict) and isinstance(err.get("message"), str):
            message = err["message"].strip()
        elif isinstance(err, str):
            message = err.strip()
        elif isinstance(payload.get("message"), str):
            message = payload["message"].strip()
        elif isinstance(payload.get("msg"), str):
            message = payload["msg"].strip()
    if not message:
        text = body.strip()
        if text and not text.startswith("<"):
            message = text
    if not message:
        message = f"upstream request failed ({status_code})"
    return _SECRET_KEY.sub("sk-…", message)[:500]


class HttpIngestIO:
    def __init__(self, supabase_url: str, service_key: str, openai_key: str, http: httpx.Client | None = None):
        self.supabase_url = supabase_url.rstrip("/")
        self.service_key = service_key
        self.openai_key = openai_key
        self.http = http or httpx.Client()
        self.transcribe_model = os.getenv("OPENAI_TRANSCRIBE_MODEL", "whisper-1")
        self.tag_model = os.getenv("OPENAI_TAG_MODEL", "gpt-4o-mini")

    @classmethod
    def from_env(cls) -> "HttpIngestIO":
        url = os.getenv("SUPABASE_URL")
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        openai_key = os.getenv("OPENAI_API_KEY")
        missing = [
            name
            for name, value in (
                ("SUPABASE_URL", url),
                ("SUPABASE_SERVICE_ROLE_KEY", key),
                ("OPENAI_API_KEY", openai_key),
            )
            if not value
        ]
        if missing:
            raise IngestError("missing configuration: " + ", ".join(missing), status=503)
        return cls(url, key, openai_key)

    def _supabase_headers(self) -> dict[str, str]:
        return {
            "apikey": self.service_key,
            "Authorization": f"Bearer {self.service_key}",
        }

    def signed_upload_url(self, storage_path: str) -> str:
        safe_path = quote(storage_path, safe="/")
        url = f"{self.supabase_url}/storage/v1/object/upload/sign/{BUCKET}/{safe_path}"
        response = self._request("POST", url, headers=self._supabase_headers(), json={"upsert": True})
        payload = response.json()
        rel = payload.get("url")
        if not isinstance(rel, str) or not rel:
            raise IngestError("storage did not return an upload URL")
        token = payload.get("token")
        if isinstance(token, str) and token and "token=" not in rel:
            sep = "&" if "?" in rel else "?"
            rel = f"{rel}{sep}token={token}"
        if rel.startswith("http://") or rel.startswith("https://"):
            return rel
        prefix = rel if rel.startswith("/") else f"/{rel}"
        return f"{self.supabase_url}/storage/v1{prefix}"

    def download(self, storage_path: str) -> bytes | None:
        safe_path = quote(storage_path, safe="/")
        url = f"{self.supabase_url}/storage/v1/object/{BUCKET}/{safe_path}"
        response = self._request("GET", url, headers=self._supabase_headers(), allow_404=True)
        if response.status_code == 404:
            return None
        return response.content

    def fetch_source(self, sha256: str) -> dict | None:
        select = "id,sha256,status,filename,encoding,byte_size,storage_path,rejection_reason,confidence,graph_url,graph_name,transcripts(text,language,model,confidence),audio_tags(kind,label)"
        query = urlencode({"sha256": f"eq.{sha256}", "select": select})
        url = f"{self.supabase_url}/rest/v1/audio_sources?{query}"
        response = self._request(
            "GET",
            url,
            headers={**self._supabase_headers(), "Accept": "application/json"},
        )
        rows = response.json()
        if not rows:
            return None
        return _source_view(rows[0])

    def upsert_message(self, row: dict) -> dict:
        url = f"{self.supabase_url}/rest/v1/messages?on_conflict=account_email,channel,external_id"
        response = self._request(
            "POST",
            url,
            headers={
                **self._supabase_headers(),
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=representation",
            },
            json=row,
        )
        rows = response.json()
        if not rows:
            raise IngestError("message upsert returned no row")
        return rows[0]

    def mark_message_processed(self, message_id: str) -> None:
        url = f"{self.supabase_url}/rest/v1/messages?id=eq.{quote(message_id, safe='')}"
        self._request(
            "PATCH",
            url,
            headers={
                **self._supabase_headers(),
                "Content-Type": "application/json",
                "Prefer": "return=minimal",
            },
            json={"status": "processed"},
        )

    def upsert_source(self, row: dict) -> dict:
        url = f"{self.supabase_url}/rest/v1/audio_sources?on_conflict=sha256"
        response = self._request(
            "POST",
            url,
            headers={
                **self._supabase_headers(),
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=representation",
            },
            json=row,
        )
        rows = response.json()
        if not rows:
            raise IngestError("source upsert returned no row")
        return rows[0]

    def mark_rejected(self, source_id: str, reason: str, confidence: float | None) -> None:
        url = f"{self.supabase_url}/rest/v1/audio_sources?id=eq.{source_id}"
        self._request(
            "PATCH",
            url,
            headers={
                **self._supabase_headers(),
                "Content-Type": "application/json",
                "Prefer": "return=minimal",
            },
            json={"status": "rejected", "rejection_reason": reason, "confidence": confidence},
        )

    def save_success(
        self,
        source_id: str,
        transcript: dict,
        tags: list[dict],
        confidence: float,
        graph: dict | None = None,
    ) -> None:
        source_url = f"{self.supabase_url}/rest/v1/audio_sources?id=eq.{source_id}"
        source_update = {"status": "loaded", "rejection_reason": None, "confidence": confidence}
        if graph:
            url = graph.get("url")
            name = graph.get("name")
            if isinstance(url, str) and url:
                source_update["graph_url"] = url
            if isinstance(name, str) and name:
                source_update["graph_name"] = name
        self._request(
            "PATCH",
            source_url,
            headers={
                **self._supabase_headers(),
                "Content-Type": "application/json",
                "Prefer": "return=minimal",
            },
            json=source_update,
        )
        transcript_url = f"{self.supabase_url}/rest/v1/transcripts?on_conflict=source_id"
        self._request(
            "POST",
            transcript_url,
            headers={
                **self._supabase_headers(),
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
            json=transcript,
        )
        delete_url = f"{self.supabase_url}/rest/v1/audio_tags?source_id=eq.{source_id}"
        self._request(
            "DELETE",
            delete_url,
            headers={**self._supabase_headers(), "Prefer": "return=minimal"},
        )
        if tags:
            self._request(
                "POST",
                f"{self.supabase_url}/rest/v1/audio_tags",
                headers={
                    **self._supabase_headers(),
                    "Content-Type": "application/json",
                    "Prefer": "return=minimal",
                },
                json=tags,
            )

    def transcribe(self, data: bytes, filename: str, content_type: str) -> dict:
        response = self._request(
            "POST",
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {self.openai_key}"},
            data={"model": self.transcribe_model, "response_format": "verbose_json"},
            files={"file": (filename, data, content_type)},
            timeout=60,
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise IngestError("transcription failed")
        return payload

    def tag(self, text: str) -> dict[str, list[str]]:
        response = self._request(
            "POST",
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {self.openai_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.tag_model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": TAG_SYSTEM},
                    {"role": "user", "content": text[:12000]},
                ],
            },
            timeout=25,
        )
        payload = response.json()
        try:
            content = payload["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise IngestError("tagging failed") from exc
        if not isinstance(parsed, dict):
            raise IngestError("tagging failed")
        return normalize_tags(parsed)

    def write_graph(self, record: dict) -> dict:
        return write_graph(record, http=self.http)

    def _request(self, method: str, url: str, allow_404: bool = False, timeout: float = 30, **kwargs) -> httpx.Response:
        try:
            response = self.http.request(method, url, timeout=timeout, **kwargs)
        except httpx.HTTPError as exc:
            raise IngestError(str(exc) or "upstream request failed") from exc
        if allow_404 and response.status_code == 404:
            return response
        if response.status_code >= 400:
            raise IngestError(upstream_error_message(response.status_code, response.text))
        return response


def _source_view(row: dict) -> dict:
    transcripts = row.get("transcripts") or []
    if isinstance(transcripts, dict):
        transcripts = [transcripts]
    transcript = transcripts[0] if transcripts else None
    tags = row.get("audio_tags") or []
    return {
        "id": row.get("id"),
        "sha256": row.get("sha256"),
        "status": row.get("status"),
        "filename": row.get("filename"),
        "encoding": row.get("encoding"),
        "byte_size": row.get("byte_size"),
        "storage_path": row.get("storage_path"),
        "rejection_reason": row.get("rejection_reason"),
        "confidence": row.get("confidence"),
        "graph_url": row.get("graph_url"),
        "graph_name": row.get("graph_name"),
        "transcript": transcript,
        "tags": group_tags(tags if isinstance(tags, list) else []),
    }


INFRANODUS_URL = "https://infranodus.com/api/v1/graphAndStatements"


def write_graph(record: dict, http: httpx.Client | None = None) -> dict:
    api_key = os.getenv("INFRANODUS_API_KEY")
    name = os.getenv("INFRANODUS_GRAPH_NAME", "audio-ingest")
    if not api_key:
        return {"ok": False, "error": "INFRANODUS_API_KEY is not set"}
    client = http or httpx.Client()
    owns_client = http is None
    try:
        response = client.post(
            INFRANODUS_URL,
            params={
                "doNotSave": "false",
                "addStats": "true",
                "includeGraph": "false",
                "includeStatements": "true",
                "includeGraphSummary": "false",
            },
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "name": name,
                "statements": graph_statements(record),
                "contextType": "STANDARD",
                "contextSettings": {"partOfSpeechToProcess": "HASHTAGS_AND_WORDS"},
            },
            timeout=45,
        )
    except httpx.HTTPError:
        return {"ok": False, "error": "InfraNodus request failed"}
    finally:
        if owns_client:
            client.close()
    if response.status_code >= 400:
        return {"ok": False, "error": "InfraNodus request failed"}
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    body = payload.get("entriesAndGraphOfContext")
    if not isinstance(body, dict):
        body = payload
    url = body.get("graphUrl") or payload.get("graphUrl")
    user = body.get("userName") or payload.get("userName")
    if not isinstance(url, str) or not url:
        if isinstance(user, str) and user:
            url = f"https://infranodus.com/{quote(user, safe='')}/{quote(name, safe='')}/edit"
        else:
            url = f"https://infranodus.com/{quote(name, safe='')}"
    return {"ok": True, "name": name, "url": url}
