"""Read message branches from a ChatGPT JSON export or its original ZIP."""

import json
import re
import zlib
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from .records import Node


_SHARD = re.compile(r"conversations(?:[._ -]?\d+| ?\(\d+\))?\.json", re.I)


def _documents(path: Path) -> Iterator[object]:
    try:
        if path.suffix.lower() != ".zip":
            with path.open("rb") as stream:
                yield json.load(stream)
            return

        with ZipFile(path) as archive:
            for entry in archive.infolist():
                if _SHARD.fullmatch(entry.filename.rsplit("/", 1)[-1]):
                    with archive.open(entry) as stream:
                        yield json.load(stream)
    except (OSError, ValueError, BadZipFile, EOFError, RuntimeError, zlib.error):
        raise ValueError("无法读取 ChatGPT 导出文件") from None


def _string(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _time(value: object) -> str:
    if not isinstance(value, (int, float, str)) or isinstance(value, bool):
        return ""
    try:
        if isinstance(value, str):
            try:
                value = float(value)
            except ValueError:
                if value.endswith("Z"):
                    value = value[:-1] + "+00:00"
                return datetime.fromisoformat(value).isoformat()
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return ""


def _model(metadata: dict) -> str | None:
    slug = _string(metadata.get("model_slug"))
    resolved = _string(metadata.get("resolved_model_slug"))
    if slug and resolved and slug != resolved:
        return None
    return resolved or slug


def _role(message: object) -> str | None:
    author = message.get("author") if isinstance(message, dict) else None
    return _string(author.get("role")) if isinstance(author, dict) else None


def _node(message: dict, mapping_id: str, parent: str | None) -> Node | None:
    role = _role(message)
    if role not in ("user", "assistant"):
        return None
    metadata = message.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    if (metadata.get("is_visually_hidden_from_conversation") or metadata.get("is_hidden")
            or message.get("is_hidden") or message.get("recipient") not in (None, "all")
            or message.get("channel") not in (None, "final")
            or metadata.get("channel") not in (None, "final")):
        return None

    content = message.get("content")
    if not isinstance(content, dict):
        content = {}
    if content.get("content_type") not in (None, "text", "multimodal_text"):
        return None
    parts = content.get("parts")
    text = "\n".join(p for p in parts if isinstance(p, str)) if isinstance(parts, list) else ""
    identifier = _string(message.get("id")) or _string(mapping_id)
    if identifier is None:
        raise ValueError("ChatGPT 消息缺少标识")
    key = "chatgpt:" + identifier
    at = _time(message.get("create_time"))
    if role == "user":
        return Node(key, parent, "user", text, at=at) if text.strip() else None

    status = message.get("status")
    finish = metadata.get("finish_details")
    partial = (status not in (None, "finished_successfully")
               or metadata.get("is_complete") is False
               or (isinstance(finish, dict) and finish.get("type") in ("max_tokens", "length")))
    if not text.strip():
        if partial or message.get("end_turn") is True:
            return Node(key, parent, "gap", "", at=at)
        return None
    return Node(key, parent, "answer", text, model=_model(metadata), at=at, partial=partial)


def _branch_nodes(mapping: dict) -> Iterator[Node]:
    # Resolve ancestors first, even for unordered exports and very long branches.
    # A skipped entry inherits only its own parent's nearest emitted key.
    nearest: dict[str, str | None] = {}
    for start in mapping:
        chain = {}
        current = start
        while current in mapping and current not in nearest:
            if current in chain:
                raise ValueError("ChatGPT 会话父链存在循环")
            entry = mapping[current]
            if not isinstance(entry, dict):
                break
            chain[current] = entry
            current = _string(entry.get("parent"))

        parent = nearest.get(current)
        while chain:
            mapping_id, entry = chain.popitem()
            message = entry.get("message")
            if isinstance(message, dict):
                node = _node(message, mapping_id, parent)
                if node is not None:
                    yield node
                    parent = node.key
            nearest[mapping_id] = parent


def parse(path: Path) -> Iterator[Node]:
    found = False
    for document in _documents(path):
        conversations = document if isinstance(document, list) else [document]
        for conversation in conversations:
            mapping = conversation.get("mapping") if isinstance(conversation, dict) else None
            if not isinstance(mapping, dict):
                raise ValueError("文件不符合 ChatGPT 会话格式")
            if any(isinstance(entry, dict) and _role(entry.get("message"))
                   for entry in mapping.values()):
                found = True
            yield from _branch_nodes(mapping)
    if not found:
        raise ValueError("未找到 ChatGPT 会话消息")
