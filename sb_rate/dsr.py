"""DSR v4 has several assistant steps in one turn, including tool calls."""
from .records import Node, iso, lines, text_parts


def parse(path):
    tail = None
    session = turn = None
    for record in lines(path):
        event = record["type"]
        p = record.get("data") or {}
        at = iso(record.get("time"))
        if event == "session":
            if record.get("delegationDepth") or record.get("parentSession"):
                return
            session = record["id"]
        elif event == "turn/start":
            turn = p["turn"]
            asked = False
            visible = []
        elif session and turn is not None:
            if event == "user/message" and (p.get("source") or {}).get("kind") == "user":
                if not p.get("id"):
                    raise ValueError("缺少 DSR 用户消息 ID")
                key = "dsr:u:" + p["id"]
                yield Node(key, tail, "user", text_parts(p.get("content")), at=at)
                tail, asked = key, True
            elif event == "assistant/message" and p["turn"] == turn:
                message = p["message"]
                text = text_parts(message.get("content"))
                if text.strip():
                    visible.append((message, text, at, p.get("interrupted")))
            elif event == "turn/end" and p["turn"] == turn:
                reason = p.get("reason")
                if isinstance(reason, dict):
                    reason = reason.get("kind")
                if asked and visible:
                    m, text, stamp, interrupted = visible[-1]
                    source = m.get("source") or {}
                    key = "dsr:a:" + (m.get("id") or f"{session}:{turn}")
                    yield Node(key, tail, "answer", text, source.get("model"),
                               stamp, bool(interrupted or reason != "completed"))
                else:
                    key = f"dsr:g:{session}:{turn}"
                    yield Node(key, tail, "gap", "", at=at)
                tail, turn = key, None
