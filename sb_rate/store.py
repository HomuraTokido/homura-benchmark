"""Keep source snapshots private and retain decisions across overlapping imports."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import astuple, replace
from pathlib import Path

from . import chatgpt, claude, codex, dsr
from .records import Node

DEFAULT_DB = Path.home() / ".homura-benchmark" / "sb-rate.sqlite3"
ADAPTERS = {"chatgpt": chatgpt, "claude": claude, "codex": codex, "dsr": dsr}
# Bump after parser changes to refresh file snapshots without losing judgments.
FORMAT = 1


def digest(*args):
    return hashlib.sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest()


def open_db(path, create=False):
    path = Path(path).resolve()
    if any((p / ".git").exists() for p in path.parents):
        raise ValueError("私人数据库必须放在 Git 仓库之外")
    if not create and not path.is_file():
        raise ValueError("尚无本地数据，请先执行 import")
    if create:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(path)
    if create:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, stamp TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS nodes (
            file TEXT, id TEXT, parent TEXT, kind TEXT, body TEXT, model TEXT,
            at TEXT, partial INTEGER, PRIMARY KEY(file,id));
        CREATE TABLE IF NOT EXISTS judgments (
            id TEXT PRIMARY KEY, verdict TEXT, reason TEXT, judge TEXT,
            manual TEXT, recorded TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
    return db


def inputs(source, path):
    path = Path(path).expanduser().resolve()
    if path.is_file():
        yield source, path
        return
    if not path.is_dir():
        raise ValueError(f"未找到 {source} 输入目录")
    patterns = {"codex": ("rollout*.jsonl", "rollout*.jsonl.zst"), "claude": ("*.jsonl",),
                "chatgpt": ("conversations*.json",), "dsr": ("*.jsonl.zstd", "*.jsonl")}
    for pattern in patterns[source]:
        for p in sorted(path.rglob(pattern)):
            if source == "claude" and ("subagents" in p.parts or p.name.startswith("agent-")):
                continue
            if p.is_file():
                yield source, p


def ingest(db, files):
    # A Codex archive replaces the same snapshot. Prefer the live file when
    # both were selected, including through overlapping CLI arguments.
    snapshots = {}
    for source, path in files:
        logical = path
        if source == "codex" and path.name.endswith(".jsonl.zst"):
            logical = path.with_suffix("")
        if logical == path or (source, logical) not in snapshots:
            snapshots[source, logical] = path

    changed = total = 0
    with db:
        for (source, logical), path in snapshots.items():
            total += 1
            stat = path.stat()
            token = digest(source, str(logical))
            stamp = f"{FORMAT}:{stat.st_size}:{stat.st_mtime_ns}"
            if logical != path:
                stamp += ":zst"
            if db.execute("SELECT stamp FROM files WHERE id=?", (token,)).fetchone() == (stamp,):
                continue
            db.execute("DELETE FROM nodes WHERE file=?", (token,))
            try:
                seen = {}
                for node in ADAPTERS[source].parse(path):
                    if node.key in seen and seen[node.key] != node:
                        raise ValueError("同文件节点冲突")
                    if node.key not in seen:
                        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?)", (token, *astuple(node)))
                        seen[node.key] = node
            except Exception as exc:
                # A raw JSON parser error may include private text.
                reason = type(exc).__name__
                if isinstance(exc, ImportError) and exc.name == "zstandard":
                    reason = "读取压缩记录需要 Python 3.14+ 或安装 zstandard"
                raise ValueError(f"{source} 输入 #{total} 读取失败（{reason}），本批未写入") from None
            db.execute("INSERT OR REPLACE INTO files VALUES(?,?)", (token, stamp))
            changed += 1
        if not total:
            raise ValueError("没有找到匹配的聊天文件")
    return changed, total


def graph(db):
    nodes = {}
    for row in db.execute("SELECT id,parent,kind,body,model,at,partial FROM nodes ORDER BY file,id"):
        n = Node(*row)
        old = nodes.get(n.key)
        if old:
            # Never choose a branch by import order. Preserve both originals in SQLite.
            if (old.kind, old.text) != (n.kind, n.text):
                n = Node(n.key, None, "gap", "")
            else:
                n = replace(n, parent=n.parent if old.parent == n.parent else None,
                            model=n.model if old.model == n.model else None,
                            at=min(filter(None, [old.at, n.at]), default=""),
                            partial=old.partial and n.partial)
        nodes[n.key] = n
    return nodes
