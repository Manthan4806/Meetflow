from datetime import date

from backend.app.extractor import heuristic_extract, resolve_date

SAMPLE = open("sample/transcript.txt").read()


def test_resolve_weekday():
    assert resolve_date("by Friday", date(2026, 12, 20)) == "2026-12-25"


def test_extracts_tasks_and_decisions():
    r = heuristic_extract(SAMPLE, date(2026, 12, 20))
    owners = {t["owner"] for t in r["tasks"]}
    assert {"Rahul", "Ananya", "Karan"} <= owners
    assert len(r["decisions"]) >= 2
    karan = next(t for t in r["tasks"] if t["owner"] == "Karan")
    assert karan["priority"] == "high" and karan["due_date"] == "2026-12-21"
