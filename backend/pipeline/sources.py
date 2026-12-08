"""Where a video comes from: YouTube, Twitch, Kick (or an upload / other link),
and which part of it to process.

classify() is pure (no network): it names the platform and kind of a pasted
link, rejects links that can't be processed (a channel, a list of videos, a
stream that is live right now) with a message for the user, and gives yt-dlp a
clean URL. The time window helpers keep a multi-hour VOD inside what the free
Groq tiers can transcribe and rank: HIGHLYTE_MAX_SOURCE_S (default 2 h) is
the longest stretch a Twitch or Kick VOD (or any ranged job) may cover.

Mirrored in frontend/src/utils/sources.js (tests/test_sources.py checks).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

DEFAULT_MAX_SOURCE_S = 7200.0
MIN_WINDOW_S = 30.0

LIVE_MESSAGE = (
    "That stream is live right now. Highlyte can't clip a live stream yet: "
    "paste the VOD link once the stream has ended."
)
CHANNEL_MESSAGE = (
    "That's a channel link. Paste the link of a VOD or a clip. If the "
    "streamer is live right now, use the VOD once the stream has ended "
    "(live recording isn't supported yet)."
)
LIST_MESSAGE = "That's a list of videos. Open one VOD or clip and paste its link."


class SourceError(ValueError):
    """The source can't be processed. The message is user-facing."""


@dataclass(frozen=True)
class Source:
    platform: str  # youtube | twitch | kick | upload | other
    kind: str  # video | vod | clip | upload | other
    url: str  # what to hand to yt-dlp (normalised)
    id: str | None = None


_TWITCH_HOSTS = {"twitch.tv", "www.twitch.tv", "m.twitch.tv", "go.twitch.tv", "clips.twitch.tv", "player.twitch.tv"}
_KICK_HOSTS = {"kick.com", "www.kick.com"}
_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}
_KICK_RESERVED = {"video", "videos", "categories", "category", "search", "auth", "browse", "clips", "following", "dashboard"}
_SLUG = r"[A-Za-z0-9_-]+"
_UUID = r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"
# Twitch channel pages that are not a single video.
_TWITCH_LISTS = {"videos", "clips", "schedule", "about", "videos/all", "collections", "followers", "directory"}


def max_source_s() -> float:
    try:
        v = float(os.environ.get("HIGHLYTE_MAX_SOURCE_S") or DEFAULT_MAX_SOURCE_S)
    except ValueError:
        return DEFAULT_MAX_SOURCE_S
    return v if v >= MIN_WINDOW_S else DEFAULT_MAX_SOURCE_S


def _parse(url: str):
    raw = (url or "").strip()
    if not raw:
        raise SourceError("Paste a video link")
    if "://" not in raw:
        raw = "https://" + raw
    p = urlparse(raw)
    if p.scheme not in ("http", "https") or not p.hostname or "." not in p.hostname:
        raise SourceError("That doesn't look like a link")
    return p, p.hostname.lower()


def _twitch(p, host: str) -> Source:
    path = p.path.strip("/")
    q = parse_qs(p.query)
    if host == "player.twitch.tv":
        m = re.fullmatch(r"v?(\d+)", (q.get("video") or [""])[0])
        if m:
            return Source("twitch", "vod", f"https://www.twitch.tv/videos/{m.group(1)}", m.group(1))
        slug = (q.get("clip") or [""])[0]
        if re.fullmatch(_SLUG, slug):
            return Source("twitch", "clip", f"https://clips.twitch.tv/{slug}", slug)
        raise SourceError("That Twitch player link has no video in it")
    if host == "clips.twitch.tv":
        if path == "embed":
            slug = (q.get("clip") or [""])[0]
        else:
            slug = path
        if re.fullmatch(_SLUG, slug or ""):
            return Source("twitch", "clip", f"https://clips.twitch.tv/{slug}", slug)
        raise SourceError("That Twitch clip link is incomplete")
    m = re.fullmatch(r"(?:[^/]+/)?v(?:ideo)?/(\d+)|videos/(\d+)", path)
    if m:
        vid = m.group(1) or m.group(2)
        return Source("twitch", "vod", f"https://www.twitch.tv/videos/{vid}", vid)
    m = re.fullmatch(r"(?:[^/]+/)?clip/(" + _SLUG + ")", path)
    if m:
        return Source("twitch", "clip", f"https://clips.twitch.tv/{m.group(1)}", m.group(1))
    if not path:
        raise SourceError("Paste the link of a Twitch VOD or clip")
    parts = path.split("/")
    if len(parts) == 1:
        raise SourceError(CHANNEL_MESSAGE)
    if "/".join(parts[1:]) in _TWITCH_LISTS or parts[1] in _TWITCH_LISTS or parts[0] in _TWITCH_LISTS:
        raise SourceError(LIST_MESSAGE)
    raise SourceError("That Twitch link isn't a VOD or a clip. VOD links look like twitch.tv/videos/123456789.")


def _kick(p, host: str) -> Source:
    parts = [x for x in p.path.split("/") if x]
    q = parse_qs(p.query)
    # kick.com/video/<uuid> (the share link) works under any channel name for yt-dlp.
    if len(parts) == 2 and parts[0] == "video" and re.fullmatch(_UUID, parts[1]):
        return Source("kick", "vod", f"https://kick.com/_/videos/{parts[1].lower()}", parts[1].lower())
    if len(parts) == 3 and parts[1] == "videos" and re.fullmatch(_UUID, parts[2]):
        return Source("kick", "vod", f"https://kick.com/{parts[0]}/videos/{parts[2].lower()}", parts[2].lower())
    clip_q = (q.get("clip") or [""])[0]
    if len(parts) == 1 and clip_q.startswith("clip_") and re.fullmatch(_SLUG, clip_q):
        return Source("kick", "clip", f"https://kick.com/{parts[0]}/clips/{clip_q}", clip_q)
    if len(parts) == 3 and parts[1] == "clips" and parts[2].startswith("clip_") and re.fullmatch(_SLUG, parts[2]):
        return Source("kick", "clip", f"https://kick.com/{parts[0]}/clips/{parts[2]}", parts[2])
    if not parts:
        raise SourceError("Paste the link of a Kick VOD or clip")
    if len(parts) == 1 and parts[0] not in _KICK_RESERVED:
        raise SourceError(CHANNEL_MESSAGE)
    if (len(parts) == 2 and parts[1] in ("videos", "clips")) or parts[0] in ("videos", "clips"):
        raise SourceError(LIST_MESSAGE)
    raise SourceError("That Kick link isn't a VOD or a clip. VOD links look like kick.com/channel/videos/…")


def classify(url: str) -> Source:
    """What a pasted link is. Raises SourceError for a Twitch or Kick link
    that is a channel or a list; any other site is passed through to yt-dlp
    as before ("other"), and YouTube links are untouched."""
    if (url or "").strip().lower().startswith("upload:"):
        return Source("upload", "upload", url.strip())
    p, host = _parse(url)
    if host in _TWITCH_HOSTS:
        return _twitch(p, host)
    if host in _KICK_HOSTS:
        return _kick(p, host)
    if host in _YOUTUBE_HOSTS:
        return Source("youtube", "video", (url or "").strip())
    return Source("other", "other", (url or "").strip())


def platform_of(url: str | None) -> str:
    """Best-effort platform name for display; never raises."""
    try:
        return classify(url or "").platform
    except SourceError:
        h = (urlparse(url or "").hostname or "").lower()
        return "twitch" if h in _TWITCH_HOSTS else "kick" if h in _KICK_HOSTS else "other"


def is_live(info: dict) -> bool:
    return bool(info.get("is_live")) or info.get("live_status") in ("is_live", "is_upcoming")


def check_live(info: dict) -> None:
    if is_live(info):
        raise SourceError(LIVE_MESSAGE)


def clock(seconds: float) -> str:
    s = int(round(seconds or 0))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def check_window(start: float | None, end: float | None, source: Source) -> tuple[float, float] | None:
    """Validate a requested time range without knowing the video's length.
    Returns (start, end) with the end filled in from the limit when only a
    start was given, or None for no range."""
    if start is None and end is None:
        return None
    if source.kind in ("clip", "upload"):
        raise SourceError("A time range only applies to full videos, not clips or uploads.")
    limit = max_source_s()
    s = 0.0 if start is None else float(start)
    if s < 0 or (end is not None and float(end) <= s):
        raise SourceError("The end of the range has to be after its start.")
    e = s + limit if end is None else float(end)
    if e - s < MIN_WINDOW_S:
        raise SourceError(f"Pick a range of at least {int(MIN_WINDOW_S)} seconds.")
    if e - s > limit + 0.5:
        raise SourceError(f"Pick at most {clock(limit)} at a time (you picked {clock(e - s)}).")
    return s, e


def resolve_window(duration: float, window: tuple[float, float] | None, source: Source) -> tuple[float, float] | None:
    """The range to process, given the video's real length. A video longer
    than the limit needs a range (Twitch and Kick VODs; a YouTube video only
    when it has one). Raises SourceError with what to do."""
    limit = max_source_s()
    duration = float(duration or 0)
    capped = source.platform in ("twitch", "kick") and source.kind == "vod"
    if window is None:
        if capped and duration > limit + 0.5:
            raise SourceError(
                f"This VOD is {clock(duration)} long. Highlyte processes up to {clock(limit)} at a time, "
                f"so pick a start and end time (for example 0:00:00 to {clock(limit)}) and submit it again."
            )
        return None
    s, e = window
    if duration:
        if s >= duration - MIN_WINDOW_S:
            raise SourceError(f"The range starts at {clock(s)} but the video is only {clock(duration)} long.")
        e = min(e, duration)  # at least MIN_WINDOW_S is left: the start is before duration - MIN_WINDOW_S
    return s, e


def window_id(video_id: str, window: tuple[float, float] | None) -> str:
    """Cache key: the video id, plus the range when only part is processed."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(video_id))
    return safe if window is None else f"{safe}_{int(window[0])}-{int(window[1])}"
