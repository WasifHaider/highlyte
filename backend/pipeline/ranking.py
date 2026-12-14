"""Ranking videos: "Top N" countdowns of the best moments in a video for a
theme (oops / fails, funniest, craziest, most satisfying, or the user's own
words), e.g. "Top 5 MrBeast Oops Moments".

Unlike clip selection (selection.py), which looks for 15-60 s stand-alone
talking clips, a ranking entry is a short moment (about 5-20 s): a little
lead-in, the thing that happens, and the reaction after it. The action in
these videos is mostly visual, so moments are found from what is cheap and
already stored:

1. an excitement curve over the 0.5 s loudness track (signals.py): sudden
   loud spikes (screams, crashes), laughter and crowd noise, a quiet stretch
   followed by an outburst, theme words in the transcript ("oh no", "wait",
   "nooo", "oops"), and fast talking;
2. peaks of that curve become candidate moments, snapped to word gaps so
   no word is cut in half, and stretched to the end of the reaction so the
   payoff is never cut off;
3. one LLM call (free Groq tier, about 2-4k tokens per video) scores how
   well each candidate fits the theme and writes its on-screen label. With
   no key, or when the call fails, the audio scores and simple labels are
   used instead; the job never fails here.

The winners are ordered as a countdown, weakest first (#N) and best last (#1).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from . import groq_llm, scoring, signals
from .groq_llm import estimate_tokens
from .ingest import duration_label
from .segments import Segment
from .selection import Clip
from .utterances import build_utterances, flat_words, norm

STEP_S = signals.STEP_S

MIN_COUNT, MAX_COUNT, DEFAULT_COUNT = 3, 10, 5
# Each entry: about LEAD_S of setup before the peak, then the reaction.
MIN_MOMENT_S = 5.0
MAX_MOMENT_S = 20.0
LEAD_S = 6.0
MAX_LEAD_S = 12.0
MIN_LEAD_S = 1.5
TAIL_S = 1.2              # kept after the reaction dies down
MAX_REACTION_S = 9.0      # how far after the peak the reaction may run
REACTION_GAP_S = 1.5      # a quieter gap this long ends the reaction
SNAP_PAUSE_S = 0.3        # a word gap this long is a clean place to cut
SNAP_BACK_S = 3.0         # how far a start may move back to reach one
SMOOTH_BLOCKS = 4         # +-2 s triangular smoothing of the curve
MIN_PEAK_GAP_S = 20.0     # two candidates' peaks are at least this far apart
MAX_CANDIDATES = 24
MIN_PEAK = 0.35           # weaker curve peaks are not moments
SILENCE_BEFORE_S = 1.5    # silence-then-reaction: this much quiet before
MAX_ALTERNATES = 10
OVERLAP = 0.3             # entries may share at most this much (scoring.span_overlap)
EXCERPT_WORDS = 45
LLM_MAX_TOKENS_BASE = 120
LLM_TOKENS_PER_CANDIDATE = 40
LLM_WEIGHT = 0.65         # final = LLM_WEIGHT * llm + (1 - LLM_WEIGHT) * audio (0-10 each)
LABEL_MAX_WORDS = 7

# Everyday words that only hint at a moment: they count for less, and a
# label prefers any other word heard.
WEAK_WORDS = {"what", "why", "bro", "dude", "run", "stop", "wait", "yes", "drop", "fall", "sorry", "help", "wow",
              "clean", "finally", "smooth", "funny", "joke", "dying"}

_GENERIC_WORDS = ("oh my god", "omg", "no way", "what", "wow", "whoa", "bro", "dude", "wait", "insane",
                  "crazy", "let's go", "lets go", "nooo", "yes", "holy")


@dataclass(frozen=True)
class Theme:
    id: str
    label: str            # for titles: "Top 5 ... Oops Moments"
    tag: str              # a clip card's tag
    description: str      # what the LLM looks for
    words: tuple[str, ...]
    # Weight of each audio cue in the excitement curve.
    loud: float = 1.0
    laugh: float = 0.6
    crowd: float = 0.6
    silence_react: float = 0.8
    keyword: float = 1.0
    fast: float = 0.25


THEMES: dict[str, Theme] = {
    "oops": Theme(
        "oops", "Oops Moments", "Oops moment",
        "fails, accidents, mistakes, things breaking or going wrong, someone falling, dropping or losing "
        "something, embarrassing or painful moments, and the reaction right after",
        ("oh no", "oops", "whoops", "nooo", "no no", "wait", "stop", "careful", "watch out", "help",
         "ow", "ouch", "fail", "failed", "broke", "broken", "dropped", "drop", "fell", "fall", "missed",
         "my bad", "sorry", "what happened", "uh oh", "run", "dude", "bro", "oh god", "what", "why"),
        loud=1.0, laugh=0.5, crowd=0.5, silence_react=1.0, keyword=1.0, fast=0.3),
    "funniest": Theme(
        "funniest", "Funniest Moments", "Funny moment",
        "the funniest moments: jokes that land, absurd situations, pranks, people losing it laughing",
        ("haha", "lol", "lmao", "funny", "hilarious", "joke", "prank", "dying", "stop", "bro", "dude",
         "what", "why", "no way"),
        loud=0.6, laugh=1.2, crowd=0.8, silence_react=0.6, keyword=0.8, fast=0.2),
    "craziest": Theme(
        "craziest", "Craziest Moments", "Crazy moment",
        "the craziest, most shocking or unbelievable moments: huge stakes, big reveals, jaw-dropping stunts",
        ("insane", "crazy", "no way", "oh my god", "omg", "million", "unbelievable", "what", "whoa", "wow",
         "holy", "are you serious", "impossible", "bro", "dude"),
        loud=1.0, laugh=0.4, crowd=0.9, silence_react=0.9, keyword=1.0, fast=0.3),
    "satisfying": Theme(
        "satisfying", "Most Satisfying Moments", "Satisfying moment",
        "the most satisfying moments: perfect shots, clean wins, things fitting perfectly, big successes "
        "and the cheer after",
        ("perfect", "satisfying", "clean", "yes", "let's go", "lets go", "nailed", "did it", "wow", "smooth",
         "first try", "made it", "beautiful", "finally"),
        loud=0.7, laugh=0.3, crowd=1.0, silence_react=0.9, keyword=1.0, fast=0.2),
}
THEME_IDS = (*THEMES.keys(), "custom")

_STOP = {"the", "and", "with", "that", "this", "from", "most", "best", "moments", "moment", "video", "videos",
         "top", "some", "when", "where", "what", "they", "their", "them", "have", "into", "about", "like"}


def theme_for(theme_id: str, prompt: str | None = None) -> Theme:
    """The theme to rank by. "custom" uses the user's own words as the
    description and their longer words as extra transcript keywords; a
    preset theme with a prompt adds the prompt to its description."""
    if theme_id in THEMES:
        base = THEMES[theme_id]
        if prompt and prompt.strip():
            return Theme(base.id, base.label, base.tag, f"{base.description}; also: {prompt.strip()}", base.words,
                         base.loud, base.laugh, base.crowd, base.silence_react, base.keyword, base.fast)
        return base
    text = (prompt or "").strip() or "the most exciting moments"
    extra = tuple(w for w in re.findall(r"[a-zA-Z']{4,}", text.lower()) if w not in _STOP)
    label = " ".join(w.capitalize() for w in text.split()[:4])
    if not label.lower().endswith(("moment", "moments")):
        label = f"{label} Moments"
    return Theme("custom", label, "Top moment", text, tuple(dict.fromkeys(extra + _GENERIC_WORDS)))


def default_title(theme: Theme, count: int, channel: str | None = None) -> str:
    who = (channel or "").strip()
    who = who if who and len(who) <= 24 else ""
    return " ".join(p for p in (f"Top {count}", who, theme.label) if p)[:80]


@dataclass
class Moment:
    start: float
    end: float
    peak: float
    audio: float            # 0..1, the curve's peak relative to the best one
    cues: list[str] = field(default_factory=list)
    hits: list[str] = field(default_factory=list)   # theme words heard
    text: str = ""
    excerpt: str = ""       # the words around the peak, for the LLM
    llm: float | None = None    # 0..10 from the LLM, None when not scored
    label: str = ""
    score: float = 0.0      # 0..10, final
    flags: list[str] = field(default_factory=list)

    def to_alternate(self, theme: Theme) -> dict:
        return {"start": self.start, "end": self.end, "text": self.text, "score": self.score, "tag": theme.tag,
                "flags": list(self.flags), "reason": reason(self), "emphasis": emphasis(self), "label": self.label,
                "peak": self.peak}


@dataclass
class RankingResult:
    clips: list[Clip]               # countdown order: #N first, #1 last
    alternates: list[dict]
    note: str | None
    report: dict


# --- the excitement curve -----------------------------------------------------

def _squeeze(word: str) -> str:
    """'noooo' -> 'nooo' -> matches; 'whaaat' -> 'what'."""
    return re.sub(r"(.)\1{2,}", r"\1\1\1", word)


def keyword_hits(flat, theme: Theme) -> list[tuple[float, str]]:
    """(time, phrase) for every theme word or phrase in the transcript. A
    stretched word ("noooooo", "whaaat") counts as its short form."""
    singles = {w for w in theme.words if " " not in w}
    multi = [tuple(w.split()) for w in theme.words if " " in w]
    normed = [_squeeze(norm(w.t)) for w in flat]
    out: list[tuple[float, str]] = []
    for i, n in enumerate(normed):
        if not n:
            continue
        for ph in multi:
            if tuple(normed[i:i + len(ph)]) == ph:
                out.append((flat[i].start, " ".join(ph)))
                break
        else:
            single = re.sub(r"(.)\1+", r"\1", n)  # 'whaaat' -> 'what'
            if n in singles:
                out.append((flat[i].start, n))
            elif single in singles:
                out.append((flat[i].start, single))
            elif re.fullmatch(r"no{3,}", n) and "nooo" in singles:
                out.append((flat[i].start, "nooo"))
    return out


def word_weight(phrase: str) -> float:
    if " " in phrase:
        return 1.2
    return 0.4 if phrase in WEAK_WORDS else 0.8


def best_hit(hits: list[str]) -> str | None:
    """The most telling theme word heard: a phrase, else a strong word."""
    return max(hits, key=word_weight) if hits else None


def _smooth(values: list[float], half: int) -> list[float]:
    if half <= 0 or not values:
        return list(values)
    weights = [half + 1 - abs(k) for k in range(-half, half + 1)]
    out = []
    for i in range(len(values)):
        acc = wsum = 0.0
        for k, w in zip(range(-half, half + 1), weights):
            j = i + k
            if 0 <= j < len(values):
                acc += values[j] * w
                wsum += w
        out.append(acc / wsum if wsum else 0.0)
    return out


@dataclass
class Curve:
    raw: list[float]
    smooth: list[float]
    cues: list[set[str]]
    hits: list[list[str]]


def build_curve(loudness: list[float], flat, utterances, theme: Theme, total_s: float) -> Curve:
    n = max(len(loudness), int(total_s / STEP_S) + 1)
    raw = [0.0] * n
    cues: list[set[str]] = [set() for _ in range(n)]
    hits: list[list[str]] = [[] for _ in range(n)]
    sig = signals.analyse(loudness, flat, utterances)
    med = signals.rolling_median(loudness, int(signals.WINDOW_S / STEP_S / 2)) if loudness else []
    spoken = [False] * n
    for w in flat:
        for i in range(int(w.start / STEP_S), min(n, int(w.end / STEP_S) + 1)):
            spoken[i] = True

    def add(i: int, v: float, cue: str) -> None:
        if 0 <= i < n and v > 0:
            raw[i] += v
            cues[i].add(cue)

    quiet_run = int(SILENCE_BEFORE_S / STEP_S)
    for i in sig.spikes:
        over = (loudness[i] - med[i]) / signals.SPIKE_DB
        add(i, theme.loud * min(1.5, max(1.0, over)), "loud")
        before = range(max(0, i - quiet_run), i)
        if len(before) == quiet_run and not any(spoken[j] for j in before) and \
                all(loudness[j] < med[j] for j in before):
            add(i, theme.silence_react, "silence->reaction")
    for spans, weight, cue in ((sig.laughs, theme.laugh, "laugh"), (sig.crowds, theme.crowd, "crowd")):
        for a, b in spans:
            blocks = range(int(a / STEP_S), min(n, int(b / STEP_S) + 1))
            # A long burst is worth more than a short one, but not linearly.
            per = weight * 2.0 / max(1, len(blocks)) ** 0.5
            for i in blocks:
                add(i, per, cue)
    for t, phrase in keyword_hits(flat, theme):
        i = int(t / STEP_S)
        if 0 <= i < n:
            add(i, theme.keyword * word_weight(phrase), "words")
            hits[i].append(phrase)
    if sig.median_wps:
        for u in utterances:
            if signals._wps(u.words) >= max(signals.FAST_MIN_WPS, signals.FAST_RATIO * sig.median_wps):
                for i in range(int(u.start / STEP_S), min(n, int(u.end / STEP_S) + 1)):
                    add(i, theme.fast / 2, "fast")
    return Curve(raw, _smooth(raw, SMOOTH_BLOCKS), cues, hits)


def find_peaks(curve: Curve, limit: int = MAX_CANDIDATES, min_gap_s: float = MIN_PEAK_GAP_S,
               min_peak: float = MIN_PEAK) -> list[int]:
    """Block indices of the strongest local maxima, at least min_gap_s apart,
    strongest first. Each is moved to the busiest raw block near it (the
    moment itself rather than the middle of its smoothing)."""
    s = curve.smooth
    order = sorted((i for i in range(len(s)) if s[i] >= min_peak), key=lambda i: s[i], reverse=True)
    gap = int(min_gap_s / STEP_S)
    centres: list[int] = []
    out: list[int] = []
    for i in order:
        if all(abs(i - j) >= gap for j in centres):
            centres.append(i)
            lo, hi = max(0, i - SMOOTH_BLOCKS), min(len(s), i + SMOOTH_BLOCKS + 1)
            best = max(range(lo, hi), key=lambda k: curve.raw[k])
            out.append(best if curve.raw[best] > 0 else i)
        if len(out) >= limit:
            break
    return out


# --- cutting a moment around a peak -------------------------------------------

def _word_at(flat, t: float):
    for w in flat:
        if w.start <= t < w.end:
            return w
    return None


GUARD_S = 0.03  # never cut closer than this to a neighbouring word


def _before_word(flat, j: int, lead: float = 0.2) -> float:
    """Just before word j: up to "lead" of silence, never into word j - 1."""
    t = flat[j].start - lead
    if j > 0:
        t = max(t, min(flat[j - 1].end + GUARD_S, flat[j].start))
    return max(0.0, t)


def _after_word(flat, j: int, air: float = 0.3) -> float:
    t = flat[j].end + air
    if j + 1 < len(flat):
        t = min(t, max(flat[j + 1].start - GUARD_S, flat[j].end))
    return t


def off_word_start(flat, t: float) -> float:
    """A start that falls inside a word moves to just after it."""
    for j, w in enumerate(flat):
        if w.start + GUARD_S < t < w.end - GUARD_S:
            return _before_word(flat, j + 1, 0.0) if j + 1 < len(flat) else w.end
    return t


def snap_start(flat, t: float, earliest: float) -> float:
    """A start moved back to the nearest clean gap between words (never
    mid-word, at most SNAP_BACK_S), but not before "earliest"."""
    idx = next((i for i, x in enumerate(flat) if x.end > t), len(flat))
    if idx >= len(flat):
        return max(earliest, t)
    j = idx
    while j > 0 and flat[idx].start - flat[j - 1].start <= SNAP_BACK_S:
        if flat[j].start - flat[j - 1].end >= SNAP_PAUSE_S:
            break
        j -= 1
    start = min(t, _before_word(flat, j))
    if start < earliest:
        start = off_word_start(flat, earliest)
    return start


def snap_end(flat, t: float, latest: float) -> float:
    """An end moved to just after the word it falls in (with a little air,
    never into the next word), but not after "latest"."""
    for j, w in enumerate(flat):
        if w.start < t < w.end:
            return min(latest, _after_word(flat, j))
        if w.start >= t:
            break
    return min(latest, t)


def reaction_end(curve: Curve, peak: int) -> float:
    """Where the reaction after a peak dies down: the last active block
    before a quieter gap of REACTION_GAP_S, within MAX_REACTION_S."""
    raw = curve.raw
    thresh = max(0.15, 0.25 * raw[peak])
    gap_blocks = int(REACTION_GAP_S / STEP_S)
    last = peak
    limit = min(len(raw), peak + int(MAX_REACTION_S / STEP_S) + 1)
    for i in range(peak + 1, limit):
        if raw[i] >= thresh:
            last = i
        elif i - last >= gap_blocks:
            break
    return (last + 1) * STEP_S


def cut_moment(curve: Curve, flat, peak: int, total_s: float, min_s: float = MIN_MOMENT_S,
               max_s: float = MAX_MOMENT_S) -> tuple[float, float]:
    tp = peak * STEP_S
    end = snap_end(flat, reaction_end(curve, peak) + TAIL_S, total_s)
    start = snap_start(flat, max(0.0, tp - LEAD_S), max(0.0, tp - MAX_LEAD_S))
    if end - start < min_s:
        start = max(0.0, end - min_s)
        if end - start < min_s:
            end = min(total_s, start + min_s)
    if end - start > max_s:
        # Keep the payoff: give up setup first, but keep MIN_LEAD_S of it.
        start = min(end - max_s, max(0.0, tp - MIN_LEAD_S))
        end = min(end, start + max_s)
    start = off_word_start(flat, max(0.0, start))
    return round(start, 2), round(min(total_s, end), 2)


def _text_between(flat, a: float, b: float) -> str:
    return " ".join(w.t for w in flat if w.end > a and w.start < b)


def _excerpt(flat, start: float, end: float, peak: float) -> str:
    words = [w for w in flat if w.end > start and w.start < end]
    if len(words) > EXCERPT_WORDS:
        centre = min(range(len(words)), key=lambda i: abs(words[i].start - peak))
        lo = max(0, min(centre - EXCERPT_WORDS // 2, len(words) - EXCERPT_WORDS))
        words = words[lo:lo + EXCERPT_WORDS]
    return " ".join(w.t for w in words)


def candidates(segments: list[Segment], loudness: list[float], theme: Theme,
               limit: int = MAX_CANDIDATES) -> list[Moment]:
    utterances = build_utterances(segments)
    flat = flat_words(utterances)
    total_s = max(len(loudness) * STEP_S, flat[-1].end if flat else 0.0)
    if total_s <= 0:
        return []
    curve = build_curve(loudness, flat, utterances, theme, total_s)
    peaks = find_peaks(curve, limit=limit)
    if not peaks:
        return []
    best = max(curve.smooth[p] for p in peaks) or 1.0
    out: list[Moment] = []
    for p in peaks:
        start, end = cut_moment(curve, flat, p, total_s)
        if end - start < 1.0:
            continue
        cue_set: set[str] = set()
        hit_list: list[str] = []
        for i in range(int(start / STEP_S), min(len(curve.cues), int(end / STEP_S) + 1)):
            cue_set |= curve.cues[i]
            hit_list += curve.hits[i]
        peak_s = round(p * STEP_S, 2)
        out.append(Moment(start=start, end=end, peak=peak_s, audio=round(min(1.0, curve.smooth[p] / best), 3),
                          cues=sorted(cue_set), hits=list(dict.fromkeys(hit_list)),
                          text=_text_between(flat, start, end), excerpt=_excerpt(flat, start, end, peak_s)))
    return out


# --- labels, reasons and the LLM pass -------------------------------------------

def fallback_label(m: Moment, theme: Theme) -> str:
    hit = best_hit(m.hits)
    if hit and len(hit) <= 14 and word_weight(hit) > 0.4:
        return f"\u201c{hit.capitalize()}\u201d moment"
    if "silence->reaction" in m.cues:
        return "Out of nowhere"
    if "laugh" in m.cues:
        return "Everyone loses it"
    if "crowd" in m.cues:
        return "The crowd goes wild"
    if "loud" in m.cues:
        return "Loud reaction"
    if hit and len(hit) <= 14:
        return f"\u201c{hit.capitalize()}\u201d moment"
    return f"Moment at {duration_label(m.peak)}"


def reason(m: Moment) -> str:
    parts = []
    if m.cues:
        parts.append("Audio: " + ", ".join(c.replace("->", " then ") for c in m.cues))
    if m.hits:
        parts.append("heard " + ", ".join(f"\u201c{h}\u201d" for h in m.hits[:4]))
    if m.llm is not None:
        parts.append(f"theme fit {m.llm:.0f}/10")
    return "; ".join(parts)


def emphasis(m: Moment) -> list[str]:
    return [h for h in m.hits if " " not in h][:6]


PROMPT = """You rank moments for a "{title}" countdown video (Shorts / TikTok / YouTube), cut from one video{source}.
Theme: {description}.
Each candidate line is "<id> [m:ss, <length>s] cues: <cues> | <transcript>". The cues come from the audio: loud (a sudden scream, crash or shout), laugh, crowd (cheering or noise), silence->reaction (quiet, then an outburst), fast (rapid talking), words (theme words such as "oh no" were said). Much of the action is visual and not in the words, so judge from the words and the cues together. The transcript may mix English with Roman-script Hindi/Urdu.
Return only a JSON array with one object for every candidate that fits the theme: {{"id": <id>, "score": <0-10, how well it fits the theme and how strong the moment is>, "label": "<2-6 word on-screen label in Title Case, no emoji, no quotes, no rank numbers>"}}. Leave out candidates that clearly do not fit, such as intros, sponsor reads, calm talking or outros.

Candidates:
{lines}
"""

_JSON_ARRAY_RE = re.compile(r"\[.*\]", re.DOTALL)


def build_prompt(moments: list[Moment], theme: Theme, title: str, source: str | None = None) -> str:
    lines = []
    for i, m in enumerate(moments):
        cues = ", ".join(m.cues) or "none"
        lines.append(f"{i} [{duration_label(m.start)}, {m.end - m.start:.0f}s] cues: {cues} | "
                     f"{m.excerpt or m.text or '(no words)'}")
    src = f' ("{source[:90]}")' if source else ""
    return PROMPT.format(title=title, source=src, description=theme.description, lines="\n".join(lines))


def _clean_label(text: object) -> str:
    s = re.sub(r"[\"\u201c\u201d#*]", "", str(text or ""))
    s = re.sub(r"\s+", " ", s).strip(" .-:")
    s = re.sub(r"^\d+\s*[.):-]\s*", "", s)
    return " ".join(s.split()[:LABEL_MAX_WORDS])[:60]


def parse_scores(content: str, count: int) -> dict[int, tuple[float, str]]:
    match = _JSON_ARRAY_RE.search(content or "")
    if not match:
        raise groq_llm.BadAnswer("no JSON array in the answer")
    try:
        items = json.loads(match.group(0))
    except ValueError as e:
        raise groq_llm.BadAnswer(f"bad JSON: {e}") from e
    out: dict[int, tuple[float, str]] = {}
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        try:
            i = int(it.get("id"))
            score = float(it.get("score"))
        except (TypeError, ValueError):
            continue
        if 0 <= i < count and i not in out:
            out[i] = (max(0.0, min(10.0, score)), _clean_label(it.get("label")))
    return out


def max_tokens_for(n: int) -> int:
    return LLM_MAX_TOKENS_BASE + LLM_TOKENS_PER_CANDIDATE * n


def fit_budget(moments: list[Moment], theme: Theme, title: str, source: str | None,
               budget: int = groq_llm.GROQ_WINDOW_TOKENS) -> list[Moment]:
    """The strongest candidates (they come strongest first) whose prompt plus
    answer fit one call's token budget (the free tier allows about 8k tokens
    a minute)."""
    kept = list(moments)
    while kept and estimate_tokens(build_prompt(kept, theme, title, source)) + max_tokens_for(len(kept)) > budget:
        kept.pop()
    return kept


def llm_score(chat, moments: list[Moment], theme: Theme, title: str, source: str | None = None) -> bool:
    """Fill m.llm and m.label from one call. False (nothing changed) when the
    call fails or the answer can't be read."""
    if chat is None or not moments:
        return False
    prompt = build_prompt(moments, theme, title, source)
    try:
        res = chat.complete(prompt, max_tokens=max_tokens_for(len(moments)))
        scores = parse_scores(res.content, len(moments))
    except Exception as e:  # noqa: BLE001  the audio scores still work
        print(f"[ranking] LLM pass failed, using audio cues only: {type(e).__name__}: {e}")
        return False
    if not scores:
        return False
    for i, m in enumerate(moments):
        if i in scores:
            m.llm, label = scores[i]
            m.label = label or m.label
        else:
            m.llm = 0.0  # judged not to fit the theme
    return True


# --- choosing and ordering ----------------------------------------------------

def final_score(m: Moment) -> float:
    audio = m.audio * 10.0
    if m.llm is None:
        return round(audio, 1)
    return round(LLM_WEIGHT * m.llm + (1 - LLM_WEIGHT) * audio, 1)


def choose(moments: list[Moment], count: int) -> tuple[list[Moment], list[Moment]]:
    """The best "count" moments that don't overlap, and the rest (best first)
    as alternates. Moments the LLM judged off-theme come after the rest."""
    ordered = sorted(moments, key=lambda m: (m.llm is None or m.llm > 0, m.score), reverse=True)
    picked: list[Moment] = []
    rest: list[Moment] = []
    for m in ordered:
        if len(picked) < count and all(scoring.span_overlap((m.start, m.end), (p.start, p.end)) < OVERLAP
                                       for p in picked):
            picked.append(m)
        else:
            rest.append(m)
    return picked, rest


def countdown(picked: list[Moment]) -> list[Moment]:
    """Weakest first (#N) to best last (#1)."""
    return sorted(picked, key=lambda m: (m.score, m.audio))


def to_clip(m: Moment, theme: Theme) -> Clip:
    return Clip(start=m.start, end=m.end, text=m.text, score=m.score, tag=theme.tag, hook_title=m.label or None,
                emphasis=emphasis(m), flags=list(m.flags), energy=m.audio, reason=reason(m))


def rank(segments: list[Segment], loudness: list[float], *, theme: Theme, count: int = DEFAULT_COUNT,
         title: str | None = None, source: str | None = None, chat=None, use_llm: bool = True) -> RankingResult:
    count = max(MIN_COUNT, min(MAX_COUNT, int(count)))
    title = title or default_title(theme, count)
    moments = candidates(segments, loudness, theme, limit=max(MAX_CANDIDATES // 2, min(MAX_CANDIDATES, count * 3)))
    if not moments:
        return RankingResult([], [], "No stand-out moments were found in this video. Try another video or theme.",
                             {"candidates": 0, "llm": False, "theme": theme.id, "found": 0, "requested": count})
    for m in moments:
        m.label = fallback_label(m, theme)
    llm_used = False
    if use_llm:
        if chat is None:
            chat = groq_llm.build_chat()
        llm_used = llm_score(chat, fit_budget(moments, theme, title, source), theme, title, source)
    for m in moments:
        m.score = final_score(m)
    picked, rest = choose(moments, count)
    if llm_used:
        for m in picked:
            if m.llm is None or m.llm <= 0:
                m.flags.append("weak_pick")
    ordered = countdown(picked)
    notes = []
    if len(ordered) < count:
        notes.append(f"Only {len(ordered)} stand-out moment{'s' if len(ordered) != 1 else ''} found, so this is a "
                     f"Top {len(ordered)}.")
    if use_llm and not llm_used:
        notes.append("Ranked from the audio only (sound spikes, laughter, reactions). Add a Groq key under "
                     "Settings, or try again later, for theme-aware ranking and labels.")
    alternates = [m.to_alternate(theme) for m in rest[:MAX_ALTERNATES]]
    report = {"candidates": len(moments), "llm": llm_used, "theme": theme.id, "found": len(ordered),
              "requested": count}
    return RankingResult([to_clip(m, theme) for m in ordered], alternates, " ".join(notes) or None, report)


def alternate_to_clip(d: dict, theme: Theme) -> Clip:
    return Clip(start=float(d["start"]), end=float(d["end"]), text=d.get("text", ""), score=float(d.get("score") or 0),
                tag=d.get("tag") or theme.tag, hook_title=d.get("label") or None,
                emphasis=list(d.get("emphasis") or []), flags=list(d.get("flags") or []), reason=d.get("reason", ""))


# --- the compilation (mirrors renderer/src/lib/ranking.ts) ----------------------

INTRO_S = 2.2
CARD_S = 1.0
CARD_OVERLAP_S = 0.2
OUTRO_S = 2.0
SHORTS_WARN_S = 60.0
MAX_TOTAL_S = 300.0


def total_seconds(entry_lengths: list[float], show_intro: bool = True, show_outro: bool = False) -> float:
    """The compilation's length: intro, then per entry a rank card that the
    clip overlaps by CARD_OVERLAP_S, then the outro."""
    t = (INTRO_S if show_intro else 0.0) + (OUTRO_S if show_outro else 0.0)
    for length in entry_lengths:
        t += CARD_S - CARD_OVERLAP_S + length
    return round(t, 2)
