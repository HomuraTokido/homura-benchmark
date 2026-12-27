"""Only regex candidates need semantic review. Every answer contributes at most one hit."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from fractions import Fraction

from .store import digest, graph

UNKNOWN = "模型未知"
UNASSIGNED = "未归因"
AGI_MIN_ANSWERS = 1000
# Match SB as a token (including next to Chinese), not the end of USB.
SEP = r"[\s.。,，·_\-*~～/]{0,5}"
WORDS = re.compile(
    rf"(?:傻|煞|沙){SEP}(?:逼|比|屄|笔|筆|哔|嗶|币|幣|[bBxX×])"
    rf"|(?<![a-z0-9])(?:s{SEP}b|sha{SEP}bi)(?![a-z0-9])", re.I)
UNSPECIFIED = {"", "unknown", "auto", "default", "router", "<unknown>", "dynamic", "automatic"}


def match(text):
    return WORDS.search(unicodedata.normalize("NFKC", text))


def model_name(node):
    if not node:
        return UNASSIGNED
    name = (node.model or "").strip()
    if name.lower() in UNSPECIFIED or name.startswith("<"):
        return UNKNOWN
    return name


def day(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().date().isoformat()
    except (ValueError, OverflowError, OSError):
        return ""


class Board:
    def __init__(self, db):
        self.db = db
        self.nodes = graph(db)
        self.cases = {}
        for n in self.nodes.values():
            if n.kind != "user" or not match(n.text):
                continue
            target = None
            trail = []
            for item in self.history(n):
                trail.append(item.key)
                if item.kind == "answer":
                    target = item
                    break
                if item.kind == "gap":
                    break
            # Stable across re-imports, but changed text or attribution needs a fresh decision.
            key = digest(trail, n.text, target.text if target else None)
            self.cases[key] = n, target

    def history(self, node):
        seen = set()
        while node and node.key not in seen:
            yield node
            seen.add(node.key)
            if node.kind == "gap":
                break
            node = self.nodes.get(node.parent)

    def detail(self, key):
        return {"messages": [asdict(m) for m in reversed(list(self.history(self.cases[key][0])))]}

    def queue(self, retry=False):
        decided = {k for k, verdict, manual in self.db.execute("SELECT id,verdict,manual FROM judgments")
                   if manual or verdict and not (retry and verdict == "unsure")}
        for k, (n, target) in self.cases.items():
            if k not in decided:
                yield k, n, target

    def judge(self, key, verdict, reason, judge):
        if key not in self.cases or verdict not in ("yes", "no", "unsure"):
            raise ValueError("无效判定")
        with self.db:
            self.db.execute("""INSERT INTO judgments(id,verdict,reason,judge) VALUES(?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET verdict=excluded.verdict,reason=excluded.reason,
                judge=excluded.judge,recorded=CURRENT_TIMESTAMP""", (key, verdict, reason, judge))

    def review(self, key, verdict):
        if key not in self.cases or verdict not in ("yes", "no", "unsure", "reset"):
            raise ValueError("无效更正")
        with self.db:
            self.db.execute("""INSERT INTO judgments(id,manual) VALUES(?,?)
                ON CONFLICT(id) DO UPDATE SET manual=excluded.manual""",
                            (key, None if verdict == "reset" else verdict))

    def data(self):
        saved = {k: (v, reason, manual) for k, v, reason, manual in
                 self.db.execute("SELECT id,verdict,reason,manual FROM judgments")}
        totals, hits, pending = Counter(), Counter(), Counter()
        latest, states, cases = {}, {}, []
        unknown = 0
        for answer in self.nodes.values():
            if answer.kind != "answer":
                continue
            model = model_name(answer)
            totals[model] += 1
            latest[model] = max(latest.get(model, ""), day(answer.at))
        for k, (user, target) in self.cases.items():
            raw, reason, manual = saved.get(k, (None, None, None))
            verdict = manual or raw or "unsure"
            if not target:
                unknown += 1
                reason = "缺少对应回答，不计入任何模型。" + (reason or "")
            else:
                states.setdefault(target.key, set()).add(verdict)
            cases.append(dict(id=k, text=user.text, model=model_name(target), at=user.at,
                              reason=reason or "尚未调用裁判", manual=bool(manual), verdict=verdict))
        for key, decisions in states.items():
            model = model_name(self.nodes[key])
            if "yes" in decisions:
                hits[model] += 1
            elif "unsure" in decisions:
                pending[model] += 1
        rows = []
        eligible = [m for m in totals
                    if m != UNKNOWN and (hits[m] > 0 or totals[m] >= AGI_MIN_ANSWERS)]
        eligible.sort(key=lambda m: (Fraction(hits[m], totals[m]), m))
        last_rate = rank = None
        for i, model in enumerate(eligible, 1):
            rate = Fraction(1000 * hits[model], totals[model])
            if rate != last_rate:
                rank = i
            last_rate = rate
            rows.append(dict(model=model, rank=rank, agi=not hits[model] and not pending[model],
                             answers=totals[model], hits=hits[model], pending=pending[model],
                             rate=float(rate), last=latest[model]))
        return dict(rows=rows, agi_minimum=AGI_MIN_ANSWERS, unknown=unknown,
                    totals=dict(answers=sum(totals.values()), hits=sum(hits.values()),
                                pending=sum(pending.values())),
                    cases=sorted(cases, key=lambda c: c["at"], reverse=True))
