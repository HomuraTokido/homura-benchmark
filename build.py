"""Build the public database and standalone page from the checked-in JSON."""
import json
import re
import sqlite3
from datetime import date
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from sb_rate.ranking import AGI_MIN_ANSWERS, rank_models

ROOT = Path(__file__).resolve().parent
TABLES = ("capabilities", "observations", "evidence_links", "input_specs",
          "inferences", "api_prices", "opinions")
DEEPSEEK = "DeepSeek V4.1 Flash"


def load(db):
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    for table in TABLES:
        data = json.loads((ROOT / "data" / f"{table}.json").read_text(encoding="utf-8"))
        columns = [r["name"] for r in db.execute(f"PRAGMA table_info({table})")]
        for row in data:
            refs = row.pop("refs", []) if table == "opinions" else []
            if row.keys() - set(columns):
                raise ValueError(f"{table}: unknown keys {row.keys() - set(columns)}")
            db.execute(f"INSERT INTO {table} VALUES ({','.join('?' for _ in columns)})",
                       [row.get(k) for k in columns])
            for ref in refs:
                db.execute("INSERT INTO opinion_sources VALUES (?,?)", (row["id"], ref))
    db.commit()


def source(text):
    label, sep, url = (text or "").partition("https://")
    if not sep:
        return escape(label)
    parts = re.split(r"(\s+)", url, maxsplit=1)
    address = sep + parts[0]
    if not urlsplit(address).hostname:
        raise ValueError(address)
    return (escape(label) + f'<a href="{escape(address)}" rel="noreferrer">查看来源 ↗</a>'
            + escape("".join(parts[1:])))


def public_board():
    """Only publish the checked-in aggregate, never a local transcript or verdict."""
    data = json.loads((ROOT / "data/sb_rate.json").read_text(encoding="utf-8"))
    if set(data) != {"date", "models", "totals"}:
        raise ValueError("Public snapshots contain date, models and totals only")
    date.fromisoformat(data["date"])
    counts = {"answers", "hits", "pending"}
    for item in [data["totals"], *data["models"]]:
        fields = counts if item is data["totals"] else counts | {"model", "last"}
        if set(item) != fields or any(type(item[k]) is not int or item[k] < 0 for k in counts):
            raise ValueError("Unexpected public ranking fields or counts")
        if item["hits"] + item["pending"] > item["answers"]:
            raise ValueError("Invalid answer count")
    if len({r["model"] for r in data["models"]}) != len(data["models"]):
        raise ValueError("Duplicate model in public snapshot")
    if any(sum(r[k] for r in data["models"]) > data["totals"][k] for k in counts):
        raise ValueError("Public rows exceed totals")
    rows = rank_models(data["models"])
    board = dict(rows=rows, date=data["date"], totals=data["totals"], agi_minimum=AGI_MIN_ANSWERS)
    agi = sum(r["agi"] for r in rows)
    unsure = sum(not r["agi"] and not r["hits"] for r in rows)
    lead = f"{len(rows)} 个模型上榜，" if rows else "暂无模型上榜"
    if agi:
        verdict, color = f"{agi} 个达成 AGI。", "yes"
    elif unsure:
        verdict, color = f"{unsure} 个存疑。", ""
    else:
        verdict = "都不是 AGI。" if len(rows) > 1 else "不是 AGI。" if rows else ""
        color = "no"
    highest = max((r["rate"] for r in rows), default=0) or 1
    lines = []
    for r in rows:
        badge, tone = ("达成 AGI", "yes") if r["agi"] else ("不是 AGI", "no") if r["hits"] else ("存疑", "")
        rate = "&lt;0.01" if 0 < r["rate"] < 0.005 else f'{r["rate"]:.2f}'
        lines.append(f'<tr><td>{r["rank"]}</td><td>{escape(r["model"])}</td>'
                     f'<td>{r["answers"]:,}</td><td>{r["hits"]:,}</td>'
                     f'<td style="--rate:{100*r["rate"]/highest:.2f}%">{rate}</td>'
                     f'<td>{r["pending"]}</td><td>{escape(r["last"])}</td>'
                     f'<td class="{tone}">{badge}</td></tr>')
    return dict(lead=lead, verdict=verdict, tone=color, ranking="\n".join(lines),
                boardDate=data["date"].replace("-", "."), totalAnswers=f'{data["totals"]["answers"]:,}',
                totalHits=f'{data["totals"]["hits"]:,}', threshold=f'{AGI_MIN_ANSWERS:,}',
                boardJSON=json.dumps(board, ensure_ascii=False).replace("<", "\\u003c"),
                shareJS=(ROOT / "share.js").read_text(encoding="utf-8"))


def render(db):
    def query(sql, *args):
        return db.execute(sql, args).fetchall()

    models = [r[0] for r in query("SELECT model FROM models ORDER BY model")]
    cases = {r["id"]: r for r in query("SELECT * FROM observations")}

    def case(ref):
        row = cases[ref]
        meta = " · ".join(filter(None, (row["period"], row["point"], row["conditions"])))
        return (f'<p class="ref">#{ref:02}　{escape(meta)}<br>'
                f'{source(row["evidence"])}</p>')

    opinions = []
    for row in query("SELECT * FROM opinions ORDER BY as_of DESC, id DESC"):
        score = "" if row["score"] is None else f' · {row["score"]:g}（{escape(row["scale"])}）'
        refs = query("SELECT observation_id FROM opinion_sources WHERE opinion_id=?", row["id"])
        opinions.append(f'<article><b>{escape(row["author"])} · {escape(row["model"])} · '
                        f'{escape(row["task"] or "整体")} · {escape(row["as_of"])}{score}</b>'
                        f'<p>{escape(row["comment"])}</p>{"".join(case(r[0]) for r in refs)}</article>')

    prices = []
    # Each model, currency and billing tier has an independent quote history.
    for r in query("""
        SELECT a.* FROM api_prices a
        WHERE a.as_of = (
            SELECT max(b.as_of) FROM api_prices b
            WHERE b.model=a.model AND b.currency=a.currency AND b.tier=a.tier
        )
        ORDER BY a.model,a.rowid
    """):
        unit = {"USD": "$", "CNY": "¥"}[r["currency"]]
        rates = [r[k + "_per_million"] for k in ("input", "cached", "output")]
        if not r["source"].startswith("https://"):
            raise ValueError("Expected an HTTPS pricing URL")
        prices.append(f'<tr data-rates="{",".join(map(str, rates))}" data-lo="{r["min_input"]}" '
                      f'data-hi="{r["max_input"] or ""}" data-unit="{unit}">'
                      f'<td><a href="{escape(r["source"])}">{escape(r["model"])}</a></td>'
                      f'<td title="{escape(r["conditions"])}">{escape(r["tier"])}</td>'
                      f'<td>{escape(r["as_of"])}</td>'
                      + "".join(f"<td>{unit}{v:g}</td>" for v in rates) + "<td>—</td></tr>")

    # DeepSeek observations start with a release label, followed by optional tool details.
    versions = {r["id"]: r["conditions"].split(" · ", 1)[0] for r in cases.values()
                if r["model"] == DEEPSEEK and re.match(r"^(初版|[0-9]{4})(?: · |$)", r["conditions"] or "")}
    # Use first appearance so adding a later retest of an old release won't move the badge back.
    first_seen = {}
    for ref, version in versions.items():
        date = cases[ref]["period"] or ""
        first_seen[version] = min(first_seen.get(version, date), date)
    latest = max(first_seen, key=first_seen.get, default=None)

    def badge(version, label):
        return f' <sup class="version" title="{label} {version}">{version}</sup>'

    def heading(model):
        tag = badge(latest, "最新收录版本") if model == DEEPSEEK and latest else ""
        return f"<span>{escape(model)}{tag}</span>"

    matrix = ['<div class="head"><span>任务与能力</span>'
              + "".join(heading(m) for m in models) + "</div>"]
    for domain, in query("SELECT domain FROM capabilities GROUP BY domain ORDER BY min(rowid)"):
        matrix.append(f"<h2>{escape(domain)}</h2>")
        for task, scope in query("SELECT name,scope FROM capabilities WHERE domain=? ORDER BY rowid", domain):
            answers = query("SELECT * FROM assignments WHERE task=? ORDER BY model", task)
            cells, notes = [], []
            for a in answers:
                answer = a["answer"]
                style = "muted" if answer == "未知" else "strong" if answer == "能" else ""
                evidence = query("SELECT * FROM evidence WHERE model=? AND capability=? ORDER BY id",
                                 a["model"], task)
                tag = ""
                if a["model"] == DEEPSEEK and answer in ("能", "做成过一部分"):
                    basis = "实绩" if answer == "能" else "局部"
                    releases = {versions[e["id"]] for e in evidence
                                if e["basis"] == basis and e["id"] in versions}
                    if releases and latest not in releases:
                        tag = badge(max(releases, key=first_seen.get), "该结果最近有记录的版本")
                cells.append(f'<span class="{style}">{escape(answer)}{tag}</span>')
                if not (evidence or a["note"] or a["source"]):
                    continue
                notes.append(f'<article><b>{escape(a["model"])} · {escape(answer)}</b>')
                if a["note"]:
                    notes.append(f'<p>{escape(a["note"])} {source(a["source"])}</p>')
                shown = {a["note"]}
                for row in evidence:
                    if row["reason"] not in shown:
                        notes.append(f'<p>{escape(row["reason"])}</p>')
                        shown.add(row["reason"])
                    notes.append(case(row["id"]))
                notes.append("</article>")
            matrix.append(f'<details><summary><span>{escape(task)}</span>{"".join(cells)}</summary>'
                          f'<div class="info"><p>{escape(scope)}</p>{"".join(notes)}</div></details>')
    values = dict(**public_board(), models=len(models), cases=len(cases), prices="\n".join(prices),
                  matrix="\n".join(matrix), opinions="".join(opinions),
                  date=query("SELECT max(as_of) FROM api_prices")[0][0])
    template = (ROOT / "template.html").read_text(encoding="utf-8")
    return re.sub(r"@@(\w+)@@", lambda m: str(values[m[1]]), template)


if __name__ == "__main__":
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    load(db)
    html = render(db)
    with sqlite3.connect(ROOT / "benchmark.sqlite3") as output:
        db.backup(output)
    (ROOT / "index.html").write_bytes(html.encode("utf-8"))
