"""Clip selection (roadmap Step 3; spec 2026-09-26-clip-selection-design.md).

utterances -> thought units -> LLM ranker (ids only) -> cut points snapped
in code -> hard rejects -> score -> pack -> titles call.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace

from . import content_type as content_types
from . import groq_llm, ranker, scoring, shortlist, signals, snap, titles
from . import lang as langs
from .groq_llm import SelectionFailed
from .ingest import duration_label
from .ranker import SelectionPaused
from .segments import Segment
from .utterances import build_thought_units, build_utterances, flat_words

__all__ = ["Clip", "Selection", "SelectionFailed", "rank_and_pack", "select", "skipped_note", "regenerate", "alternate_to_clip", "with_titles", "build_report",
           "SelectionOptions", "SelectionPaused", "compact_text"]

TITLES_FAILED_NOTE = "Hook titles could not be written this time."
ZERO_CLIPS_NOTE = "No moment passed the clip checks. Try another video, or re-run later."
ALL_WEAK_NOTE = ("No moment cleared the bar, so these are the best weaker picks (marked). "
                 "Try another video for stronger clips.")
WEAK_ONLY_NOTE = ("Only {n} moment{s} cleared the bar. {w} weaker one{ws} {are} available under Swap, "
                  "marked as weaker picks.")

MAX_ALTERNATES = 10
REGENERATE_MARGIN_S = 120.0
SAME_MOMENT_OVERLAP = 0.9


@dataclass
class Clip:
    start: float
    end: float
    text: str
    score: float  # virality score, 0-10
    tag: str
    hook_title: str | None = None
    emphasis: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    standalone: float = 0.0
    hook: float = 0.0
    payoff: float = 0.0
    energy: float = 0.5
    duration_fit: float = 0.0
    reason: str = ""


@dataclass
class SelectionOptions:
    """Per-job settings for selection. content_type "auto" is resolved by
    resolve() from the video's title/channel and transcript."""
    content_type: str = "auto"
    language: str = "hinglish"
    length: scoring.LengthRule = field(default_factory=lambda: scoring.DEFAULT_LENGTH)
    # The shortlist pass: one extra call that orders the top candidates
    # side by side. Only spent when there are more candidates than clips.
    rerank: bool = field(default_factory=lambda: os.environ.get("HIGHLYTE_RERANK", "1") != "0")

    def resolve(self, segments: list[Segment] | None = None, title: str | None = None,
                channel: str | None = None) -> "SelectionOptions":
        return replace(self, content_type=content_types.detect(self.content_type, title=title, channel=channel,
                                                               segments=segments))

    @property
    def lang(self) -> langs.LangPack:
        return langs.pack_for(self.language)

    def template(self) -> str:
        ct = self.content_type if self.content_type in ranker.TYPE_GUIDANCE else "other"
        return ranker.build_prompt(ct, self.language, self.length.as_tuple(), self.lang.prompt_fillers)


@dataclass
class Selection:
    clips: list[Clip]
    note: str | None = None
    alternates: list[dict] = field(default_factory=list)
    # What selection looked at and why moments were dropped; see build_report.
    report: dict | None = None
    content_type: str | None = None


REPORT_VERSION = 1
MAX_REJECT_SAMPLES = 25


def _merged_spans(spans: list[tuple[float, float, str]]) -> list[dict]:
    out: list[dict] = []
    for start, end, reason in sorted(spans):
        if out and start <= out[-1]["end"]:
            out[-1]["end"] = max(out[-1]["end"], end)
            if reason not in out[-1]["reason"].split(", "):
                out[-1]["reason"] += f", {reason}"
        else:
            out.append({"start": round(start, 2), "end": round(end, 2), "reason": reason})
    return out


def build_report(total_s: float, skipped: list[ranker.Skipped], candidates: list[scoring.Candidate],
                 kept: list[scoring.Candidate], alternates: list[dict], rejected: list[dict],
                 gates: scoring.Gates, **extra) -> dict:
    """A small JSON summary for the job page: how much of the video was
    analysed, which windows were skipped (and why), and why picks were
    dropped. `rejected` holds {start, end, reason, text} from _candidates."""
    skipped_spans = _merged_spans([(s.start, s.end, s.reason) for s in skipped])
    skipped_s = sum(max(0.0, s["end"] - s["start"]) for s in skipped_spans)
    kept_spans = [(k.start, k.end) for k in kept]
    alt_spans = {(round(a["start"], 2), round(a["end"], 2)) for a in alternates}
    items = list(rejected)
    for c in candidates:
        if (c.start, c.end) in kept_spans or (round(c.start, 2), round(c.end, 2)) in alt_spans:
            continue
        reason = ("overlaps_better" if any(scoring.span_overlap((c.start, c.end), k) >= scoring.MAX_OVERLAP
                                           for k in kept_spans)
                  else "below_bar" if not scoring.passes_thresholds(c, gates) else "not_needed")
        items.append({"start": c.start, "end": c.end, "reason": reason, "text": _text(c)})
    counts: dict[str, int] = {}
    for it in items:
        counts[it["reason"]] = counts.get(it["reason"], 0) + 1
    samples = [{"start": round(it["start"], 2), "end": round(it["end"], 2), "reason": it["reason"],
                "text": " ".join(it.get("text", "").split()[:18])} for it in items[:MAX_REJECT_SAMPLES]]
    return {
        "version": REPORT_VERSION,
        "totalS": round(total_s, 2),
        "analysedS": round(max(0.0, total_s - skipped_s), 2),
        "skipped": skipped_spans,
        "candidates": len(candidates),
        "picked": len(kept),
        "weakAlternates": sum("weak_pick" in a.get("flags", []) for a in alternates),
        "rejects": {"counts": counts, "samples": samples},
        **extra,
    }


def skipped_note(skipped: list[ranker.Skipped]) -> str | None:
    if not skipped:
        return None
    spans = sorted((s.start, s.end) for s in skipped)
    merged = [list(spans[0])]
    for start, end in spans[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    ranges = ", ".join(f"{duration_label(a)}–{duration_label(b)}" for a, b in merged)
    reasons = ", ".join(sorted({s.reason for s in skipped}))
    return f"Skipped {ranges} ({reasons}). Some moments may be missing."


def _candidates(words, units, picks, loudness, rejects: list[str] | None = None,
                details: list[dict] | None = None, options: SelectionOptions | None = None,
                sig: signals.AudioSignals | None = None) -> list[scoring.Candidate]:
    """Scored candidates for the picks that survive cutting and the hard
    rejects. When `rejects` is given, the reason for each dropped pick is
    appended to it; `details` gets {start, end, reason, text} for each."""
    out: list[scoring.Candidate] = []
    opts = options or SelectionOptions()
    rule = opts.length

    def drop(first: int, last: int, reason: str) -> None:
        if rejects is not None:
            rejects.append(reason)
        if details is not None:
            details.append({"start": words[first].start, "end": words[last].end, "reason": reason.removeprefix("snap: "),
                            "text": " ".join(w.t for w in words[first:last + 1][:18])})

    for p in picks:
        first = units[p.first_unit].utterances[0].first
        last = units[p.last_unit].utterances[-1].last
        try:
            cut = snap.snap(words, first, last, max_s=rule.max_s, min_s=rule.min_s,
                            hook_first=p.hook_first, lang=opts.lang)
        except snap.Reject as e:
            drop(first, last, f"snap: {e}")
            continue
        c = scoring.Candidate(
            start=cut.start, end=cut.end, words=words[cut.first:cut.last + 1],
            standalone=p.standalone, hook=p.hook, payoff=p.payoff, reason=p.reason,
            # The model scored the longer span; a shortened one may have lost
            # its payoff, so the card says to check the ending.
            # A start moved past setup lines is flagged so the card can say so.
            flags=(["shortened"] if cut.shortened else []) + (["trimmed_setup"] if cut.trimmed_setup else []),
            window=p.window, audio=signals.boost(sig, cut.start, cut.end),
        )
        reason = scoring.structural_reject(c, rule)
        if reason:
            drop(cut.first, cut.last, reason)
            continue
        out.append(scoring.score(c, loudness, rule))
    return scoring.normalise_windows(out, loudness, rule)


def _text(c: scoring.Candidate) -> str:
    return " ".join(w.t for w in c.words)


def _to_clip(c: scoring.Candidate, meta: titles.Titles, gates: scoring.Gates = scoring.FIXED_GATES) -> Clip:
    flags = [*scoring.qa_flags(c), *c.flags]
    if not scoring.passes_thresholds(c, gates) and "weak_pick" not in flags:
        flags.append("weak_pick")
    return Clip(
        start=c.start, end=c.end, text=_text(c), score=round(c.total * 10, 1), tag=meta.tag,
        hook_title=meta.hook_title, emphasis=meta.emphasis, flags=flags,
        standalone=c.standalone, hook=c.hook, payoff=c.payoff,
        energy=c.energy, duration_fit=c.duration_fit, reason=c.reason,
    )


def _alternates(candidates: list[scoring.Candidate], kept: list[scoring.Candidate],
                gates: scoring.Gates = scoring.FIXED_GATES) -> list[dict]:
    out: list[dict] = []
    chosen: list[tuple[float, float]] = [(k.start, k.end) for k in kept]
    # Moments that clear the bar first, then weaker ones (flagged weak_pick).
    ordered = sorted(candidates, key=lambda c: (scoring.passes_thresholds(c, gates), c.total), reverse=True)
    for i, c in enumerate(ordered):
        if len(out) >= MAX_ALTERNATES:
            break
        span = (c.start, c.end)
        if any(scoring.span_overlap(span, s) >= scoring.MAX_OVERLAP for s in chosen):
            continue
        chosen.append(span)
        clip = _to_clip(c, titles.fallback(_text(c), i), gates)
        out.append({
            "start": clip.start, "end": clip.end, "text": clip.text, "score": clip.score,
            "tag": clip.tag, "flags": clip.flags, "reason": clip.reason, "emphasis": clip.emphasis,
        })
    return out


def alternate_to_clip(d: dict) -> Clip:
    return Clip(
        start=float(d["start"]), end=float(d["end"]), text=d.get("text", ""), score=float(d.get("score", 0.0)),
        tag=d.get("tag") or titles.TAGS[0], emphasis=list(d.get("emphasis") or []),
        flags=list(d.get("flags") or []), reason=d.get("reason", ""),
    )


def with_titles(clip: Clip, *, chat=None) -> Clip:
    """`clip` with a hook title, emphasis and tag from one titles call, or
    unchanged when there is no key or the call fails."""
    if chat is None:
        chat = groq_llm.build_chat()
    if chat is None:
        return clip
    meta, ok = titles.write_titles(chat, [clip.text])
    if not ok or not meta:
        return clip
    m = meta[0]
    return replace(clip, hook_title=m.hook_title, emphasis=m.emphasis or clip.emphasis, tag=m.tag)


def rank_and_pack(
    segments: list[Segment], loudness: list[float], chat, *, template: str | None = None,
    rejects: list[str] | None = None, clock: bool = True, rerank: bool | None = False,
    details: list[dict] | None = None, options: SelectionOptions | None = None,
    store: dict | None = None, pause_on_daily: bool = False, stats: dict | None = None,
) -> tuple[ranker.RankResult, list[scoring.Candidate], list[scoring.Candidate]] | None:
    """Everything in select() before the titles call: rank the transcript,
    turn picks into scored candidates and pack the keepers. None when the
    transcript has no utterances; `rejects` collects why picks were
    dropped (see _candidates). `template` defaults to the prompt built from
    `options`. `rerank` True always runs the shortlist pass, None runs it
    only when there are more candidates than clips (what select() does), and
    False never does. `store` and `pause_on_daily` go to ranker.rank. The
    comparison script (backend/eval) calls this directly to try other
    prompts without spending a titles call."""
    opts = options or SelectionOptions()
    utterances = build_utterances(segments)
    if not utterances:
        return None
    units = build_thought_units(utterances, opts.lang)
    words = flat_words(utterances)
    sig = signals.analyse(loudness, words, utterances)
    ranked = ranker.rank(chat, units, template=template or opts.template(), clock=clock, store=store,
                         pause_on_daily=pause_on_daily, tagger=lambda u: signals.tags(sig, u))
    candidates = _candidates(words, units, ranked.picks, loudness, rejects, details, opts, sig)
    video_s = utterances[-1].end
    cap = scoring.max_clips(video_s)
    gates = scoring.gates(candidates)
    if rerank or (rerank is None and len(candidates) > cap):
        ordered = _reranked(chat, candidates, opts)
        if stats is not None:
            stats["reranked"] = ordered is not None
        if ordered is not None:
            return ranked, candidates, scoring.pack(ordered, cap, presorted=True, gates=gates)
    return ranked, candidates, scoring.pack(candidates, cap, gates=gates)


def compact_text(c: scoring.Candidate) -> str:
    """What the shortlist pass sees of a candidate: its opening and its
    ending, which is what decides a clip, and its length. About a third of
    the tokens of the full text."""
    words = [w.t for w in c.words]
    head, tail = shortlist.HEAD_WORDS, shortlist.TAIL_WORDS
    body = " ".join(words) if len(words) <= head + tail + 4 else (
        " ".join(words[:head]) + " … " + " ".join(words[-tail:]))
    return f"({c.duration:.0f}s) {body}"


def _reranked(chat, candidates: list[scoring.Candidate],
              options: SelectionOptions | None = None) -> list[scoring.Candidate] | None:
    """All candidates, the top SHORTLIST_SIZE by score reordered by the
    shortlist pass and the rest after them by score; None if that pass fails."""
    opts = options or SelectionOptions()
    by_total = sorted(candidates, key=lambda c: c.total, reverse=True)
    top, rest = by_total[:shortlist.SHORTLIST_SIZE], by_total[shortlist.SHORTLIST_SIZE:]
    order = shortlist.rerank(chat, [compact_text(c) for c in top], content_type=opts.content_type,
                             language=opts.language)
    if order is None:
        return None
    return [top[i] for i in order] + rest


def select(segments: list[Segment], loudness: list[float], *, chat=None,
           options: SelectionOptions | None = None, store: dict | None = None,
           pause_on_daily: bool = False) -> Selection:
    """Pick a job's clips. `options` should already be resolved (see
    SelectionOptions.resolve). With `store`, each ranker window's answer is
    kept there, so a retry after a pause (SelectionPaused, raised when
    `pause_on_daily` and Groq's daily limit runs out mid-video) only spends
    on the windows still missing."""
    if chat is None:
        chat = groq_llm.build_chat()
    if chat is None:
        raise SelectionFailed("Clip selection needs a Groq key. Add yours under Settings.")
    opts = options or SelectionOptions()

    details: list[dict] = []
    stats: dict = {}
    ranked_pack = rank_and_pack(segments, loudness, chat, details=details, options=opts, rerank=None if opts.rerank else False,
                                store=store, pause_on_daily=pause_on_daily, stats=stats)
    if ranked_pack is None:
        return Selection([], content_type=opts.content_type)
    ranked, candidates, kept = ranked_pack
    # The same per-video bar packing used, so "weaker pick" means the same.
    gates = scoring.gates(candidates)
    all_weak = not kept and bool(candidates)
    if all_weak:
        # Nothing cleared the bar: show the best near misses, clearly marked,
        # rather than an empty job the user can't swap anything into.
        kept = scoring.pack(candidates, scoring.MIN_CLIPS, gates=gates, fill_to=scoring.MIN_CLIPS)
    texts = [_text(c) for c in kept]
    meta, titles_ok = titles.write_titles(chat, texts)
    clips = [_to_clip(c, m, gates) for c, m in zip(kept, meta)]

    alternates = _alternates(candidates, kept, gates)
    notes = [skipped_note(ranked.skipped)]
    if not kept:
        notes.append(ZERO_CLIPS_NOTE)
    elif not titles_ok:
        notes.append(TITLES_FAILED_NOTE)
    weak = sum("weak_pick" in a["flags"] for a in alternates)
    if all_weak and kept:
        notes.append(ALL_WEAK_NOTE)
    elif len(kept) < scoring.MIN_CLIPS and weak:
        notes.append(_weak_note(len(kept), weak))
    total_s = max((w.end for seg in segments for w in seg.words[-1:]), default=0.0)
    report = build_report(total_s, ranked.skipped, candidates, kept, alternates, details, gates,
                          contentType=opts.content_type, language=opts.language,
                          length=list(opts.length.as_tuple()), windows=ranked.windows,
                          cachedWindows=ranked.cached, calls=ranked.calls, retriedWindows=ranked.retried,
                          reranked=stats.get("reranked", False), promptVersion=ranker.PROMPT_VERSION)
    return Selection(clips, " ".join(n for n in notes if n) or None, alternates=alternates, report=report,
                     content_type=opts.content_type)


def _weak_note(n: int, w: int) -> str:
    return WEAK_ONLY_NOTE.format(n=n, s="" if n == 1 else "s", w=w, ws="" if w == 1 else "s",
                                 are="is" if w == 1 else "are")


def regenerate(
    segments: list[Segment], loudness: list[float], current: tuple[float, float],
    avoid: list[tuple[float, float]], *, chat=None, options: SelectionOptions | None = None,
) -> Clip | None:
    """A fresh take on one clip: re-rank the transcript around it and pick
    the best candidate that is not the same moment and does not collide
    with the job's other clips."""
    if chat is None:
        chat = groq_llm.build_chat()
    if chat is None:
        raise SelectionFailed("Regenerate needs a Groq key. Add yours under Settings.")
    opts = options or SelectionOptions()
    utterances = build_utterances(segments)
    if not utterances:
        return None
    units = [u for u in build_thought_units(utterances, opts.lang)
             if u.end >= current[0] - REGENERATE_MARGIN_S and u.start <= current[1] + REGENERATE_MARGIN_S]
    if not units:
        return None
    # Tell the model which moment is already used; without it, the same
    # prompt on the same text tends to return the same pick.
    template = opts.template().replace(
        "\nReply with ONLY a JSON array",
        f"\nThe range starting at {ranker._clock(current[0])} is already a clip; pick other moments.\n\n"
        "Reply with ONLY a JSON array", 1)
    words = flat_words(utterances)
    sig = signals.analyse(loudness, words, utterances)
    ranked = ranker.rank(chat, units, template=template, tagger=lambda u: signals.tags(sig, u))
    fresh = [
        c for c in _candidates(words, units, ranked.picks, loudness, options=opts, sig=sig)
        if scoring.span_overlap((c.start, c.end), current) < SAME_MOMENT_OVERLAP
        and all(scoring.span_overlap((c.start, c.end), a) < scoring.MAX_OVERLAP for a in avoid)
    ]
    usable = [c for c in fresh if scoring.passes_thresholds(c)] or [c for c in fresh if scoring.near_miss(c)]
    if not usable:
        return None
    best = max(usable, key=lambda c: c.total)
    meta, _ = titles.write_titles(chat, [_text(best)])
    return _to_clip(best, meta[0])
