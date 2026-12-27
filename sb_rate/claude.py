"""Claude Code main transcripts, grouped by parentUuid and human turn."""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .records import Node, lines


@dataclass(slots=True)
class _Entry:
    uuid: str
    parent: str | None
    at: str
    kind: str = ""
    text: str = ""
    message_id: str | None = None
    model: str | None = None
    stop: str | None = None


def _text(content: str | list) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        block["text"] for block in content
        if isinstance(block, dict) and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    )


def _entry(row: dict, uuid: str) -> _Entry:
    entry = _Entry(uuid, row.get("parentUuid"), row.get("timestamp") or "")
    message = row.get("message") or {}
    if row.get("isMeta") or not isinstance(message, dict):
        return entry
    content = message.get("content")
    if row.get("type") == "assistant":
        entry.kind = "assistant"
        if message.get("model") == "<synthetic>" or row.get("isApiErrorMessage"):
            entry.kind = "interrupted"
            return entry
        entry.message_id = message.get("id") or uuid
        entry.model = message.get("model") or None
        entry.stop = message.get("stop_reason")
        entry.text = _text(content)
        if not entry.stop and isinstance(content, list) and any(
            isinstance(block, dict) and block.get("type") == "tool_use" for block in content
        ):
            entry.stop = "tool_use"
        return entry

    if row.get("type") != "user" or row.get("toolUseResult") is not None:
        return entry
    if isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") == "tool_result" for block in content
    ):
        return entry
    text = _text(content)
    start = text.lstrip()
    if start.startswith("[Request interrupted by user"):
        entry.kind = "interrupted"
        return entry
    if start.startswith(("<task-notification", "<system-reminder", "<local-command-")):
        return entry
    origin = row.get("origin")
    if origin is None:
        source = (row.get("entrypoint") or "").lower()
        human = not ("sdk" in source or source.startswith(("agent", "system")) or row.get("agentId"))
    else:
        kinds = (origin.get("kind"), origin.get("type")) if isinstance(origin, dict) else ()
        if "task-notification" in kinds:
            return entry
        human = "human" in kinds
    if human and start:
        entry.kind = "user"
        entry.text = text
    else:
        entry.kind = "gap"
    return entry


def _reply(turn: list[_Entry], parent: str) -> Node:
    # The walk collects assistant blocks newest first, including tool-only blocks.
    last = next((e for e in turn if e.text.strip()), None)
    if last is None:
        return Node("claude:gap:" + turn[0].uuid, parent, "gap", "", at=turn[0].at)

    blocks = [e for e in turn if e.message_id == last.message_id]
    stop = next((e.stop for e in blocks if e.stop), None)
    model = next((e.model for e in blocks if e.model), None)
    text = "\n".join(e.text for e in reversed(blocks) if e.text)
    partial = turn[0].message_id != last.message_id or stop not in (None, "end_turn", "stop_sequence")
    return Node("claude:" + last.message_id, parent, "answer", text, model, last.at, partial)


def parse(path: Path) -> Iterator[Node]:
    entries: dict[str, _Entry] = {}
    for index, row in enumerate(lines(path)):
        if isinstance(row, str):
            try:
                row = json.loads(row)
            except json.JSONDecodeError:
                continue
        if not isinstance(row, dict) or row.get("isSidechain"):
            continue
        uuid = row.get("uuid") or f"line:{path.name}:{index}"
        entries[uuid] = _entry(row, uuid)

    # Ignore notification-only forks when finding the tips of real branches.
    parents = set()
    for entry in entries.values():
        if not entry.kind:
            continue
        seen = set()
        while entry.parent in entries and not entries[entry.parent].kind:
            if entry.parent in seen:
                entry.parent = None
                break
            seen.add(entry.parent)
            entry.parent = entries[entry.parent].parent
        parents.add(entry.parent)

    # Close a turn only at a new input or a branch tip. A missing link ends
    # the walk, so an orphan reply cannot attach to a nearby unrelated user.
    emitted = set()
    for entry in entries.values():
        if not entry.kind:
            continue
        boundary = entry.kind in ("user", "gap")
        if not boundary and entry.uuid in parents:
            continue
        cursor = entry.parent if boundary else entry.uuid
        parent = None
        turn = []
        seen = set()
        while cursor in entries and cursor not in seen:
            seen.add(cursor)
            prev = entries[cursor]
            if prev.kind in ("user", "gap"):
                parent = "claude:" + prev.uuid
                if prev.kind == "user" and turn:
                    reply = _reply(turn, parent)
                    parent = reply.key
                    if parent not in emitted:
                        emitted.add(parent)
                        yield reply
                break
            turn.append(prev)
            cursor = prev.parent
        if boundary:
            yield Node("claude:" + entry.uuid, parent, entry.kind, entry.text, at=entry.at)
