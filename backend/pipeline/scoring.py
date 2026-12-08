"""Scores, hard rejects, QA flags and packing for clip candidates (spec
section 3). Thresholds are first guesses; the Step 6 eval tunes them."""
from __future__ import annotations

import math
import os
import statistics
from dataclasses import dataclass, field, replace

from . import hooks
from .segments import SegWord

# Phase 1: the hook leads. A clip nobody stops for doesn't get watched, so
# the opening counts most; standalone and payoff still decide between
# hooks of the same strength.
W_HOOK, W_STANDALONE, W_PAYOFF, W_ENERGY, W_DURATION = 0.35, 0.25, 0.20, 0.10, 0.10
# How far the rule check on the opening sentence (hooks.score_opening, -1..1)
# moves the model's hook score.
W_OPENING_RULES = 0.10
# Phase 5 audio signals (signals.boost, 0..1): a loud opening, a reaction at
# the end. A small bonus on top of the weighted total.
W_AUDIO = 0.05

# The bar is absolute: the same for every video, applied after the scores
# are put on one scale across the whole video (normalise_windows). The old
# per-video median gate let a dull video's "best of a bad lot" through.
MIN_STANDALONE = 0.6
MIN_HOOK = 0.5
NEAR_MIN_STANDALONE = 0.45
NEAR_MIN_HOOK = 0.3


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class LengthRule:
    """Clip length in seconds: never under min_s or over max_s, best between
    low and high. Defaults come from HIGHLYTE_CLIP_MIN_S / _MAX_S /
    _TARGET_LOW_S / _TARGET_HIGH_S; a job may pass its own."""
    min_s: float = 15.0
    max_s: float = 60.0
    low: float = 20.0
    high: float = 45.0

    def __post_init__(self) -> None:
        if not (0 < self.min_s <= self.low <= self.high <= self.max_s):
            raise ValueError(f"bad clip length rule {self}")

    @classmethod
    def from_env(cls) -> "LengthRule":
        try:
            return cls(_env_float("HIGHLYTE_CLIP_MIN_S", 15.0), _env_float("HIGHLYTE_CLIP_MAX_S", 60.0),
                       _env_float("HIGHLYTE_CLIP_TARGET_LOW_S", 20.0), _env_float("HIGHLYTE_CLIP_TARGET_HIGH_S", 45.0))
        except ValueError as e:
            print(f"[scoring] {e}; using 15-60 s, best 20-45 s")
            return cls()

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.min_s, self.max_s, self.low, self.high)


DEFAULT_LENGTH = LengthRule.from_env()
MIN_CLIP_S = DEFAULT_LENGTH.min_s
MAX_CLIP_S = DEFAULT_LENGTH.max_s
FIT_LOW_S = DEFAULT_LENGTH.low
FIT_HIGH_S = DEFAULT_LENGTH.high
MAX_FIRST_WORD_DELAY_S = 1.2
MIN_MEAN_CONFIDENCE = 0.45

LOW_CONF_MEAN = 0.70
LOW_CONF_WORD = 0.4
LOW_CONF_SHARE = 0.15

ENERGY_RANGE_DB = 6.0
SPEECH_FLOOR_DB = -60.0
LOUDNESS_STEP_S = 0.5

MAX_CLIPS = 8           # cap for videos up to 80 minutes
MAX_CLIPS_CEILING = 12  # longest videos; provisional until the gold set tunes it
CLIP_EVERY_S = 600.0    # past 80 minutes, one more clip per 10 minutes
MIN_CLIPS = 5
# Packing no longer pads the result with weaker picks by default: a clip
# that doesn't clear the bar goes to the Swap alternates (flagged weak_pick)
# instead of the main list. Set HIGHLYTE_FILL_WEAK_TO=5 for the old top-up.
FILL_WEAK_TO = int(os.environ.get("HIGHLYTE_FILL_WEAK_TO", "0") or 0)
MAX_OVERLAP = 0.30


@dataclass
class Candidate:
    start: float
    end: float
    words: list[SegWord]
    standalone: float
    hook: float
    payoff: float
    reason: str = ""
    energy: float = 0.5
    duration_fit: float = 0.0
    total: float = 0.0
    flags: list[str] = field(default_factory=list)
    window: int = -1          # which ranker window picked it (normalise_windows)
    opening: float = 0.0      # hooks.score_opening of the first sentence
    model_hook: float | None = None  # the model's own hook score, before rules
    audio: float = 0.0        # signals.boost: loud opening / reaction at the end

    @property
    def duration(self) -> float:
        return self.end - self.start

    @property
    def mean_confidence(self) -> float:
        return sum(w.prob for w in self.words) / len(self.words) if self.words else 0.0


def duration_fit(seconds: float, rule: LengthRule | None = None) -> float:
    """1 inside the target range, falling to 0 at the hard limits."""
    if rule is None:
        rule = LengthRule(MIN_CLIP_S, MAX_CLIP_S, FIT_LOW_S, FIT_HIGH_S)
    if seconds < rule.min_s or seconds > rule.max_s:
        return 0.0
    if seconds < rule.low:
        return (seconds - rule.min_s) / (rule.low - rule.min_s) if rule.low > rule.min_s else 1.0
    if seconds > rule.high:
        return (rule.max_s - seconds) / (rule.max_s - rule.high) if rule.max_s > rule.high else 1.0
    return 1.0


def energy(loudness: list[float], start: float, end: float) -> float:
    """Clip mean loudness against the episode's median speech loudness,
    -6 dB -> 0, +6 dB -> 1. Neutral 0.5 when nothing is stored."""
    speech = [v for v in loudness if v > SPEECH_FLOOR_DB]
    if not speech:
        return 0.5
    i0 = int(start / LOUDNESS_STEP_S)
    i1 = max(i0 + 1, math.ceil(end / LOUDNESS_STEP_S))
    clip = [v for v in loudness[i0:i1] if v > SPEECH_FLOOR_DB]
    if not clip:
        return 0.0
    diff = statistics.fmean(clip) - statistics.median(speech)
    return max(0.0, min(1.0, (diff + ENERGY_RANGE_DB) / (2 * ENERGY_RANGE_DB)))


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def score(c: Candidate, loudness: list[float], rule: LengthRule | None = None) -> Candidate:
    """Weighted total. The hook is the model's score nudged by the rule
    check on the opening sentence (applied once: model_hook keeps the
    model's own number, so re-scoring after normalise_windows is safe)."""
    model_hook = c.hook if c.model_hook is None else c.model_hook
    opening = hooks.score_opening(hooks.first_sentence(c.words, 0)) if c.words else 0.0
    hook = _clamp01(model_hook + W_OPENING_RULES * opening)
    e = energy(loudness, c.start, c.end)
    fit = duration_fit(c.duration, rule)
    total = (W_HOOK * hook + W_STANDALONE * c.standalone + W_PAYOFF * c.payoff
             + W_ENERGY * e + W_DURATION * fit + W_AUDIO * c.audio)
    return replace(c, hook=round(hook, 4), model_hook=model_hook, opening=round(opening, 3),
                   energy=round(e, 3), duration_fit=round(fit, 3), total=round(total, 4))


NORMALISE_STRENGTH = 0.5   # how far a window's mean is pulled to the video's
NORMALISE_MIN_PICKS = 3    # fewer picks than this say too little about a window


def normalise_windows(cands: list[Candidate], loudness: list[float], rule: LengthRule | None = None,
                      strength: float = NORMALISE_STRENGTH) -> list[Candidate]:
    """Put model scores from different ranker windows on one scale. Each
    window is a separate LLM call and some calls score everything higher
    than others; a generous window shouldn't crowd out a strict one. A
    window's standalone/hook/payoff are shifted by `strength` x (video mean
    - window mean), then the candidate is re-scored."""
    by_window: dict[int, list[Candidate]] = {}
    for c in cands:
        by_window.setdefault(c.window, []).append(c)
    if len([w for w, cs in by_window.items() if len(cs) >= NORMALISE_MIN_PICKS]) < 2:
        return list(cands)

    def mean(xs: list[float]) -> float:
        return statistics.fmean(xs) if xs else 0.0

    dims = ("standalone", "model_hook", "payoff")

    def val(c: Candidate, d: str) -> float:
        return c.hook if d == "model_hook" and c.model_hook is None else getattr(c, d)

    video = {d: mean([val(c, d) for c in cands]) for d in dims}
    out: list[Candidate] = []
    for c in cands:
        group = by_window[c.window]
        if len(group) < NORMALISE_MIN_PICKS:
            out.append(c)
            continue
        shift = {d: strength * (video[d] - mean([val(g, d) for g in group])) for d in dims}
        moved = replace(c, standalone=round(_clamp01(c.standalone + shift["standalone"]), 4),
                        payoff=round(_clamp01(c.payoff + shift["payoff"]), 4),
                        model_hook=round(_clamp01(val(c, "model_hook") + shift["model_hook"]), 4))
        out.append(score(moved, loudness, rule))
    return out


def structural_reject(c: Candidate, rule: LengthRule | None = None) -> str | None:
    """Rejects that the near-miss fill never relaxes. Filler starts and
    hanging ends are rejected earlier, by snap.Reject."""
    min_s = rule.min_s if rule else MIN_CLIP_S
    max_s = rule.max_s if rule else MAX_CLIP_S
    if c.duration < min_s:
        return "too_short"
    if c.duration > max_s:
        return "too_long"
    if not c.words or c.words[0].start - c.start > MAX_FIRST_WORD_DELAY_S:
        return "late_speech"
    if c.mean_confidence < MIN_MEAN_CONFIDENCE:
        return "low_confidence"
    return None


@dataclass(frozen=True)
class Gates:
    standalone: float
    hook: float


FIXED_GATES = Gates(MIN_STANDALONE, MIN_HOOK)
GATE_MIN_CANDIDATES = 6  # fewer than this and the median says too little


def gates(cands: list[Candidate]) -> Gates:
    """The bar candidates must clear: FIXED_GATES, the same for every video
    (Phase 1). Scores are first put on one scale across the video by
    normalise_windows. median_gates keeps the old per-video bar for the
    comparison script."""
    return FIXED_GATES


def median_gates(cands: list[Candidate]) -> Gates:
    """The old bar: the median of a video's own standalone and hook scores,
    never above the fixed bar and never below the near-miss floor."""
    if len(cands) < GATE_MIN_CANDIDATES:
        return FIXED_GATES

    def gate(values: list[float], floor: float, ceiling: float) -> float:
        return round(min(ceiling, max(floor, statistics.median(values))), 3)

    return Gates(
        gate([c.standalone for c in cands], NEAR_MIN_STANDALONE, MIN_STANDALONE),
        gate([c.hook for c in cands], NEAR_MIN_HOOK, MIN_HOOK),
    )


def passes_thresholds(c: Candidate, g: Gates = FIXED_GATES) -> bool:
    return c.standalone >= g.standalone and c.hook >= g.hook


def near_miss(c: Candidate) -> bool:
    return c.standalone >= NEAR_MIN_STANDALONE and c.hook >= NEAR_MIN_HOOK


def qa_flags(c: Candidate) -> list[str]:
    if not c.words:
        return []
    low_share = sum(1 for w in c.words if w.prob < LOW_CONF_WORD) / len(c.words)
    if c.mean_confidence < LOW_CONF_MEAN or low_share > LOW_CONF_SHARE:
        return ["low_confidence"]
    return []


def span_overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Shared length of two time spans as a share of the shorter one."""
    shortest = min(a[1] - a[0], b[1] - b[0])
    shared = min(a[1], b[1]) - max(a[0], b[0])
    if shortest <= 0 or shared <= 0:
        return 0.0
    return shared / shortest


def overlap_ratio(a: Candidate, b: Candidate) -> float:
    return span_overlap((a.start, a.end), (b.start, b.end))


def _fits(c: Candidate, kept: list[Candidate]) -> bool:
    return all(overlap_ratio(c, k) < MAX_OVERLAP for k in kept)


def max_clips(video_s: float) -> int:
    """How many clips a video of this length may get: MAX_CLIPS up to 80
    minutes, then one per CLIP_EVERY_S, never more than MAX_CLIPS_CEILING.
    More clips mean a longer job (each is cut, framed and uploaded)."""
    return max(MAX_CLIPS, min(MAX_CLIPS_CEILING, math.ceil(video_s / CLIP_EVERY_S)))


def pack(cands: list[Candidate], max_clips: int = MAX_CLIPS, presorted: bool = False,
         gates: Gates = FIXED_GATES, fill_to: int | None = None) -> list[Candidate]:
    """The best candidates that pass the thresholds and don't overlap, up to
    max_clips. With `fill_to` (default FILL_WEAK_TO, 0 = off) the result is
    topped up with near misses, flagged weak_pick, to that many. Best means
    highest total, or the given order when `presorted` (see
    selection.rank_and_pack)."""
    fill_to = FILL_WEAK_TO if fill_to is None else fill_to
    by_total = list(cands) if presorted else sorted(cands, key=lambda c: c.total, reverse=True)
    kept: list[Candidate] = []
    for c in by_total:
        if len(kept) >= max_clips:
            break
        if passes_thresholds(c, gates) and _fits(c, kept):
            kept.append(c)
    if len(kept) < fill_to:
        for c in by_total:
            if len(kept) >= fill_to:
                break
            if not passes_thresholds(c, gates) and near_miss(c) and _fits(c, kept):
                kept.append(replace(c, flags=[*c.flags, "weak_pick"]))
    return sorted(kept, key=lambda c: c.start)
