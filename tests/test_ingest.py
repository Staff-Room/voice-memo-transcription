import hashlib
import json

import pytest

from ingest.clients import write_graph
from ingest.clients import upstream_error_message
from ingest.records import message_row, source_row, tag_rows, transcript_row
from ingest.transform import assess_transcript, author_from_filename, graph_statements, normalize_tags
from ingest.validate import hashes_match, validate_prepare
from voice_memo_server import app

DIGEST = "a" * 64


class FakeIO:
    def __init__(self):
        self.calls = []
        self.downloaded = b"audio-bytes"
        self.existing = None
        self.transcript = {
            "text": "Ada should call the harbor project.",
            "language": "en",
            "segments": [{"avg_logprob": -0.4}],
        }
        self.tags = {
            "people": ["Ada"],
            "ideas": ["harbor"],
            "projects": ["Harbor"],
            "tasks": ["Call Ada"],
        }
        self.transcribe_model = "whisper-1"

    def signed_upload_url(self, storage_path):
        self.calls.append(("sign", storage_path))
        return "https://example.test/signed"

    def download(self, storage_path):
        self.calls.append(("download", storage_path))
        return self.downloaded

    def fetch_source(self, sha256):
        self.calls.append(("fetch", sha256))
        return self.existing

    def upsert_source(self, row):
        self.calls.append(("upsert", row))
        return {"id": "source-1", **row}

    def mark_rejected(self, source_id, reason, confidence):
        self.calls.append(("reject", source_id, reason, confidence))

    def save_success(self, source_id, transcript, tags, confidence, graph=None):
        self.calls.append(("save", source_id, transcript, tags, confidence, graph))

    def transcribe(self, data, filename, content_type):
        self.calls.append("transcribe")
        return self.transcript

    def tag(self, text):
        self.calls.append(("tag", text))
        return self.tags

    def write_graph(self, record):
        self.calls.append(("graph", record["hash"]))
        return {"ok": True}

    def upsert_message(self, row):
        self.calls.append(("message", row))
        return {"id": "message-1", **row}

    def mark_message_processed(self, message_id):
        self.calls.append(("processed", message_id))


@pytest.fixture
def fake_io():
    return FakeIO()


@pytest.fixture
def client(fake_io):
    app.config["TESTING"] = True
    app.config["INGEST_IO"] = fake_io
    return app.test_client()


def login(client, password="test-password"):
    return client.post("/login", data={"password": password})


def test_rejects_encoding_and_size():
    bad_type, error = validate_prepare(
        {
            "filename": "notes.txt",
            "byte_size": 10,
            "content_type": "text/plain",
            "sha256": DIGEST,
        }
    )
    assert bad_type is None
    assert "encoding" in error

    empty, error = validate_prepare(
        {
            "filename": "memo.m4a",
            "byte_size": 0,
            "content_type": "audio/mp4",
            "sha256": DIGEST,
        }
    )
    assert empty is None
    assert "size" in error

    huge, error = validate_prepare(
        {
            "filename": "memo.m4a",
            "byte_size": 25_000_001,
            "content_type": "audio/mp4",
            "sha256": DIGEST,
        }
    )
    assert huge is None
    assert "size" in error

    bad_hash, error = validate_prepare(
        {
            "filename": "memo.m4a",
            "byte_size": 10,
            "content_type": "audio/mp4",
            "sha256": "xyz",
        }
    )
    assert bad_hash is None
    assert "sha256" in error


def test_hash_mismatch():
    assert hashes_match(hashlib.sha256(b"audio-bytes").hexdigest(), b"audio-bytes")
    assert not hashes_match(DIGEST, b"audio-bytes")


def test_confidence_gate():
    ok, reason, score = assess_transcript(
        {"text": "hello", "segments": [{"avg_logprob": -0.2}, {"avg_logprob": -0.4}]}
    )
    assert ok and reason is None
    assert score == pytest.approx(-0.3)

    ok, reason, score = assess_transcript({"text": "  ", "segments": [{"avg_logprob": -0.1}]})
    assert not ok
    assert reason == "empty transcript"

    ok, reason, score = assess_transcript(
        {"text": "hello", "segments": [{"avg_logprob": -1.2}]}
    )
    assert not ok
    assert reason == "low transcription confidence"
    assert score == pytest.approx(-1.2)


def test_sql_upsert_shape():
    tags = normalize_tags(
        {
            "people": [" Ada ", "ada", ""],
            "ideas": ["a quiet idea"],
            "projects": [],
            "tasks": "nope",
        }
    )
    assert tags["people"] == ["Ada"]
    source = source_row(
        sha256=DIGEST,
        filename="memo.m4a",
        encoding="m4a",
        byte_size=12,
        content_type="audio/mp4",
        storage_path=f"audio/{DIGEST}.m4a",
        status="pending",
    )
    assert source["sha256"] == DIGEST
    assert source["status"] == "pending"
    transcript = transcript_row(
        source_id="source-1",
        text="hello",
        language="en",
        model="whisper-1",
        confidence=-0.2,
    )
    assert transcript["source_id"] == "source-1"
    rows = tag_rows("source-1", tags)
    assert rows == [
        {"source_id": "source-1", "kind": "people", "label": "Ada"},
        {"source_id": "source-1", "kind": "ideas", "label": "a quiet idea"},
    ]


def test_upstream_error_uses_provider_message():
    body = json.dumps(
        {
            "error": {
                "message": "Incorrect API key provided: sk-proj-" + ("a" * 24) + ".",
                "code": "invalid_api_key",
            }
        }
    )
    message = upstream_error_message(401, body)
    assert message.startswith("Incorrect API key provided:")
    assert "a" * 24 not in message


def test_health_and_shortcut_routes_stay_open(client):
    health = client.get("/health")
    assert health.status_code == 200
    assert health.get_json()["status"] == "healthy"
    rules = {rule.rule for rule in app.url_map.iter_rules()}
    assert "/create-meeting-note" in rules


def test_mark_processed_requires_secret(client, monkeypatch):
    monkeypatch.delenv("GRAPH_SYNC_SECRET", raising=False)
    response = client.post("/api/messages/mark-processed", json={"id": "message-1"})
    assert response.status_code == 503


def test_mark_processed_flips_status(client, fake_io, monkeypatch):
    monkeypatch.setenv("GRAPH_SYNC_SECRET", "sync-secret")
    denied = client.post("/api/messages/mark-processed", json={"id": "message-1"})
    assert denied.status_code == 401
    ok = client.post(
        "/api/messages/mark-processed",
        json={"id": "message-1"},
        headers={"X-Graph-Sync-Secret": "sync-secret"},
    )
    assert ok.status_code == 200
    assert ok.get_json()["status"] == "processed"
    assert ("processed", "message-1") in fake_io.calls


def test_wrong_password_and_unauthorized_prepare(client):
    page = client.get("/")
    assert page.status_code == 200
    assert b"Password" in page.data
    denied = client.post("/login", data={"password": "nope"})
    assert denied.status_code == 401
    assert b"wrong" in denied.data
    blocked = client.post("/api/ingest/prepare", json={})
    assert blocked.status_code == 401


def test_prepare_rejects_bad_file_before_signing(client, fake_io):
    login(client)
    response = client.post(
        "/api/ingest/prepare",
        json={
            "filename": "notes.txt",
            "byte_size": 10,
            "content_type": "text/plain",
            "sha256": DIGEST,
        },
    )
    assert response.status_code == 400
    assert fake_io.calls == []


def test_commit_hash_mismatch_stops_before_transcription(client, fake_io):
    login(client)
    digest = hashlib.sha256(b"other").hexdigest()
    response = client.post(
        "/api/ingest/commit",
        json={
            "filename": "memo.wav",
            "content_type": "audio/wav",
            "sha256": digest,
            "storage_path": f"audio/{digest}.wav",
        },
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "sha256 mismatch"
    assert "transcribe" not in fake_io.calls
    assert not any(call[0] == "upsert" for call in fake_io.calls if isinstance(call, tuple))


def test_low_confidence_rejects_without_graph_write(client, fake_io):
    login(client)
    data = b"quiet"
    digest = hashlib.sha256(data).hexdigest()
    fake_io.downloaded = data
    fake_io.transcript = {"text": "maybe", "segments": [{"avg_logprob": -1.4}]}
    response = client.post(
        "/api/ingest/commit",
        json={
            "filename": "memo.wav",
            "content_type": "audio/wav",
            "sha256": digest,
            "storage_path": f"audio/{digest}.wav",
        },
    )
    body = response.get_json()
    assert response.status_code == 422
    assert body["status"] == "rejected"
    assert body["rejection_reason"] == "low transcription confidence"
    assert any(call[0] == "reject" for call in fake_io.calls)
    assert not any(call[0] == "graph" for call in fake_io.calls if isinstance(call, tuple))
    assert not any(call[0] == "save" for call in fake_io.calls if isinstance(call, tuple))


def test_commit_loads_tags_and_graph(client, fake_io):
    login(client)
    data = b"spoken"
    digest = hashlib.sha256(data).hexdigest()
    fake_io.downloaded = data
    response = client.post(
        "/api/ingest/commit",
        json={
            "filename": "memo.wav",
            "content_type": "audio/wav",
            "sha256": digest,
            "storage_path": f"audio/{digest}.wav",
        },
    )
    body = response.get_json()
    assert response.status_code == 200
    assert body["status"] == "loaded"
    assert body["tags"]["people"] == ["Ada"]
    assert body["graph"]["ok"] is True
    saved = next(call for call in fake_io.calls if isinstance(call, tuple) and call[0] == "save")
    assert saved[2]["text"] == "Ada should call the harbor project."
    assert saved[2]["source_id"] == "source-1"
    upsert = next(call for call in fake_io.calls if isinstance(call, tuple) and call[0] == "upsert")
    assert upsert[1]["sha256"] == digest
    assert upsert[1]["status"] == "pending"
    message = next(call for call in fake_io.calls if isinstance(call, tuple) and call[0] == "message")
    assert message[1]["channel"] == "audio"
    assert message[1]["body"] == "Ada should call the harbor project."
    assert body["message"]["id"] == "message-1"


def test_commit_links_apple_voice_memo_author(client, fake_io):
    login(client)
    data = b"spoken"
    digest = hashlib.sha256(data).hexdigest()
    fake_io.downloaded = data
    response = client.post(
        "/api/ingest/commit",
        json={
            "filename": "Audio Message from Sana Keshtkaran.m4a",
            "content_type": "audio/x-m4a",
            "sha256": digest,
            "storage_path": f"audio/{digest}.m4a",
        },
    )
    body = response.get_json()
    assert response.status_code == 200
    message = next(call for call in fake_io.calls if isinstance(call, tuple) and call[0] == "message")
    assert message[1]["contact_name"] == "Sana Keshtkaran"
    assert message[1]["from_addr"] == "Sana Keshtkaran"
    assert message[1]["direction"] == "inbound"
    assert body["message"]["contact_name"] == "Sana Keshtkaran"


def test_loaded_source_is_reused(client, fake_io):
    login(client)
    digest = hashlib.sha256(b"spoken").hexdigest()
    fake_io.existing = {
        "id": "source-9",
        "sha256": digest,
        "status": "loaded",
        "filename": "memo.wav",
        "encoding": "wav",
        "byte_size": 6,
        "transcript": {"text": "already saved", "language": "en", "model": "whisper-1", "confidence": -0.2},
        "tags": {"people": [], "ideas": [], "projects": [], "tasks": []},
    }
    response = client.post(
        "/api/ingest/commit",
        json={
            "filename": "memo.wav",
            "content_type": "audio/wav",
            "sha256": digest,
            "storage_path": f"audio/{digest}.wav",
        },
    )
    body = response.get_json()
    assert response.status_code == 200
    assert body["reused"] is True
    assert body["transcript"] == "already saved"
    assert "transcribe" not in fake_io.calls
    assert not any(call[0] == "graph" for call in fake_io.calls if isinstance(call, tuple))


def test_author_from_apple_voice_memo_filename():
    assert author_from_filename("Audio Message from Sana Keshtkaran.m4a") == "Sana Keshtkaran"
    assert author_from_filename("\u200eAudio Message from Sana Keshtkaran.m4a") == "Sana Keshtkaran"
    assert author_from_filename("memo.wav") is None


def test_message_row_links_apple_sender():
    row = message_row(
        sha256="a" * 64,
        filename="Audio Message from Sana Keshtkaran.m4a",
        text="Hi, Ethan.",
        contact_notion_url="https://app.notion.com/c476b1dbe1dd45cdbb01202d7ba035ef",
    )
    assert row["channel"] == "audio"
    assert row["direction"] == "inbound"
    assert row["contact_name"] == "Sana Keshtkaran"
    assert row["from_addr"] == "Sana Keshtkaran"
    assert row["contact_notion_url"].endswith("c476b1dbe1dd45cdbb01202d7ba035ef")
    assert row["external_id"] == "a" * 64


def test_graph_statements_tag_people_and_ideas():
    statements = graph_statements(
        {
            "hash": "abcdef0123456789" + "0" * 48,
            "filename": "memo.m4a",
            "text": "Ada should call the harbor project.",
            "tags": {
                "people": ["Ada"],
                "ideas": ["harbor"],
                "projects": ["Harbor"],
                "tasks": ["Call Ada"],
            },
        }
    )
    assert statements[0].startswith("#audio_abcdef012345 memo.m4a:")
    assert "#people #Ada" in statements[1]
    assert any("#ideas #harbor" in item for item in statements)
    assert any("#projects #Harbor" in item for item in statements)
    assert any("#tasks #Call_Ada" in item for item in statements)


def test_write_graph_posts_infranodus_statements(monkeypatch):
    monkeypatch.setenv("INFRANODUS_API_KEY", "test-key")
    monkeypatch.setenv("INFRANODUS_GRAPH_NAME", "audio-ingest")

    class FakeResponse:
        status_code = 200
        content = b'{"entriesAndGraphOfContext":{"graphUrl":"https://infranodus.com/ezwalk/audio-ingest/edit","userName":"ezwalk"}}'

        def json(self):
            return {
                "entriesAndGraphOfContext": {
                    "graphUrl": "https://infranodus.com/ezwalk/audio-ingest/edit",
                    "userName": "ezwalk",
                }
            }

    class FakeHttp:
        def __init__(self):
            self.calls = []

        def post(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return FakeResponse()

    http = FakeHttp()
    result = write_graph(
        {
            "hash": "a" * 64,
            "filename": "memo.wav",
            "text": "hello",
            "tags": {"people": ["Ada"], "ideas": [], "projects": [], "tasks": []},
        },
        http=http,
    )
    assert result["ok"] is True
    assert result["name"] == "audio-ingest"
    assert result["url"].endswith("/audio-ingest/edit")
    url, kwargs = http.calls[0]
    assert url == "https://infranodus.com/api/v1/graphAndStatements"
    assert kwargs["json"]["name"] == "audio-ingest"
    assert kwargs["json"]["statements"][0].startswith("#audio_aaaaaaaaaaaa")
    assert kwargs["params"]["doNotSave"] == "false"
    assert kwargs["headers"]["Authorization"] == "Bearer test-key"
