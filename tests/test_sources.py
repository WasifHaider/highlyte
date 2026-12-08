import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend import main, projects
from backend.pipeline import ingest, sources
from tests.support import TEST_TEAM_ID, api_client

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "tests/source_cases.json").read_text(encoding="utf-8"))["cases"]
client = api_client()


def _expect_error(kind):
    return {"channel": sources.CHANNEL_MESSAGE, "list": sources.LIST_MESSAGE}.get(kind)


@pytest.mark.parametrize("case", CASES, ids=[c["url"] for c in CASES])
def test_classify(case):
    if case["error"]:
        with pytest.raises(sources.SourceError) as e:
            sources.classify(case["url"])
        want = _expect_error(case["error"])
        assert str(e.value) == want if want else "isn't a VOD or a clip" in str(e.value)
        return
    s = sources.classify(case["url"])
    assert (s.platform, s.kind) == (case["platform"], case["kind"])


def test_urls_are_normalised_for_yt_dlp():
    assert sources.classify("https://twitch.tv/videos/1536751224?t=1h2m3s").url == "https://www.twitch.tv/videos/1536751224"
    assert sources.classify("https://m.twitch.tv/riotgames/v/6528877").url == "https://www.twitch.tv/videos/6528877"
    assert sources.classify("https://www.twitch.tv/x/clip/AbC-1_d?filter=clips").url == "https://clips.twitch.tv/AbC-1_d"
    # yt-dlp's Kick extractor wants a channel segment but ignores its value.
    s = sources.classify("https://kick.com/video/01A24DB9-FBE0-74DD-9CBF-B0F7D4FC49AD")
    assert s.url == "https://kick.com/_/videos/01a24db9-fbe0-74dd-9cbf-b0f7d4fc49ad" and s.id == "01a24db9-fbe0-74dd-9cbf-b0f7d4fc49ad"
    assert sources.classify("https://kick.com/xqc?clip=clip_01ABC&x=1").url == "https://kick.com/xqc/clips/clip_01ABC"
    assert sources.classify("https://youtu.be/dQw4w9WgXcQ").url == "https://youtu.be/dQw4w9WgXcQ"


def test_bad_links():
    for bad in ("", "   ", "not a link", "ftp://twitch.tv/videos/1"):
        with pytest.raises(sources.SourceError):
            sources.classify(bad)
    assert sources.platform_of("https://www.twitch.tv/riotgames") == "twitch"  # channel: still labelled
    assert sources.platform_of("https://youtu.be/dQw4w9WgXcQ") == "youtube"
    assert sources.platform_of(None) == "other" and sources.platform_of("upload:abc") == "upload"


def test_live_streams_are_refused():
    sources.check_live({"is_live": False, "live_status": "was_live"})
    for info in ({"is_live": True}, {"live_status": "is_live"}, {"live_status": "is_upcoming"}):
        with pytest.raises(sources.SourceError, match="once the stream has ended"):
            sources.check_live(info)


VOD = sources.Source("twitch", "vod", "https://www.twitch.tv/videos/1")


def test_range_limits(monkeypatch):
    monkeypatch.delenv("HIGHLYTE_MAX_SOURCE_S", raising=False)
    assert sources.max_source_s() == 7200
    assert sources.check_window(None, None, VOD) is None
    assert sources.check_window(3600, 7200, VOD) == (3600, 7200)
    assert sources.check_window(100, None, VOD) == (100, 7300)  # an open end runs to the limit
    assert sources.check_window(None, 600, VOD) == (0, 600)
    for start, end, text in ((10, 5, "after its start"), (0, 20, "at least 30"), (0, 7300, "at most 2:00:00"), (-1, 50, "after its start")):
        with pytest.raises(sources.SourceError, match=text):
            sources.check_window(start, end, VOD)
    with pytest.raises(sources.SourceError, match="only applies to full videos"):
        sources.check_window(0, 60, sources.Source("twitch", "clip", "u"))


def test_the_limit_is_configurable(monkeypatch):
    monkeypatch.setenv("HIGHLYTE_MAX_SOURCE_S", "3600")
    assert sources.check_window(0, 3600, VOD) == (0, 3600)
    with pytest.raises(sources.SourceError, match="at most 1:00:00"):
        sources.check_window(0, 3700, VOD)
    monkeypatch.setenv("HIGHLYTE_MAX_SOURCE_S", "junk")
    assert sources.max_source_s() == 7200


def test_a_long_vod_needs_a_range(monkeypatch):
    monkeypatch.delenv("HIGHLYTE_MAX_SOURCE_S", raising=False)
    assert sources.resolve_window(3600, None, VOD) is None
    with pytest.raises(sources.SourceError, match=r"5:00:00 long.*pick a start and end"):
        sources.resolve_window(18000, None, VOD)
    # YouTube and clips keep working as before.
    yt = sources.Source("youtube", "video", "https://youtu.be/x")
    assert sources.resolve_window(18000, None, yt) is None


def test_the_range_is_fitted_to_the_video(monkeypatch):
    monkeypatch.delenv("HIGHLYTE_MAX_SOURCE_S", raising=False)
    assert sources.resolve_window(18000, (3600, 7200), VOD) == (3600, 7200)
    assert sources.resolve_window(5000, (4000, 9000), VOD) == (4000, 5000)  # end clamped to the video
    with pytest.raises(sources.SourceError, match="only 1:23:20 long"):
        sources.resolve_window(5000, (6000, 7000), VOD)
    assert sources.resolve_window(5000, (4900, 9000), VOD) == (4900, 5000)


def test_cache_ids():
    assert sources.window_id("v123", None) == "v123"
    assert sources.window_id("v123", (3600.0, 7200.0)) == "v123_3600-7200"
    assert "/" not in sources.window_id("../x", (1, 2))


# --- ingest ---------------------------------------------------------------

class FakeYDL:
    info: dict = {}
    downloads: list = []

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False):
        return dict(FakeYDL.info)

    def download(self, urls):
        FakeYDL.downloads.append((urls[0], self.opts))
        with open(self.opts["outtmpl"].replace("%(ext)s", "mp4"), "wb") as f:
            f.write(b"x")


@pytest.fixture
def ydl(monkeypatch):
    FakeYDL.info = {"id": "v1", "title": "T", "uploader": "U", "duration": 18000.0, "live_status": "was_live"}
    FakeYDL.downloads = []
    monkeypatch.setattr(ingest.yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    monkeypatch.delenv("HIGHLYTE_MAX_SOURCE_S", raising=False)
    ingest.BOARD.reset()
    return FakeYDL


def test_ingest_downloads_only_the_range(ydl, tmp_path):
    meta = ingest.ingest("https://www.twitch.tv/videos/1", str(tmp_path), window=(3600.0, 7200.0))
    assert meta.window == (3600.0, 7200.0) and meta.duration == 3600.0 and meta.full_duration == 18000.0
    assert meta.video_id == "v1_3600-7200"
    opts = ydl.downloads[0][1]
    assert opts["force_keyframes_at_cuts"] is True and "download_ranges" in opts
    assert opts["outtmpl"].endswith("v1_3600-7200.audio.%(ext)s")
    assert meta.audio_path.endswith("v1_3600-7200.audio.mp4")


def test_a_cached_range_is_not_downloaded_again(ydl, tmp_path):
    ingest.ingest("https://www.twitch.tv/videos/1", str(tmp_path), window=(0.0, 3600.0))
    ingest.ingest("https://www.twitch.tv/videos/1", str(tmp_path), window=(0.0, 3600.0))
    assert len(ydl.downloads) == 1


def test_a_long_vod_without_a_range_is_refused_before_downloading(ydl, tmp_path):
    with pytest.raises(sources.SourceError, match="pick a start and end"):
        ingest.ingest("https://www.twitch.tv/videos/1", str(tmp_path))
    assert ydl.downloads == []


def test_a_live_stream_is_refused_before_downloading(ydl, tmp_path):
    ydl.info = {**ydl.info, "is_live": True, "live_status": "is_live"}
    with pytest.raises(sources.SourceError, match="once the stream has ended"):
        ingest.ingest("https://www.twitch.tv/videos/1", str(tmp_path), window=(0.0, 600.0))
    assert ydl.downloads == []


def test_a_short_vod_downloads_whole(ydl, tmp_path):
    ydl.info = {**ydl.info, "duration": 3000.0}
    meta = ingest.ingest("https://www.twitch.tv/videos/1", str(tmp_path))
    assert meta.window is None and meta.duration == 3000.0 and meta.video_id == "v1"
    assert "download_ranges" not in ydl.downloads[0][1]


def test_kick_audio_falls_back_to_its_small_muxed_stream(ydl, tmp_path):
    ingest.ingest("https://kick.com/_/videos/01a24db9-fbe0-74dd-9cbf-b0f7d4fc49ad", str(tmp_path), window=(0.0, 600.0))
    assert ydl.downloads[0][1]["format"].endswith("/worst")


def test_clips_are_cut_from_their_own_section(ydl, tmp_path, monkeypatch):
    cuts = []
    monkeypatch.setattr(ingest.cut, "cut_clip", lambda src, s, e, out: cuts.append((src, s, e)) or out)
    src = ingest.SectionSource("https://www.twitch.tv/videos/1", str(tmp_path), "v1_3600-7200",
                               offset=3600.0, per_section=True)
    src(100.0, 160.0, str(tmp_path / "c0.mp4"))
    src(100.0, 160.0, str(tmp_path / "c0b.mp4"))  # same section: cached
    assert len(ydl.downloads) == 1
    url, opts = ydl.downloads[0]
    assert opts["download_ranges"] is not None and opts["force_keyframes_at_cuts"]
    assert ".sec370000-376000" in opts["outtmpl"]  # job time 100 s is 3700 s into the VOD
    assert cuts[0][1:] == (0.0, 60.0) and cuts[0][0].endswith(".sec370000-376000.mp4")


def test_a_transient_ffmpeg_failure_is_retried_once(monkeypatch):
    monkeypatch.setattr(ingest, "_sleep", lambda s: None)
    monkeypatch.setattr(ingest, "_probe", lambda route: True)
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    ingest.BOARD.reset()
    calls = []

    def action(route):
        calls.append(route)
        if len(calls) == 1:
            raise ingest.DownloadError("ERROR: ffmpeg exited with code 183")
        return "ok"

    assert ingest._with_routes(action) == "ok" and len(calls) == 2


# --- API ------------------------------------------------------------------

@pytest.fixture
def started(monkeypatch):
    jobs = []
    monkeypatch.setattr(main, "_start_thread", lambda target, *a, **k: jobs.append(a[0]))
    return jobs


def test_generate_stores_the_platform_and_range(started):
    r = client.post("/api/generate", json={"url": "https://kick.com/video/01a24db9-fbe0-74dd-9cbf-b0f7d4fc49ad",
                                            "rangeStart": 3600, "rangeEnd": 7200})
    assert r.status_code == 200
    job = started[0]
    assert job.url == "https://kick.com/_/videos/01a24db9-fbe0-74dd-9cbf-b0f7d4fc49ad"
    assert job.source == {"platform": "kick", "kind": "vod", "url": job.url, "rangeStartS": 3600, "rangeEndS": 7200}
    assert main._state_row(job)["options"]["source"]["platform"] == "kick"
    assert main._source_of({"selection_state": main._state_row(job), "url": job.url}) == job.source
    main.JOBS.pop(job.id, None)


def test_generate_refuses_what_cannot_be_clipped(started):
    for url, text in (("https://www.twitch.tv/riotgames", "channel link"), ("https://kick.com/xqc/videos", "list of videos")):
        r = client.post("/api/generate", json={"url": url})
        assert r.status_code == 400 and text in r.json()["detail"]
    r = client.post("/api/generate", json={"url": "https://www.twitch.tv/videos/1", "rangeStart": 100, "rangeEnd": 50})
    assert r.status_code == 400 and "after its start" in r.json()["detail"]
    r = client.post("/api/generate", json={"url": "https://www.twitch.tv/videos/1", "rangeStart": 0, "rangeEnd": 9000})
    assert r.status_code == 400 and "at most 2:00:00" in r.json()["detail"]
    r = client.post("/api/generate", json={"url": "https://clips.twitch.tv/Abc", "rangeStart": 0, "rangeEnd": 60})
    assert r.status_code == 400
    assert started == []


def test_a_range_applies_to_youtube_too(started):
    r = client.post("/api/generate", json={"url": "https://youtu.be/dQw4w9WgXcQ", "rangeStart": 60, "rangeEnd": 600})
    assert r.status_code == 200 and started[0].source["rangeEndS"] == 600
    main.JOBS.pop(started[0].id, None)


def _job(monkeypatch, **kw):
    j = main.Job(id="50a000000001", url="https://www.twitch.tv/videos/1", status="done", team_id=TEST_TEAM_ID, **kw)
    main.JOBS[j.id] = j
    return j


def test_status_reports_the_source_and_vod_times(monkeypatch):
    j = _job(monkeypatch, source={"platform": "twitch", "kind": "vod", "url": "https://www.twitch.tv/videos/1",
                                  "rangeStartS": 3600.0, "rangeEndS": 7200.0, "fullDurationS": 18000.0},
             clips=[{"id": "50a000000001-0", "start": 125.0, "end": 160.0, "spec": None}])
    try:
        s = client.get(f"/api/status/{j.id}").json()
        assert s["source"]["platform"] == "twitch" and s["source"]["rangeStartS"] == 3600.0
        assert s["clips"][0]["vodStart"] == 3725.0 and s["clips"][0]["vodStartLabel"] == "1:02:05"
    finally:
        main.JOBS.pop(j.id, None)


def test_a_whole_video_has_no_vod_times(monkeypatch):
    j = _job(monkeypatch, clips=[{"id": "50a000000001-0", "start": 5.0, "end": 40.0, "spec": None}])
    try:
        s = client.get(f"/api/status/{j.id}").json()
        assert s["source"]["platform"] == "twitch" and "vodStart" not in s["clips"][0]
    finally:
        main.JOBS.pop(j.id, None)


def test_twitch_and_kick_jobs_default_to_the_stream_type():
    for platform, want in (("twitch", "stream"), ("kick", "stream"), ("youtube", "auto")):
        j = main.Job(id="x", url="u", source={"platform": platform}, content_type="auto")
        got = main._selection_options(j).content_type
        assert got == "stream" if want == "stream" else got != "stream"
    j = main.Job(id="x", url="u", source={"platform": "twitch"}, content_type="podcast")
    assert main._selection_options(j).content_type == "podcast"


def test_inspect_source(monkeypatch):
    monkeypatch.setattr(main.ingest, "probe", lambda url: {"id": "v1", "title": "Big stream", "channel": "Riot",
                                                           "duration": 18000.0, "thumbnail": None,
                                                           "platform": "twitch", "kind": "vod"})
    r = client.get("/api/source", params={"url": "https://m.twitch.tv/riotgames/v/6528877"})
    assert r.status_code == 200
    body = r.json()
    assert body["url"] == "https://www.twitch.tv/videos/6528877" and body["needsRange"] is True and body["maxS"] == 7200
    r = client.get("/api/source", params={"url": "https://youtu.be/dQw4w9WgXcQ"})
    assert r.json()["platform"] == "youtube" and r.json()["needsRange"] is False
    r = client.get("/api/source", params={"url": "https://www.twitch.tv/riotgames"})
    assert r.status_code == 400 and "channel link" in r.json()["detail"]

    def live(url):
        raise sources.SourceError(sources.LIVE_MESSAGE)

    monkeypatch.setattr(main.ingest, "probe", live)
    r = client.get("/api/source", params={"url": "https://www.twitch.tv/videos/9"})
    assert r.status_code == 400 and "live right now" in r.json()["detail"]


def test_projects_carry_the_platform():
    job = main.Job(id="p", url="https://kick.com/_/videos/01a24db9-fbe0-74dd-9cbf-b0f7d4fc49ad", source={"platform": "kick"})
    assert projects.from_job(job)["platform"] == "kick"
    assert projects.from_row({"id": "p", "url": "https://www.twitch.tv/videos/1", "status": "done"}, 0)["platform"] == "twitch"
    assert projects.thumbnail_url("v1536751224", None) is None  # not a YouTube id


# --- the browser copy of the detector ---------------------------------------

@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_frontend_detector_agrees_with_the_backend():
    script = (
        "import {detectSource} from './frontend/src/utils/sources.js';"
        "import fs from 'node:fs';"
        "const cases = JSON.parse(fs.readFileSync('tests/source_cases.json','utf8')).cases;"
        "console.log(JSON.stringify(cases.map(c => { const d = detectSource(c.url); return [d.platform, d.kind, !!d.error]; })));"
    )
    out = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True, check=True)
    got = json.loads(out.stdout)
    for case, (platform, kind, errored) in zip(CASES, got):
        assert (platform, kind, errored) == (case["platform"], case["kind"], bool(case["error"])), case["url"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_frontend_range_helpers():
    script = (
        "import {parseClock, formatClock, rangeProblem} from './frontend/src/utils/sources.js';"
        "console.log(JSON.stringify([parseClock('1:30:00'), parseClock('90:00'), parseClock('1h2m3s'), parseClock('45'), parseClock(''), parseClock('abc'),"
        "formatClock(5400), formatClock(65), rangeProblem('0','3:00:00',7200,18000), rangeProblem('1:00:00','2:00:00',7200,18000),"
        "rangeProblem('2:00:00','1:00:00',7200,null), rangeProblem('1:00','1:10',7200,null), rangeProblem('x','',7200,null), rangeProblem('5:00:00','6:00:00',7200,5400), rangeProblem('','',7200,null)]))"
    )
    out = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [
        5400, 5400, 3723, 45, None, None, "1:30:00", "1:05",
        "Pick at most 2:00:00 at a time", "", "The end has to be after the start", "Pick at least 30 seconds",
        "Use a time like 1:30:00 or 90:00", "The video is only 1:30:00 long", "",
    ]


# --- the ranker's budget for a full-size window ------------------------------

def test_a_two_hour_stream_window_stays_within_the_ranker_budget():
    from backend.pipeline import ranker, segments
    from backend.pipeline.utterances import ThoughtUnit, Utterance

    text = " ".join(["matlab", "chat", "dekho", "ye", "kya", "ho", "gaya", "bhai"] * 6)  # ~48 words, a stream's pace
    units = []
    for i in range(7200 // 25):
        a = i * 25.0
        words = [segments.SegWord(t=t, raw=t, start=a, end=a + 20, kind="hinglish", prob=0.9) for t in text.split()]
        units.append(ThoughtUnit([Utterance(id=f"u{i + 1}", first=0, last=0, start=a, end=a + 20, words=words)]))
    wins = ranker.windows(units)
    # Free Groq allows a few thousand tokens per minute: the window count is
    # what the whole video costs, so it must stay modest for the max range.
    assert 1 < len(wins) <= 14
    for w in wins:
        assert sum(ranker._unit_chars(units[i]) for i in w) <= ranker.WINDOW_TOKENS * ranker.CHARS_PER_TOKEN * 1.2
    assert wins[-1][-1] == len(units) - 1
    assert ranker._clock(3725.0) == "62:05"  # clock stamps past the hour still read as minutes:seconds
