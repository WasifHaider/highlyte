"""Rule-based checks on a clip's opening sentence (Phase 1).

The model scores the hook, but it sees whole windows and tends to score
generously. These cheap rules nudge that score using what the first
sentence actually says: a number, a question, a strong claim or a story
opener up; a dangling pronoun, a back-reference or a greeting down. They
also decide whether dropping a span's opening sentence (snap.trim_setup)
gets to a stronger first line.
"""
from __future__ import annotations

import re

from .segments import SegWord
from .utterances import norm

_SENTENCE_END = (".", "?", "!")
FIRST_SENTENCE_MAX_WORDS = 25

_NUMBER_WORDS = {
    "hundred", "thousand", "million", "billion", "crore", "crores", "lakh", "lakhs", "percent",
    "half", "double", "triple", "first", "last", "one", "two", "three", "five", "ten", "twenty", "fifty",
    "ek", "do", "teen", "char", "paanch", "das", "sau", "hazaar", "hazar",
}
_STRONG = {
    "never", "nobody", "everyone", "everybody", "always", "secret", "truth", "biggest", "worst", "best",
    "mistake", "crazy", "insane", "wrong", "lie", "lied", "scam", "fired", "broke", "rich", "millionaire",
    "died", "dead", "quit", "hate", "love", "shocking", "honestly", "actually", "nobody's", "stop",
    "kabhi", "nahi", "sach", "galti", "sabse", "pagal", "jhooth", "dhoka", "paisa", "paise", "barbaad",
}
_STORY = {("so", "one", "day"), ("one", "day"), ("i", "remember"), ("let", "me", "tell"), ("ek", "baar"),
          ("there", "was"), ("story", "time"), ("when", "i", "was")}
_CONFESSION = {("i", "was"), ("i", "lost"), ("i", "made"), ("i", "got"), ("i", "never"), ("maine",), ("mujhe",),
               ("main", "nahi")}
_BACK_REFERENCE = ("as i said", "like i said", "as we discussed", "going back to", "jaisa maine kaha",
                   "jaise maine bola", "wo jo", "that thing", "as i mentioned")
_GREETING = {"hello", "hi", "hey", "welcome", "namaste", "namaskar", "salaam", "assalamualaikum", "subscribe"}
# A clip that opens on one of these leans on something said before it.
_DANGLING = {"he", "she", "they", "it", "that", "this", "those", "these", "him", "her", "them",
             "woh", "wo", "ye", "yeh", "usne", "unhone", "isne", "uska", "uski"}
_DIGIT_RE = re.compile(r"\d")


def first_sentence(words: list[SegWord], first: int, last: int | None = None) -> list[SegWord]:
    last = len(words) - 1 if last is None else last
    out: list[SegWord] = []
    for w in words[first:last + 1]:
        out.append(w)
        if w.t.endswith(_SENTENCE_END) or len(out) >= FIRST_SENTENCE_MAX_WORDS:
            break
    return out


def score_opening(sentence: list[SegWord]) -> float:
    """-1..1: how much the opening sentence looks like a hook."""
    if not sentence:
        return 0.0
    toks = [norm(w.t) for w in sentence]
    text = " " + " ".join(toks) + " "
    raw = " ".join(w.t for w in sentence)
    s = 0.0
    if _DIGIT_RE.search(raw) or any(t in _NUMBER_WORDS for t in toks):
        s += 0.35
    if raw.rstrip().endswith("?") or toks[0] in {"why", "how", "what", "kya", "kyun", "kaise"}:
        s += 0.3
    if any(t in _STRONG for t in toks):
        s += 0.3
    if any(" " + " ".join(p) + " " in text for p in _STORY):
        s += 0.25
    if any(tuple(toks[:len(p)]) == p for p in _CONFESSION):
        s += 0.15
    if toks[0] in {"you", "your", "aap", "tum"}:
        s += 0.1
    if any(f" {p} " in text for p in _BACK_REFERENCE):
        s -= 0.6
    if toks[0] in _DANGLING:
        s -= 0.35
    if any(t in _GREETING for t in toks[:4]):
        s -= 0.5
    if len(sentence) <= 2 and not raw.rstrip().endswith(("?", "!")):
        s -= 0.15  # "Okay." / "Right." says nothing
    return max(-1.0, min(1.0, s))


def opening_score(words: list[SegWord], first: int, last: int | None = None) -> float:
    return score_opening(first_sentence(words, first, last))
