import re
from pathlib import Path

import pytest

from backend import campaigns, main
from tests.support import TEST_TEAM_ID, api_client

client = api_client()
JOB = "ca7100000001"
JS = (Path(__file__).resolve().parents[1] / "frontend/src/utils/campaigns.js").read_text(encoding="utf-8")


@pytest.fixture
def job(monkeypatch):
    j = main.Job(id=JOB, url="https://youtu.be/x", status="done", team_id=TEST_TEAM_ID, clips=[])
    main.JOBS[JOB] = j
    rows = []
    monkeypatch.setattr(main.db, "upsert_job", lambda row: rows.append(row))
    yield j, rows
    main.JOBS.pop(JOB, None)


def test_saving_the_campaign_persists_it_and_narrows_the_length_range(job):
    j, rows = job
    r = client.put(f"/api/jobs/{JOB}/campaign", json={"preset": "vyro", "disclosure": "#ad", "hashtags": "#clips",
                                                       "captions": {f"{JOB}-0": "watch this"}})
    assert r.status_code == 200
    assert r.json()["campaign"]["preset"] == "vyro" and r.json()["lengthLimits"]["min"] == 15.0
    assert rows[-1]["selection_state"]["options"]["campaign"]["disclosure"] == "#ad"
    status = client.get(f"/api/status/{JOB}").json()
    assert status["campaign"]["captions"] == {f"{JOB}-0": "watch this"}
    # Rebuilt from the row after a restart.
    assert main._campaign_of(rows[-1])["hashtags"] == "#clips"


def test_bad_campaigns_are_refused(job):
    assert client.put(f"/api/jobs/{JOB}/campaign", json={"preset": "tiktok"}).status_code == 422
    assert client.put(f"/api/jobs/{JOB}/campaign", json={"preset": "vyro", "disclosure": "x" * 301}).status_code == 422


def test_limit_lengths():
    base = {"min": 25.0, "max": 60.0, "low": 35.0, "high": 55.0}
    assert campaigns.limit_lengths(base, "none") == base
    assert campaigns.limit_lengths({"min": 10.0, "max": 90.0, "low": 20.0, "high": 45.0}, "vyro") == \
        {"min": 15.0, "max": 60.0, "low": 20.0, "high": 45.0}


def test_the_frontend_mirrors_the_presets():
    for cid, rule in campaigns.CAMPAIGNS.items():
        m = re.search(rf"'{cid}': \{{(.*?)\}}", JS, re.S)
        assert m, cid
        body = m.group(1)
        assert f"label: '{rule['label']}'" in body
        assert "...BASE" in body
    base = re.search(r"const BASE = \{(.*?)\}", JS, re.S).group(1)
    assert f"minS: {rule['min_s']:g}" in base and f"maxS: {rule['max_s']:g}" in base
    assert f"hookS: {rule['hook_s']:g}" in base and f"aspect: '{rule['aspect']}'" in base
