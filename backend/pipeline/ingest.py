"""Ingest: download audio/video via yt-dlp and get basic metadata."""
from __future__ import annotations

import os
import random
import shutil
import socket
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.utils import DownloadError

from . import cut, sources

# YouTube blocks datacenter IPs like EC2's. YTDLP_PROXIES lists proxies
# (Tailscale sidecars that leave through teammates' home laptops) to use;
# unset means a direct connection, as in local development.
PROXIES_ENV = "YTDLP_PROXIES"

# Error text that means "this route is rate-limited by YouTube right now".
# Waiting (not switching IP faster) is what clears it.
_RATE_ERRORS = (
    "not a bot",
    "http error 429",
    "too many requests",
)

# Error text that means "this route can't reach YouTube at all right now"
# (a laptop asleep, Tailscale down, a dropped connection).
_OFFLINE_ERRORS = (
    "unable to connect to proxy",
    "proxyerror",
    "tunnel connection failed",
    "socks",
    "connection refused",
    "connection reset",
    "timed out",
    "network is unreachable",
    "name resolution",
)

# Errors that might pass on a retry but say nothing about the route itself.
_TRANSIENT_ERRORS = (
    "ffmpeg exited",
    "connection closed abruptly",
    "ssl_error_syscall",
    # A response that ended early: "[download] Got error: 4610851 bytes
    # read, 5553558 more expected. Giving up after N retries"
    "more expected",
    "incompleteread",
    "giving up after",
    "content too short",
    "bytes read",
    "remote end closed",
    "connection aborted",
    "eof occurred",
)

# Download resilience. retries used to be 2 so a dead proxy failed fast, but
# with a direct connection (no proxy) that made yt-dlp give up on a dropped
# YouTube chunk after two tries. Dead HTTP proxies are caught by _probe
# before yt-dlp is called, so the higher counts cost little there.
# remote_components lets yt-dlp fetch YouTube's challenge solver script when
# it is not bundled; without it formats go missing and requests multiply.
DOWNLOAD_RETRIES = 10
FRAGMENT_RETRIES = 10
FILE_ACCESS_RETRIES = 5
# Seconds between retries: 1, 2, 4, 8, then 10.
_BACKOFF = lambda n: min(2 ** n, 10)  # noqa: E731

_ROUTE_OPTS = {
    "socket_timeout": 30,
    "retries": DOWNLOAD_RETRIES,
    "fragment_retries": FRAGMENT_RETRIES,
    "file_access_retries": FILE_ACCESS_RETRIES,
    "extractor_retries": 3,
    "retry_sleep_functions": {"http": _BACKOFF, "fragment": _BACKOFF, "file_access": _BACKOFF},
    # Resume a partial .part file instead of starting over.
    "continuedl": True,
    # Section downloads (Twitch/Kick VODs, time windows) go through ffmpeg,
    # which ignores yt-dlp's retries: let ffmpeg reconnect a dropped HTTP
    # stream itself. These are input options, placed before -i.
    "external_downloader_args": {"ffmpeg_i": [
        "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_on_network_error", "1",
        "-reconnect_delay_max", "10",
    ]},
    "remote_components": ["ejs:github"],
}

# Optional helpers that make YouTube treat downloads as less bot-like:
# YTDLP_POT_URL is the bgutil PO-token provider sidecar (see
# deploy/docker-compose.yml); YTDLP_COOKIES is a cookies.txt exported from
# a throwaway YouTube account. Both unset means anonymous downloads.
POT_URL_ENV = "YTDLP_POT_URL"
COOKIES_ENV = "YTDLP_COOKIES"
_POT_EXTRACTOR = "youtubepot-bgutilhttp"
_EXPIRED_COOKIES = "cookies are no longer valid"

# How long a route is skipped after failing, by kind of failure (seconds).
RATE_COOLDOWN_S = 600.0
OFFLINE_COOLDOWN_S = 45.0
TRANSIENT_COOLDOWN_S = 30.0
# Pause before retrying a rate-limited route once, with jitter added.
RATE_BACKOFF_S = 45.0
# How long a job waits for any route to come back before giving up.
DEFAULT_WAIT_S = 900.0
WAIT_POLL_S = 15.0

# A proxy that answered a probe is trusted for this long.
_PROBE_TTL_S = 30.0
_PROBE_TIMEOUT_S = 8.0

# Pause before retrying a transient failure (ffmpeg or a CDN dropping a
# connection), doubled each time: 4 s, 8 s, 16 s.
TRANSIENT_RETRY_S = 4.0
# Attempts per route for a transient failure, the first one included.
TRANSIENT_ATTEMPTS = 4

WAITING_NOTE = "waiting for a download route to come back…"


class NoDownloadRoute(RuntimeError):
    """Every configured route was blocked by YouTube or offline."""


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


def download_routes() -> list[str | None]:
    """Proxies from YTDLP_PROXIES in order, or [None] for a direct connection."""
    raw = os.environ.get(PROXIES_ENV) or ""
    routes = [p.strip() for p in raw.split(",") if p.strip()]
    return routes or [None]


def _classify(e: Exception) -> str | None:
    """"rate", "offline", "transient", or None when the video itself is the
    problem (private, removed, age-gated) and no other route would help."""
    text = str(e).lower()
    if any(m in text for m in _RATE_ERRORS):
        return "rate"
    if any(m in text for m in _OFFLINE_ERRORS):
        return "offline"
    if any(m in text for m in _TRANSIENT_ERRORS):
        return "transient"
    return None


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _label(route: str | None) -> str:
    return route or "direct"


class _RouteBoard:
    """Shared by every job: which routes are cooling down, and whose turn
    is next, so load spreads over the laptops instead of hitting the first
    one every time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._until: dict[str | None, tuple[float, str]] = {}
        self._cursor = 0

    def reset(self) -> None:
        with self._lock:
            self._until.clear()
            self._cursor = 0

    def order(self, routes: list[str | None]) -> list[str | None]:
        """Routes not cooling down, starting from the next one in turn."""
        now = time.monotonic()
        with self._lock:
            start = self._cursor % len(routes)
            rotated = routes[start:] + routes[:start]
            return [r for r in rotated if self._until.get(r, (0.0, ""))[0] <= now]

    def used(self, routes: list[str | None], route: str | None) -> None:
        with self._lock:
            if route in routes:
                self._cursor = (routes.index(route) + 1) % len(routes)

    def penalize(self, route: str | None, kind: str) -> None:
        seconds = {
            "rate": _env_float("YTDLP_RATE_COOLDOWN_S", RATE_COOLDOWN_S),
            "offline": OFFLINE_COOLDOWN_S,
        }.get(kind, TRANSIENT_COOLDOWN_S)
        with self._lock:
            self._until[route] = (time.monotonic() + seconds, kind)

    def seconds_until_ready(self, routes: list[str | None]) -> float:
        now = time.monotonic()
        with self._lock:
            return max(0.0, min(self._until.get(r, (0.0, ""))[0] for r in routes) - now)

    def kinds(self, routes: list[str | None]) -> set[str]:
        with self._lock:
            return {self._until[r][1] for r in routes if r in self._until}


BOARD = _RouteBoard()

# Caps simultaneous YouTube downloads so two jobs never hammer one IP.
_DOWNLOAD_SLOTS = threading.BoundedSemaphore(max(1, int(_env_float("YTDLP_CONCURRENCY", 2))))

_probed: dict[str, float] = {}


def _probe(route: str | None) -> bool:
    """Cheap check that an HTTP proxy can reach YouTube right now: ask it to
    open a tunnel. A sleeping laptop fails this in seconds instead of
    costing yt-dlp's full timeout and retries."""
    if route is None:
        return True
    parsed = urlparse(route)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return True  # can't probe it (e.g. SOCKS); let the download decide
    if time.monotonic() - _probed.get(route, -1e9) < _PROBE_TTL_S:
        return True
    try:
        with socket.create_connection((parsed.hostname, parsed.port or 80), _PROBE_TIMEOUT_S) as s:
            s.settimeout(_PROBE_TIMEOUT_S)
            s.sendall(b"CONNECT www.youtube.com:443 HTTP/1.1\r\nHost: www.youtube.com:443\r\n\r\n")
            status_line = s.recv(256).split(b"\r\n", 1)[0]
    except OSError:
        return False
    ok = b" 200" in status_line
    if ok:
        _probed[route] = time.monotonic()
    return ok


def _explain(kinds: set[str]) -> str:
    if kinds == {"rate"}:
        return (
            "YouTube is rate-limiting every download route right now. This "
            "usually clears within 10-15 minutes: try again then."
        )
    if "rate" in kinds:
        return (
            "YouTube is rate-limiting a download route and the other route(s) "
            "are offline. Try again in 10-15 minutes, and ask a teammate to "
            "check their laptop is awake with Tailscale running."
        )
    return (
        "No download route is reachable. Ask a teammate to wake their laptop "
        "and make sure Tailscale is running (exit node on), then try again."
    )


def _with_routes(action: "callable", on_progress: "callable | None" = None):
    """Run action(route) on the configured routes. Routes take turns, one
    that is rate-limited is retried once after a pause and then rested, one
    that is offline is skipped until it answers a probe. If none is usable,
    wait for one to return (up to YTDLP_WAIT_S) before giving up."""
    routes = download_routes()
    direct = routes == [None]
    deadline = time.monotonic() + _env_float("YTDLP_WAIT_S", DEFAULT_WAIT_S)
    last_transient: DownloadError | None = None
    while True:
        for route in BOARD.order(routes):
            label = _label(route)
            if not _probe(route):
                print(f"[ingest] route {label} is not answering, skipping it")
                BOARD.penalize(route, "offline")  # _probe only fails real proxies
                continue
            for attempt in range(TRANSIENT_ATTEMPTS):
                try:
                    with _DOWNLOAD_SLOTS:
                        result = action(route)
                    BOARD.used(routes, route)
                    return result
                except DownloadError as e:
                    kind = _classify(e)
                    if kind is None:
                        raise
                    print(f"[ingest] route {label} failed ({kind}, attempt {attempt + 1}): {e}")
                    if kind == "transient":
                        last_transient = e
                    if kind == "rate" and attempt == 0:
                        _sleep(RATE_BACKOFF_S + random.uniform(0, 15))
                        continue
                    if kind == "transient" and attempt < TRANSIENT_ATTEMPTS - 1:
                        # e.g. a CDN dropping the connection: try again on the
                        # same route; yt-dlp resumes the .part file.
                        _sleep(TRANSIENT_RETRY_S * 2 ** attempt)
                        continue
                    if not direct:  # a direct connection has nothing to rotate to
                        BOARD.penalize(route, kind)
                    break
        kinds = BOARD.kinds(routes)
        if direct and last_transient is not None:
            # The site was reachable; the download kept dropping. Report
            # yt-dlp's own error rather than "couldn't reach the video site".
            raise last_transient
        if direct:
            raise NoDownloadRoute(
                "The video site blocked the download from this server, and no download "
                "route (YTDLP_PROXIES) is set up."
                if "rate" in kinds else
                "Couldn't reach the video site from this server."
            )
        wait = BOARD.seconds_until_ready(routes)
        if time.monotonic() + wait > deadline:
            raise NoDownloadRoute(_explain(kinds))
        if on_progress is not None:
            try:
                on_progress("downloading", None, WAITING_NOTE)
            except Exception:
                pass
        _sleep(min(max(wait, 1.0), WAIT_POLL_S))


@dataclass
class VideoMeta:
    video_id: str
    title: str
    channel: str
    duration: float  # seconds
    audio_path: str
    # yt-dlp's best thumbnail URL for the video, when it reports one.
    thumbnail_url: str | None = None
    # Set when only part of a long video is processed: the (start, end) in
    # the original video. Times everywhere after ingest (transcript, clips,
    # the cached audio and video) count from `window[0]`; `duration` is then
    # the length of the window, and `full_duration` the video's.
    window: tuple[float, float] | None = None
    full_duration: float = 0.0


def _fmt_duration(seconds: float) -> str:
    seconds = int(seconds or 0)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _touch(path: str) -> None:
    try:
        os.utime(path)
    except OSError:
        pass


class _YtdlpLogger:
    """Quiet yt-dlp logger that still prints warnings, and calls out loudly
    when YouTube says the burner account's cookies have expired."""

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        if _EXPIRED_COOKIES in msg.lower():
            print(
                "[ingest] YouTube rejected the cookies in YTDLP_COOKIES (expired "
                "or logged out). Export fresh ones from the burner account: "
                "see docs/tailscale-download-route.md."
            )
        else:
            print(f"[ingest] yt-dlp warning: {msg}")

    def error(self, msg: str) -> None:
        print(f"[ingest] yt-dlp error: {msg}")


def _base_opts(route: str | None) -> dict:
    base = {"quiet": True, "noplaylist": True, "logger": _YtdlpLogger(), **_ROUTE_OPTS}
    if route:
        base["proxy"] = route
    pot_url = os.environ.get(POT_URL_ENV)
    if pot_url:
        base["extractor_args"] = {_POT_EXTRACTOR: {"base_url": [pot_url]}}
    return base


# Kick changed how it serves VOD details in 2026; yt-dlp releases before
# 2026.10.21 ask the old address and get "HTTP Error 404" for every Kick VOD.
KICK_MIN_YTDLP = "2026.10.21"


def _explain_kick_404(e: Exception) -> str | None:
    text = str(e)
    low = text.lower()
    if "[kick" not in low or "404" not in low:
        return None
    version = getattr(getattr(yt_dlp, "version", None), "__version__", "") or "unknown"
    if version != "unknown" and version >= KICK_MIN_YTDLP:
        return None  # a current yt-dlp: the VOD really is gone, private or deleted
    return (
        f"{text.rstrip()} -- Kick changed how it serves VODs, and this server's yt-dlp "
        f"({version}) is too old to read them. Update it with "
        f"pip install -U \"yt-dlp[default,curl-cffi]\" (needs {KICK_MIN_YTDLP} or newer), "
        "then restart the backend."
    )


class _ExplainedYDL:
    """Delegates to YoutubeDL, rewriting the old-yt-dlp Kick 404 on failure."""

    def __init__(self, ydl) -> None:
        self._ydl = ydl

    def __getattr__(self, name):
        return getattr(self._ydl, name)

    def _call(self, name, *args, **kwargs):
        try:
            return getattr(self._ydl, name)(*args, **kwargs)
        except DownloadError as e:
            explained = _explain_kick_404(e)
            if explained is None:
                raise
            raise DownloadError(explained) from e

    def extract_info(self, *args, **kwargs):
        return self._call("extract_info", *args, **kwargs)

    def download(self, *args, **kwargs):
        return self._call("download", *args, **kwargs)


@contextmanager
def _ydl(opts: dict):
    """yt_dlp.YoutubeDL with the burner account's cookies, if set. yt-dlp
    writes cookies back to the file when it closes, so each instance gets
    its own temporary copy: parallel downloads would otherwise corrupt one
    shared file, and the original is never changed."""
    cookies = os.environ.get(COOKIES_ENV)
    copy_path = None
    if cookies and os.path.isfile(cookies):
        fd, copy_path = tempfile.mkstemp(prefix="ytdlp-cookies-", suffix=".txt")
        os.close(fd)
        shutil.copyfile(cookies, copy_path)
        opts = {**opts, "cookiefile": copy_path}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            yield _ExplainedYDL(ydl)
    except DownloadError as e:
        explained = _explain_kick_404(e)
        if explained is None:
            raise
        raise DownloadError(explained) from e
    finally:
        if copy_path:
            try:
                os.remove(copy_path)
            except OSError:
                pass


def _find_audio(cache_dir: str, video_id: str) -> str | None:
    for name in sorted(os.listdir(cache_dir)):
        if name.startswith(f"{video_id}.audio.") and not name.endswith((".part", ".ytdl")):
            return os.path.join(cache_dir, name)
    return None


def _progress_hook(on_progress: "callable | None"):
    def _hook(d: dict) -> None:
        if on_progress is None:
            return
        try:
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                downloaded = d.get("downloaded_bytes") or 0
                pct = (downloaded / total * 100.0) if total else None
                speed = d.get("speed")
                note = f"{pct:.1f}%" if pct is not None else f"{downloaded} bytes"
                if speed:
                    note += f" @ {speed / 1024:.0f} KiB/s"
                on_progress("downloading", pct, note)
            elif d.get("status") == "finished":
                on_progress("downloading", 100.0, "download complete")
        except Exception:
            pass  # progress reporting must never break the pipeline

    return _hook


def _section_opts(window: tuple[float, float] | None) -> dict:
    """yt-dlp options that download only [start, end] seconds. Cuts are
    re-encoded at the edges so the file starts exactly at `start`: every
    time in the job counts from there."""
    if window is None:
        return {}
    from yt_dlp.utils import download_range_func

    return {"download_ranges": download_range_func(None, [window]), "force_keyframes_at_cuts": True}


def _fetch_audio(
    url: str, cache_dir: str, route: str | None, on_progress: "callable | None",
    window: tuple[float, float] | None = None,
) -> tuple[dict, str, tuple[float, float] | None]:
    """Read the video's info and download its audio track only (unless
    cached) over one route. With `window`, only that part. Returns (info,
    path of the cached audio, the window actually used)."""
    base = _base_opts(route)
    source = sources.classify(url)

    # First pass: extract info only, to get a stable video_id for caching.
    with _ydl({**base, "skip_download": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    sources.check_live(info)
    window = sources.resolve_window(float(info.get("duration") or 0), window, source)

    video_id = info["id"] if window is None else sources.window_id(info["id"], window)
    cached = _find_audio(cache_dir, video_id)
    if cached:
        _touch(cached)  # marks it as recently used for cache pruning
        return info, cached, window

    ydl_opts = {
        **base,
        # Audio only: transcription needs nothing else. The video for the
        # clips is fetched later, by SectionSource. (Kick has no audio-only
        # stream: "worst" is its small 160p one.)
        "format": "bestaudio[ext=m4a]/bestaudio/worst",
        "outtmpl": os.path.join(cache_dir, f"{video_id}.audio.%(ext)s"),
        "progress_hooks": [_progress_hook(on_progress)],
        **_section_opts(window),
    }
    with _ydl(ydl_opts) as ydl:
        ydl.download([url])
    audio = _find_audio(cache_dir, video_id)
    if audio is None:
        raise RuntimeError("audio download finished but no file was found")
    return info, audio, window


def probe(url: str) -> dict:
    """Title, channel, length and live state of a link, without downloading
    anything. Raises sources.SourceError for a live stream."""
    source = sources.classify(url)
    if source.platform == "upload":
        raise sources.SourceError("Paste a video link")

    def look(route: str | None) -> dict:
        with _ydl({**_base_opts(route), "skip_download": True}) as ydl:
            return ydl.extract_info(source.url, download=False)

    info = _with_routes(look)
    sources.check_live(info)
    return {
        "id": info.get("id"), "title": info.get("title") or "Untitled",
        "channel": info.get("uploader") or info.get("channel") or "Unknown",
        "duration": float(info.get("duration") or 0), "thumbnail": info.get("thumbnail"),
        "platform": source.platform, "kind": source.kind,
    }


def ingest(url: str, cache_dir: str, on_progress: "callable | None" = None,
           window: tuple[float, float] | None = None) -> VideoMeta:
    """Download the video's audio track (for transcription) with yt-dlp.
    Results are cached by video ID so re-processing the same link is
    instant. The video itself is not downloaded here: SectionSource fetches
    it, once, when the first clip is prepared.

    If given, `on_progress(stage, percent, note)` is called during
    download (stage="downloading") — lets callers surface live progress
    instead of the caller staring at a silent status for minutes on a
    large podcast file.
    """
    from . import uploads  # here, not at the top: uploads imports VideoMeta from this module

    if uploads.is_upload(url):
        return uploads.ingest_upload(uploads.upload_id_of(url), cache_dir)
    os.makedirs(cache_dir, exist_ok=True)
    info, audio_path, used = _with_routes(
        lambda route: _fetch_audio(url, cache_dir, route, on_progress, window), on_progress
    )
    full = float(info.get("duration") or 0)
    return VideoMeta(
        video_id=info["id"] if used is None else sources.window_id(info["id"], used),
        title=info.get("title") or "Untitled",
        channel=info.get("uploader") or info.get("channel") or "Unknown",
        duration=(used[1] - used[0]) if used else full,
        audio_path=audio_path,
        thumbnail_url=info.get("thumbnail"),
        window=used,
        full_duration=full,
    )


# Same preference as before: H.264 at 1080p or lower, which every browser
# can decode for the live preview.
_VIDEO_FORMAT = (
    "bestvideo[vcodec^=avc1][height<=1080][ext=mp4]+bestaudio[ext=m4a]"
    "/best[vcodec^=avc1][height<=1080][ext=mp4]"
    "/bestvideo[height<=1080]+bestaudio/best"
)

_video_locks: dict[str, threading.Lock] = {}
_video_locks_guard = threading.Lock()


def _video_lock(video_id: str) -> threading.Lock:
    with _video_locks_guard:
        return _video_locks.setdefault(video_id, threading.Lock())


def _video_path(cache_dir: str, video_id: str) -> str:
    return os.path.join(cache_dir, f"{video_id}.video.mp4")


def _fetch_video(url: str, cache_dir: str, video_id: str, route: str | None,
                 on_progress: "callable | None", window: tuple[float, float] | None = None,
                 name: str | None = None) -> None:
    opts = {
        **_base_opts(route),
        "format": _VIDEO_FORMAT,
        "merge_output_format": "mp4",
        "outtmpl": os.path.join(cache_dir, f"{name or video_id + '.video'}.%(ext)s"),
        "progress_hooks": [_progress_hook(on_progress)],
        **_section_opts(window),
    }
    with _ydl(opts) as ydl:
        ydl.download([url])


class SectionSource:
    """Gives clip sections of one video. The whole video is downloaded once
    (cached by video id), then every clip is cut out of it locally with
    ffmpeg, so a job makes one YouTube download no matter how many clips it
    has. Call it as source(start, end, out_path)."""

    def __init__(self, url: str, cache_dir: str, video_id: str,
                 on_progress: "callable | None" = None, offset: float = 0.0,
                 per_section: bool = False) -> None:
        self.url, self.cache_dir, self.video_id = url, cache_dir, video_id
        self.on_progress = on_progress
        # Twitch and Kick VODs run to many hours and gigabytes, so each clip
        # downloads only its own stretch (`per_section`) instead of the whole
        # video. `offset` is where the job's time 0 sits in the original video.
        self.offset, self.per_section = offset, per_section

    def _section(self, start: float, end: float) -> str:
        """Download just [start, end] (job time) of the original video."""
        a, b = round(self.offset + start, 2), round(self.offset + end, 2)
        name = f"{self.video_id}.sec{int(a * 100)}-{int(b * 100)}"
        path = os.path.join(self.cache_dir, name + ".mp4")
        with _video_lock(name):
            if os.path.exists(path) and os.path.getsize(path) > 0:
                _touch(path)
                return path
            os.makedirs(self.cache_dir, exist_ok=True)
            _with_routes(
                lambda route: _fetch_video(self.url, self.cache_dir, self.video_id, route,
                                           self.on_progress, (a, b), name),
                self.on_progress,
            )
            if not os.path.exists(path) or os.path.getsize(path) == 0:
                raise RuntimeError("video section download finished but no file was found")
            return path

    def _video(self) -> str:
        from . import uploads

        if uploads.is_upload(self.url):
            return uploads.source_path(uploads.upload_id_of(self.url), self.cache_dir)
        path = _video_path(self.cache_dir, self.video_id)
        with _video_lock(self.video_id):  # one download even if clips run together
            if os.path.exists(path) and os.path.getsize(path) > 0:
                _touch(path)
                return path
            os.makedirs(self.cache_dir, exist_ok=True)
            _with_routes(
                lambda route: _fetch_video(self.url, self.cache_dir, self.video_id, route, self.on_progress),
                self.on_progress,
            )
            if not os.path.exists(path) or os.path.getsize(path) == 0:
                raise RuntimeError("video download finished but no file was found")
            return path

    def __call__(self, start: float, end: float, out_path: str) -> str:
        if self.per_section:
            section = self._section(start, end)
            # The file starts at `start`, so the cut is the whole of it.
            return cut.cut_clip(section, 0.0, end - start, out_path)
        source = self._video()
        # Re-encodes at the cut points, so the file starts exactly at
        # `start` (every caption time in the clip's spec depends on it).
        return cut.cut_clip(source, start, end, out_path)


def duration_label(seconds: float) -> str:
    return _fmt_duration(seconds)
