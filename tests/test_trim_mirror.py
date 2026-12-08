"""renderer/src/lib/trim.ts mirrors the filler and hanging-word lists in
backend/pipeline/lang.py for the trim editor's warnings."""
import re
from pathlib import Path

from backend.pipeline.lang import PACKS

TS = (Path(__file__).resolve().parents[1] / "renderer/src/lib/trim.ts").read_text(encoding="utf-8")


def _set(name: str) -> set[str]:
    body = re.search(rf"export const {name} = new Set\(\[(.*?)\]\)", TS, re.S).group(1)
    return set(re.findall(r"'([^']+)'", body))


def test_filler_and_hanging_words_match_the_language_packs():
    fillers = set().union(*(p.filler_start_words for p in PACKS.values()))
    hanging = set().union(*(p.hanging_end_words for p in PACKS.values()))
    assert _set("FILLER_START") == fillers
    assert _set("HANGING_END") == hanging


def test_filler_phrases_match():
    body = re.search(r"export const FILLER_PHRASES = \[(.*?)\n\]", TS, re.S).group(1)
    ts = set(re.findall(r"\['([^']+)', '([^']+)'\]", body))
    assert ts == set().union(*(p.filler_start_phrases for p in PACKS.values()))
