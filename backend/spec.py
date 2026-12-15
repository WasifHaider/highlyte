"""The ClipSpec contract between the Python analysis pipeline and the
Remotion renderer (renderer/src/schema.ts mirrors these models in zod).

A spec holds what analysis measured about one clip and is written once.
A style holds what the team chose for it and changes freely. Remotion
receives both as {spec, style} input props, so the browser preview and
the Lambda render draw exactly the same thing. One deliberate exception:
behind a fit frame the preview shows the blurred poster image instead of a
blurred copy of the video (renderer/src/layouts/LayoutView.tsx).

All times are seconds. start/end are positions inside the padded source
segment (the cut file). In version 2, word, face-track, speaker and shot
times are also positions inside the cut file and cover the whole file;
in version 1 they covered only the clip and were relative to start. The
renderer converts both to clip time (renderer/src/lib/timeline.ts).
"""
from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, Field, field_validator

LayoutKind = Literal["follow", "speaker", "split", "fit", "gameplay"]
# Caption styles: the ids of renderer/src/captions/presets.ts (31 offered in
# the picker, plus the hidden classic "pop" kept for old clips).
CaptionPreset = Literal[
    "bold-pop", "karaoke", "typewriter", "one-word", "neon", "pop-3d", "gradient", "beast",
    "boxed", "subtitle", "highlight", "comic", "terminal", "soft-glass", "magazine", "highlighter",
    "paper", "label", "sticker",
    "clean", "minimal", "handwritten", "serif", "quiet", "editorial", "notebook", "script-mix",
    "cinema", "lyric", "duo", "retro",
    "pop",
]
# New clips start on the stacked word-by-word style.
DEFAULT_CAPTION_PRESET = "bold-pop"
# Caption and hook-title fonts (renderer/src/fonts.ts loads each one).
FontId = Literal["montserrat", "poppins", "anton", "bebas"]
# The caption font: the preset's own, or a brand font over it.
CaptionFont = Literal["preset", "montserrat", "poppins", "anton", "bebas"]
ProgressBar = Literal["off", "top", "bottom"]
# Output shape; renderer/src/constants.ts has the pixel size of each.
Aspect = Literal["9:16", "4:5", "1:1"]
# Camera motion on face crops (renderer/src/lib/zoom.ts).
Zoom = Literal["off", "emphasis", "dynamic"]
# Cutting dead air (renderer/src/lib/tighten.ts): pauses, or pauses and
# filler words.
Tighten = Literal["off", "pauses", "all"]
# What the frame shows during a cutaway (a shot with no usable face, such as
# B-roll or a screen): the whole picture letterboxed over a blurred copy
# ("fit"), the middle of it filling the frame ("fill"), or the framing of
# the shot before it kept as is ("hold").
Cutaway = Literal["fit", "fill", "hold"]


class Word(BaseModel):
    text: str
    start: float
    end: float
    # 0 none, 1 marked (a key word from the titles call), 2 key (the
    # strongest word of its caption page, pipeline/words.py). Specs from
    # before levels stored true/false, read here as 1/0.
    emphasis: int = Field(0, ge=0, le=2)

    @field_validator("emphasis", mode="before")
    @classmethod
    def _level(cls, v: object) -> object:
        if isinstance(v, bool):
            return int(v)
        return 0 if v is None else v


class Source(BaseModel):
    # Empty in stored specs: a fresh URL is filled in whenever the spec is
    # served (presigned R2 URLs expire, so they are never persisted).
    url: str
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    fps: float = Field(gt=0)
    duration: float | None = Field(None, gt=0)  # seconds of the cut file; v2 only


class TrackPoint(BaseModel):
    """One smoothed face sample. Coordinates are normalized 0-1 of the
    source frame: (cx, cy) is the face centre, (w, h) its box size."""
    t: float
    cx: float
    cy: float
    w: float
    h: float


class FaceTrack(BaseModel):
    id: int
    track: list[TrackPoint]


class SpeakerTurn(BaseModel):
    t: float
    faceId: int


ShotKind = Literal["two", "one", "none"]


class Shot(BaseModel):
    """One camera shot of the clip. faceIds refer to Reframe.faces; for a
    "two" shot they are ordered left to right (top panel first in split)."""
    start: float
    end: float
    kind: ShotKind
    faceIds: list[int]
    # Index of this shot's still in the clip's shot-poster strip
    # (clip_N.shots.jpg), used behind fit frames in the browser preview.
    poster: int | None = None


class Reframe(BaseModel):
    auto: LayoutKind
    # Sorted by how often each face is present, most present first.
    faces: list[FaceTrack]
    speakerTimeline: list[SpeakerTurn]
    # Empty for clips analysed before shots existed; they render as before.
    shots: list[Shot] = Field(default_factory=list)
    # True when shots start exactly on frame-accurate cuts (Phase 2,
    # cutdetect.py). Older specs start shots between two 5 fps samples, so
    # the renderer holds the framing through longer no-face blips for them.
    cutsExact: bool = False
    # How many stills the clip's shot-poster strip holds (0 = none made).
    posters: int = 0


class ClipSpec(BaseModel):
    version: Literal[1, 2] = 2
    clipId: str
    source: Source
    start: float = Field(ge=0)
    end: float
    words: list[Word]
    wordsApprox: bool
    hookTitle: str | None
    viralityScore: float = Field(ge=0, le=10)
    reframe: Reframe
    # Pauses in the speech, [[start, end], ...] in cut-file time (like the
    # word times), for tightening. Empty for clips prepared before pauses
    # were measured: those can only have filler words cut.
    silences: list[list[float]] = Field(default_factory=list)
    # Audio level of the cut file, 20 values a second, 0-100, for the trim
    # editor's waveform. Empty for clips prepared before it existed.
    peaks: list[int] = Field(default_factory=list)


def window_duration(spec: dict) -> float | None:
    """Length of a v2 clip's cut file, which bounds nudges and caption
    times. None for v1 clips, which cannot be trimmed."""
    if spec.get("version") != 2:
        return None
    duration = (spec.get("source") or {}).get("duration")
    return float(duration) if duration else None


class ClipStyle(BaseModel):
    layout: LayoutKind
    captionPreset: CaptionPreset = "karaoke"
    showHook: bool = True
    hookTitle: str | None = Field(None, max_length=80)
    accent: str = Field("#FFD400", pattern=r"^#[0-9A-Fa-f]{6}$")
    captionPosition: Literal["lower", "middle"] = "lower"
    font: FontId = "montserrat"
    progressBar: ProgressBar = "off"
    aspect: Aspect = "9:16"
    zoom: Zoom = "off"
    tighten: Tighten = "off"
    cutaway: Cutaway = "fit"
    captionFont: CaptionFont = "preset"


class BrandKit(BaseModel):
    """A member's starting style for their new clips (Settings > Brand kit)."""
    accent: str = Field("#FFD400", pattern=r"^#[0-9A-Fa-f]{6}$")
    font: FontId = "montserrat"
    progressBar: ProgressBar = "off"


def brand_kit_from(raw: object) -> BrandKit | None:
    """A stored kit, or None when there is none or it no longer validates."""
    if not isinstance(raw, dict):
        return None
    try:
        return BrandKit.model_validate(raw)
    except ValueError:
        return None


def facecam_like(spec: ClipSpec) -> bool:
    """A small face that stays put for most of the clip: a streamer's
    facecam over gameplay, the case for the gameplay layout (facecam on
    top, the game below)."""
    from statistics import median

    faces = spec.reframe.faces
    if not faces:
        return False
    main = max(faces, key=lambda f: len(f.track))
    pts = main.track
    if len(pts) < 3:
        return False
    # v2 tracks cover the whole cut file, v1 only the clip.
    span = (spec.source.duration if spec.version == 2 and spec.source.duration else spec.end - spec.start) or 1.0
    covered = (pts[-1].t - pts[0].t) / span
    area = median(p.w * p.h for p in pts)
    still = (max(p.cx for p in pts) - min(p.cx for p in pts)) < 0.12
    return area < FACECAM_MAX_AREA and still and covered >= 0.5


# Faces smaller than this (share of the frame) look like a facecam overlay.
FACECAM_MAX_AREA = 0.03


def default_style(spec: ClipSpec, kit: BrandKit | None = None, *, stream: bool = False) -> ClipStyle:
    """`stream`: the job is a stream or gaming video; a clip with a
    facecam then starts on the gameplay layout."""
    kit = kit or BrandKit()
    layout = "gameplay" if stream and facecam_like(spec) else spec.reframe.auto
    return ClipStyle(
        layout=layout,
        captionPreset=DEFAULT_CAPTION_PRESET,
        showHook=spec.hookTitle is not None,
        hookTitle=spec.hookTitle,
        captionPosition="middle" if spec.reframe.auto == "split" else "lower",
        accent=kit.accent,
        font=kit.font,
        progressBar=kit.progressBar,
    )


# Style fields added after renders were already cached. At their default
# value they are left out of the fingerprints below, so a clip that doesn't
# use them keeps the fingerprint (and the finished export) it already had.
_LATER_FIELDS = {"font": "montserrat", "progressBar": "off", "aspect": "9:16", "zoom": "off", "tighten": "off",
                 "cutaway": "fit", "captionFont": "preset"}


def _fingerprint_style(style: ClipStyle) -> dict:
    data = style.model_dump()
    for k, default in _LATER_FIELDS.items():
        if data.get(k) == default:
            data.pop(k)
    return data


def style_hash(style: ClipStyle) -> str:
    """Stable fingerprint of a style, used to reuse an existing render
    instead of paying for an identical one again."""
    payload = json.dumps(_fingerprint_style(style), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _fingerprint_word(w: Word) -> dict:
    # Levels 0/1 hash as the booleans they were before levels existed, so
    # old clips keep their cached exports.
    data = w.model_dump()
    if data["emphasis"] in (0, 1):
        data["emphasis"] = bool(data["emphasis"])
    return data


def render_hash(style: ClipStyle, words: list[Word], bounds: tuple[float, float] | None = None) -> str:
    """Fingerprint of everything an export depends on that a user can
    change: the style, the caption words and (once clips can be trimmed)
    the clip's bounds. Editing any of them must not reuse the old mp4."""
    payload: dict = {"style": _fingerprint_style(style), "words": [_fingerprint_word(w) for w in words]}
    if bounds is not None:
        payload["bounds"] = [round(bounds[0], 3), round(bounds[1], 3)]
    data = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]
