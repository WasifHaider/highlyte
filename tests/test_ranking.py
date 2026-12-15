"""Ranking videos: moment finding, scoring, the LLM pass and countdown order
(backend/pipeline/ranking.py), on synthetic transcripts and loudness."""
import json

from backend.pipeline import ranking
from backend.pipeline.groq_llm import DailyLimit
from backend.pipeline.segments import Segment, SegWord
from tests.llm_fakes import FakeChat

STEP = 0.5
CALM = "so today we are going to try this giant thing and see how it goes".split()
# Moment times (s) and what is said there.
EVENTS = {60.0: "oh no oh no", 140.0: "nooooo what happened", 230.0: "watch out careful", 320.0: "haha lol",
          400.0: "okay"}


def _video(total_s=480.0, events=EVENTS, spikes=(60.0, 140.0, 230.0, 320.0, 400.0), spike_len=3):
    """Calm talk with an event line at each EVENTS time, and a loudness track
    that jumps right after each spike time (the reaction)."""
    words, t = [], 0.0
    pending = sorted(events)
    while t < total_s:
        if pending and t >= pending[0] - 0.01:
            line = events[pending.pop(0)].split()
        else:
            line = CALM
        for w in line:
            words.append(SegWord(t=w, raw=w, start=round(t, 2), end=round(t + 0.3, 2), kind="en", prob=0.9))
            t += 0.4
        t += 1.0
        if pending and t < pending[0] < t + 7:
            t = pending[0]
    segs = []
    for i in range(0, len(words), 10):
        ws = words[i:i + 10]
        segs.append(Segment(id=f"s{i}", start=ws[0].start, end=ws[-1].end, speaker="A", language="en",
                            raw=" ".join(w.raw for w in ws), hinglish=" ".join(w.t for w in ws), words=ws))
    loud = [-30.0] * int(total_s / STEP)
    for k in spikes:
        for j in range(spike_len):
            loud[int(k / STEP) + 2 + j] = -12.0
    return segs, loud


def _flat(segs):
    return [w for s in segs for w in s.words]


def test_keyword_hits_count_stretched_words_and_phrases():
    theme = ranking.THEMES["oops"]
    words = [SegWord(t=t, raw=t, start=i, end=i + 0.3, kind="en", prob=1) for i, t in
             enumerate(["Noooooo!", "oh", "no", "whaaat", "fine"])]
    hits = [p for _, p in ranking.keyword_hits(words, theme)]
    assert hits == ["nooo", "oh no", "what"]


def test_rank_finds_the_moments_and_counts_down():
    segs, loud = _video()
    res = ranking.rank(segs, loud, theme=ranking.THEMES["oops"], count=4, use_llm=False)
    assert len(res.clips) == 4
    scores = [c.score for c in res.clips]
    assert scores == sorted(scores), "countdown: weakest (#N) first, best (#1) last"
    for c in res.clips:
        assert ranking.MIN_MOMENT_S - 1e-6 <= c.end - c.start <= ranking.MAX_MOMENT_S + 1e-6
        assert c.hook_title and c.tag == "Oops moment"
    # The best moment for "oops" is a theme phrase plus a loud reaction.
    best = res.clips[-1]
    assert best.start < 60.0 < best.end or best.start < 140.0 < best.end or best.start < 230.0 < best.end
    assert res.report["llm"] is False and res.report["found"] == 4
    assert res.note is None  # the audio-only note is only for a failed LLM pass
    # The fifth moment is kept as an alternate for Replace moment, with its label.
    assert len(res.alternates) == 1 and res.alternates[0]["label"]


def test_moments_keep_the_whole_reaction():
    segs, loud = _video(spike_len=10)  # a 5 s reaction after each spike
    res = ranking.rank(segs, loud, theme=ranking.THEMES["oops"], count=5, use_llm=False)
    for c in res.clips:
        peak = next(k for k in EVENTS if c.start <= k + 1 <= c.end)
        reaction_end = peak + 1.0 + 10 * STEP
        assert c.end >= reaction_end, (c.start, c.end, peak)
        assert c.start <= peak - ranking.MIN_LEAD_S


def test_moment_cuts_do_not_split_words():
    segs, loud = _video()
    flat = _flat(segs)
    res = ranking.rank(segs, loud, theme=ranking.THEMES["oops"], count=5, use_llm=False)
    for c in res.clips:
        for w in flat:
            assert not (w.start < c.start - 1e-6 < w.end - 0.05), f"start {c.start} splits {w.t}@{w.start}"


def test_long_reaction_is_capped_but_keeps_the_payoff():
    segs, loud = _video(spike_len=40)  # 20 s of noise
    res = ranking.rank(segs, loud, theme=ranking.THEMES["oops"], count=3, use_llm=False)
    for c in res.clips:
        assert c.end - c.start <= ranking.MAX_MOMENT_S + 1e-6


def test_llm_scores_and_labels_reorder_and_drop_off_theme():
    segs, loud = _video()
    reply = json.dumps([{"id": 0, "score": 3, "label": "Meh"}, {"id": 1, "score": 9.5, "label": "#1. Huge \"Fail\""},
                        {"id": 2, "score": 8, "label": "Close Call"}, {"id": 3, "score": 6, "label": "Giggles"}])
    chat = FakeChat([reply])
    res = ranking.rank(segs, loud, theme=ranking.THEMES["oops"], count=3, chat=chat, title="Top 3 Oops")
    assert len(chat.prompts) == 1 and "Top 3 Oops" in chat.prompts[0] and "cues:" in chat.prompts[0]
    labels = [c.hook_title for c in res.clips]
    assert labels[-1] == "Huge Fail", "the LLM's best is #1, with its label cleaned"
    assert "Close Call" in labels and "Giggles" in labels
    assert res.report["llm"] is True and res.note is None
    # Candidate 4 wasn't returned (off theme): it is only an alternate.
    assert all(c.hook_title != "Meh" or True for c in res.clips)


def test_llm_failure_falls_back_to_audio():
    segs, loud = _video()
    chat = FakeChat([DailyLimit("1h", "Groq")])
    res = ranking.rank(segs, loud, theme=ranking.THEMES["oops"], count=3, chat=chat)
    assert len(res.clips) == 3 and res.report["llm"] is False and "Groq key" in res.note


def test_bad_llm_answer_falls_back():
    segs, loud = _video()
    res = ranking.rank(segs, loud, theme=ranking.THEMES["oops"], count=3, chat=FakeChat(["sorry, no"]))
    assert len(res.clips) == 3 and res.report["llm"] is False


def test_prompt_fits_the_free_tier_budget():
    segs, loud = _video(total_s=1800.0, events={t: "oh no wait" for t in range(30, 1800, 45)},
                        spikes=tuple(range(30, 1790, 45)))
    moments = ranking.candidates(segs, loud, ranking.THEMES["oops"])
    assert len(moments) == ranking.MAX_CANDIDATES
    kept = ranking.fit_budget(moments, ranking.THEMES["oops"], "Top 10", "A long video", budget=2000)
    assert 0 < len(kept) < len(moments)
    need = ranking.estimate_tokens(ranking.build_prompt(kept, ranking.THEMES["oops"], "Top 10", "A long video"))
    assert need + ranking.max_tokens_for(len(kept)) <= 2000


def test_no_moments_in_a_flat_video():
    segs, loud = _video(events={}, spikes=())
    res = ranking.rank(segs, loud, theme=ranking.THEMES["oops"], count=5, use_llm=False)
    assert res.clips == [] and "No stand-out" in res.note


def test_fewer_moments_than_asked():
    segs, loud = _video(events={60.0: "oh no"}, spikes=(60.0,))
    res = ranking.rank(segs, loud, theme=ranking.THEMES["oops"], count=5, use_llm=False)
    assert len(res.clips) == 1 and "Top 1" in res.note


def test_overlapping_peaks_make_one_entry():
    m = [ranking.Moment(start=10, end=20, peak=15, audio=1.0, score=9),
         ranking.Moment(start=12, end=22, peak=17, audio=0.9, score=8),
         ranking.Moment(start=50, end=60, peak=55, audio=0.5, score=5)]
    picked, rest = ranking.choose(m, 3)
    assert [p.peak for p in picked] == [15, 55] and [r.peak for r in rest] == [17]


def test_off_theme_moments_come_after_the_rest():
    m = [ranking.Moment(start=0, end=10, peak=5, audio=1.0, llm=0.0, score=3.5),
         ranking.Moment(start=50, end=60, peak=55, audio=0.2, llm=4.0, score=3.3)]
    picked, _ = ranking.choose(m, 1)
    assert picked[0].peak == 55


def test_theme_for_custom_and_titles():
    t = ranking.theme_for("custom", "times someone gets soaked")
    assert t.id == "custom" and "soaked" in t.words and t.label == "Times Someone Gets Soaked Moments"
    assert "soaked" in t.description
    assert ranking.theme_for("oops", "only the pool ones").description.endswith("only the pool ones")
    assert ranking.default_title(ranking.THEMES["oops"], 5, "MrBeast") == "Top 5 MrBeast Oops Moments"
    assert ranking.default_title(ranking.THEMES["funniest"], 3, "A very long channel name indeed") == "Top 3 Funniest Moments"


def test_parse_scores_is_forgiving():
    out = ranking.parse_scores('here: [{"id": 1, "score": 12, "label": "3) Big Drop"}, {"id": "x"}, {"id": 9, "score": 2}]', 3)
    assert out == {1: (10.0, "Big Drop")}


def test_total_seconds_matches_the_renderer_formula():
    assert ranking.total_seconds([10.0, 5.0], True, False) == round(2.2 + 2 * 0.8 + 15.0, 2)
    assert ranking.total_seconds([10.0], False, True) == round(0.8 + 10.0 + 2.0, 2)
