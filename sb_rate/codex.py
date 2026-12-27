"""Read user-facing turns only. A raw role=user can be an injected instruction."""
from .records import Node, lines, text_parts, unique


def _prompts(turn, tail, prompts):
    for i, (uid, text, stamp) in enumerate(prompts):
        key = "codex:u:" + (uid or f"{turn}:{i}")
        yield Node(key, tail, "user", text, at=stamp)
        tail = key


def parse(path):
    tail = turn = None
    session = None
    for row in lines(path):
        k, p = row.get("type"), row.get("payload") or {}
        t, at = p.get("type"), row.get("timestamp", "")
        if k == "session_meta":
            if p.get("source") not in ("vscode", "cli", "desktop"):
                return
            session = p.get("id") or p.get("session_id")
            continue
        if not session:
            continue
        if k == "event_msg" and t in ("task_started", "turn_started"):
            turn = p.get("turn_id")
            if not turn:
                raise ValueError("缺少 Codex turn_id")
            trigger = (p.get("turn_attribution") or {}).get("turn_trigger")
            personal = trigger in (None, "composer", "queue", "edit_user_message", "user", "user_input")
            users, legacy, settings, usage = [], [], set(), set()
            final, progress = [], []
            fallback = ""
            continue
        if not turn or p.get("turn_id", turn) != turn:
            continue
        if k == "turn_context":
            settings.add(p.get("model"))
        elif k == "token_usage_record":
            usage.add(p.get("model"))
        elif k == "event_msg" and t == "model_reroute":
            settings.add(p.get("to_model"))
        elif k == "event_msg" and t == "item_completed":
            item = p.get("item", {})
            if item.get("type") == "UserMessage":
                users.append((item.get("id"), text_parts(item["content"]), at))
            elif item.get("type") == "AgentMessage" and item.get("phase") == "final_answer":
                fallback = text_parts(item.get("content"))
        elif k == "event_msg" and t == "user_message":
            legacy.append((p.get("id"), p.get("message", ""), at))
        elif k == "response_item" and t == "message" and p.get("role") == "assistant":
            text = text_parts(p.get("content"))
            if text.strip():
                (progress if p.get("phase") == "commentary" else final).append(text)
        elif k == "event_msg" and t in ("task_complete", "turn_complete", "turn_aborted"):
            interrupted = t == "turn_aborted"
            prompts = (users or legacy) if personal else []
            for node in _prompts(turn, tail, prompts):
                yield node
                tail = node.key
            text = "\n".join(final) or fallback or p.get("last_agent_message") or ""
            if not text and interrupted:
                text = "\n".join(progress)
            key = f"codex:a:{turn}"
            if prompts and text.strip():
                model = unique(settings | usage)
                yield Node(key, tail, "answer", text, model, at, interrupted)
            else:
                yield Node(key, tail, "gap", "", at=at)
            tail, turn = key, None
    # User feedback already exists while the next answer is still being written.
    if turn and personal:
        yield from _prompts(turn, tail, users or legacy)
