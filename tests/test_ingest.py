import os

import pytest
from yt_dlp.utils import DownloadError

from backend.pipeline import ingest

BOT = "ERROR: [youtube] abc: Sign in to confirm you're not a bot. Use --cookies-from-browser"
RATE = "ERROR: [youtube] abc: HTTP Error 429: Too Many Requests"
OFFLINE = (
    "ERROR: Unable to download API page: ('Unable to connect to proxy', "
    "OSError('Tunnel connection failed: 500 Internal Server Error'))"
)
GONE = "ERROR: [youtube] abc: Video unavailable. This video is private"


class FakeYDL:
    """Stands in for yt_dlp.YoutubeDL. `outcomes` maps a proxy (None for a
    direct connection) to an error message to raise, or None to succeed.
    Every call is recorded as (proxy, "info" | "download")."""

    outcomes: dict = {}
    calls: list = []
    downloads: list = []

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def _run(self, kind):
        proxy = self.opts.get("proxy")
        FakeYDL.calls.append((proxy, kind))
        error = FakeYDL.outcomes.get(proxy)
        if error:
            raise DownloadError(error)

    def extract_info(self, url, download=False):
        self._run("info")
        return {"id": "abc", "title": "T", "uploader": "U", "duration": 60, "thumbnail": None}

    def download(self, urls):
        self._run("download")
        path = self.opts["outtmpl"].replace("%(ext)s", "mp4")
        FakeYDL.downloads.append(self.opts)
        with open(path, "wb") as f:
            f.write(b"video")


@pytest.fixture
def ydl(monkeypatch, tmp_path):
    FakeYDL.outcomes = {}
    FakeYDL.calls = []
    FakeYDL.downloads = []
    monkeypatch.setattr(ingest.yt_dlp, "YoutubeDL", FakeYDL)
    ingest.BOARD.reset()
    ingest._probed.clear()
    monkeypatch.setattr(ingest, "_probe", lambda route: True)
    monkeypatch.setattr(ingest, "_sleep", lambda seconds: None)
    monkeypatch.setenv("YTDLP_WAIT_S", "0")
    return FakeYDL


def test_routes_default_to_a_direct_connection(monkeypatch):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    assert ingest.download_routes() == [None]


def test_routes_come_from_env_in_order(monkeypatch):
    monkeypatch.setenv("YTDLP_PROXIES", " http://ts-a:1056 ,, http://ts-b:1056 ")
    assert ingest.download_routes() == ["http://ts-a:1056", "http://ts-b:1056"]


def test_direct_download_passes_no_proxy(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    meta = ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert meta.video_id == "abc"
    assert ydl.calls == [(None, "info"), (None, "download")]


def test_challenge_solver_download_is_allowed(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert "ejs:github" in ydl.downloads[0]["remote_components"]


def test_offline_routes_fall_over_to_the_next(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056,http://b:1056,http://c:1056")
    ydl.outcomes = {"http://a:1056": OFFLINE, "http://b:1056": OFFLINE}
    meta = ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert os.path.exists(meta.audio_path)
    assert ydl.calls == [
        ("http://a:1056", "info"),
        ("http://b:1056", "info"),
        ("http://c:1056", "info"),
        ("http://c:1056", "download"),
    ]


def test_video_errors_are_not_retried_on_other_routes(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056,http://b:1056")
    ydl.outcomes = {"http://a:1056": GONE}
    with pytest.raises(DownloadError, match="Video unavailable"):
        ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert ydl.calls == [("http://a:1056", "info")]


def test_age_gate_is_a_video_error_not_a_route_error(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056,http://b:1056")
    ydl.outcomes = {"http://a:1056": "ERROR: [youtube] abc: Sign in to confirm your age"}
    with pytest.raises(DownloadError, match="your age"):
        ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert ydl.calls == [("http://a:1056", "info")]


def test_all_routes_offline_says_so(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056,http://b:1056")
    ydl.outcomes = {"http://a:1056": OFFLINE, "http://b:1056": OFFLINE}
    with pytest.raises(ingest.NoDownloadRoute, match="teammate"):
        ingest.ingest("https://youtu.be/abc", str(tmp_path))


def test_all_routes_rate_limited_says_so_not_tailscale(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056,http://b:1056")
    ydl.outcomes = {"http://a:1056": RATE, "http://b:1056": BOT}
    with pytest.raises(ingest.NoDownloadRoute, match="rate-limiting") as err:
        ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert "Tailscale" not in str(err.value)


def test_rate_limited_route_is_retried_once_after_a_pause(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056")
    pauses = []
    monkeypatch.setattr(ingest, "_sleep", pauses.append)
    attempts = {"n": 0}
    real_run = FakeYDL._run

    def flaky(self, kind):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise DownloadError(RATE)
        real_run(self, kind)

    monkeypatch.setattr(FakeYDL, "_run", flaky)
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert len(pauses) == 1 and pauses[0] >= ingest.RATE_BACKOFF_S


def test_a_cooling_route_is_skipped_by_the_next_job(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056,http://b:1056")
    ydl.outcomes = {"http://a:1056": RATE}
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    ydl.calls.clear()
    for f in tmp_path.glob("abc.audio.*"):
        f.unlink()
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert {c[0] for c in ydl.calls} == {"http://b:1056"}


def test_routes_take_turns(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056,http://b:1056")
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    for f in tmp_path.glob("abc.audio.*"):
        f.unlink()
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    used = [c[0] for c in ydl.calls if c[1] == "info"]
    assert used == ["http://a:1056", "http://b:1056"]


def test_unanswering_proxy_is_skipped_without_calling_yt_dlp(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056,http://b:1056")
    monkeypatch.setattr(ingest, "_probe", lambda route: route != "http://a:1056")
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert {c[0] for c in ydl.calls} == {"http://b:1056"}


def test_waits_for_a_route_to_come_back(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056")
    monkeypatch.setenv("YTDLP_WAIT_S", "600")
    state = {"up": False}
    monkeypatch.setattr(ingest, "_probe", lambda route: state["up"])
    notes = []

    def sleeper(seconds):
        state["up"] = True  # the laptop wakes up while we wait
        ingest.BOARD.reset()

    monkeypatch.setattr(ingest, "_sleep", sleeper)
    ingest.ingest("https://youtu.be/abc", str(tmp_path), on_progress=lambda *a: notes.append(a))
    assert any(n[2] == ingest.WAITING_NOTE for n in notes)
    assert ydl.calls[-1] == ("http://a:1056", "download")


def test_gives_up_after_the_wait_runs_out(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056")
    monkeypatch.setenv("YTDLP_WAIT_S", "0")
    monkeypatch.setattr(ingest, "_probe", lambda route: False)
    with pytest.raises(ingest.NoDownloadRoute):
        ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert ydl.calls == []


def test_audio_only_is_downloaded(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    opts = ydl.downloads[0]
    assert opts["format"].startswith("bestaudio")
    assert not (tmp_path / "abc.mp4").exists()


def test_cached_audio_only_fetches_info(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056")
    (tmp_path / "abc.audio.m4a").write_bytes(b"audio")
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert ydl.calls == [("http://a:1056", "info")]


def test_clips_share_one_video_download(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    cuts = []
    monkeypatch.setattr(ingest.cut, "cut_clip", lambda src, s, e, out: cuts.append((src, s, e, out)) or out)
    source = ingest.SectionSource("https://youtu.be/abc", str(tmp_path), "abc")
    source(3.0, 33.0, str(tmp_path / "c0.mp4"))
    source(50.0, 80.0, str(tmp_path / "c1.mp4"))
    ingest.SectionSource("https://youtu.be/abc", str(tmp_path), "abc")(90.0, 99.0, str(tmp_path / "c2.mp4"))
    assert ydl.calls == [(None, "download")]
    assert [(c[1], c[2]) for c in cuts] == [(3.0, 33.0), (50.0, 80.0), (90.0, 99.0)]
    assert cuts[0][0].endswith("abc.video.mp4")
    assert "bestvideo" in ydl.downloads[0]["format"]


def test_video_download_fails_over_between_routes(monkeypatch, ydl, tmp_path):
    monkeypatch.setenv("YTDLP_PROXIES", "http://a:1056,http://b:1056")
    ydl.outcomes = {"http://a:1056": OFFLINE}
    monkeypatch.setattr(ingest.cut, "cut_clip", lambda src, s, e, out: out)
    ingest.SectionSource("https://youtu.be/abc", str(tmp_path), "abc")(3.0, 33.0, str(tmp_path / "s.mp4"))
    assert [c[0] for c in ydl.calls] == ["http://a:1056", "http://b:1056"]


def test_no_cookies_or_pot_options_by_default(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    monkeypatch.delenv("YTDLP_COOKIES", raising=False)
    monkeypatch.delenv("YTDLP_POT_URL", raising=False)
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    opts = ydl.downloads[0]
    assert "cookiefile" not in opts
    assert "youtubepot-bgutilhttp" not in opts.get("extractor_args", {})


def test_pot_provider_url_is_passed_to_yt_dlp(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    monkeypatch.setenv("YTDLP_POT_URL", "http://pot-provider:4416")
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    args = ydl.downloads[0]["extractor_args"]
    assert args["youtubepot-bgutilhttp"] == {"base_url": ["http://pot-provider:4416"]}


def test_each_download_gets_its_own_copy_of_the_cookies(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n")
    monkeypatch.setenv("YTDLP_COOKIES", str(cookies))
    seen = []
    original_enter = ydl.__enter__

    def enter(self):
        path = self.opts.get("cookiefile")
        seen.append((path, path is not None and os.path.exists(path)))
        return original_enter(self)

    monkeypatch.setattr(ydl, "__enter__", enter)
    ingest.ingest("https://youtu.be/abc", str(tmp_path / "cache"))
    assert len(seen) == 2  # info pass + audio download
    paths = [p for p, _ in seen]
    assert all(exists for _, exists in seen)
    assert str(cookies) not in paths  # never the original file
    assert paths[0] != paths[1]
    assert not any(os.path.exists(p) for p in paths)  # copies are removed
    assert cookies.read_text() == "# Netscape HTTP Cookie File\n"


def test_missing_cookie_file_is_ignored(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    monkeypatch.setenv("YTDLP_COOKIES", str(tmp_path / "nope.txt"))
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    assert "cookiefile" not in ydl.downloads[0]


def test_expired_cookies_warning_is_called_out(capsys):
    ingest._YtdlpLogger().warning(
        "[youtube] The provided YouTube account cookies are no longer valid."
    )
    assert "YTDLP_COOKIES" in capsys.readouterr().out


TRUNCATED = ("ERROR: \r[download] Got error: 4610851 bytes read, 5553558 more expected. "
             "Giving up after 2 retries")


class FlakyYDL(FakeYDL):
    """Fails the first `failures` downloads with TRUNCATED, then succeeds."""

    failures = 0

    def download(self, urls):
        if FlakyYDL.failures > 0:
            FlakyYDL.failures -= 1
            FakeYDL.calls.append((self.opts.get("proxy"), "download"))
            raise DownloadError(TRUNCATED)
        super().download(urls)


def test_download_options_retry_and_resume(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    ingest.ingest("https://youtu.be/abc", str(tmp_path))
    opts = ydl.downloads[0]
    assert opts["retries"] >= 10
    assert opts["fragment_retries"] >= 10
    assert opts["file_access_retries"] >= 3
    assert opts["continuedl"] is True
    assert opts["socket_timeout"] >= 20
    sleeps = opts["retry_sleep_functions"]
    assert [sleeps["http"](n) for n in range(5)] == [1, 2, 4, 8, 10]
    assert sleeps["fragment"](0) == 1
    ff = opts["external_downloader_args"]["ffmpeg_i"]
    assert "-reconnect" in ff and "-reconnect_delay_max" in ff


def test_truncated_download_is_transient():
    assert ingest._classify(DownloadError(TRUNCATED)) == "transient"
    assert ingest._classify(DownloadError("ERROR: IncompleteRead(10 bytes read, 5 more expected)")) == "transient"
    assert ingest._classify(DownloadError(GONE)) is None


def test_clip_video_download_retries_a_truncated_response(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    monkeypatch.setattr(ingest.yt_dlp, "YoutubeDL", FlakyYDL)
    monkeypatch.setattr(ingest.cut, "cut_clip", lambda src, s, e, out: out)
    waits = []
    monkeypatch.setattr(ingest, "_sleep", waits.append)
    FlakyYDL.failures = 2
    ingest.SectionSource("https://youtu.be/abc", str(tmp_path), "abc")(3.0, 33.0, str(tmp_path / "c.mp4"))
    assert [c[1] for c in ydl.calls] == ["download", "download", "download"]
    assert waits == [4.0, 8.0]
    assert (tmp_path / "abc.video.mp4").exists()


def test_clip_video_download_gives_up_after_repeated_drops(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    monkeypatch.setattr(ingest.yt_dlp, "YoutubeDL", FlakyYDL)
    monkeypatch.setattr(ingest.cut, "cut_clip", lambda src, s, e, out: out)
    FlakyYDL.failures = 99
    with pytest.raises(DownloadError):
        ingest.SectionSource("https://youtu.be/abc", str(tmp_path), "abc")(3.0, 33.0, str(tmp_path / "c.mp4"))
    assert len(ydl.calls) == ingest.TRANSIENT_ATTEMPTS


def test_section_download_retries_a_truncated_response(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    monkeypatch.setattr(ingest.yt_dlp, "YoutubeDL", FlakyYDL)
    monkeypatch.setattr(ingest.cut, "cut_clip", lambda src, s, e, out: out)
    FlakyYDL.failures = 1
    ingest.SectionSource("https://twitch.tv/videos/1", str(tmp_path), "v1", per_section=True)(3.0, 33.0, str(tmp_path / "c.mp4"))
    assert len(ydl.calls) == 2
    assert ydl.downloads[0]["download_ranges"] is not None


KICK_404 = ("ERROR: [kick:vod] 01a27086-ef48-7355-96f3-d1512b676fef: Unable to download JSON metadata: "
            "HTTP Error 404: Not Found (caused by <HTTPError 404: Not Found>)")


def test_old_yt_dlp_kick_404_says_to_update(monkeypatch):
    monkeypatch.setattr(ingest.yt_dlp, "version", type("v", (), {"__version__": "2026.08.19"}))
    msg = ingest._explain_kick_404(DownloadError(KICK_404))
    assert msg is not None and "too old" in msg and "2026.08.19" in msg and "pip install -U" in msg


def test_current_yt_dlp_kick_404_is_left_alone(monkeypatch):
    monkeypatch.setattr(ingest.yt_dlp, "version", type("v", (), {"__version__": "2026.12.12"}))
    assert ingest._explain_kick_404(DownloadError(KICK_404)) is None
    monkeypatch.setattr(ingest.yt_dlp, "version", type("v", (), {"__version__": "2026.08.19"}))
    assert ingest._explain_kick_404(DownloadError(GONE)) is None
    assert ingest._explain_kick_404(DownloadError("ERROR: [youtube] x: HTTP Error 404: Not Found")) is None


def test_kick_404_from_an_old_yt_dlp_is_explained_through_the_pipeline(monkeypatch, ydl, tmp_path):
    monkeypatch.delenv("YTDLP_PROXIES", raising=False)
    monkeypatch.setattr(ingest.yt_dlp, "version", type("v", (), {"__version__": "2026.08.19"}))
    ydl.outcomes = {None: KICK_404}
    with pytest.raises(DownloadError, match="too old"):
        ingest.probe("https://kick.com/_/videos/01a27086-ef48-7355-96f3-d1512b676fef")
