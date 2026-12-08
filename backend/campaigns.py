"""Campaign presets (phase 6): the posting rules of clipping programs a clip
is made for, checked in the export queue. Content Rewards and Vyro take the
same basic rules: vertical 9:16, 15-60 s, a hook in the first 2 s, captions
on, 1080p. Each post also needs its disclosure, caption and hashtags, which
the user fills in per project (and per clip for the caption).

Mirrored in frontend/src/utils/campaigns.js (tests/test_campaigns.py checks)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

CampaignId = Literal["none", "content-rewards", "vyro"]

_BASE: dict[str, Any] = {"aspect": "9:16", "min_s": 15.0, "max_s": 60.0, "hook_s": 2.0, "captions": True, "height": 1920}

CAMPAIGNS: dict[str, dict[str, Any]] = {
    "content-rewards": {**_BASE, "label": "Content Rewards"},
    "vyro": {**_BASE, "label": "Vyro"},
}


class CampaignState(BaseModel):
    """What a project stores about its campaign: the preset and the post
    text. `captions` is per clip id."""
    preset: CampaignId = "none"
    disclosure: str = Field("", max_length=300)
    hashtags: str = Field("", max_length=300)
    captions: dict[str, str] = Field(default_factory=dict)

    def model_post_init(self, _context: Any) -> None:
        if len(self.captions) > 50:
            raise ValueError("too many clip captions")
        for k, v in self.captions.items():
            if len(k) > 40 or len(v) > 2200:
                raise ValueError("clip caption too long")


def rules(preset: str | None) -> dict[str, Any] | None:
    return CAMPAIGNS.get(preset or "none")


def limit_lengths(limits: dict[str, float], preset: str | None) -> dict[str, float]:
    """The job's length range narrowed to the campaign's."""
    r = rules(preset)
    if r is None:
        return limits
    lo, hi = max(limits["min"], r["min_s"]), min(limits["max"], r["max_s"])
    if lo > hi:
        lo, hi = r["min_s"], r["max_s"]
    return {**limits, "min": lo, "max": hi, "low": min(max(limits["low"], lo), hi), "high": max(min(limits["high"], hi), lo)}
