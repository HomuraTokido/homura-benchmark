"""Shared scoring for public snapshots and the local, private dashboard."""
from fractions import Fraction

AGI_MIN_ANSWERS = 1000
UNKNOWN = "模型未知"


def rank_models(models):
    eligible = [m for m in models if m["model"] != UNKNOWN and
                (m["hits"] > 0 or m["answers"] >= AGI_MIN_ANSWERS)]
    eligible.sort(key=lambda m: (Fraction(m["hits"], m["answers"]), m["model"]))
    rows = []
    last_rate = rank = None
    for i, m in enumerate(eligible, 1):
        rate = Fraction(1000 * m["hits"], m["answers"])
        if rate != last_rate:
            rank = i
        last_rate = rate
        rows.append(dict(model=m["model"], rank=rank, agi=not m["hits"] and not m["pending"],
                         answers=m["answers"], hits=m["hits"], pending=m["pending"],
                         rate=float(rate), last=m["last"]))
    return rows
