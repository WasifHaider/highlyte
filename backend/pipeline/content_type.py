"""What kind of video a job is (Phase 1): podcast, stream, talk or other.

The user picks it at upload; "auto" (the default) is worked out here from
the title, channel and transcript, with no LLM call. The answer picks the
ranker's guidance (ranker.TYPE_GUIDANCE).
"""
from __future__ import annotations

import re
from collections import Counter

from .segments import Segment

TYPES = ("podcast", "stream", "talk", "other")

_PATTERNS = {
    "podcast": re.compile(
        r"\b(podcast|episode|ep\s?\.?\s?\d+|e\d{1,4}\b|interview|in conversation|ft\.?|feat\.?|"
        r"conversation with|sit ?down|show\s?#?\d+|#\d+|guest|baatcheet|baat cheet)\b", re.I),
    "stream": re.compile(
        r"\b(live ?stream|stream|streaming|livestream|vod|twitch|gameplay|gaming|let'?s play|playthrough|"
        r"walkthrough|ranked|clutch|valorant|minecraft|gta|fortnite|bgmi|pubg|free ?fire|cs2|csgo|apex|"
        r"warzone|call of duty|league of legends|dota|roblox|speedrun|irl|reacts?|reaction|just chatting)\b", re.I),
    "talk": re.compile(
        r"\b(ted|tedx|ted talk|keynote|lecture|seminar|sermon|bayan|khutbah|masterclass|lesson|course|"
        r"tutorial|explained|explainer|commencement|speech|conference|summit|webinar|workshop)\b", re.I),
}


def from_text(*texts: str | None) -> str | None:
    """The type whose words appear most in the title/channel, or None."""
    hits = Counter()
    for text in texts:
        if not text:
            continue
        for kind, pat in _PATTERNS.items():
            hits[kind] += len(pat.findall(text))
    if not hits:
        return None
    (best, n), *rest = hits.most_common()
    if n == 0 or (rest and rest[0][1] == n):
        return None
    return best


def from_transcript(segments: list[Segment]) -> str | None:
    """A guess from how people talk: two or more speakers taking turns
    reads as a podcast; many very short bursts as a stream. None when it
    can't tell. (Transcripts have no speaker labels yet, so the podcast
    branch only fires once diarization lands.)"""
    if not segments:
        return None
    total = sum(max(0.0, s.end - s.start) for s in segments)
    if total < 60:
        return None
    by_speaker = Counter()
    for s in segments:
        by_speaker[s.speaker or "A"] += max(0.0, s.end - s.start)
    major = [sp for sp, t in by_speaker.items() if t >= 0.1 * total]
    turns = sum(1 for a, b in zip(segments, segments[1:]) if (a.speaker or "A") != (b.speaker or "A"))
    if len(major) >= 2 and turns >= 6:
        return "podcast"
    words = [w for s in segments for w in s.words]
    if not words:
        return None
    wpm = len(words) / (total / 60)
    short = sum(1 for s in segments if len(s.words) <= 4) / len(segments)
    if short > 0.45 and len(segments) > 30 and wpm > 60:
        return "stream"
    return None


def detect(requested: str | None, *, title: str | None = None, channel: str | None = None,
           segments: list[Segment] | None = None) -> str:
    """The type to use: the user's pick, else title/channel words, else the
    transcript's shape, else "other"."""
    if requested in TYPES:
        return requested
    return from_text(title, channel) or from_transcript(segments or []) or "other"
