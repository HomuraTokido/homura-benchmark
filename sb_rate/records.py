"""Adapters expose the visible conversation tree, never raw tool traffic."""
from __future__ import annotations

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


def lines(path: Path):
    opener = open
    if path.suffix.lower() == ".zstd":
        try:
            from compression import zstd
        except ImportError:
            try:
                import zstandard as zstd
            except ImportError:
                raise ValueError("读取 DSR .zstd 请使用 Python 3.14+ 或安装 zstandard") from None
        opener = zstd.open
    with opener(path, "rb") as stream:
        for number, raw in enumerate(stream, 1):
            if not raw.strip():
                continue
            try:
                yield json.loads(raw)
            except (ValueError, UnicodeError):
                if not raw.endswith(b"\n") and not stream.read(1):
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
