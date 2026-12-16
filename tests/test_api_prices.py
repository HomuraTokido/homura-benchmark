"""Regression tests for independently maintained API quote histories."""
import re
import sqlite3
import unittest
from xml.etree import ElementTree

import build


UNITS = {"$": "USD", "¥": "CNY"}


def rendered_prices(db):
    html = build.render(db)
    rows = {}
    for markup in re.findall(r'<tr data-rates=".*?</tr>', html):
        row = ElementTree.fromstring(markup)
        cells = row.findall("td")
        key = (cells[0].findtext("a"), UNITS[row.attrib["data-unit"]], cells[1].text)
        if key in rows:
            raise AssertionError(f"Duplicate displayed price: {key}")
        rows[key] = {
            "as_of": cells[2].text,
            "rates": tuple(map(float, row.attrib["data-rates"].split(","))),
            "bounds": (row.attrib["data-lo"], row.attrib["data-hi"]),
            "source": cells[0].find("a").attrib["href"],
            "conditions": cells[1].attrib.get("title"),
            "cells": tuple(cell.text for cell in cells[3:]),
        }
    return rows


def append_quote(db, key, as_of, **changes):
    model, currency, tier = key
    row = dict(db.execute("""
        SELECT * FROM api_prices WHERE model=? AND currency=? AND tier=?
        ORDER BY as_of DESC LIMIT 1
    """, key).fetchone())
    row.update(as_of=as_of, **changes)
    db.execute(f"INSERT INTO api_prices ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
               tuple(row.values()))


class ApiPriceTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        build.load(self.db)

    def test_1214_update_retains_all_other_models_and_tiers(self):
        # Reproduce the repository's 12/13 -> 12/14 transition.
        new_rows = self.db.execute("""
            SELECT * FROM api_prices WHERE model=? AND as_of='2026-12-14'
        """, (build.DEEPSEEK,)).fetchall()
        self.assertEqual(len(new_rows), 4)
        self.db.execute("DELETE FROM api_prices WHERE as_of > '2026-12-13'")
        before = rendered_prices(self.db)
        self.assertEqual(len(before), 9)
        columns = new_rows[0].keys()
        self.db.executemany(
            f"INSERT INTO api_prices ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
            [tuple(r) for r in new_rows],
        )
        after = rendered_prices(self.db)
        self.assertEqual(set(after), set(before))
        for key, old in before.items():
            if key[0] == build.DEEPSEEK:
                self.assertEqual(after[key]["as_of"], "2026-12-14")
                self.assertIn("1214", after[key]["conditions"])
                self.assertEqual(after[key]["rates"], old["rates"])
            else:
                self.assertEqual(after[key], old)
        self.assertEqual(self.db.execute("SELECT count(*) FROM api_prices").fetchone()[0], 13)
        historical = self.db.execute("""
            SELECT conditions FROM api_prices WHERE model=? AND as_of='2026-12-13'
        """, (build.DEEPSEEK,)).fetchall()
        self.assertEqual(len(historical), 4)
        self.assertTrue(all("1017" in row[0] for row in historical))

    def test_new_single_tier_does_not_hide_other_currencies_or_tiers(self):
        before = rendered_prices(self.db)
        key = (build.DEEPSEEK, "USD", "高峰")
        append_quote(self.db, key, "2099-01-02", output_per_million=2.75)
        after = rendered_prices(self.db)
        self.assertEqual(set(after), set(before))
        self.assertEqual(after[key]["as_of"], "2099-01-02")
        self.assertEqual(after[key]["rates"][2], 2.75)
        self.assertEqual(after[key]["cells"][2], "$2.75")
        self.assertEqual(after[key]["cells"][-1], "—")
        for other in set(before) - {key}:
            self.assertEqual(after[other], before[other])

    def test_backfilled_older_quote_does_not_replace_latest(self):
        before = rendered_prices(self.db)
        key = ("GPT-6.3 Astra", "USD", "长上下文")
        append_quote(self.db, key, "2000-01-01", input_per_million=999.0)
        self.assertEqual(rendered_prices(self.db), before)

    def test_official_1214_price_snapshot(self):
        expected = {
            ("USD", "空闲"): (0.15, 0.003, 0.6),
            ("USD", "高峰"): (0.3, 0.006, 1.2),
            ("CNY", "空闲"): (1.0, 0.02, 4.0),
            ("CNY", "高峰"): (2.0, 0.04, 8.0),
        }
        rows = self.db.execute("""
            SELECT * FROM api_prices WHERE model=? AND as_of='2026-12-14'
        """, (build.DEEPSEEK,)).fetchall()
        self.assertEqual({
            (r["currency"], r["tier"]):
                (r["input_per_million"], r["cached_per_million"], r["output_per_million"])
            for r in rows
        }, expected)
        self.assertTrue(all(r["api_model"] == "deepseek-flash" for r in rows))
        self.assertTrue(all("1214" in r["conditions"] for r in rows))

    def test_all_current_prices_match_latest_record_per_group(self):
        # Independently compute the expected records from the full history.
        expected = {}
        for r in self.db.execute("SELECT * FROM api_prices ORDER BY as_of"):
            expected[r["model"], r["currency"], r["tier"]] = r
        rendered = rendered_prices(self.db)
        self.assertEqual(set(rendered), set(expected))
        for key, r in expected.items():
            self.assertEqual(rendered[key]["as_of"], r["as_of"])
            self.assertEqual(rendered[key]["rates"], tuple(
                r[f"{kind}_per_million"] for kind in ("input", "cached", "output")))
            self.assertEqual(rendered[key]["bounds"], (
                str(r["min_input"]), str(r["max_input"] or "")))
            self.assertEqual(rendered[key]["source"], r["source"])
            self.assertEqual(rendered[key]["conditions"], r["conditions"])


if __name__ == "__main__":
    unittest.main()
