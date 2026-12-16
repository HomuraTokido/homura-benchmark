"""Build the public database and standalone page from the checked-in JSON."""
import json
import re
import sqlite3
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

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
    values = dict(models=len(models), cases=len(cases), prices="\n".join(prices),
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
