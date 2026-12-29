"""Adapters expose the visible conversation tree, never raw tool traffic."""
from __future__ import annotations

import io
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class Node:
    key: str
    parent: str | None
    kind: str
    text: str
    model: str | None = None
    at: str = ""
    partial: bool = False


def _zstd_lines(source):
    try:
        from compression import zstd
    except ImportError:
        import zstandard

        # The third-party binary reader lacks readline and can return early
        # on truncated frames. Codex stores the original length in the header.
        expected = zstandard.frame_content_size(source.peek(18))
        with io.BufferedReader(zstandard.open(source, "rb")) as stream:
            yield from stream
            if stream.tell() < expected:
                raise ValueError("压缩记录不完整")
    else:
        with zstd.open(source, "rb") as stream:
            yield from stream


def lines(path: Path):
    compressed = path.suffix.lower() in (".zst", ".zstd")
    with path.open("rb") as source:
        rows = _zstd_lines(source) if compressed else source
        for number, raw in enumerate(rows, 1):
            if not raw.strip():
                continue
            try:
                yield json.loads(raw)
            except (ValueError, UnicodeError):
                if not compressed and not raw.endswith(b"\n"):
                    # A live writer can still be appending this record.
                    return
                raise ValueError(f"第 {number} 行 JSON 不完整") from None


def text_parts(parts):
    if isinstance(parts, str):
        return parts
    return "\n".join(b["text"] for b in (parts or []) if isinstance(b, dict)
                     and b.get("type") in ("text", "input_text", "output_text")
                     and isinstance(b.get("text"), str))


def iso(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc).isoformat()
    return value or ""


def unique(values):
    known = {v for v in values if isinstance(v, str) and v.strip()}
    return next(iter(known)) if len(known) == 1 else None
