"""Word lists that depend on the transcript's language (Phase 1).

snap.py and utterances.py used one merged Hinglish + English list for
everything. On an English transcript that made Hindi words like "aur" or
"ki" look like hanging ends; on a Hinglish one it missed common Hindi
fillers. Each pack below is used for the language the transcript was made
in (transcript.Transcript.language: "hinglish" | "english").
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LangPack:
    name: str
    # A clip may not open on these (snap strips them, or rejects the pick).
    filler_start_words: frozenset[str]
    filler_start_phrases: frozenset[tuple[str, ...]]
    # A clip may not end on these: the sentence isn't finished.
    hanging_end_words: frozenset[str]
    # An utterance that opens with one of these carries on the previous one.
    continuation_start: frozenset[str]
    # Phrases a host uses to close a topic; a thought unit ends there.
    closing_phrases: tuple[str, ...]
    # Shown to the ranker as examples of filler words.
    prompt_fillers: str


_EN_FILLER = {"uh", "um", "umm", "uhh", "hmm", "erm", "so", "like", "basically", "okay", "ok",
              "yeah", "right", "well", "anyway", "anyways", "alright"}
_EN_FILLER_PHRASES = {("you", "know"), ("i", "mean"), ("okay", "so"), ("ok", "so"), ("so", "yeah"),
                      ("yeah", "so"), ("kind", "of"), ("sort", "of"), ("and", "so"), ("but", "yeah")}
# Only words that can't end a finished sentence: "that's what it was." is
# fine, "and the." isn't.
_EN_HANGING = {"but", "because", "and", "so", "or", "the", "a", "an", "of"}
_EN_CONTINUATION = {"because", "but", "so", "whereas", "although"}
_EN_CLOSING = ("moving on", "next question", "let's move on", "anyway moving on", "that's it for",
               "alright guys", "before we go")

_HI_FILLER = {"toh", "to", "matlab", "acha", "achha", "accha", "haan", "han", "arey", "arre", "are",
              "yaar", "bas", "dekho", "dekh", "suno", "chalo", "haina", "na", "ki", "bhai", "basically"}
_HI_FILLER_PHRASES = {("toh", "basically"), ("matlab", "ki"), ("dekho", "na"), ("haan", "toh"),
                      ("acha", "toh"), ("toh", "matlab"), ("toh", "haan")}
# "ki"/"ke"/"ka" are left out: "maine baat ki." ends a sentence.
_HI_HANGING = {"lekin", "kyunki", "aur", "toh", "magar", "agar", "jab", "ya"}
_HI_CONTINUATION = {"kyunki", "lekin", "matlab", "yaani", "isliye", "magar"}
_HI_CLOSING = ("chalo next", "chalo aage", "aage badhte", "next topic", "agla sawal")

ENGLISH = LangPack(
    name="english",
    filler_start_words=frozenset(_EN_FILLER),
    filler_start_phrases=frozenset(_EN_FILLER_PHRASES),
    hanging_end_words=frozenset(_EN_HANGING),
    continuation_start=frozenset(_EN_CONTINUATION),
    closing_phrases=_EN_CLOSING,
    prompt_fillers="uh, um, so, like, you know, I mean, okay so",
)

# Hinglish speakers switch to English mid-sentence, so the pack covers both.
# "to" is left out of the filler list here: it's a common English word and
# Roman-script "toh" is spelled "to" too often to tell them apart safely.
HINGLISH = LangPack(
    name="hinglish",
    filler_start_words=frozenset((_HI_FILLER - {"to", "na", "ki", "are"}) | _EN_FILLER - {"right", "well"}),
    filler_start_phrases=frozenset(_HI_FILLER_PHRASES | _EN_FILLER_PHRASES),
    hanging_end_words=frozenset(_HI_HANGING | _EN_HANGING | {"ki"}),
    continuation_start=frozenset(_HI_CONTINUATION | _EN_CONTINUATION),
    closing_phrases=_HI_CLOSING + _EN_CLOSING,
    prompt_fillers="toh, matlab, acha, haan, dekho, uh, um, so, like, you know",
)

PACKS = {"english": ENGLISH, "hinglish": HINGLISH}


def pack_for(language: str | None) -> LangPack:
    return PACKS.get((language or "").lower(), HINGLISH)
