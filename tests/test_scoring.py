import pytest

from backend.pipeline import scoring, segments


def words(start, end, prob=0.9, n=20):
    step = (end - start) / n
    return [segments.SegWord(t="baat", raw="baat", start=start + i * step, end=start + (i + 1) * step,
                             kind="hinglish", prob=prob) for i in range(n)]


def cand(start=0.0, end=20.0, standalone=0.9, hook=0.8, payoff=0.7, total=None, prob=0.9):
    c = scoring.Candidate(start=start, end=end, words=words(start, end, prob),
                          standalone=standalone, hook=hook, payoff=payoff)
    if total is not None:
        c.total = total
    return c


def test_duration_fit():
    # Defaults: never under 15 s or over 60 s, best between 20 and 45 s.
    assert scoring.duration_fit(20) == 1.0
    assert scoring.duration_fit(45) == 1.0
    assert scoring.duration_fit(17.5) == 0.5
    assert scoring.duration_fit(14) == 0.0
    assert scoring.duration_fit(52.5) == 0.5
    assert scoring.duration_fit(61) == 0.0


def test_length_rule_can_be_set_per_job_and_checks_itself():
    rule = scoring.LengthRule(10, 30, 12, 20)
    assert scoring.duration_fit(25, rule) == 0.5
    assert scoring.structural_reject(cand(0, 35), rule) == "too_long"
    with pytest.raises(ValueError):
        scoring.LengthRule(30, 20, 25, 25)


def test_length_rule_reads_the_environment(monkeypatch):
    monkeypatch.setenv("HIGHLYTE_CLIP_MIN_S", "10")
    monkeypatch.setenv("HIGHLYTE_CLIP_TARGET_HIGH_S", "30")
    assert scoring.LengthRule.from_env() == scoring.LengthRule(10, 60, 20, 30)
    monkeypatch.setenv("HIGHLYTE_CLIP_MIN_S", "90")   # nonsense: falls back
    assert scoring.LengthRule.from_env() == scoring.LengthRule()


def test_energy_compares_clip_with_episode_median():
    loud = [-20.0] * 200
    for i in range(20, 40):
        loud[i] = -14.0
    assert scoring.energy(loud, 10.0, 20.0) == 1.0
    assert scoring.energy(loud, 50.0, 60.0) == 0.5
    assert scoring.energy([], 0.0, 10.0) == 0.5
    assert scoring.energy([-100.0] * 50, 0.0, 10.0) == 0.5


def test_score_leads_with_the_hook():
    c = scoring.score(cand(standalone=0.8, hook=0.6, payoff=0.4), [])
    assert c.energy == 0.5 and c.duration_fit == 1.0
    assert c.total == pytest.approx(0.35 * 0.6 + 0.25 * 0.8 + 0.20 * 0.4 + 0.05 + 0.10)


def _opening(text):
    c = cand()
    toks = text.split()
    for w, t in zip(c.words, toks):
        w.t = t
    return c


def test_opening_rules_nudge_the_hook_once():
    strong = scoring.score(_opening("Nobody tells you he lost 40 lakh in one night."), [])
    weak = scoring.score(_opening("As I said, he was there."), [])
    assert strong.opening > 0 and strong.hook > 0.8 and strong.model_hook == 0.8
    assert weak.opening < 0 and weak.hook < 0.8
    again = scoring.score(strong, [])
    assert again.hook == strong.hook                 # not nudged twice


def test_normalise_windows_pulls_a_generous_window_toward_the_video():
    generous = [scoring.score(scoring.Candidate(**{**cand(i * 25.0, i * 25.0 + 20).__dict__,
                                                  "standalone": 0.95, "hook": 0.95, "payoff": 0.9, "window": 0}), [])
                for i in range(3)]
    strict = [scoring.score(scoring.Candidate(**{**cand(100 + i * 25.0, 120 + i * 25.0).__dict__,
                                                "standalone": 0.6, "hook": 0.55, "payoff": 0.5, "window": 1}), [])
              for i in range(3)]
    out = scoring.normalise_windows([*generous, *strict], [])
    assert out[0].hook < generous[0].hook and out[3].hook > strict[0].hook
    assert out[0].total > out[3].total                # order within the video is kept
    # One window only: nothing to compare against.
    assert scoring.normalise_windows(generous, []) == generous


def test_structural_rejects():
    assert scoring.structural_reject(cand(0, 7)) == "too_short"
    assert scoring.structural_reject(cand(0, 61)) == "too_long"
    late = cand(0, 20)
    late.words = words(1.5, 20)
    assert scoring.structural_reject(late) == "late_speech"
    assert scoring.structural_reject(cand(prob=0.4)) == "low_confidence"
    assert scoring.structural_reject(cand()) is None


def test_qa_flags_low_confidence():
    assert scoring.qa_flags(cand(prob=0.65)) == ["low_confidence"]
    mixed = cand()
    for word in mixed.words[:4]:  # 20% of words under 0.4, mean still high
        word.prob = 0.3
    mixed.words[4].prob = 1.0
    assert scoring.qa_flags(mixed) == ["low_confidence"]
    assert scoring.qa_flags(cand(prob=0.9)) == []


def test_thresholds_and_near_miss():
    assert scoring.passes_thresholds(cand(standalone=0.6, hook=0.5))
    assert not scoring.passes_thresholds(cand(standalone=0.59, hook=0.9))
    assert scoring.near_miss(cand(standalone=0.45, hook=0.3))
    assert not scoring.near_miss(cand(standalone=0.44, hook=0.9))


def test_overlap_ratio_uses_shorter_clip():
    assert scoring.overlap_ratio(cand(0, 20), cand(10, 20)) == 1.0
    assert scoring.overlap_ratio(cand(0, 20), cand(15, 35)) == 0.25
    assert scoring.overlap_ratio(cand(0, 20), cand(30, 50)) == 0.0


def test_span_overlap():
    assert scoring.span_overlap((0, 20), (10, 20)) == 1.0
    assert scoring.span_overlap((0, 20), (15, 35)) == 0.25
    assert scoring.span_overlap((0, 20), (30, 50)) == 0.0
    assert scoring.span_overlap((0, 0), (0, 10)) == 0.0


def test_pack_keeps_best_non_overlapping_up_to_eight():
    cands = [cand(i * 25.0, i * 25.0 + 20, total=0.5 + i / 100) for i in range(10)]
    kept = scoring.pack(cands)
    assert len(kept) == 8
    assert [c.start for c in kept] == sorted(c.start for c in kept)
    assert min(c.total for c in kept) == 0.52


def test_pack_drops_heavy_overlap():
    best, dup, other = cand(0, 20, total=0.9), cand(5, 25, total=0.8), cand(30, 50, total=0.7)
    extra = [cand(60 + i * 25.0, 80 + i * 25.0, total=0.6) for i in range(3)]
    kept = scoring.pack([best, dup, other, *extra])
    assert dup not in kept and best in kept and other in kept


def test_pack_fills_to_five_with_flagged_near_misses():
    strong = [cand(i * 25.0, i * 25.0 + 20, total=0.9) for i in range(3)]
    weak = [cand(100 + i * 25.0, 120 + i * 25.0, standalone=0.6, hook=0.4, total=0.5) for i in range(3)]
    junk = cand(200, 220, standalone=0.3, hook=0.2, total=0.3)
    kept = scoring.pack([*strong, *weak, junk], fill_to=scoring.MIN_CLIPS)
    assert len(kept) == 5
    assert sum("weak_pick" in c.flags for c in kept) == 2
    assert all(c.start != 200 for c in kept)


def test_pack_does_not_pad_with_weak_picks_by_default():
    strong = [cand(i * 25.0, i * 25.0 + 20, total=0.9) for i in range(3)]
    weak = [cand(100 + i * 25.0, 120 + i * 25.0, standalone=0.6, hook=0.4, total=0.5) for i in range(3)]
    kept = scoring.pack([*strong, *weak])
    assert len(kept) == 3 and not any("weak_pick" in c.flags for c in kept)


def test_max_clips_grows_with_video_length():
    assert scoring.max_clips(10 * 60) == 8          # short videos keep the old cap
    assert scoring.max_clips(75 * 60) == 8
    assert scoring.max_clips(120 * 60) == 12        # one per 10 minutes past 80 min
    assert scoring.max_clips(240 * 60) == scoring.MAX_CLIPS_CEILING
    assert scoring.max_clips(0) == 8


def test_pack_takes_a_larger_cap():
    cands = [cand(i * 25.0, i * 25.0 + 20, total=0.5 + i / 100) for i in range(14)]
    assert len(scoring.pack(cands, max_clips=12)) == 12
    assert len(scoring.pack(cands)) == 8


def test_gates_are_absolute():
    low = [cand(i * 25.0, i * 25.0 + 20, standalone=0.5, hook=0.4) for i in range(8)]
    assert scoring.gates(low) == scoring.FIXED_GATES


def test_median_gates_follow_the_median_but_stay_within_the_fixed_bounds():
    low = [cand(i * 25.0, i * 25.0 + 20, standalone=0.55, hook=0.4) for i in range(8)]
    g = scoring.median_gates(low)
    assert (g.standalone, g.hook) == (0.55, 0.4)
    high = [cand(i * 25.0, i * 25.0 + 20, standalone=0.95, hook=0.9) for i in range(8)]
    assert scoring.median_gates(high) == scoring.FIXED_GATES
    very_low = [cand(i * 25.0, i * 25.0 + 20, standalone=0.2, hook=0.1) for i in range(8)]
    g = scoring.median_gates(very_low)
    assert (g.standalone, g.hook) == (scoring.NEAR_MIN_STANDALONE, scoring.NEAR_MIN_HOOK)


def test_gates_need_enough_candidates_to_adapt():
    few = [cand(i * 25.0, i * 25.0 + 20, standalone=0.6, hook=0.45) for i in range(3)]
    assert scoring.median_gates(few) == scoring.FIXED_GATES


def test_pack_with_relative_gates_keeps_a_low_scoring_video_full():
    low = [cand(i * 25.0, i * 25.0 + 20, total=0.5 + i / 100, standalone=0.55, hook=0.4) for i in range(10)]
    fixed = scoring.pack(low, fill_to=scoring.MIN_CLIPS)
    relative = scoring.pack(low, gates=scoring.median_gates(low))
    assert len(fixed) == scoring.MIN_CLIPS and all("weak_pick" in c.flags for c in fixed)
    assert len(relative) == scoring.MAX_CLIPS and not any("weak_pick" in c.flags for c in relative)
