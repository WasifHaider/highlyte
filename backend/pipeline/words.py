"""Word-level timings for one clip, relative to the clip's start.

Every transcript is word-level now (see transcript.py), so a clip's words
are sliced straight from it.
"""
from __future__ import annotations

import re

from ..spec import Word
from .transcript import TranscriptSegment

_NON_WORD_RE = re.compile(r"[^\w']+", re.UNICODE)


def _norm(token: str) -> str:
    return _NON_WORD_RE.sub("", token.lower())


def _overlaps(start: float, end: float, clip_start: float, clip_end: float) -> bool:
    return end > clip_start and start < clip_end


def words_from_segments(
    segments: list[TranscriptSegment], clip_start: float, clip_end: float
) -> list[Word]:
    out: list[Word] = []
    for s in segments:
        text = s.text.strip()
        if not text or not _overlaps(s.start, s.end, clip_start, clip_end):
            continue
        start = max(s.start, clip_start) - clip_start
        end = min(s.end, clip_end) - clip_start
        out.append(Word(text=text, start=round(start, 3), end=round(max(end, start), 3)))
    return out


# Emphasis levels (spec.Word.emphasis), picked in code with no extra LLM
# call: the titles call's key words are level 1 everywhere they occur; the
# strongest word of each short caption-sized group (numbers, negations,
# intensifiers, the titles call's words, long content words) is level 2,
# which stacked caption styles show larger and in the accent colour.
NEGATIONS = {
    "nahi", "nahin", "nai", "mat", "never", "not", "no", "dont", "cant", "wont", "nothing", "nobody",
    "zero", "kabhi", "kabhie", "isnt", "aint", "didnt", "wasnt", "shouldnt",
}
INTENSIFIERS = {
    "bahut", "bohot", "bohat", "sabse", "ekdum", "bilkul", "literally", "insane", "crazy", "huge",
    "massive", "best", "worst", "always", "everyone", "everything", "million", "millions", "billion",
    "crore", "crores", "lakh", "lakhs", "hazaar", "thousand", "hundred", "biggest", "only", "sirf",
    "free", "secret", "truth", "money", "paisa", "paise", "pagal", "kamaal", "khatarnak", "zabardast",
    "impossible", "dangerous", "illegal", "rich", "broke", "dead", "die", "love", "hate", "war",
}
NUMBER_WORDS = {
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "twenty", "fifty",
    "hundred", "thousand", "million", "billion", "ek", "teen", "paanch", "das", "bees", "pachas", "sau",
}
_COMMON = {
    "that", "this", "with", "have", "from", "they", "there", "their", "what", "when", "where", "which",
    "would", "could", "should", "about", "just", "like", "really", "because", "then", "than", "them",
    "were", "been", "your", "into", "some", "very", "also", "basically", "actually", "matlab", "kyunki",
    "lekin", "isliye", "people", "things", "thing", "something", "someone", "going", "gonna",
}
KEY_MIN_SCORE = 2.0
KEY_GROUP_WORDS = 3
KEY_GROUP_PAUSE_S = 0.4
_ENDS_SENTENCE = re.compile(r"[.!?…][\"')\]]?$")


def word_strength(text: str, marked: bool) -> float:
    n = _norm(text)
    if not n:
        return 0.0
    if any(ch.isdigit() for ch in n) or n in NUMBER_WORDS:
        return 3.0
    score = 0.0
    if marked:
        score = 2.5
    if n in NEGATIONS:
        score = max(score, 2.2)
    if n in INTENSIFIERS:
        score = max(score, 2.0)
    if len(n) >= 6 and n not in _COMMON:
        score = max(score, min(1.6, 1.0 + (len(n) - 6) * 0.1))
    return score


def _groups(words: list[Word]) -> list[list[int]]:
    # Caption-sized groups, like the stacked styles' pages (renderer
    # captions/paginate.ts): up to 3 words, broken at sentence ends and pauses.
    out: list[list[int]] = []
    cur: list[int] = []
    for i, w in enumerate(words):
        cur.append(i)
        nxt = words[i + 1] if i + 1 < len(words) else None
        pause = nxt is not None and nxt.start - w.end > KEY_GROUP_PAUSE_S
        if len(cur) >= KEY_GROUP_WORDS or _ENDS_SENTENCE.search(w.text) or pause:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def emphasis_levels(words: list[Word], keywords: list[str]) -> list[int]:
    targets = {_norm(tok) for kw in keywords for tok in kw.split()} - {""}
    marked = [_norm(w.text) in targets for w in words]
    levels = [1 if m else 0 for m in marked]
    for group in _groups(words):
        best = max(group, key=lambda i: word_strength(words[i].text, marked[i]))
        if word_strength(words[best].text, marked[best]) >= KEY_MIN_SCORE:
            levels[best] = 2
    return levels


def mark_emphasis(words: list[Word], keywords: list[str]) -> list[Word]:
    levels = emphasis_levels(words, keywords)
    return [w.model_copy(update={"emphasis": lvl}) for w, lvl in zip(words, levels)]


def clip_words(
    segments: list[TranscriptSegment], clip_start: float, clip_end: float, emphasis: list[str]
) -> list[Word]:
    return mark_emphasis(words_from_segments(segments, clip_start, clip_end), emphasis)
