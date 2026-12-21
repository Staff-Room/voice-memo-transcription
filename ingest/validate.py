from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

MAX_BYTES = 25_000_000
ALLOWED_EXTENSIONS = {"m4a", "mp3", "wav", "aac", "caf", "mp4", "webm"}
ALLOWED_CONTENT_TYPES = {
    "audio/mp4",
    "audio/m4a",
    "audio/x-m4a",
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/x-wav",
    "audio/wave",
    "audio/aac",
    "audio/x-caf",
    "audio/webm",
    "video/mp4",
    "video/webm",
    "application/octet-stream",
}


@dataclass(frozen=True)
class PrepareRequest:
    filename: str
    byte_size: int
    content_type: str
    sha256: str
    encoding: str
    storage_path: str


@dataclass(frozen=True)
class CommitRequest:
    filename: str
    content_type: str
    sha256: str
    encoding: str
    storage_path: str


def storage_path_for(sha256: str, encoding: str) -> str:
    return f"audio/{sha256}.{encoding}"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hashes_match(expected: str, data: bytes) -> bool:
    actual = sha256_hex(data)
    if len(expected) != len(actual):
        return False
    return hmac.compare_digest(actual, expected)


def _encoding(filename: str) -> str | None:
    if "." not in filename:
        return None
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return None
    return ext


def _safe_filename(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    name = value.replace("\\", "/").split("/")[-1].strip()
    if not name or len(name) > 200 or name in {".", ".."}:
        return None
    return name


def _sha256(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    digest = value.strip().lower()
    if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
        return None
    return digest


def _content_type(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    media = value.split(";", 1)[0].strip().lower()
    if media not in ALLOWED_CONTENT_TYPES:
        return None
    return media


def _byte_size(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 1 or value > MAX_BYTES:
        return None
    return value


def validate_prepare(payload: dict) -> tuple[PrepareRequest | None, str | None]:
    filename = _safe_filename(payload.get("filename"))
    if filename is None:
        return None, "filename is required"
    encoding = _encoding(filename)
    if encoding is None:
        return None, "source encoding is not supported"
    byte_size = _byte_size(payload.get("byte_size"))
    if byte_size is None:
        return None, "source file size is outside the allowed range"
    content_type = _content_type(payload.get("content_type"))
    if content_type is None:
        return None, "source encoding is not supported"
    digest = _sha256(payload.get("sha256"))
    if digest is None:
        return None, "sha256 must be 64 hex characters"
    return PrepareRequest(
        filename=filename,
        byte_size=byte_size,
        content_type=content_type,
        sha256=digest,
        encoding=encoding,
        storage_path=storage_path_for(digest, encoding),
    ), None


def validate_commit(payload: dict) -> tuple[CommitRequest | None, str | None]:
    digest = _sha256(payload.get("sha256"))
    if digest is None:
        return None, "sha256 must be 64 hex characters"
    filename = _safe_filename(payload.get("filename"))
    if filename is None:
        return None, "filename is required"
    encoding = _encoding(filename)
    if encoding is None:
        return None, "source encoding is not supported"
    content_type = _content_type(payload.get("content_type"))
    if content_type is None:
        return None, "source encoding is not supported"
    storage_path = payload.get("storage_path")
    expected = storage_path_for(digest, encoding)
    if not isinstance(storage_path, str) or storage_path != expected:
        return None, "storage path does not match the file hash"
    return CommitRequest(
        filename=filename,
        content_type=content_type,
        sha256=digest,
        encoding=encoding,
        storage_path=expected,
    ), None


def check_downloaded(data: bytes) -> str | None:
    if len(data) < 1 or len(data) > MAX_BYTES:
        return "source file size is outside the allowed range"
    return None
