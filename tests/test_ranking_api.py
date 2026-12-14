import io
import json
import os

import pytest

from backend import main, render
from backend.pipeline import ranking
from backend.spec import ClipSpec, default_style
from tests.support import TEST_TEAM_ID, api_client

FIXTURE = os.path.join(os.path.dirname(__file__), "..", "renderer", "src", "__fixtures__", "clip-spec.json")
JOB_ID = "rank12345678"
IDS = [f"{JOB_ID}-{i}" for i in range(4)]

client = api_client()


class FakeRenderer:
    def __init__(self):
        self.done = False
        self.calls = []

    def start(self, input_props, duration_s, composition="Clip"):
        self.calls.append((input_props, duration_s, composition))
        return f"lambda-{len(self.calls)}", "bucket"

    def progress(self, render_id, bucket):
        return {"overallProgress": 1.0 if self.done else 0.5, "done": self.done, "fatal": False,
                "errors": [], "outKey": "out.mp4"}

    def fetch_output(self, bucket, key):
        return io.BytesIO(b"mp4")

    def delete_output(self, bucket, key):
        pass


def _record(i, spec):
    s = spec.model_copy(update={"clipId": IDS[i], "hookTitle": f"Moment {i}"})
    return {
        "id": IDS[i], "start": 10.0 + 30 * i, "end": 18.0 + 30 * i, "text": "t", "tag": "Oops", "score": 8.0 - i,
        "hookTitle": f"Moment {i}", "viralityScore": 80, "reason": "a scream",
        "downloadUrl": f"/api/clips/{JOB_ID}/clip_{i}.mp4", "storageProvider": "r2",
        "storageKey": f"{JOB_ID}/clip_{i}.mp4", "spec": s.model_dump(), "style": default_style(s).model_dump(),
    }


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(render, "MAX_ACTIVE", 4)
    monkeypatch.setattr(main, "RENDER_MODE", "lambda")
    with open(FIXTURE, encoding="utf-8") as f:
        spec = ClipSpec.model_validate(json.load(f))
    records = [_record(i, spec) for i in range(4)]
    settings = main._initial_ranking(main.RankingOptions(count=3))
    settings["title"] = "Top 3 Oops Moments"
    job = main.Job(id=JOB_ID, url="u", status="done", clips=records, team_id=TEST_TEAM_ID,
                   mode="ranking", ranking=settings)
    # Three in the countdown (#3, #2, #1); the fourth is left out.
    settings["order"] = IDS[:3]
    settings["labels"] = {c["id"]: c["hookTitle"] for c in records[:3]}
    main.JOBS[JOB_ID] = job
    fake = FakeRenderer()
    svc = render.RenderService(fake, render.RenderStore(), main._build_props, lambda body, key, name: None,
                               build_ranking_props=main._build_ranking_props)
    monkeypatch.setattr(main, "RENDER_SERVICE", svc)
    monkeypatch.setattr(main.storage, "clip_url", lambda key: f"https://r2.example/{key}")
    yield job, fake
    main.JOBS.pop(JOB_ID, None)


def test_status_has_ranking(env):
    body = client.get(f"/api/status/{JOB_ID}").json()
    assert body["mode"] == "ranking"
    r = body["ranking"]
    assert r["order"] == IDS[:3] and r["removed"] == [IDS[3]]
    assert [e["rank"] for e in r["entries"]] == [3, 2, 1]
    assert r["entries"][0]["label"] == "Moment 0"
    assert r["title"] == "Top 3 Oops Moments"
    assert r["totalS"] == ranking.total_seconds([e["lengthS"] for e in r["entries"]], True, False)
    assert body["lengthLimits"]["hardMin"] == main.RANKING_MIN_CLIP_S


def test_save_ranking_edits(env):
    job, _ = env
    r = client.put(f"/api/jobs/{JOB_ID}/ranking", json={
        "order": [IDS[3], IDS[0], IDS[2]], "labels": {IDS[3]: "  New   one "}, "title": "My top 3",
        "aspect": "16:9", "showOutro": True, "captionPreset": "bold-pop"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["order"] == [IDS[3], IDS[0], IDS[2]]
    assert body["removed"] == [IDS[1]]
    assert body["entries"][0] == {"clipId": IDS[3], "rank": 3, "label": "New one", "lengthS": body["entries"][0]["lengthS"]}
    assert body["title"] == "My top 3" and job.ranking["titleAuto"] is False
    assert body["aspect"] == "16:9" and body["showOutro"] is True and body["captionPreset"] == "bold-pop"


@pytest.mark.parametrize("edit", [
    {"order": []},
    {"order": [IDS[0], IDS[0]]},
    {"order": ["nope12345678-0"]},
    {"labels": {"other1234567-0": "x"}},
    {"aspect": "4:5"},
    {"order": IDS * 3},
])
def test_save_ranking_validates(env, edit):
    assert client.put(f"/api/jobs/{JOB_ID}/ranking", json=edit).status_code == 422


def test_clip_jobs_have_no_ranking(env):
    job, _ = env
    job.mode = "clips"
    assert client.put(f"/api/jobs/{JOB_ID}/ranking", json={"title": "x"}).status_code == 409


def test_render_ranking(env):
    job, fake = env
    r = client.post(f"/api/jobs/{JOB_ID}/ranking/render", json={"labels": {IDS[2]: "The big one"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "rendering" and body["kind"] == "ranking"
    props, dur, comp = fake.calls[0]
    assert comp == "Ranking"
    assert [e["rank"] for e in props["entries"]] == [3, 2, 1]
    assert [e["label"] for e in props["entries"]] == ["Moment 0", "Moment 1", "The big one"]
    assert props["entries"][0]["spec"]["source"]["url"] == f"https://r2.example/{JOB_ID}/clip_0.mp4"
    assert all(e["style"]["showHook"] is False and e["style"]["aspect"] == "9:16" for e in props["entries"])
    assert props["title"] == "Top 3 Oops Moments" and props["accent"] == main.RANKING_ACCENT
    assert dur == pytest.approx(ranking.total_seconds(
        [e["spec"]["end"] - e["spec"]["start"] for e in props["entries"]], True, False))

    # The same video again is the same render; a change is a new one.
    again = client.post(f"/api/jobs/{JOB_ID}/ranking/render").json()
    assert again["id"] == body["id"] and len(fake.calls) == 1
    other = client.post(f"/api/jobs/{JOB_ID}/ranking/render", json={"aspect": "16:9"}).json()
    assert other["id"] != body["id"]
    wide = fake.calls[1][0]
    assert wide["aspect"] == "16:9"
    assert all(e["style"]["layout"] == "fit" and e["style"]["aspect"] == "16:9" for e in wide["entries"])

    fake.done = True
    done = client.get(f"/api/renders/{body['id']}").json()
    assert done["status"] == "done"
    r_obj = main.RENDER_SERVICE.store.get(body["id"])
    assert main.render_zip_name(r_obj) == f"highlyte-{JOB_ID}-top3.mp4"


def test_render_ranking_refuses_too_long(env, monkeypatch):
    monkeypatch.setattr(ranking, "MAX_TOTAL_S", 5)
    assert client.post(f"/api/jobs/{JOB_ID}/ranking/render").status_code == 422


def test_render_ranking_needs_r2_on_lambda(env):
    job, _ = env
    job.clips[1]["storageKey"] = None
    assert client.post(f"/api/jobs/{JOB_ID}/ranking/render").status_code == 409


def test_ranking_hash_ignores_source_urls():
    a = {"title": "t", "entries": [{"rank": 1, "spec": {"source": {"url": "https://a/1?sig=1"}, "start": 1}}]}
    b = {"title": "t", "entries": [{"rank": 1, "spec": {"source": {"url": "https://a/1?sig=2"}, "start": 1}}]}
    c = {"title": "u", "entries": [{"rank": 1, "spec": {"source": {"url": "https://a/1?sig=1"}, "start": 1}}]}
    assert render.ranking_hash(a) == render.ranking_hash(b) != render.ranking_hash(c)


def test_ranking_bounds_allow_short_moments(env):
    job, _ = env
    spec = job.clips[0]["spec"]
    spec["version"], spec["source"]["duration"] = 2, 30.0
    start = spec["start"]
    r = client.patch(f"/api/clips/{IDS[0]}/bounds", json={"start": start, "end": start + 4})
    assert r.status_code == 200, r.text
    r = client.patch(f"/api/clips/{IDS[0]}/bounds", json={"start": start, "end": start + 2})
    assert r.status_code == 422


def test_regenerate_refused_for_ranking(env):
    assert client.post(f"/api/clips/{IDS[0]}/regenerate").status_code == 409


def test_rank_moments_sets_title_and_order(env, monkeypatch):
    job, _ = env
    job.ranking = main._initial_ranking(main.RankingOptions(count=5, theme="funniest"))
    job.video_meta = {"channel": "MrBeast", "title": "I Survived"}
    clips = [{"start": 1.0, "end": 9.0, "hook_title": "A"}, {"start": 30.0, "end": 40.0, "hook_title": "B"}]
    seen = {}

    def fake_rank(segs, loudness, **kw):
        seen.update(kw)
        return ranking.RankingResult(clips=clips, alternates=[], note="Only 2 moments stood out.",
                                     report={"found": 2, "requested": 5})

    monkeypatch.setattr(ranking, "rank", fake_rank)
    monkeypatch.setattr(main, "_persist_job", lambda job: None)
    sel = main._rank_moments(job, [], [])
    assert seen["count"] == 5 and seen["theme"].id == "funniest"
    assert sel.clips == clips and sel.report is None
    assert job.ranking["title"] == "Top 2 MrBeast Funniest Moments"
    job.clips = [{"id": IDS[0], "hookTitle": "A"}, {"id": IDS[1], "hookTitle": "B"}]
    main._init_ranking_order(job)
    assert job.ranking["order"] == IDS[:2] and job.ranking["labels"] == {IDS[0]: "A", IDS[1]: "B"}


def test_generate_request_accepts_ranking():
    req = main.GenerateRequest(url="https://youtu.be/x", mode="ranking",
                               ranking={"count": 7, "theme": "custom", "prompt": "people getting soaked"})
    assert req.mode == "ranking" and req.ranking.count == 7
    with pytest.raises(Exception):
        main.RankingOptions(count=11)
    with pytest.raises(Exception):
        main.RankingOptions(count=2)
