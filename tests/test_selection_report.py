import json

from backend import db
from backend.pipeline import ranker, scoring, selection
from tests.llm_fakes import FakeChat
from tests.test_selection import pick, transcript


def test_report_counts_skipped_windows_and_reject_reasons():
    chat = FakeChat([json.dumps([pick("u1", "u1"), pick("u2", "u2", standalone=0.2, hook=0.1)]), "[]"])
    result = selection.select(transcript(), [], chat=chat)
    rep = result.report
    assert rep["version"] == selection.REPORT_VERSION
    assert rep["totalS"] > 60 and rep["analysedS"] == rep["totalS"] and rep["skipped"] == []
    assert rep["picked"] == 1 and rep["candidates"] == 2
    # The weak pick isn't dropped: it waits under Swap, flagged weak_pick.
    assert rep["weakAlternates"] == 1 and rep["rejects"]["counts"] == {}


def test_report_lists_picks_that_overlap_a_better_one():
    chat = FakeChat([json.dumps([pick("u1", "u2"), pick("u1", "u1", hook=0.6)]), "[]"])
    rep = selection.select(transcript(), [], chat=chat).report
    assert rep["rejects"]["counts"] == {"overlaps_better": 1}
    assert rep["rejects"]["samples"][0]["text"].startswith("baat")


def test_report_merges_skipped_windows():
    skipped = [ranker.Skipped(0, 100, "daily limit"), ranker.Skipped(90, 200, "rate limit"),
               ranker.Skipped(400, 500, "error")]
    rep = selection.build_report(1000, skipped, [], [], [], [{"start": 1, "end": 9, "reason": "filler_start",
                                                              "text": "um so"}], scoring.FIXED_GATES)
    assert rep["skipped"] == [{"start": 0, "end": 200, "reason": "daily limit, rate limit"},
                              {"start": 400, "end": 500, "reason": "error"}]
    assert rep["analysedS"] == 700
    assert rep["rejects"]["counts"] == {"filler_start": 1}


class _Table:
    def __init__(self, client):
        self.client = client

    def upsert(self, row):
        self.client.rows.append(row)
        self.row = row
        return self

    def execute(self):
        if "selection_report" in self.row:
            raise RuntimeError("Could not find the 'selection_report' column of 'jobs' in the schema cache")
        return self


class _Client:
    def __init__(self):
        self.rows = []

    def table(self, name):
        return _Table(self)


def test_upsert_job_retries_without_columns_the_db_does_not_have_yet(monkeypatch):
    client = _Client()
    monkeypatch.setattr(db, "get_client", lambda: client)
    db.upsert_job({"id": "j", "status": "done", "selection_report": {"x": 1}})
    assert client.rows[-1] == {"id": "j", "status": "done"}
