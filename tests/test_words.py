from backend.pipeline import words as words_mod
from backend.pipeline.transcript import TranscriptSegment as Seg


def test_words_from_segments_slices_and_rebases():
    segs = [Seg(9.0, 9.8, "before"), Seg(10.2, 10.6, "Hello"), Seg(10.6, 11.0, "world."), Seg(30.0, 30.5, "after")]
    out = words_mod.words_from_segments(segs, 10.0, 20.0)
    assert [(w.text, w.start, w.end) for w in out] == [("Hello", 0.2, 0.6), ("world.", 0.6, 1.0)]


def test_mark_emphasis_normalizes_case_and_punctuation():
    ws = words_mod.words_from_segments([Seg(0, 1, "It"), Seg(1, 2, "WORKED!")], 0, 5)
    marked = words_mod.mark_emphasis(ws, ["worked", "big idea"])
    assert [w.emphasis for w in marked] == [0, 2]


def test_clip_words_slices_and_marks_emphasis():
    segs = [Seg(10.1, 10.4, "hey"), Seg(10.4, 10.9, "world")]
    out = words_mod.clip_words(segs, 10.0, 20.0, ["world"])
    assert [(w.text, w.start, w.emphasis) for w in out] == [("hey", 0.1, 0), ("world", 0.4, 2)]


def test_emphasis_levels_pick_one_key_word_per_caption_group():
    from backend.pipeline.words import emphasis_levels, word_strength
    from backend.spec import Word
    texts = ["ye", "hum", "nahi", "kar", "sakte", "bhai.", "I", "made", "50", "lakh", "rupees", "today"]
    ws = [Word(text=t, start=i * 0.3, end=i * 0.3 + 0.25) for i, t in enumerate(texts)]
    levels = emphasis_levels(ws, ["sakte"])
    # groups: [ye hum nahi] [kar sakte bhai.] [I made 50] [lakh rupees today]
    assert levels[2] == 2            # negation
    assert levels[4] == 2            # the titles call's word, strongest in its group
    assert levels[8] == 2            # a number
    assert levels[9] == 2            # lakh: an intensifier
    assert sum(1 for x in levels if x == 2) == 4
    assert word_strength("the", False) == 0
    # A group with nothing strong gets no key word.
    calm = [Word(text=t, start=i * 0.3, end=i * 0.3 + 0.25) for i, t in enumerate(["so", "we", "went"])]
    assert emphasis_levels(calm, []) == [0, 0, 0]
