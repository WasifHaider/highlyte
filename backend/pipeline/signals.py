"""Audio signals for clip selection (phase 5), from what is already stored:
the 0.5 s loudness track and the transcript's word times. No extra model
or API call.

- loud: a block at least SPIKE_DB over the rolling median around it (a
  shout, a slam, a big reaction), not just a loud speaker.
- fast: speech at least FAST_RATIO times the video's usual words per second.
- laugh / crowd: laughter written in the transcript ("haha", "[laughter]"),
  or a loud stretch with no words in it (laughing, cheering, a crowd):
  shorter than CROWD_MIN_S is tagged laugh, longer crowd.

The ranker sees them as short tags on each transcript line, and scoring
adds a small bonus for a loud opening and a reaction at the end.
"""
from __future__ import annotations

import bisect
import re
import statistics
from dataclasses import dataclass, field

STEP_S = 0.5             # audio.LOUDNESS_STEP_S
FLOOR_DB = -60.0         # scoring.SPEECH_FLOOR_DB: quieter is silence
WINDOW_S = 30.0          # the rolling median looks this far either side / 2
SPIKE_DB = 8.0
BURST_DB = 5.0           # a wordless stretch this far over the median is a reaction
BURST_MIN_S = 1.0
CROWD_MIN_S = 2.5
FAST_RATIO = 1.35
FAST_MIN_WPS = 3.0
MIN_RATE_WORDS = 6       # shorter lines say too little about pace

_LAUGH_RE = re.compile(r"\b(?:ha(?:ha)+h?|he(?:he)+|lol|lmao|rofl)\b|[\[(](?:laugh\w*|applause|cheer\w*|crowd\w*)[\])]|😂|🤣",
                       re.IGNORECASE)


@dataclass
class AudioSignals:
    spikes: list[int] = field(default_factory=list)          # sorted loudness block indices
    laughs: list[tuple[float, float]] = field(default_factory=list)
    crowds: list[tuple[float, float]] = field(default_factory=list)
    median_wps: float = 0.0

    def loud_in(self, start: float, end: float) -> bool:
        i = bisect.bisect_left(self.spikes, int(start / STEP_S))
        return i < len(self.spikes) and self.spikes[i] * STEP_S < end

    def laugh_in(self, start: float, end: float) -> bool:
        return any(a < end and b > start for a, b in self.laughs)

    def crowd_in(self, start: float, end: float) -> bool:
        return any(a < end and b > start for a, b in self.crowds)


def rolling_median(values: list[float], half: int) -> list[float]:
    """Median of the speech blocks within `half` blocks of each block (the
    block's own value when there are none)."""
    out: list[float] = []
    speech_idx = [i for i, v in enumerate(values) if v > FLOOR_DB]
    for i, v in enumerate(values):
        lo = bisect.bisect_left(speech_idx, i - half)
        hi = bisect.bisect_right(speech_idx, i + half)
        near = [values[j] for j in speech_idx[lo:hi]]
        out.append(statistics.median(near) if near else v)
    return out


def _wps(words) -> float:
    if len(words) < MIN_RATE_WORDS:
        return 0.0
    span = words[-1].end - words[0].start
    return len(words) / span if span > 0 else 0.0


def analyse(loudness: list[float], words, utterances=None) -> AudioSignals:
    """`words` are SegWords (t, start, end) in time order; `utterances`
    (optional) give the usual speaking rate."""
    sig = AudioSignals()
    if loudness:
        med = rolling_median(loudness, int(WINDOW_S / STEP_S / 2))
        sig.spikes = [i for i, (v, m) in enumerate(zip(loudness, med)) if v > FLOOR_DB and v - m >= SPIKE_DB]
        # Blocks with no word in them.
        spoken = [False] * len(loudness)
        for w in words:
            for i in range(int(w.start / STEP_S), min(len(loudness), int(w.end / STEP_S) + 1)):
                spoken[i] = True
        run: list[int] = []
        for i in range(len(loudness) + 1):
            hot = i < len(loudness) and not spoken[i] and loudness[i] > FLOOR_DB and loudness[i] - med[i] >= BURST_DB
            if hot:
                run.append(i)
                continue
            if run and len(run) * STEP_S >= BURST_MIN_S:
                span = (run[0] * STEP_S, (run[-1] + 1) * STEP_S)
                (sig.crowds if span[1] - span[0] >= CROWD_MIN_S else sig.laughs).append(span)
            run = []
    for w in words:
        if _LAUGH_RE.search(w.raw if getattr(w, "raw", None) else w.t):
            sig.laughs.append((w.start, w.end))
    sig.laughs.sort()
    rates = [r for r in (_wps(u.words) for u in (utterances or [])) if r > 0]
    sig.median_wps = statistics.median(rates) if rates else 0.0
    return sig


def tags(sig: AudioSignals | None, utterance) -> list[str]:
    """Short audio tags for one utterance line of the ranker's transcript.
    A reaction just after the line (laughing at the punchline) counts."""
    if sig is None:
        return []
    out: list[str] = []
    if sig.loud_in(utterance.start, utterance.end):
        out.append("loud")
    rate = _wps(utterance.words)
    if sig.median_wps and rate >= max(FAST_MIN_WPS, FAST_RATIO * sig.median_wps):
        out.append("fast")
    after = utterance.end + 1.5
    if sig.laugh_in(utterance.start, after):
        out.append("laugh")
    if sig.crowd_in(utterance.start, after):
        out.append("crowd")
    return out


HOOK_S = 3.0
TAIL_S = 4.0


def boost(sig: AudioSignals | None, start: float, end: float) -> float:
    """0..1 for scoring: half for a loud moment in the first HOOK_S seconds,
    half for laughter or a crowd at the end (or just after it)."""
    if sig is None:
        return 0.0
    hook = sig.loud_in(start, min(end, start + HOOK_S))
    tail_from, tail_to = max(start, end - TAIL_S), end + 1.5
    payoff = sig.laugh_in(tail_from, tail_to) or sig.crowd_in(tail_from, tail_to)
    return 0.5 * hook + 0.5 * payoff
