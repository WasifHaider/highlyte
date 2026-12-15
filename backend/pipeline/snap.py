"""Cut points for a picked span, placed from word timings (spec section 3).

The ranker never supplies times. Everything here works on word indices
into the whole transcript's flat word list (utterances.flat_words).
"""
from __future__ import annotations

from dataclasses import dataclass

from . import hooks
from . import lang as langs
from .lang import LangPack
from .segments import SegWord
from .utterances import norm

LEAD_S = 0.22        # silence kept before the first word (spec: 180-250 ms)
AIR_S = 0.40         # silence kept after the last word (spec: 300-500 ms)
CUT_PAUSE_S = 0.30   # a gap this long is a safe place to cut
MAX_EXTEND_S = 3.0   # how far a cut may move to reach such a gap
PREV_GUARD_S = 0.03  # never start closer than this to the previous word
NEXT_GUARD_S = 0.05  # never end closer than this to the next word
MIN_SPAN_S = 8.0     # filler/last-line trims may not leave less than this
# Hook trimming may drop at most this share of a span's words from the front
# (setup), so the payoff at the end always stays.
MAX_SETUP_TRIM = 0.45

# The merged Hinglish + English lists (lang.HINGLISH); kept as names for
# older callers. snap() takes a lang pack for the transcript's language.
FILLER_START_WORDS = set(langs.HINGLISH.filler_start_words)
FILLER_START_PHRASES = set(langs.HINGLISH.filler_start_phrases)
HANGING_END_WORDS = set(langs.HINGLISH.hanging_end_words)
TRAILING_FILLER = {"uh", "um", "umm", "uhh"}
_SENTENCE_END = (".", "?", "!")


class Reject(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Cut:
    first: int
    last: int
    start: float
    end: float
    shortened: bool = False  # the end was moved earlier to fit max_s
    trimmed_setup: bool = False  # the start was moved later, past setup lines


def back_to_pause(words: list[SegWord], first: int) -> int:
    """If the speaker was mid-flow at `first`, move back to the previous
    gap >= CUT_PAUSE_S, but only within MAX_EXTEND_S."""
    i = first
    while i > 0:
        if words[i].start - words[i - 1].end >= CUT_PAUSE_S:
            return i
        if words[first].start - words[i - 1].start > MAX_EXTEND_S:
            return first
        i -= 1
    return 0


def forward_to_pause(words: list[SegWord], last: int) -> int:
    """Move forward to the next safe cut within MAX_EXTEND_S: a gap >=
    CUT_PAUSE_S or a word that ends a sentence. Groq's word timings run back
    to back with no gaps, so on most transcripts the sentence end is the only
    signal. Neither one nearby means the clip would end mid-flow."""
    i = last
    while i < len(words) - 1:
        if words[i + 1].start - words[i].end >= CUT_PAUSE_S or words[i].t.endswith(_SENTENCE_END):
            return i
        if words[i + 1].end - words[last].end > MAX_EXTEND_S:
            raise Reject("hanging_end")
        i += 1
    return i


def _filler_len(words: list[SegWord], i: int, last: int, lang: LangPack = langs.HINGLISH) -> int:
    here = norm(words[i].t)
    if i < last and (here, norm(words[i + 1].t)) in lang.filler_start_phrases:
        return 2
    return 1 if here in lang.filler_start_words else 0


def strip_leading_filler(words: list[SegWord], first: int, last: int, lang: LangPack = langs.HINGLISH) -> int:
    i = first
    while i <= last:
        n = _filler_len(words, i, last, lang)
        if n == 0:
            break
        i += n
    if i == first:
        return first
    if i > last or words[last].end - words[i].start < MIN_SPAN_S:
        raise Reject("filler_start")
    return i


def fix_last_line(words: list[SegWord], first: int, last: int, lang: LangPack = langs.HINGLISH) -> int:
    j = last
    while j > first and norm(words[j].t) in TRAILING_FILLER:
        j -= 1
    if norm(words[j].t) not in lang.hanging_end_words:
        return j
    k = j - 1
    while k >= first and not words[k].t.endswith(_SENTENCE_END):
        k -= 1
    if k < first or words[k].end - words[first].start < MIN_SPAN_S:
        raise Reject("hanging_end")
    return k


def start_cut(words: list[SegWord], first: int) -> float:
    w = words[first]
    t = w.start - LEAD_S
    if first > 0:
        t = max(t, words[first - 1].end + PREV_GUARD_S)
    return round(min(max(t, 0.0), w.start), 3)


def end_cut(words: list[SegWord], last: int) -> float:
    w = words[last]
    t = w.end + AIR_S
    if last < len(words) - 1:
        t = min(t, words[last + 1].start - NEXT_GUARD_S)
    return round(max(t, w.end), 3)


def shorten(words: list[SegWord], first: int, last: int, max_s: float, lang: LangPack = langs.HINGLISH) -> int:
    """The latest sentence end before `last` that keeps the cut within
    max_s (and at least MIN_SPAN_S long). The opening, where the hook is,
    stays; the ending is what gives way."""
    start = start_cut(words, first)
    for k in range(last - 1, first - 1, -1):
        w = words[k]
        if words[k].end - words[first].start < MIN_SPAN_S:
            break
        if (w.t.endswith(_SENTENCE_END) and norm(w.t) not in lang.hanging_end_words
                and end_cut(words, k) - start <= max_s):
            return k
    raise Reject("too_long")


def sentence_starts(words: list[SegWord], first: int, last: int) -> list[int]:
    """Word indices in first..last that open a sentence (first included)."""
    return [first] + [i for i in range(first + 1, last + 1) if words[i - 1].t.endswith(_SENTENCE_END)]


def trim_setup(words: list[SegWord], first: int, last: int, max_s: float, min_s: float,
               hook_first: int | None = None, lang: LangPack = langs.HINGLISH) -> int:
    """A later start that cuts setup rather than payoff. With `hook_first`
    (where the model says the strong opening line is) start there, if that
    leaves at least min_s. Otherwise, when the span runs over max_s, drop
    whole opening sentences until it fits, never more than MAX_SETUP_TRIM of
    the words, but only when the new first sentence reads as a stronger
    opening (hooks.opening_score) than the old one: otherwise the end gives
    way instead (shorten). Returns `first` unchanged when neither applies."""
    total = last - first + 1
    limit = first + int(total * MAX_SETUP_TRIM)
    starts = [i for i in sentence_starts(words, first, last) if i <= limit]

    def ok(i: int) -> bool:
        return end_cut(words, last) - start_cut(words, i) >= min_s

    if hook_first is not None and first < hook_first <= limit and ok(hook_first):
        # Snap to the sentence start at or just before the model's line.
        before = [i for i in starts if i <= hook_first]
        i = before[-1] if before and before[-1] > first else hook_first
        return strip_leading_filler(words, i, last, lang) if ok(i) else first
    if end_cut(words, last) - start_cut(words, first) <= max_s:
        return first
    base = hooks.opening_score(words, first, last)
    fits = [i for i in starts[1:] if min_s <= end_cut(words, last) - start_cut(words, i) <= max_s]
    if not fits:
        return first
    best = max(fits, key=lambda i: (hooks.opening_score(words, i, last), -i))
    if hooks.opening_score(words, best, last) <= base:
        return first
    try:
        return strip_leading_filler(words, best, last, lang)
    except Reject:
        return first


def snap(words: list[SegWord], first: int, last: int, max_s: float | None = None, *,
         min_s: float = MIN_SPAN_S, hook_first: int | None = None, lang: LangPack = langs.HINGLISH) -> Cut:
    """Cut points for a picked span. A span with setup before its hook
    (`hook_first`, or one that runs over `max_s`) starts later, at a
    sentence start; one still over `max_s` is then shortened to an earlier
    sentence end instead of being dropped."""
    first = back_to_pause(words, first)
    last = forward_to_pause(words, last)
    first = strip_leading_filler(words, first, last, lang)
    last = fix_last_line(words, first, last, lang)
    trimmed = False
    if max_s is not None or hook_first is not None:
        new_first = trim_setup(words, first, last, max_s if max_s is not None else float("inf"),
                               min_s, hook_first, lang)
        trimmed = new_first != first
        first = new_first
    shortened = False
    if max_s is not None and end_cut(words, last) - start_cut(words, first) > max_s:
        last, shortened = shorten(words, first, last, max_s, lang), True
    return Cut(first, last, start_cut(words, first), end_cut(words, last), shortened, trimmed)
