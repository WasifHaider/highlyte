from backend.pipeline import ranker, scoring, signals
from backend.pipeline.segments import SegWord
from backend.pipeline.utterances import ThoughtUnit, Utterance


def w(t, start, end):
    return SegWord(t=t, raw=t, start=start, end=end, kind="en", prob=0.9)


def utt(uid, words):
    return Utterance(id=uid, first=0, last=len(words) - 1, start=words[0].start, end=words[-1].end, words=words)


def test_a_spike_over_the_rolling_median_is_loud_but_a_loud_speaker_is_not():
    loud = [-20.0] * 200
    loud[100] = -8.0          # +12 dB for half a second
    sig = signals.analyse(loud, [])
    assert sig.spikes == [100]
    assert sig.loud_in(49.0, 51.0) and not sig.loud_in(10, 40)
    steady = [-10.0] * 200    # loud all through: no spike
    assert signals.analyse(steady, []).spikes == []


def test_wordless_loud_stretches_are_laughs_or_crowds():
    loud = [-25.0] * 200
    words = [w("hi", i * 0.5, i * 0.5 + 0.4) for i in range(200) if not (60 <= i < 63 or 120 <= i < 130)]
    for i in range(60, 63):
        loud[i] = -15.0       # 1.5 s, no words
    for i in range(120, 130):
        loud[i] = -14.0       # 5 s, no words
    sig = signals.analyse(loud, words)
    assert sig.laughs == [(30.0, 31.5)]
    assert sig.crowds == [(60.0, 65.0)]


def test_laughter_in_the_transcript_counts():
    words = [w("that's", 1, 1.3), w("hahaha", 1.4, 2.0), w("[laughter]", 3, 3.5)]
    sig = signals.analyse([], words)
    assert sig.laughs == [(1.4, 2.0), (3, 3.5)]


def test_tags_mark_fast_speech_and_reactions_just_after_a_line():
    slow = [utt(f"u{i}", [w("a", i * 10 + k * 0.5, i * 10 + k * 0.5 + 0.4) for k in range(8)]) for i in range(5)]
    fast = utt("u9", [w("b", 100 + k * 0.2, 100 + k * 0.2 + 0.15) for k in range(10)])
    sig = signals.analyse([], [x for u in slow for x in u.words] + fast.words, slow + [fast])
    sig.laughs.append((102.5, 103.0))
    assert signals.tags(sig, fast) == ["fast", "laugh"]
    assert signals.tags(sig, slow[0]) == []
    assert signals.tags(None, fast) == []


def test_boost_rewards_a_loud_open_and_a_reaction_at_the_end():
    sig = signals.AudioSignals(spikes=[21], laughs=[(39.0, 40.0)])
    assert signals.boost(sig, 10.0, 38.5) == 1.0
    assert signals.boost(sig, 12.0, 30.0) == 0.0
    assert signals.boost(None, 0, 10) == 0.0


def test_the_ranker_sees_the_tags_inside_the_brackets():
    u = utt("u3", [w("no", 64, 64.3), w("way!", 64.4, 64.8)])
    units = [ThoughtUnit([u])]
    text = ranker.format_window(units, [0], clock=True, tagger=lambda x: ["loud", "laugh"])
    assert text == "u3 [1:04 loud,laugh]: no way!"
    assert ranker.format_window(units, [0], clock=True, tagger=lambda x: []) == "u3 [1:04]: no way!"
    assert ranker.format_window(units, [0], clock=False, tagger=lambda x: ["loud"]) == "u3 [loud]: no way!"


def test_audio_bonus_is_small_and_on_top():
    c = scoring.Candidate(start=0, end=30, words=[], standalone=0.7, hook=0.7, payoff=0.7)
    base = scoring.score(c, []).total
    assert round(scoring.score(scoring.Candidate(**{**c.__dict__, "audio": 1.0}), []).total - base, 4) == scoring.W_AUDIO


def _spec(faces, version=2):
    from backend.spec import ClipSpec
    return ClipSpec.model_validate({
        "version": version, "clipId": "j-0",
        "source": {"url": "x", "width": 1920, "height": 1080, "fps": 30, "duration": 60},
        "start": 20, "end": 40, "words": [], "wordsApprox": False, "hookTitle": None, "viralityScore": 5,
        "reframe": {"auto": "follow", "faces": faces, "speakerTimeline": []},
    })


def test_streams_with_a_facecam_start_on_the_gameplay_layout():
    from backend.spec import default_style, facecam_like
    cam = {"id": 0, "track": [{"t": t, "cx": 0.86, "cy": 0.8, "w": 0.06, "h": 0.1} for t in range(0, 60, 5)]}
    host = {"id": 0, "track": [{"t": t, "cx": 0.5, "cy": 0.4, "w": 0.2, "h": 0.3} for t in range(0, 60, 5)]}
    assert facecam_like(_spec([cam])) and not facecam_like(_spec([host])) and not facecam_like(_spec([]))
    assert default_style(_spec([cam]), stream=True).layout == "gameplay"
    assert default_style(_spec([cam])).layout == "follow"          # not a stream: the usual auto layout
    assert default_style(_spec([host]), stream=True).layout == "follow"
