from __future__ import annotations

import re

CONFIDENCE_FLOOR = -1.0
TAG_KINDS = ("people", "ideas", "projects", "tasks")
AUDIO_FROM = re.compile(
    r"(?i)^(?:\u200e|\u200f)*audio message from (.+)\.(m4a|mp3|wav|aac|caf|mp4|webm)$"
)


def author_from_filename(filename: str) -> str | None:
    name = filename.replace("\\", "/").split("/")[-1].strip().lstrip("\u200e\u200f")
    match = AUDIO_FROM.match(name)
    if not match:
        return None
    author = " ".join(match.group(1).split())
    return author or None


def assess_transcript(payload: dict) -> tuple[bool, str | None, float | None]:
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        return False, "empty transcript", None
    segments = payload.get("segments")
    if not isinstance(segments, list) or not segments:
        return False, "no segment confidence", None
    logs: list[float] = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        value = segment.get("avg_logprob")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        logs.append(float(value))
    if not logs:
        return False, "no segment confidence", None
    mean = sum(logs) / len(logs)
    if mean < CONFIDENCE_FLOOR:
        return False, "low transcription confidence", mean
    return True, None, mean


def graph_statements(record: dict) -> list[str]:
    digest = record.get("hash") if isinstance(record.get("hash"), str) else ""
    source = f"#audio_{digest[:12]}" if digest else "#audio"
    filename = record.get("filename") if isinstance(record.get("filename"), str) else "audio"
    text = record.get("text") if isinstance(record.get("text"), str) else ""
    statements = [f"{source} {filename}: {text.strip()}".strip()]
    tags = record.get("tags") if isinstance(record.get("tags"), dict) else {}
    for kind in TAG_KINDS:
        for name in tags.get(kind) or []:
            if isinstance(name, str) and name.strip():
                statements.append(f"{source} #{kind} #{_hashtag(name)}")
    return statements


def _hashtag(label: str) -> str:
    parts: list[str] = []
    current: list[str] = []
    for ch in label.strip():
        if ch.isalnum():
            current.append(ch)
        elif current:
            parts.append("".join(current))
            current = []
    if current:
        parts.append("".join(current))
    return "_".join(parts)[:60] or "tag"


def normalize_tags(payload: dict) -> dict[str, list[str]]:
    cleaned: dict[str, list[str]] = {}
    for kind in TAG_KINDS:
        raw = payload.get(kind) if isinstance(payload, dict) else None
        if not isinstance(raw, list):
            raw = []
        seen: set[str] = set()
        labels: list[str] = []
        for item in raw:
            if not isinstance(item, str):
                continue
            label = " ".join(item.split())
            if not label or len(label) > 80:
                continue
            key = label.casefold()
            if key in seen:
                continue
            seen.add(key)
            labels.append(label)
            if len(labels) == 20:
                break
        cleaned[kind] = labels
    return cleaned
