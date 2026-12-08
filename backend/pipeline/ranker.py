"""The LLM ranker (spec section 2). It shows the transcript to the model
in windows of thought units and gets back picks by utterance id. The
model never sees or returns timestamps; snap.py places every cut."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from .groq_llm import CHARS_PER_TOKEN, BadAnswer, DailyLimit, SelectionFailed, is_auth_failure, is_rate_limit
from .utterances import ThoughtUnit

WINDOW_TOKENS = 4500
OVERLAP_S = 60.0
PICKS_PER_WINDOW = 6
MAX_TOKENS = 1500
# A window that failed for a reason other than the daily limit (rate limit
# after GroqChat's own retries, a 5xx, a bad answer) gets one more try at
# the end, after this pause, instead of being skipped straight away.
RETRY_PASS_WAIT_S = float(os.environ.get("HIGHLYTE_RANKER_RETRY_WAIT_S", "30") or 30)
STORE_VERSION = 1

_JSON_ARRAY_RE = re.compile(r"\[.*\]", re.DOTALL)

# The live ranker prompt (was the eval-only "v2" prompt; see
# backend/eval/prompts.py). The model sees each utterance's start time, so it
# can judge a range's length, and answers with ids only: snap.py still places
# every cut. Written for any spoken source (podcasts, streams, talks), not
# just Hinglish podcasts; the language line says how the text is written.
PROMPT_VERSION = "v4"

_PROMPT_HEAD = """You pick short-form clips (TikTok, Reels, Shorts) from a video transcript. Each line is one utterance: "<id> [m:ss]: <text>", where m:ss is when it starts. Some lines carry audio cues after the time: loud (a sudden shout or spike), fast (rapid talking), laugh (laughter during or right after it), crowd (cheering or crowd noise). A blank line separates complete thoughts. {language_line}

{{transcript}}

Pick up to {{n}} clips that a stranger scrolling past would stop for, watch to the end, and understand with no other context. Each clip is a range of utterances from "s" to "e" (ids from above).
"""

_PROMPT_BODY = """
A strong clip opens with one of these in its first sentence:
- a bold or surprising claim ("Most people think X. That's wrong.")
- a specific number, result or stake ("He lost 40 lakh in one night.")
- a question the clip itself answers
- the start of a short story with tension
- a strong opinion, emotion, reaction or confession
and ends on a payoff: the answer, the twist, the lesson, the reaction, or a line that lands.
{guidance}
Never pick:
- sponsor reads, ads, product or course plugs, "link in description", "subscribe", "follow", giveaways;
- intros, outros, greetings, "welcome back", housekeeping, setup with no payoff;
- anything that leans on earlier context ("as I said", "that thing", "he" with no name given in the clip), or an answer whose question is not in the clip;
- a range that starts on a filler word ({filler}) or ends mid-sentence.

Length: from the start of "s" to the end of "e" should be {low}-{high} seconds, never under {min_s} or over {max_s}. Use the m:ss times to check.

For each clip, first write "reason" (at most 12 words: what the hook is and how it pays off), then score from 0 to 1:
- "standalone": makes complete sense to a stranger
- "hook": how hard the first 3 seconds grab a scrolling viewer
- "payoff": how satisfying the ending is
Scale: 0.9 = you would post it today, 0.7 = good, 0.5 = okay, 0.3 = weak. Most picks should score below 0.8; reserve 0.9 for the best moment in this part. Set "starts_mid" or "ends_mid" to true if it starts or ends in the middle of a thought. If the strongest opening line comes after "s" (the first lines are only setup), give its id as "h"; otherwise leave "h" out.

Reply with ONLY a JSON array, no prose:
[{{{{"s":"u12","e":"u19","reason":"surprising cost figure, ends with why it matters","standalone":0.8,"hook":0.7,"payoff":0.6,"starts_mid":false,"ends_mid":false}}}}]
If nothing here is worth clipping, reply [].
"""

LANGUAGE_LINES = {
    "hinglish": "The text mixes English with Roman-script Hindi/Urdu.",
    "english": "The text is English.",
}

# Extra guidance per kind of source (Phase 1 content types). "auto" is
# resolved to one of the others before the prompt is built
# (content_type.detect); it falls back to "other".
TYPE_GUIDANCE: dict[str, str] = {
    "podcast": (
        "This is a podcast or interview. Strong clips: a guest's surprising claim, a personal story with a "
        "turn, a hot take, one clear piece of advice, a funny back-and-forth. A host's question may open the "
        "clip when its answer is in the clip. Skip small talk about the show itself."
    ),
    "stream": (
        "This is a live stream or gaming video, so the transcript is messy: short shouted lines, reactions to "
        "what is on screen, reading chat. Strong clips: a big reaction (a win, a fail, rage, shock), funny "
        "banter, a story told to chat, a hot take. A loud reaction counts as a payoff even in few words. Skip "
        "stretches that only narrate gameplay and lines that only make sense while watching the screen."
    ),
    "talk": (
        "This is a talk, lecture, sermon or explainer with one main speaker. Strong clips: one idea explained "
        "start to finish, a striking number or example, a quotable line, a short story that makes the point. "
        "Skip agenda, slide-reading and 'in this video'."
    ),
    "other": "",
}
TYPE_GUIDANCE["auto"] = TYPE_GUIDANCE["other"]
CONTENT_TYPES = ("auto", "podcast", "stream", "talk", "other")

DEFAULT_LENGTH = (15.0, 60.0, 20.0, 45.0)  # hard min, hard max, target low, target high


def build_prompt(content_type: str = "auto", language: str = "hinglish",
                 length: tuple[float, float, float, float] = DEFAULT_LENGTH,
                 filler: str = "uh, um, so, like") -> str:
    """The ranker template for one job: {transcript} and {n} slots left
    open, everything else filled in."""
    min_s, max_s, low, high = length
    guidance = TYPE_GUIDANCE.get(content_type) or TYPE_GUIDANCE["auto"]
    head = _PROMPT_HEAD.format(language_line=LANGUAGE_LINES.get(language, LANGUAGE_LINES["english"]))
    body = _PROMPT_BODY.format(
        guidance=("\n" + guidance + "\n") if guidance else "",
        filler=filler, low=f"{low:g}", high=f"{high:g}", min_s=f"{min_s:g}", max_s=f"{max_s:g}",
    )
    return head + body


PROMPT = build_prompt()


@dataclass
class Pick:
    first_unit: int
    last_unit: int
    standalone: float
    hook: float
    payoff: float
    reason: str = ""
    # Word index (flat_words) of the line the model says is the real
    # opening ("h"), when the first lines are only setup.
    hook_first: int | None = None
    window: int = -1


@dataclass
class Skipped:
    start: float
    end: float
    reason: str  # "rate limit" | "daily limit" | "error"


@dataclass
class RankResult:
    picks: list[Pick]
    skipped: list[Skipped] = field(default_factory=list)
    windows: int = 0
    cached: int = 0     # windows answered from the store, no call spent
    calls: int = 0      # windows that cost a call this run
    retried: int = 0    # windows that failed once and were tried again


class SelectionPaused(SelectionFailed):
    """Groq's daily limit hit with windows still to analyse. The answers so
    far are in the store, so a retry spends only on the rest."""

    def __init__(self, message: str, done: int, total: int, resume_at: float, wait: str | None) -> None:
        super().__init__(message)
        self.done, self.total, self.resume_at, self.wait = done, total, resume_at, wait


def new_store() -> dict:
    return {"version": STORE_VERSION, "windows": {}}


def _usable_store(store: dict | None) -> dict | None:
    if store is None:
        return None
    if store.get("version") != STORE_VERSION or not isinstance(store.get("windows"), dict):
        store.clear()
        store.update(new_store())
    return store


def window_key(prompt: str) -> str:
    """Cache key for one window's answer: the prompt version plus the exact
    prompt (which holds the window's text and the job's guidance)."""
    return hashlib.sha1(f"{PROMPT_VERSION}\n{prompt}".encode()).hexdigest()[:24]


def _unit_chars(unit: ThoughtUnit) -> int:
    return sum(len(u.id) + 2 + len(u.text) + 1 for u in unit.utterances) + 1


def windows(units: list[ThoughtUnit]) -> list[list[int]]:
    """Unit indices per LLM call, broken only between units. Each window
    repeats the previous window's last OVERLAP_S seconds of units, so a
    clip straddling a boundary fits whole in one window."""
    budget = WINDOW_TOKENS * CHARS_PER_TOKEN
    out: list[list[int]] = []
    cur: list[int] = []
    chars = 0
    for i, unit in enumerate(units):
        size = _unit_chars(unit)
        if cur and chars + size > budget:
            out.append(cur)
            tail_from = units[cur[-1]].end - OVERLAP_S
            carry = [j for j in cur if units[j].start >= tail_from]
            if len(carry) == len(cur):
                carry = carry[1:]
            cur, chars = carry, sum(_unit_chars(units[j]) for j in carry)
        cur.append(i)
        chars += size
    if cur:
        out.append(cur)
    return out


def _clock(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


def format_window(units: list[ThoughtUnit], idxs: list[int], clock: bool = False, tagger=None) -> str:
    """One line per utterance, a blank line between thought units. With
    `clock`, each line also shows when the utterance starts (m:ss), so the
    model can judge a range's length; it still answers with ids only.
    `tagger(utterance)` adds audio cues (signals.tags) inside the brackets:
    "u12 [3:04 loud,laugh]: ..."."""
    def line(u) -> str:
        cues = ",".join(tagger(u)) if tagger else ""
        head = " ".join(x for x in ((_clock(u.start) if clock else ""), cues) if x)
        return f"{u.id} [{head}]: {u.text}" if head else f"{u.id}: {u.text}"
    return "\n\n".join("\n".join(line(u) for u in units[i].utterances) for i in idxs)


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def parse_picks(content: str, units: list[ThoughtUnit], idxs: list[int]) -> list[Pick]:
    match = _JSON_ARRAY_RE.search(content or "")
    if not match:
        raise BadAnswer("answer had no JSON array")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as e:
        raise BadAnswer(f"unreadable JSON: {e}") from e
    if not isinstance(data, list):
        raise BadAnswer("answer was not a list")

    unit_of = {u.id: i for i in idxs for u in units[i].utterances}
    utt_of = {u.id: u for i in idxs for u in units[i].utterances}
    picks: list[Pick] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        s, e = item.get("s"), item.get("e")
        if not isinstance(s, str) or not isinstance(e, str) or s not in unit_of or e not in unit_of:
            continue
        try:
            standalone, hook, payoff = (_clamp01(float(item[k])) for k in ("standalone", "hook", "payoff"))
        except (KeyError, TypeError, ValueError):
            continue
        first, last = sorted((unit_of[s], unit_of[e]))
        h = item.get("h")
        hook_first = None
        if isinstance(h, str) and h in utt_of and first <= unit_of[h] <= last and h != s:
            hook_first = utt_of[h].first
        # The model says the range starts or ends mid-thought: take in the
        # thought before or after it (snap shortens it if that runs too long),
        # or drop it when there is none.
        if item.get("starts_mid") is True:
            first -= 1
        if item.get("ends_mid") is True:
            last += 1
        if first < 0 or last >= len(units):
            continue
        picks.append(Pick(first, last, standalone, hook, payoff, reason=str(item.get("reason", ""))[:120],
                          hook_first=hook_first))
    return picks


def window_prompt(units: list[ThoughtUnit], idxs: list[int], template: str = PROMPT, clock: bool = True,
                  tagger=None) -> str:
    return template.format(transcript=format_window(units, idxs, clock, tagger), n=PICKS_PER_WINDOW)


def _rank_window(chat, units: list[ThoughtUnit], idxs: list[int], template: str = PROMPT,
                 clock: bool = True, store: dict | None = None, tagger=None) -> tuple[list[Pick], bool]:
    """Picks for one window and whether they came from the store. A usable
    answer is saved to `store` (just its JSON array) before it is parsed."""
    prompt = window_prompt(units, idxs, template, clock, tagger)
    key = window_key(prompt)
    if store is not None and key in store["windows"]:
        try:
            return parse_picks(store["windows"][key], units, idxs), True
        except BadAnswer:
            del store["windows"][key]
    last_error: BadAnswer | None = None
    for _ in range(2):  # one retry for a cut-off or unreadable answer
        result = chat.complete(prompt, max_tokens=MAX_TOKENS)
        try:
            if result.finish_reason == "length":
                raise BadAnswer("cut off at the token limit")
            picks = parse_picks(result.content, units, idxs)
            if store is not None:
                store["windows"][key] = _JSON_ARRAY_RE.search(result.content).group(0)
            return picks, False
        except BadAnswer as e:
            last_error = e
    assert last_error is not None
    raise last_error


def rank(chat, units: list[ThoughtUnit], *, template: str = PROMPT, clock: bool = True,
         store: dict | None = None, pause_on_daily: bool = False,
         retry_wait_s: float | None = None, sleep: Callable[[float], None] = time.sleep,
         tagger=None) -> RankResult:
    """`template` is the prompt with {transcript} and {n} slots and `clock`
    adds start times to the transcript lines.

    `store` (see new_store) keeps each window's answer, keyed by prompt
    version and window text, so a re-run (Retry selection, the comparison
    script) only pays for windows it hasn't seen. A window that fails for a
    reason other than the daily limit is tried once more at the end, after
    `retry_wait_s`. When the daily limit hits with windows left,
    `pause_on_daily` raises SelectionPaused (the job can resume later)
    instead of skipping the rest."""
    store = _usable_store(store)
    wait_s = RETRY_PASS_WAIT_S if retry_wait_s is None else retry_wait_s
    wins = windows(units)
    picks: list[Pick] = []
    failed: list[tuple[int, Exception]] = []
    skipped: list[Skipped] = []
    daily_wait: str | None = None
    daily = False
    last_error: Exception | None = None
    cached = calls = retried = 0

    def span(n: int) -> tuple[float, float]:
        return units[wins[n][0]].start, units[wins[n][-1]].end

    def run(n: int) -> None:
        nonlocal cached, calls
        got, hit = _rank_window(chat, units, wins[n], template, clock, store, tagger)
        for p in got:
            p.window = n
        picks.extend(got)
        cached, calls = cached + hit, calls + (not hit)

    def on_daily(n: int, e: DailyLimit, remaining: list[int]) -> None:
        nonlocal daily, daily_wait
        daily, daily_wait = True, e.wait
        done = len(wins) - len(remaining)
        if pause_on_daily and remaining:
            at = span(remaining[0])[0]
            raise SelectionPaused(
                f"Clip selection paused at {_clock(at)}: Groq's free daily limit ran out after "
                f"{done} of {len(wins)} parts."
                + (f" Retry in {e.wait}" if e.wait else " Retry later")
                + "; it picks up where it stopped without re-spending on the parts already done.",
                done, len(wins), at, e.wait,
            )
        skipped.extend(Skipped(*span(w), "daily limit") for w in remaining)

    for n in range(len(wins)):
        try:
            run(n)
        except DailyLimit as e:
            # Spend nothing more today on this job.
            on_daily(n, e, [n, *range(n + 1, len(wins))])
            failed = []
            break
        except Exception as e:  # noqa: BLE001
            start, end = span(n)
            print(f"[ranker] window {start:.0f}-{end:.0f}s failed, will retry: {e}")
            last_error = e
            failed.append((n, e))

    if failed and not daily and not all(is_auth_failure(e) for _, e in failed):
        if wait_s > 0:
            sleep(wait_s)
        for k, (n, first_error) in enumerate(failed):
            if is_auth_failure(first_error):
                skipped.append(Skipped(*span(n), "error"))
                continue
            retried += 1
            try:
                run(n)
            except DailyLimit as e:
                on_daily(n, e, [m for m, _ in failed[k:]])
                break
            except Exception as e:  # noqa: BLE001
                print(f"[ranker] window {span(n)[0]:.0f}-{span(n)[1]:.0f}s skipped: {e}")
                last_error = e
                skipped.append(Skipped(*span(n), "rate limit" if is_rate_limit(e) else "error"))
    else:
        skipped.extend(Skipped(*span(n), "rate limit" if is_rate_limit(e) else "error") for n, e in failed)

    if wins and len(skipped) == len(wins):
        if daily:
            raise SelectionFailed(
                "Clip selection hit Groq's daily limit."
                + (f" Try again in {daily_wait}." if daily_wait else " Try again later.")
            )
        if last_error is not None and is_auth_failure(last_error):
            raise SelectionFailed("Clip selection couldn't reach Groq: the API key was rejected. Check your Groq key under Settings.")
        raise SelectionFailed("Clip selection failed for this video. Try again.")
    skipped.sort(key=lambda x: x.start)
    return RankResult(picks, skipped, windows=len(wins), cached=cached, calls=calls, retried=retried)
