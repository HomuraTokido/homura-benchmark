"""Command line entry point. No automatic API calls."""
import argparse
import json
import sqlite3
import sys
import webbrowser
from contextlib import closing
from pathlib import Path

from . import judge
from .metric import Board
from .server import make_server
from .store import ADAPTERS, DEFAULT_DB, inputs, ingest, open_db


def parser():
    root = argparse.ArgumentParser(prog="python -m sb_rate", description="Homura Benchmark · 傻逼率",
                                   allow_abbrev=False)
    root.add_argument("--db", type=Path, default=DEFAULT_DB, help="私人数据库路径，必须在 Git 仓库外")
    actions = root.add_subparsers(dest="action", required=True)
    imp = actions.add_parser("import", help="本地增量导入，不联网", allow_abbrev=False)
    imp.add_argument("--local", action="store_true", help="扫描本机 Codex、Claude Code、DSR 默认目录")
    for source in ADAPTERS:
        imp.add_argument("--" + source, type=Path, action="append", default=[], help="文件或目录，可多次指定")
    stats = actions.add_parser("stats", help="打印汇总，不含原文", allow_abbrev=False)
    stats.add_argument("--json", action="store_true", help="只输出汇总 JSON")
    run = actions.add_parser("judge", help="将新候选和必要的上文交给裁判", allow_abbrev=False)
    run.add_argument("--send", action="store_true", required=True, help="确认发给配置的接口，可能产生费用")
    run.add_argument("--limit", type=int, help="最多处理多少条")
    run.add_argument("--retry-unsure", action="store_true", help="包括裁判上次无法确定的候选")
    serve = actions.add_parser("serve", help="在本机查看排行榜", allow_abbrev=False)
    serve.add_argument("--review", action="store_true", help="额外加载私人对话与手动更正功能")
    serve.add_argument("--open", action="store_true", help="打开默认浏览器")
    return root


def sources(args):
    requests = [(name, path) for name in ADAPTERS for path in getattr(args, name)]
    if args.local:
        for name, folder in (("codex", ".codex/sessions"), ("codex", ".codex/archived_sessions"),
                             ("claude", ".claude/projects"), ("dsr", ".dsr/sessions")):
            directory = Path.home() / folder
            if directory.exists():
                requests.append((name, directory))
    files = []
    for name, path in requests:
        found = list(inputs(name, path))
        if not found and path in getattr(args, name):
            raise ValueError(f"{name} 输入没有匹配的文件")
        files.extend(found)
    if not files:
        raise ValueError("请指定 --local 或具体来源，未找到可导入的文件")
    return list(dict.fromkeys(files))


def display(board, as_json=False):
    data = board.data()
    if as_json:
        print(json.dumps({key: data[key] for key in ("rows", "agi_minimum", "totals", "unknown")},
                         ensure_ascii=False, indent=2))
        return
    print(f"挨过骂就上榜。零挨骂须满 {data['agi_minimum']:,} 次有效回答。共 {len(data['rows'])} 个上榜")
    print("名次\t模型\t有效回答\t挨骂\t每千次\t存疑\t末次使用")
    for row in data["rows"]:
        award = ""
        if not row["hits"]:
            award = "AGI" if row["agi"] else "存疑"
        print("{rank}\t{model}\t{answers}\t{hits}\t{rate:.2f}\t{pending}\t{last}".format(**row), award)
    print(f"共 {len(data['cases'])} 条候选，{data['unknown']} 条未归因，{sum(1 for _ in board.queue())} 条尚未判定")


def main(argv):
    cli = parser()
    if not argv:
        cli.print_help()
        return
    args = cli.parse_args(argv)
    files = sources(args) if args.action == "import" else None
    if args.action == "judge" and args.limit is not None and args.limit < 1:
        cli.error("--limit 必须为正数，未执行")
    with closing(open_db(args.db, create=files is not None)) as db:
        if files:
            changed, total = ingest(db, files)
            print(f"已处理 {changed} 个文件，跳过 {total-changed} 个未变化的文件。")
        board = Board(db)
        if args.action == "serve":
            srv, url = make_server(board, review=args.review)
            with srv:
                print("本机排行榜（Ctrl+C 停止）", url, flush=True)
                if args.open:
                    webbrowser.open(url)
                srv.serve_forever()
        elif args.action == "judge":
            pending = list(board.queue(args.retry_unsure))[:args.limit]
            if pending:
                settings = judge.config()
                for i, (key, user, target) in enumerate(pending, 1):
                    try:
                        verdict, reason = judge.decide(settings, user, target, board.nodes.get(user.parent))
                    except Exception as error:
                        code = getattr(error, "code", type(error).__name__)
                        raise ValueError(f"裁判请求或解析失败（{code}），第 {i} 条未计入，可重试") from None
                    board.judge(key, verdict, reason, settings[1])
                    print(f"已处理 {i}/{len(pending)}", flush=True)
            else:
                print("没有待发送的候选。")
            display(board)
        else:
            display(board, getattr(args, "json", False))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, sqlite3.Error) as error:
        sys.exit(str(error))
