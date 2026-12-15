"""Phase 1 selection: window store and resume, retry pass, hook line,
content types, language packs, setup trimming and the live shortlist."""
import json

import pytest

from backend.pipeline import content_type, hooks, lang, ranker, scoring, segments, selection, snap
from backend.pipeline.groq_llm import DailyLimit
from backend.pipeline.utterances import build_thought_units, build_utterances
from tests.llm_fakes import FakeChat, RateLimitError
from tests.test_ranker import pick, units_of
from tests.test_selection import transcript


def _windows(monkeypatch, n_units=10):
    monkeypatch.setattr(ranker, "WINDOW_TOKENS", 30)
    units = units_of(n_units)
    return units, len(ranker.windows(units))


def test_store_saves_answers_and_a_rerun_spends_nothing(monkeypatch):
    units, n = _windows(monkeypatch)
    store = ranker.new_store()
    first = ranker.rank(FakeChat([json.dumps([pick("u1", "u1")])] + ["[]"] * (n - 1)), units, store=store)
    assert first.calls == n and first.cached == 0 and len(store["windows"]) == n
    chat = FakeChat([])
    again = ranker.rank(chat, units, store=store)
    assert chat.prompts == [] and again.cached == n
    assert [(p.first_unit, p.last_unit) for p in again.picks] == [(p.first_unit, p.last_unit) for p in first.picks]


def test_store_key_changes_with_the_prompt(monkeypatch):
    units, n = _windows(monkeypatch, 2)
    store = ranker.new_store()
    ranker.rank(FakeChat(["[]"] * n), units, store=store)
    chat = FakeChat(["[]"] * n)
    ranker.rank(chat, units, store=store, template=ranker.build_prompt("stream"))
    assert len(chat.prompts) == n           # other guidance, other answers


def test_daily_limit_pauses_and_resume_spends_only_on_the_rest(monkeypatch):
    units, n = _windows(monkeypatch)
    store = ranker.new_store()
    chat = FakeChat([json.dumps([pick("u1", "u1")]), "[]", DailyLimit("about 3 hours")])
    with pytest.raises(ranker.SelectionPaused) as e:
        ranker.rank(chat, units, store=store, pause_on_daily=True)
    assert e.value.done == 2 and e.value.total == n and "picks up where it stopped" in str(e.value)
    assert isinstance(e.value, selection.SelectionFailed)          # the job waits for Retry selection
    resumed = FakeChat(["[]"] * (n - 2))
    result = ranker.rank(resumed, units, store=store, pause_on_daily=True)
    assert len(resumed.prompts) == n - 2 and result.cached == 2 and result.skipped == []
    assert len(result.picks) == 1


def test_a_failed_window_is_retried_once_after_a_wait(monkeypatch):
    units, n = _windows(monkeypatch, 4)
    slept = []
    chat = FakeChat([RateLimitError("429")] + ["[]"] * (n - 1) + [json.dumps([pick("u1", "u1")])])
    result = ranker.rank(chat, units, retry_wait_s=12, sleep=slept.append)
    assert slept == [12] and result.retried == 1 and result.skipped == [] and len(result.picks) == 1


def test_parse_picks_reads_the_hook_line():
    units = units_of(3)
    for i, u in enumerate(units):
        u.utterances[0].first = i * 10
    picks = ranker.parse_picks(json.dumps([{**pick("u1", "u3"), "h": "u2"}, {**pick("u1", "u1"), "h": "u9"}]),
                               units, [0, 1, 2])
    assert picks[0].hook_first == 10 and picks[1].hook_first is None


def test_build_prompt_carries_type_guidance():
    assert "live stream or gaming" in ranker.build_prompt("stream")
    assert "podcast or interview" in ranker.build_prompt("podcast")
    assert ranker.build_prompt("auto") == ranker.build_prompt("other")


@pytest.mark.parametrize("title,channel,expected", [
    ("Why I quit my job | Ep. 42 ft. Rahul", "The Barber Shop Podcast", "podcast"),
    ("VALORANT ranked clutch moments LIVE", "xyzGaming", "stream"),
    ("The power of habits | TEDx Lahore", "TEDx Talks", "talk"),
    ("My trip to Hunza", "vlogs", None),
])
def test_content_type_from_title_and_channel(title, channel, expected):
    assert content_type.from_text(title, channel) == expected


def test_content_type_respects_the_users_pick_and_falls_back_to_other():
    assert content_type.detect("talk", title="Ep 4 podcast") == "talk"
    assert content_type.detect("auto", title="Ep 4 podcast") == "podcast"
    assert content_type.detect("auto", title="random") == "other"


def test_options_resolve_auto_and_build_the_prompt():
    opts = selection.SelectionOptions(language="english").resolve([], title="Live stream: Minecraft hardcore")
    assert opts.content_type == "stream"
    assert "The text is English." in opts.template() and "live stream" in opts.template()


def _w(text, start=0.0, step=0.4):
    return [segments.SegWord(t=t, raw=t, start=start + i * step, end=start + i * step + 0.35, kind="english", prob=0.9)
            for i, t in enumerate(text.split())]


def test_language_packs_differ():
    assert "aur" in lang.HINGLISH.hanging_end_words and "aur" not in lang.ENGLISH.hanging_end_words
    assert "matlab" in lang.HINGLISH.filler_start_words and "matlab" not in lang.ENGLISH.filler_start_words
    assert lang.pack_for("english") is lang.ENGLISH and lang.pack_for(None) is lang.HINGLISH
    # An English clip ending on "aur" (a name, say) is fine with the English pack.
    words = _w("this is the story my friend told me about Aur.")
    assert snap.fix_last_line(words, 0, len(words) - 1, lang.ENGLISH) == len(words) - 1


def test_snap_starts_at_the_models_hook_line():
    setup = "so we were talking earlier about the show and stuff today. "
    hook = "Nobody tells you that I lost 40 lakh in one night. " + "then it got worse and worse for me " * 6 + "done."
    words = _w(setup + hook)
    h = len(setup.split())
    cut = snap.snap(words, 0, len(words) - 1, max_s=60, min_s=15, hook_first=h, lang=lang.ENGLISH)
    assert cut.trimmed_setup and cut.first == h and words[cut.first].t == "Nobody"


def test_snap_trims_setup_not_payoff_when_the_opening_is_weaker():
    setup = "okay so as I said he was there and that was that. "
    body = ("Nobody believed that I made 10 million dollars in a year. " + "it was wild " * 44 + "end.")
    words = _w(setup + body)                         # about 64 s: over the limit
    cut = snap.snap(words, 0, len(words) - 1, max_s=60, min_s=15, lang=lang.ENGLISH)
    assert cut.trimmed_setup and not cut.shortened and words[cut.first].t == "Nobody"
    assert words[cut.last].t == "end."               # the payoff stays


def test_opening_rules():
    assert hooks.score_opening(_w("Why do 90% of startups fail?")) > 0.5
    assert hooks.score_opening(_w("As I said, he was there.")) < 0
    assert hooks.score_opening(_w("Hello everyone welcome back to the channel.")) < 0


def test_compact_text_keeps_opening_and_ending():
    c = scoring.Candidate(0, 30, _w(" ".join(f"w{i}" for i in range(80))), 0.9, 0.9, 0.9)
    t = selection.compact_text(c)
    assert t.startswith("(30s) w0 ") and " … " in t and t.endswith("w79") and "w40" not in t


def test_select_runs_the_shortlist_only_when_there_are_more_candidates_than_clips(monkeypatch):
    monkeypatch.setattr(scoring, "MAX_CLIPS", 1)
    picks = json.dumps([pick("u1", "u1"), pick("u3", "u3")])
    chat = FakeChat([picks, '["c2","c1"]', "[]"])
    result = selection.select(transcript(), [], chat=chat)
    assert result.report["reranked"] is True
    assert "(20s)" in chat.prompts[1] and "one video" in chat.prompts[1]
    assert result.clips[0].start > 40                 # the shortlist's pick won
    off = FakeChat([picks, "[]"])
    selection.select(transcript(), [], chat=off, options=selection.SelectionOptions(rerank=False))
    assert len(off.prompts) == 2


def test_select_report_records_options_and_calls():
    chat = FakeChat([json.dumps([pick("u1", "u1")]), "[]"])
    rep = selection.select(transcript(), [], chat=chat,
                           options=selection.SelectionOptions(content_type="podcast")).report
    assert rep["contentType"] == "podcast" and rep["calls"] == 1 and rep["promptVersion"] == ranker.PROMPT_VERSION
    assert rep["length"] == [15.0, 60.0, 20.0, 45.0]
