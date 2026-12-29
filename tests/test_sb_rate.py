"""Synthetic records only. No private data or real API key is required."""
import json
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from sb_rate import judge
from sb_rate.metric import Board, match
from sb_rate.records import Node
from sb_rate.store import ingest, inputs, open_db


def compressed(data):
    try:
        from compression import zstd
    except ImportError:
        try:
            import zstandard as zstd
        except ImportError:
            raise unittest.SkipTest("requires Python 3.14+ or zstandard")
    return zstd.compress(data)


def gpt(key, parent, role, text, model=None, **extra):
    return {"parent": parent, "message": {
        "id": key, "author": {"role": role}, "content": {"parts": [text]},
        "metadata": {"model_slug": model}, **extra}}


class MetricTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = open_db(self.root / "test.sqlite", create=True)
        self.addCleanup(self.db.close)

    def log(self, name, rows):
        path = self.root / (name + ".jsonl")
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        ingest(self.db, [(name, path)])
        return Board(self.db)

    def add_answers(self, board, model, start, stop):
        for i in range(start, stop):
            key = f"test:{model}:{i}"
            board.nodes[key] = Node(key, None, "answer", "模拟回答", model)

    def test_only_unscolded_models_need_1000_answers(self):
        b = Board(self.db)
        self.add_answers(b, "small", 0, 999)
        self.add_answers(b, "unknown", 0, 1001)
        self.assertEqual(b.data()["rows"], [])
        self.add_answers(b, "eligible", 0, 1000)
        rows = b.data()["rows"]
        self.assertEqual([(r["model"], r["rank"], r["rate"]) for r in rows],
                         [("eligible", 1, 0)])
        self.assertTrue(rows[0]["agi"])
        self.assertEqual(b.data()["totals"]["answers"], 3000)
        self.add_answers(b, "small", 999, 1000)
        self.assertEqual([r["rank"] for r in b.data()["rows"]], [1, 1])

    def chat(self):
        mapping = {
            "y": gpt("y", "x", "user", "你真是傻逼"),
            "x": gpt("x", "a", "user", "你是傻逼吗？"),
            "a": gpt("a", None, "assistant", "原回答", "foo-v1"),
            "z": gpt("z", "a", "user", "我现在都想骂你傻逼了"),
            "b": gpt("b", "z", "assistant", "被打断的内容", "foo-v2", status="in_progress"),
            "q": gpt("q", "b", "user", "写个有傻逼的段子"),
            "r": gpt("r", "x", "assistant", "另一个分支"),
            "i": gpt("i", "r", "user", "什么叫傻逼"),
        }
        return json.dumps([{"default_model_slug": "wrong", "mapping": mapping, "current_node": "b"}])

    def test_fork_switch_overlap_and_manual_review(self):
        path, copy = self.root / "conversations.json", self.root / "export.zip"
        path.write_text(self.chat(), encoding="utf-8")
        with zipfile.ZipFile(copy, "w") as z:
            z.writestr("data/conversations-001.json", self.chat())
        files = [("chatgpt", f) for f in (path, copy)]
        self.assertEqual(ingest(self.db, files), (2, 2))
        b = Board(self.db)
        self.assertEqual(len(b.nodes), 8)
        self.assertTrue(b.nodes["chatgpt:b"].partial)
        queue = list(b.queue())
        self.assertEqual(len(queue), 5)
        for k, n, target in queue:
            b.judge(k, "yes" if target.model == "foo-v1" else "no", "示例", "fake")
        self.assertEqual(ingest(self.db, files), (0, 2))
        b = Board(self.db)
        self.assertFalse(list(b.queue()))
        self.assertEqual([r["model"] for r in b.data()["rows"]], ["foo-v1"])
        self.assertFalse(b.data()["rows"][0]["agi"])
        self.assertEqual(b.data()["rows"][0]["rate"], 1000)
        for model in ("foo-v1", "foo-v2"):
            self.add_answers(b, model, 1, 1000)
        rows = {r["model"]: r for r in b.data()["rows"]}
        self.assertEqual(rows["foo-v1"]["hits"], 1)
        self.assertEqual(rows["foo-v1"]["rate"], 1)
        self.assertEqual(rows["foo-v2"]["rank"], 1)
        self.assertEqual(rows["foo-v1"]["rank"], 2)
        keys = [k for k, n, t in queue if t.model == "foo-v1"]
        for k in keys:
            b.review(k, "no")
        self.assertEqual(Board(self.db).data()["totals"]["hits"], 0)
        b.review(keys[0], "unsure")
        self.assertEqual(sum(r["pending"] for r in b.data()["rows"]), 1)
        b.review(keys[0], "reset")
        self.assertEqual(sum(r["hits"] for r in b.data()["rows"]), 1)

    def test_codex_interrupt_and_automation(self):
        def event(t, **payload):
            return {"type": "event_msg", "payload": dict(type=t, **payload)}
        rows = [{"type": "session_meta", "payload": {"source": "vscode", "id": "s"}}]
        for turn, trigger in [("a", "composer"), ("b", "automation_heartbeat_scheduled")]:
            rows += [event("task_started", turn_id=turn, turn_attribution={"turn_trigger": trigger}),
                     {"type": "turn_context", "payload": {"turn_id": turn, "model": "m"}},
                     event("item_completed", item={"id": turn, "type": "UserMessage",
                                                   "content": [{"type": "text", "text": "问题"}]}),
                     {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                      "phase": "commentary", "content": [{"type": "output_text", "text": "已经改掉原文件"}]}},
                     event("turn_aborted", turn_id=turn)]
        b = self.log("codex", rows)
        self.assertEqual(b.data()["totals"]["answers"], 1)
        self.assertTrue(b.nodes["codex:a:a"].partial)
        self.assertEqual(b.nodes["codex:a:b"].kind, "gap")

    def test_codex_archive_matches_incremental_import_and_preserves_reviews(self):
        def event(kind, **fields):
            return {"type": "event_msg", "payload": dict(type=kind, **fields)}

        rows = [{"type": "session_meta", "payload": {"source": "cli", "id": "s"}},
                event("task_started", turn_id="a"), event("user_message", message="问题"),
                {"type": "turn_context", "payload": {"model": "m"}},
                event("task_complete", turn_id="a", last_agent_message="回答"),
                event("task_started", turn_id="b"), event("user_message", message="SB")]
        plain = self.root / "archived_sessions" / "rollout-s.jsonl"
        plain.parent.mkdir()
        archive = plain.with_suffix(".jsonl.zst")
        data = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
        plain.write_bytes(data)
        ingest(self.db, inputs("codex", self.root))
        before = Board(self.db)
        key, _, _ = next(before.queue())
        before.review(key, "no")

        archive.write_bytes(compressed(data))
        plain.unlink()
        self.assertEqual(ingest(self.db, inputs("codex", self.root)), (1, 1))
        self.assertEqual(ingest(self.db, inputs("codex", archive)), (0, 1))
        self.assertEqual(Board(self.db).data(), before.data())
        self.assertEqual(self.db.execute("SELECT count(*) FROM files").fetchone()[0], 1)
        fresh = open_db(self.root / "fresh.sqlite", create=True)
        self.addCleanup(fresh.close)
        ingest(fresh, inputs("codex", self.root))
        self.assertEqual(Board(fresh).nodes, before.nodes)

        # The uncompressed copy wins even if the archive is picked first.
        archive.write_bytes(archive.read_bytes()[:-1])
        plain.write_bytes(data)
        self.assertEqual(ingest(self.db, [("codex", archive), ("codex", plain)]), (1, 1))
        plain.unlink()
        with self.assertRaises(ValueError):
            ingest(self.db, inputs("codex", self.root))
        self.assertEqual(Board(self.db).data(), before.data())

    def test_feedback_visible_before_next_codex_answer(self):
        def event(t, **p):
            return {"type": "event_msg", "payload": dict(type=t, **p)}
        rows = [{"type": "session_meta", "payload": {"source": "vscode", "id": "s"}},
                event("task_started", turn_id="a"), event("user_message", message="问题"),
                {"type":"turn_context", "payload":{"model":"m"}},
                event("task_complete", turn_id="a", last_agent_message="一次就评第一"),
                event("task_started", turn_id="b"), event("user_message", message="你是傻逼吗"),
                event("user_message", message="我在骂你傻逼")]
        b = self.log("codex", rows)
        self.assertEqual(len(list(b.queue())), 2)
        for k, _, target in b.queue():
            self.assertEqual(target.key, "codex:a:a")
            b.judge(k, "yes", "示例", "test")
        self.assertEqual(b.data()["totals"], {"answers": 1, "hits": 1, "pending": 0})
        b = self.log("codex", rows + [event("task_complete", turn_id="b", last_agent_message="收到")])
        self.assertEqual(list(b.queue()), [])
        self.assertEqual(b.data()["totals"]["hits"], 1)

    def test_no_guess_across_broken_branches_or_reused_ids(self):
        files = []
        for i in range(2):
            path = self.root / f"conversations-{i}.json"
            mapping = {
                "a": gpt("a", None, "assistant", "回答", "m1"),
                "b": gpt("b", None, "assistant", "其他回答", "m2"),
                "u": gpt("u", "a" if i else "b", "user", "你是傻逼吗"),
                "v": gpt("v", "missing", "user", "傻比"),
            }
            path.write_text(json.dumps({"mapping": mapping}), encoding="utf-8")
            files.append(("chatgpt", path))
        ingest(self.db, files)
        b = Board(self.db)
        self.assertEqual(b.data()["unknown"], 2)
        # The LLM can still classify an insult without assigning it to a model.
        self.assertEqual(len(list(b.queue())), 2)
        for key, _, target in b.queue():
            self.assertIsNone(target)
            b.judge(key, "yes", "对象未能归属到具体回答", "test")
        self.assertFalse(list(b.queue()))
        self.assertEqual(b.data()["totals"]["hits"], 0)
        self.assertEqual(b.data()["totals"]["answers"], 2)

    def test_failed_update_keeps_previous_snapshot_and_corrections(self):
        path = self.root / "conversations.json"
        path.write_text(self.chat(), encoding="utf-8")
        files = [("chatgpt", path)]
        ingest(self.db, files)
        b = Board(self.db)
        key = next(b.queue())[0]
        b.review(key, "yes")
        path.write_text("invalid json", encoding="utf-8")
        with self.assertRaises(ValueError):
            ingest(self.db, files)
        self.assertEqual(Board(self.db).data(), b.data())
        self.assertEqual(len(Board(self.db).nodes), 8)

    def test_claude_tool_result_is_not_the_user(self):
        def msg(key, parent, role, text, stop=None):
            return dict(uuid=key, parentUuid=parent, type=role,
                        message=dict(id="m" + key, model="model", content=text, stop_reason=stop))
        b = self.log("claude", [
            msg("u", None, "user", "开始"),
            msg("p", "u", "assistant", "查资料", "tool_use"),
            msg("t", "p", "user", [{"type": "tool_result", "content": "傻逼"}]),
            msg("a", "t", "assistant", "结果", "end_turn"),
            msg("h", "a", "user", "傻B"),
            msg("j", "a", "user", "傻 逼"),
            dict(msg("s", "a", "user", "傻逼"), isSidechain=True)])
        self.assertEqual([(n.text, a.text) for _, n, a in b.queue()], [("傻B", "结果"), ("傻 逼", "结果")])
        self.assertEqual(b.data()["totals"]["pending"], 1)
        self.assertEqual(b.data()["totals"]["answers"], 1)

    def test_dsr_merge_by_model_and_interruption(self):
        rows = [{"type": "session", "id": "s", "delegationDepth": 0}]
        for i, kind in enumerate(("completed", "interrupted")):
            rows += [{"type": "turn/start", "data": {"turn": i}},
                     {"type": "user/message", "data": {"id": str(i), "source": {"kind": "user"},
                                                      "content": "你是sb吗" if i else "问题"}},
                     {"type": "assistant/message", "data": {"turn": i, "message": {
                         "id": str(i), "content": "可见回答", "source": {"model": "foo-v1"}}}},
                     {"type": "turn/end", "data": {"turn": i, "reason": {"kind": kind}}}]
        self.log("dsr", rows)
        path = self.root / "conversations.json"
        path.write_text(self.chat(), encoding="utf-8")
        ingest(self.db, [("chatgpt", path)])
        b = Board(self.db)
        self.add_answers(b, "foo-v1", 3, 1000)
        self.assertEqual(next(r["answers"] for r in b.data()["rows"] if r["model"] == "foo-v1"), 1000)
        self.assertTrue(b.nodes["dsr:a:1"].partial)

    def test_regex_and_minimal_judge_request(self):
        for example in ["你是傻逼吗", "Ｓ．Ｂ", "他是个shabi", "傻*屄", "煞笔"]:
            self.assertTrue(match(example))
        self.assertFalse(match("USB 和 sbin"))
        path = self.root / "test.json"
        path.write_text(self.chat(), encoding="utf-8")
        ingest(self.db, [("chatgpt", path)])
        b = Board(self.db)
        k, n, target = next(b.queue())
        seen = []

        class Mock(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                content = json.dumps(dict(verdict="unsure", reason="指向不清"))
                self.wfile.write(json.dumps({"choices": [{"message": {"content": content}}]}).encode())

        with HTTPServer(("127.0.0.1", 0), Mock) as server:
            thread = threading.Thread(target=server.handle_request, daemon=True)
            thread.start()
            settings = (f"http://127.0.0.1:{server.server_port}/v1/chat/completions", "test", "")
            b.judge(k, *judge.decide(settings, n, target), "test")
            thread.join(2)
        payload = json.loads(seen[0]["messages"][-1]["content"])
        self.assertEqual(set(payload.values()), {n.text, target.text})
        self.assertNotIn(k, dict((k, n) for k, n, _ in b.queue()))
        self.assertIn(k, [key for key, _, _ in b.queue(retry=True)])
