from __future__ import annotations

import contextlib
import copy
import os
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

import math

from fastapi import Body, Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

from . import accounts, captions, db, projects, render, srt, storage
from .accounts import Member, current_member
from .pipeline import cache, clipprep, cut, groq_context, groq_llm, ingest, ranking, scoring, selection, sources, transcript, uploads
from .pipeline.segments import Segment
from .pipeline.segments import from_dict as segment_from_dict
from .spec import BrandKit, CaptionPreset, ClipStyle, Word, default_style, window_duration
from . import campaigns
from .campaigns import CampaignId, CampaignState
from . import validation
from .validation import check_clip_filename, check_id

MIN_CLIP_S = 8.0
MAX_CLIP_S = 60.0

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(BASE_DIR, "data", "cache")
CLIPS_DIR = os.path.join(BASE_DIR, "data", "clips")
MODELS_DIR = os.path.join(BASE_DIR, "data", "models")
RENDERS_DIR = os.path.join(BASE_DIR, "data", "renders")
os.makedirs(CACHE_DIR, exist_ok=True)
os.makedirs(CLIPS_DIR, exist_ok=True)

# Minimum interval between progress-triggered Supabase writes — download
# progress hooks can fire many times per second, and we don't want to
# hammer the DB. Progress is always available immediately in-memory via
# /api/status regardless of this throttle.
PROGRESS_PERSIST_INTERVAL_S = 2.0

app = FastAPI(title="Highlyte")

app.add_middleware(
    CORSMiddleware,
    # Production traffic arrives through the Vercel /api rewrite, which is
    # same-origin, so CORS_ORIGINS is only for callers hitting the API directly.
    allow_origins=["http://localhost:6100", "http://127.0.0.1:6100"]
    + [o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _start_cache_sweeper() -> None:
    cache.start_sweeper(CACHE_DIR)


@app.on_event("startup")
def _warm_local_renderer() -> None:
    """Build the Remotion bundle and fetch Chrome in the background, so the
    first local export doesn't wait for them."""
    prepare = getattr(getattr(RENDER_SERVICE, "renderer", None), "prepare", None)
    if prepare is not None and os.environ.get("HIGHLYTE_RENDER_PREPARE", "1") != "0":
        prepare()


app.middleware("http")(accounts.session_middleware)
app.include_router(accounts.router)

RENDERER_PACKAGE_JSON = os.path.join(BASE_DIR, "renderer", "package.json")
MAX_ZIP_RENDERS = 60  # up to 12 clips in three shapes
# How long a browser may reuse /api/clips's redirect to a presigned R2 URL.
CLIP_REDIRECT_MAX_AGE_S = 600


ContentType = Literal["auto", "podcast", "stream", "talk", "other"]
ClipLength = Literal["short", "standard", "long"]

# Clip length presets offered at upload. "standard" is the env default
# (HIGHLYTE_CLIP_*; 15-60 s, best 20-45 s).
CLIP_LENGTHS: dict[str, tuple[float, float, float, float]] = {
    "short": (15.0, 35.0, 15.0, 30.0),
    "long": (25.0, 60.0, 35.0, 55.0),
}


def _length_rule(preset: str | None) -> scoring.LengthRule:
    if preset in CLIP_LENGTHS:
        return scoring.LengthRule(*CLIP_LENGTHS[preset])
    return scoring.DEFAULT_LENGTH


def _length_limits(preset: str | None, campaign: str | None = None) -> dict[str, float]:
    """The job's clip length rule for the trim editor's warnings (the hard
    trim limits stay MIN_CLIP_S / MAX_CLIP_S), narrowed to its campaign's."""
    r = _length_rule(preset)
    return campaigns.limit_lengths({"min": r.min_s, "max": r.max_s, "low": r.low, "high": r.high}, campaign)


# --- ranking videos ("Top 5 Oops Moments", pipeline/ranking.py) ------------------
RankingTheme = Literal["oops", "funniest", "craziest", "satisfying", "custom"]
RankingAspect = Literal["9:16", "16:9"]
JobMode = Literal["clips", "ranking"]
# A ranking entry is a short moment: the trim limits for its clips (the trim
# editor reads hardMin / hardMax; clip jobs keep MIN_CLIP_S / MAX_CLIP_S).
RANKING_MIN_CLIP_S = 3.0
RANKING_MAX_CLIP_S = 30.0
RANKING_LENGTHS = {"min": RANKING_MIN_CLIP_S, "max": RANKING_MAX_CLIP_S, "low": ranking.MIN_MOMENT_S,
                   "high": ranking.MAX_MOMENT_S, "hardMin": RANKING_MIN_CLIP_S, "hardMax": RANKING_MAX_CLIP_S}
RANKING_DEFAULT_OUTRO = "Which one was your #1?"
RANKING_ACCENT = "#FFD400"


class RankingOptions(BaseModel):
    """What the New project form asks for a ranking video."""
    count: int = Field(ranking.DEFAULT_COUNT, ge=ranking.MIN_COUNT, le=ranking.MAX_COUNT)
    theme: RankingTheme = "oops"
    # The custom theme's own words ("times someone gets soaked"), or extra
    # guidance for a preset theme.
    prompt: str | None = Field(None, max_length=200)
    title: str | None = Field(None, max_length=80)
    aspect: RankingAspect = "9:16"


def _initial_ranking(opts: RankingOptions | None) -> dict[str, Any]:
    o = opts or RankingOptions()
    title = (o.title or "").strip()
    return {"count": o.count, "theme": o.theme, "prompt": (o.prompt or "").strip() or None,
            "title": title or None, "titleAuto": not title, "aspect": o.aspect,
            "showIntro": True, "showOutro": False, "outroText": RANKING_DEFAULT_OUTRO, "showLabels": True,
            "captionPreset": "own", "order": [], "labels": {}, "report": None}


class GenerateRequest(BaseModel):
    url: str
    language: Literal["hinglish", "english"] = "hinglish"
    contentType: ContentType = "auto"
    clipLength: ClipLength = "standard"
    campaign: CampaignId = "none"
    # Seconds into the video to process (Twitch / Kick VODs run for hours).
    rangeStart: float | None = Field(None, ge=0, le=7 * 86400)
    rangeEnd: float | None = Field(None, gt=0, le=7 * 86400)
    # "ranking" makes a Top N countdown video instead of separate clips.
    mode: JobMode = "clips"
    ranking: RankingOptions | None = None

    @field_validator("url")
    @classmethod
    def _web_link(cls, v: str) -> str:
        # "upload:" sources are made only by /api/uploads/{id}/complete,
        # after checking the upload belongs to the caller's team.
        if v.strip().lower().startswith(uploads.PREFIX):
            raise ValueError("Paste a video link")
        return v.strip()


@dataclass
class Job:
    id: str
    url: str
    status: str = "queued"  # queued|transcribing|analyzing|preparing|done|error|selection_failed
    error: str | None = None
    video_meta: dict[str, Any] | None = None
    transcript_source: str | None = None
    clips: list[dict[str, Any]] = field(default_factory=list)
    # Live progress within the current status, e.g. download %, whisper
    # chunk N/M. Always in-memory/fresh; only sampled into Supabase.
    progress: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    team_id: str | None = None
    created_by: str | None = None
    language_requested: str = "hinglish"
    language_used: str | None = None
    language_note: str | None = None
    selection_note: str | None = None
    alternates: list[dict[str, Any]] = field(default_factory=list)
    # selection.build_report: analysed vs total seconds, skipped windows,
    # reject reasons. Shown as a banner and a "why not" list on the job page.
    selection_report: dict[str, Any] | None = None
    # What the user said the video is ("auto" until selection resolves it).
    content_type: str = "auto"
    clip_length: str = "standard"
    # The campaign preset and post text (campaigns.CampaignState, as a dict).
    campaign: dict[str, Any] = field(default_factory=dict)
    # Where the video came from, for the export queue: platform, kind, link,
    # the part processed (rangeStartS / rangeEndS) and the video's length.
    source: dict[str, Any] = field(default_factory=dict)
    # ranker.new_store(): each ranker window's answer, so Retry selection
    # after Groq's daily limit resumes instead of re-spending. Persisted.
    selection_state: dict[str, Any] | None = None
    # The starting style for this job's clips: the brand kit of the member
    # who started (or retried) it. In memory only; a job rebuilt after a
    # restart uses the default style.
    brand_kit: BrandKit | None = field(default=None, repr=False)
    # "clips" (separate clips) or "ranking" (a Top N countdown video).
    mode: str = "clips"
    # A ranking job's settings and edits (_initial_ranking): theme, title,
    # the countdown order (clip ids, #N first), labels, intro/outro, shape.
    # Persisted in selection_state.options, so no migration is needed.
    ranking: dict[str, Any] = field(default_factory=dict)
    _last_persist: float = field(default=0.0, repr=False)


JOBS: dict[str, Job] = {}

_MISSING = object()

# Guards the check-then-set on Job.status in retry_selection: without it, two
# concurrent POSTs (a double-click, or two requests racing after a restart,
# each building their own Job from the row) could both see "selection_failed"
# and both start a selection thread, doubling Groq quota use and writing the
# same clip ids twice.
_SELECTION_LOCK = threading.Lock()


def _require_job(member: Member, job_id: str) -> None:
    """404 unless the job exists and belongs to the caller's team. Another
    team's job gets the same answer as a missing one, so ids can't be probed."""
    job = JOBS.get(job_id)
    if job is not None:
        team_id = job.team_id
    else:
        row = db.get_job(job_id)
        team_id = row.get("team_id") if row is not None else _MISSING
    if team_id != member.team_id:
        raise HTTPException(404, "job not found")


def _job_id_of_clip(clip_id: str) -> str:
    return clip_id.rsplit("-", 1)[0]


def _persist_job(job: Job, *, throttle: bool = False) -> None:
    now = time.monotonic()
    if throttle and (now - job._last_persist) < PROGRESS_PERSIST_INTERVAL_S:
        return
    job._last_persist = now
    row: dict[str, Any] = {
        "id": job.id,
        "url": job.url,
        "status": job.status,
        "error": job.error,
        "language_requested": job.language_requested,
        "language_used": job.language_used,
        "language_note": job.language_note,
        "transcript_source": job.transcript_source,
        "selection_note": job.selection_note,
        "team_id": job.team_id,
        "created_by": job.created_by,
        "alternates": job.alternates,
        "selection_report": job.selection_report,
        "content_type": job.content_type,
        "selection_state": _state_row(job),
    }
    if job.video_meta:
        row["video_title"] = job.video_meta.get("title")
        row["video_channel"] = job.video_meta.get("channel")
        row["video_duration"] = job.video_meta.get("duration")
        row["video_id"] = job.video_meta.get("videoId")
        row["thumbnail_url"] = job.video_meta.get("thumbnailUrl")
    db.upsert_job(row)


def _state_row(job: Job) -> dict[str, Any] | None:
    state = dict(job.selection_state or {})
    state["options"] = {"clipLength": job.clip_length}
    if job.campaign:
        state["options"]["campaign"] = job.campaign
    if job.source:
        state["options"]["source"] = job.source
    if job.mode == "ranking":
        state["options"]["mode"] = "ranking"
        state["options"]["ranking"] = job.ranking
    return state


def _selection_options(job: Job, segs: list[Segment] | None = None) -> selection.SelectionOptions:
    """The job's selection settings, with content type "auto" resolved from
    the title, channel and transcript."""
    meta = job.video_meta or {}
    content_type = job.content_type
    if content_type == "auto" and (job.source or {}).get("platform") in ("twitch", "kick"):
        content_type = "stream"  # a Twitch / Kick link is a stream whatever its title says
    opts = selection.SelectionOptions(content_type=content_type, language=job.language_used or job.language_requested,
                                      length=_length_rule(job.clip_length))
    return opts.resolve(segs, title=meta.get("title"), channel=meta.get("channel"))


def _qa_flags(flags: list[str], face_at_start: bool | None) -> list[str]:
    out = list(flags)
    if face_at_start is False and "no_face_start" not in out:
        out.append("no_face_start")
    return out


def _video_meta_from_row(row: dict[str, Any]) -> dict[str, Any] | None:
    if not row.get("video_title"):
        return None
    video_id = row.get("video_id") or projects.youtube_id(row.get("url"))
    return {
        "title": row.get("video_title"),
        "channel": row.get("video_channel"),
        "duration": row.get("video_duration"),
        "durationLabel": ingest.duration_label(float(row.get("video_duration") or 0)),
        "videoId": video_id,
        "thumbnailUrl": projects.thumbnail_url(video_id, row.get("thumbnail_url")),
    }


def _campaign_of(row: dict[str, Any]) -> dict[str, Any]:
    raw = ((row.get("selection_state") or {}).get("options") or {}).get("campaign") or {}
    try:
        return CampaignState.model_validate(raw).model_dump()
    except ValueError:
        return CampaignState().model_dump()


def _source_of(row: dict[str, Any]) -> dict[str, Any]:
    raw = ((row.get("selection_state") or {}).get("options") or {}).get("source")
    if isinstance(raw, dict) and raw:
        return raw
    return _source_info(row.get("url"))


def _source_info(url: str | None, window: tuple[float, float] | None = None) -> dict[str, Any]:
    """The job's `source` before anything is downloaded."""
    if not url or uploads.is_upload(url):
        return {"platform": "upload", "kind": "upload"}
    try:
        s = sources.classify(url)
    except sources.SourceError:
        return {"platform": sources.platform_of(url), "kind": "other", "url": url}
    out: dict[str, Any] = {"platform": s.platform, "kind": s.kind, "url": s.url}
    if window:
        out["rangeStartS"], out["rangeEndS"] = window
    return out


def _job_from_row(row: dict[str, Any]) -> Job:
    return Job(
        id=row["id"], url=row["url"], status=row["status"], error=row.get("error"),
        video_meta=_video_meta_from_row(row), transcript_source=row.get("transcript_source"),
        team_id=row.get("team_id"), created_by=row.get("created_by"),
        language_requested=row.get("language_requested") or "hinglish",
        language_used=row.get("language_used"), language_note=row.get("language_note"),
        selection_note=row.get("selection_note"),
        alternates=row.get("alternates") or [],
        selection_report=row.get("selection_report"),
        content_type=row.get("content_type") or "auto",
        clip_length=((row.get("selection_state") or {}).get("options") or {}).get("clipLength") or "standard",
        campaign=_campaign_of(row),
        source=_source_of(row),
        selection_state=row.get("selection_state"),
        created_at=row.get("created_at") or datetime.now(timezone.utc).isoformat(),
        mode=_mode_of(row),
        ranking=_ranking_of(row),
    )


def _options_of(row: dict[str, Any]) -> dict[str, Any]:
    return (row.get("selection_state") or {}).get("options") or {}


def _mode_of(row: dict[str, Any]) -> str:
    return "ranking" if _options_of(row).get("mode") == "ranking" else "clips"


def _ranking_of(row: dict[str, Any]) -> dict[str, Any]:
    raw = _options_of(row).get("ranking")
    return dict(raw) if isinstance(raw, dict) else {}


def _job_mode(job_id: str) -> str:
    job = JOBS.get(job_id)
    if job is not None:
        return job.mode
    row = db.get_job(job_id)
    return _mode_of(row) if row is not None else "clips"


def _job_length_limits(mode: str, clip_length: str | None, campaign: str | None) -> dict[str, float]:
    return dict(RANKING_LENGTHS) if mode == "ranking" else _length_limits(clip_length, campaign)


def _start_thread(target, *args, groq_key: str | None = None, groq_backup_key: str | None = None) -> None:
    # A plain Thread doesn't inherit the request thread's groq_context, so
    # the worker sets it itself as its first line, before anything in
    # `target` can call groq_llm.build_chat().
    def run() -> None:
        groq_context.set_groq_keys(groq_key, groq_backup_key)
        target(*args)

    threading.Thread(target=run, daemon=True).start()


def _clip_record(
    job_id: str, idx: int, clip: selection.Clip, prepared: clipprep.PreparedClip, revision: int = 0,
    kit: BrandKit | None = None, stream: bool = False,
) -> dict[str, Any]:
    spec = prepared.spec
    filename = prepared.filename or clipprep.clip_filename(idx, revision)
    return {
        "id": spec.clipId,
        "start": clip.start,
        "end": clip.end,
        "startLabel": ingest.duration_label(clip.start),
        "endLabel": ingest.duration_label(clip.end),
        "durationLabel": ingest.duration_label(clip.end - clip.start),
        "text": clip.text,
        "tag": clip.tag,
        "score": clip.score,
        "hookTitle": spec.hookTitle,
        "viralityScore": spec.viralityScore,
        "downloadUrl": f"/api/clips/{job_id}/{filename}",
        "storageProvider": "r2" if prepared.storage_key else "local",
        "storageKey": prepared.storage_key,
        "spec": spec.model_dump(),
        "style": default_style(spec, kit, stream=stream).model_dump(),
        "qaFlags": _qa_flags(clip.flags, prepared.face_at_start),
        "reason": clip.reason,
        "pendingAction": None,
        "actionError": None,
        "boundsOriginal": None,
        "boundsEdited": False,
        "revision": revision,
    }


def _clip_row(job_id: str, idx: int, record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "job_id": job_id,
        "idx": idx,
        "start_s": record["start"],
        "end_s": record["end"],
        "text": record["text"],
        "tag": record["tag"],
        "score": record["score"],
        "download_path": record["downloadUrl"],
        "storage_provider": record["storageProvider"],
        "storage_key": record["storageKey"],
        "hook_title": record["hookTitle"],
        "virality_score": record["viralityScore"],
        "spec": record["spec"],
        "style": record["style"],
        "qa_flags": record["qaFlags"],
        "reason": record["reason"],
        "revision": record["revision"],
    }


def _clip_row_to_api(r: dict[str, Any]) -> dict[str, Any]:
    start_s = float(r.get("start_s") or 0.0)
    end_s = float(r.get("end_s") or 0.0)
    return {
        "id": r["id"],
        "jobId": r["job_id"],
        "start": start_s,
        "end": end_s,
        "startLabel": ingest.duration_label(start_s),
        "endLabel": ingest.duration_label(end_s),
        "durationLabel": ingest.duration_label(end_s - start_s),
        "text": r.get("text"),
        "tag": r.get("tag"),
        "score": r.get("score"),
        "hookTitle": r.get("hook_title"),
        "viralityScore": r.get("virality_score"),
        "downloadUrl": r.get("download_path") or f"/api/clips/{r['job_id']}/clip_{r.get('idx', 0)}.mp4",
        "storageProvider": r.get("storage_provider", "local"),
        "storageKey": r.get("storage_key"),
        "createdAt": r.get("created_at"),
        "spec": r.get("spec"),
        "style": r.get("style"),
        "wordsOriginal": r.get("words_original"),
        "captionsEdited": r.get("words_original") is not None,
        "qaFlags": r.get("qa_flags") or [],
        "reason": r.get("reason") or "",
        "pendingAction": r.get("pending_action"),
        "actionError": r.get("action_error"),
        "boundsOriginal": r.get("bounds_original"),
        "boundsEdited": r.get("bounds_original") is not None,
        "revision": r.get("revision") or 0,
        # Earlier versions of this clip (Replace moment), oldest first, for Undo.
        "revisions": r.get("revisions") or [],
    }


def _with_source_url(record: dict[str, Any]) -> dict[str, Any]:
    """Copy of a clip record whose spec points the preview Player at the
    clip's own download path. That path proxies to R2 or local disk (see
    get_clip), so no expiring presigned URL ever reaches the client
    or the database."""
    out = dict(record)
    out.pop("wordsOriginal", None)
    out.pop("boundsOriginal", None)
    # Revisions hold whole old specs; the client only needs how many.
    out["undoCount"] = len(out.pop("revisions", None) or [])
    if out.get("spec"):
        out["spec"] = copy.deepcopy(out["spec"])
        download_url = out["downloadUrl"]
        revision = record.get("revision") or 0
        out["spec"]["source"]["url"] = f"{download_url}?r={revision}" if revision > 0 else download_url
        # The card's poster, next to the segment (clip_2.mp4 -> clip_2.jpg).
        # Clips cut before posters existed 404 here; the card falls back.
        out["thumbUrl"] = storage.thumb_filename(download_url)
        if (out["spec"].get("reframe") or {}).get("posters"):
            out["shotsUrl"] = storage.shots_filename(download_url)
    return out


def _with_vod_times(clips: list[dict[str, Any]], source: dict[str, Any] | None) -> list[dict[str, Any]]:
    """When only part of a long VOD was processed, each clip's time in the
    whole VOD (what to look for when checking the source)."""
    offset = float((source or {}).get("rangeStartS") or 0.0)
    if not offset:
        return clips
    return [{**c, "vodStart": round(offset + float(c.get("start") or 0.0), 2),
             "vodStartLabel": ingest.duration_label(offset + float(c.get("start") or 0.0))} for c in clips]


def _clear_orphaned_pending_action(row: dict[str, Any], record: dict[str, Any]) -> None:
    """A clip rebuilt from the database (job not in memory, e.g. after a
    restart) may still carry a pending_action from before: the thread that
    would have cleared it is gone, so left alone it would 409 every action
    and edit on this clip forever. Clear it here, in memory and in the row,
    the same way the status DB fallback already reports it."""
    if row.get("pending_action"):
        record["pendingAction"] = None
        record["actionError"] = "Interrupted by a server restart. Try again."
        db.update_clip(row["id"], {"pending_action": None, "action_error": record["actionError"]})


def _find_clip(clip_id: str) -> dict[str, Any] | None:
    job_id = clip_id.rsplit("-", 1)[0]
    job = JOBS.get(job_id)
    if job is not None:
        for c in job.clips:
            if c["id"] == clip_id:
                return c
    row = db.get_clip(clip_id)
    if row is None:
        return None
    record = _clip_row_to_api(row)
    _clear_orphaned_pending_action(row, record)
    return record


def _build_props(clip_id: str, style: dict[str, Any]) -> tuple[dict[str, Any], float]:
    """Remotion input props for a Lambda render. Lambda can't reach this
    machine, so the source must be a presigned R2 URL (fresh, since those
    expire)."""
    record = _find_clip(clip_id)
    if record is None or not record.get("spec"):
        raise RuntimeError("clip has no spec")
    if not record.get("storageKey"):
        raise RuntimeError("clip source is not in R2")
    spec = copy.deepcopy(record["spec"])
    spec["source"]["url"] = storage.clip_url(record["storageKey"])
    return {"spec": spec, "style": style}, spec["end"] - spec["start"]


def _build_props_local(clip_id: str, style: dict[str, Any]) -> tuple[dict[str, Any], float]:
    """Remotion input props for a render on this machine: the clip's own file
    in data/clips when it is still there, else its R2 copy (fetched by the
    render script)."""
    record = _find_clip(clip_id)
    if record is None or not record.get("spec"):
        raise RuntimeError("clip has no spec")
    spec = copy.deepcopy(record["spec"])
    path = _local_clip_path(record)
    if path is not None:
        spec["source"]["url"] = render.LOCAL_SOURCE_PREFIX + path
    elif record.get("storageKey") and storage.is_enabled():
        spec["source"]["url"] = storage.clip_url(record["storageKey"])
    else:
        raise RuntimeError("the clip's video file is gone. Re-run the video.")
    return {"spec": spec, "style": style}, spec["end"] - spec["start"]


def _local_clip_path(record: dict[str, Any]) -> str | None:
    name = os.path.basename((record.get("downloadUrl") or "").split("?")[0])
    if not name:
        return None
    path = os.path.join(CLIPS_DIR, _job_id_of_clip(record["id"]), name)
    return path if os.path.isfile(path) else None


def _ranking_entry_style(style: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """A clip's saved style as it plays inside the ranking video: the video's
    shape, no hook title (the rank card and label take its place), and the
    video's caption preset when one is chosen for every entry."""
    out = {**style, "showHook": False}
    aspect = settings.get("aspect") or "9:16"
    out["aspect"] = aspect
    if aspect == "16:9":
        # A wide frame shows the whole picture; captions sit low.
        out["layout"], out["captionPosition"] = "fit", "lower"
    preset = settings.get("captionPreset")
    if preset and preset != "own":
        out["captionPreset"] = preset
    return out


def _build_ranking_props_with(build_one, anchor_clip_id: str, settings: dict[str, Any]) -> tuple[dict[str, Any], float]:
    """Remotion input props for the "Ranking" composition: every entry's spec
    (its source resolved by build_one, as for a single clip's render) and
    style, in countdown order (#N first)."""
    order = list(settings.get("order") or [])
    if not order:
        raise RuntimeError("the ranking has no entries")
    labels = settings.get("labels") or {}
    entries = []
    for i, clip_id in enumerate(order):
        record = _find_clip(clip_id)
        if record is None or not record.get("spec"):
            raise RuntimeError(f"entry #{len(order) - i} is gone. Refresh and export again.")
        one, _ = build_one(clip_id, record.get("style") or {})
        label = labels.get(clip_id)
        entries.append({"rank": len(order) - i, "label": (record.get("hookTitle") or "") if label is None else label,
                        "spec": one["spec"], "style": _ranking_entry_style(one["style"], settings)})
    props = {
        "title": settings.get("title") or "", "aspect": settings.get("aspect") or "9:16",
        "showIntro": bool(settings.get("showIntro", True)), "showOutro": bool(settings.get("showOutro", False)),
        "outroText": settings.get("outroText") or "", "showLabels": bool(settings.get("showLabels", True)),
        "accent": settings.get("accent") or RANKING_ACCENT, "entries": entries,
    }
    length = ranking.total_seconds([e["spec"]["end"] - e["spec"]["start"] for e in entries],
                                   props["showIntro"], props["showOutro"])
    return props, length


def _build_ranking_props(anchor_clip_id: str, settings: dict[str, Any]) -> tuple[dict[str, Any], float]:
    return _build_ranking_props_with(_build_props, anchor_clip_id, settings)


def _build_ranking_props_local(anchor_clip_id: str, settings: dict[str, Any]) -> tuple[dict[str, Any], float]:
    return _build_ranking_props_with(_build_props_local, anchor_clip_id, settings)


RENDER_MODE = render.render_mode()
RENDER_SERVICE = render.build_service(_build_props, storage.upload_fileobj,
                                      build_props_local=_build_props_local, renders_dir=RENDERS_DIR,
                                      build_ranking_props=_build_ranking_props,
                                      build_ranking_props_local=_build_ranking_props_local)
if RENDER_SERVICE is not None and RENDER_MODE == "lambda":
    for _problem in render.check_versions(RENDERER_PACKAGE_JSON, os.environ.get("REMOTION_FUNCTION_NAME")):
        print(f"[render] VERSION MISMATCH: {_problem}")


def _clip_for_style(clip_id: str, member: Member) -> dict[str, Any]:
    check_id(clip_id, "clip id")
    _require_job(member, _job_id_of_clip(clip_id))
    record = _find_clip(clip_id)
    if record is None:
        raise HTTPException(404, "clip not found")
    if not record.get("spec"):
        raise HTTPException(409, "This clip was made before vertical clips existed. Re-run the video to get one.")
    return record


def _save_style(record: dict[str, Any], style: ClipStyle) -> dict[str, Any]:
    record["style"] = style.model_dump()
    db.update_clip(record["id"], {"style": record["style"]})
    return record["style"]


def _section_source(job: Job, meta: ingest.VideoMeta, report: bool = True) -> ingest.SectionSource:
    """Clip sections cut from one cached download of the job's video. With
    `report`, the job's progress shows that download (and any wait for a
    download route)."""
    def on_progress(stage: str, percent: float | None, note: str) -> None:
        job.progress = {"stage": stage, "percent": percent, "note": f"video for clips: {note}"}
        _persist_job(job, throttle=True)

    src = job.source or {}
    return ingest.SectionSource(job.url, CACHE_DIR, meta.video_id, on_progress if report else None,
                                offset=float(src.get("rangeStartS") or 0.0), per_section=bool(src.get("perSection")))


def _ingest(job: Job, on_progress=None) -> ingest.VideoMeta:
    """ingest.ingest for the job's link and time range; records what part of
    the video is processed on job.source."""
    src = job.source or {}
    window = None
    if src.get("rangeStartS") is not None and src.get("rangeEndS") is not None:
        window = (float(src["rangeStartS"]), float(src["rangeEndS"]))
    kwargs: dict[str, Any] = {"on_progress": on_progress} if on_progress else {}
    if window is not None:
        kwargs["window"] = window
    meta = ingest.ingest(job.url, CACHE_DIR, **kwargs)
    used = getattr(meta, "window", None)
    info = {k: v for k, v in src.items() if k not in ("rangeStartS", "rangeEndS")}
    if used:
        info["rangeStartS"], info["rangeEndS"] = round(used[0], 2), round(used[1], 2)
    full = getattr(meta, "full_duration", 0.0)
    if full:
        info["fullDurationS"] = round(full, 2)
    # Long VODs are cut clip by clip, never downloaded whole.
    info["perSection"] = bool(used) or (info.get("platform") in ("twitch", "kick") and info.get("kind") == "vod")
    job.source = info
    return meta


def _select_and_prepare(job: Job, meta: ingest.VideoMeta, segs: list[Segment], loudness: list[float],
                        partial: bool = False) -> None:
    """Pick clips from the transcript, then cut and frame each one. A
    selection that cannot run is not an error: the transcript is kept and
    the job waits in selection_failed for Retry selection. If Groq's daily
    limit runs out part-way, the job pauses there (selection_failed with
    selectionReport.paused) and a retry resumes from the stored window
    answers; `partial` instead finishes with what was analysed."""
    job.status = "analyzing"
    job.progress = {"stage": "analyzing", "percent": None, "note": "picking clips…"}
    _persist_job(job)
    if job.selection_state is None:
        job.selection_state = selection.ranker.new_store()
    try:
        if job.mode == "ranking":
            result = _rank_moments(job, segs, loudness)
        else:
            opts = _selection_options(job, segs)
            result = selection.select(segs, loudness, options=opts, store=job.selection_state,
                                      pause_on_daily=not partial)
    except selection.SelectionPaused as e:
        job.status = "selection_failed"
        job.error = str(e)
        job.progress = {}
        job.selection_report = {"version": selection.REPORT_VERSION, "paused": True, "windowsDone": e.done,
                                "windows": e.total, "resumeAtS": round(e.resume_at, 2), "wait": e.wait,
                                "totalS": round(max((w.end for sg in segs for w in sg.words[-1:]), default=0.0), 2),
                                "analysedS": round(e.resume_at, 2), "skipped": []}
        _persist_job(job)
        return
    except selection.SelectionFailed as e:
        job.status = "selection_failed"
        job.error = str(e)
        job.progress = {}
        _persist_job(job)
        return
    job.content_type = result.content_type or job.content_type
    job.selection_note = result.note
    job.alternates = result.alternates
    job.selection_report = result.report
    clips = result.clips
    word_segments = transcript.word_segments(segs)

    job.status = "preparing"
    job.progress = {"stage": "preparing", "percent": 0, "note": f"0/{len(clips)} clips prepared"}
    _persist_job(job)

    for i, c in enumerate(clips):
        def on_step(step: str, i: int = i) -> None:
            job.progress = {
                "stage": "preparing",
                "percent": i / len(clips) * 100.0,
                "note": f"clip {i + 1}/{len(clips)}: {step}",
            }
            _persist_job(job, throttle=True)

        prepared = clipprep.prepare_clip(
            job_id=job.id, idx=i, clip=c,
            fetch_section=_section_source(job, meta), video_duration=meta.duration,
            segments=word_segments,
            clips_dir=CLIPS_DIR, models_dir=MODELS_DIR, on_step=on_step,
        )
        record = _clip_record(job.id, i, c, prepared, kit=job.brand_kit, stream=job.content_type == "stream")
        job.clips.append(record)
        # Saved per clip, so a failure later in the job doesn't lose
        # the clips already prepared.
        db.insert_clips([_clip_row(job.id, i, record)])

    if job.mode == "ranking":
        _init_ranking_order(job)
    job.status = "done"
    job.progress = {}
    _persist_job(job)


def _rank_moments(job: Job, segs: list[Segment], loudness: list[float]) -> selection.Selection:
    """A ranking job's moments (pipeline/ranking.py), in countdown order, as
    a Selection the clip preparation below can use as it is."""
    r = dict(job.ranking or _initial_ranking(None))
    theme = ranking.theme_for(r.get("theme") or "oops", r.get("prompt"))
    meta = job.video_meta or {}
    count = int(r.get("count") or ranking.DEFAULT_COUNT)
    if r.get("titleAuto", True) or not r.get("title"):
        r["title"], r["titleAuto"] = ranking.default_title(theme, count, meta.get("channel")), True
    job.progress = {"stage": "analyzing", "percent": None, "note": "finding the best moments…"}
    _persist_job(job)
    result = ranking.rank(segs, loudness, theme=theme, count=count, title=r["title"], source=meta.get("title"))
    if not result.clips:
        raise selection.SelectionFailed(result.note or "No stand-out moments were found in this video.")
    if len(result.clips) < count and r.get("titleAuto"):
        r["title"] = ranking.default_title(theme, len(result.clips), meta.get("channel"))
    r["report"] = result.report
    job.ranking = r
    # selection_report is clip selection's (the job page's "why not" list).
    return selection.Selection(clips=result.clips, note=result.note, alternates=result.alternates, report=None)


def _init_ranking_order(job: Job) -> None:
    """The countdown as picked: clips were prepared #N first, so in order."""
    r = job.ranking
    r["order"] = [c["id"] for c in job.clips]
    r["labels"] = {c["id"]: (c.get("hookTitle") or "") for c in job.clips}


def _run_selection_retry(job: Job, stored: dict[str, Any], partial: bool = False) -> None:
    try:
        meta = _ingest(job)
    except Exception as e:  # noqa: BLE001
        # The video is still there and Retry selection will try the
        # download again, so this stays retryable rather than a dead end.
        job.status = "selection_failed"
        job.error = f"Couldn't fetch the video again: {e}. Try again."
        job.progress = {}
        _persist_job(job)
        return
    try:
        segs = [segment_from_dict(d) for d in stored.get("segments") or []]
        _select_and_prepare(job, meta, segs, stored.get("loudness") or [], partial=partial)
    except Exception as e:  # noqa: BLE001
        job.status = "error"
        job.error = str(e)
        job.progress = {}
        _persist_job(job)


def _run_pipeline(job: Job) -> None:
    _persist_job(job)
    try:
        job.status = "transcribing"
        job.progress = {"stage": "downloading", "percent": 0, "note": "starting download…"}
        _persist_job(job)

        def on_ingest_progress(stage: str, percent: float | None, note: str) -> None:
            job.progress = {"stage": stage, "percent": percent, "note": note}
            _persist_job(job, throttle=True)

        meta = _ingest(job, on_ingest_progress)
        job.video_meta = {
            "title": meta.title,
            "channel": meta.channel,
            "duration": meta.duration,
            "durationLabel": ingest.duration_label(meta.duration),
            "videoId": meta.video_id,
            "thumbnailUrl": projects.thumbnail_url(meta.video_id, meta.thumbnail_url),
        }
        job.progress = {"stage": "downloading", "percent": 100, "note": "download complete"}
        _persist_job(job)

        def on_transcribe_progress(part: int, total: int, latest_text: str) -> None:
            job.progress = {
                "stage": "transcribing",
                "percent": (part / total * 100.0) if total else None,
                "note": f"part {part} of {total}",
                "chunk": part,
                "totalChunks": total,
                "latestText": latest_text[:160],
            }
            _persist_job(job, throttle=True)

        job.progress = {"stage": "transcribing", "percent": 0, "note": "checking language…"}
        _persist_job(job)
        tr = transcript.transcribe(meta.audio_path, job.language_requested, on_progress=on_transcribe_progress)
        job.language_used, job.language_note = tr.language, tr.note
        job.transcript_source = tr.source
        _persist_job(job)
        db.save_transcript(job.id, tr.language, tr.source, [s.to_dict() for s in tr.segments], tr.loudness)
        _select_and_prepare(job, meta, tr.segments, tr.loudness)
    except Exception as e:  # noqa: BLE001
        job.status = "error"
        job.error = str(e)
        job.progress = {}
        _persist_job(job)


@app.get("/api/source")
def inspect_source(url: str = Query(..., max_length=2000), member: Member = Depends(current_member)) -> dict[str, Any]:
    """What a pasted link is, for the New project form: its platform, title and
    length, and whether it needs a time range. Rejects live streams, channels
    and lists with the reason."""
    try:
        source = sources.classify(url)
        if source.platform in ("twitch", "kick"):
            info = ingest.probe(source.url)
        else:
            info = {"platform": source.platform, "kind": source.kind}
    except sources.SourceError as e:
        raise HTTPException(400, str(e)) from e
    except ingest.NoDownloadRoute as e:
        raise HTTPException(502, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, _short_download_error(e)) from e
    limit = sources.max_source_s()
    duration = float(info.get("duration") or 0)
    return {**info, "url": source.url, "maxS": limit,
            "needsRange": source.kind == "vod" and duration > limit + 0.5}


def _short_download_error(e: Exception) -> str:
    text = str(e).replace("ERROR: ", "").strip()
    first = text.splitlines()[0] if text else "Couldn't read that link."
    return first[:300]


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "supabase": db.is_enabled(),
        "auth": db.is_enabled(),
        "rendering": RENDER_SERVICE is not None,
        "renderMode": RENDER_MODE if RENDER_SERVICE is not None else None,
        "uploads": storage.is_enabled(),
    }


@app.post("/api/generate")
def generate(req: GenerateRequest, member: Member = Depends(current_member)) -> dict[str, str]:
    try:
        source = sources.classify(req.url)
        window = sources.check_window(req.rangeStart, req.rangeEnd, source)
    except sources.SourceError as e:
        raise HTTPException(400, str(e)) from e
    job_id = uuid.uuid4().hex[:12]
    job = Job(id=job_id, url=source.url, source=_source_info(source.url, window), team_id=member.team_id, created_by=member.user_id,
              language_requested=req.language, brand_kit=member.brand_kit,
              content_type=req.contentType, clip_length=req.clipLength,
              campaign=CampaignState(preset=req.campaign).model_dump(),
              mode=req.mode, ranking=_initial_ranking(req.ranking) if req.mode == "ranking" else {})
    JOBS[job_id] = job
    _start_thread(_run_pipeline, job, groq_key=member.groq_key, groq_backup_key=member.groq_backup_key)
    return {"job_id": job_id}


# --- video upload (the fallback when YouTube blocks every route) -------------
# Pending uploads: upload id -> {"team", "key", "r2UploadId"}. In memory only;
# a restart forgets them and the R2 lifecycle rule removes the orphaned parts.
PENDING_UPLOADS: dict[str, dict[str, str]] = {}
_UPLOADS_LOCK = threading.Lock()


class StartUploadBody(BaseModel):
    filename: str = Field(max_length=255)
    size: int
    contentType: str | None = None


class UploadPart(BaseModel):
    partNumber: int = Field(ge=1, le=10000)
    etag: str = Field(max_length=200)


class CompleteUploadBody(BaseModel):
    parts: list[UploadPart] = Field(min_length=1, max_length=10000)
    language: Literal["hinglish", "english"] = "hinglish"
    contentType: ContentType = "auto"
    clipLength: ClipLength = "standard"
    campaign: CampaignId = "none"
    mode: JobMode = "clips"
    ranking: RankingOptions | None = None


def _require_r2() -> None:
    if not storage.is_enabled():
        raise HTTPException(503, "Uploads aren't available: storage isn't configured.")


def _take_pending(upload_id: str, member: Member) -> dict[str, str]:
    """Remove and return a pending upload of the caller's team, else 404."""
    with _UPLOADS_LOCK:
        pending = PENDING_UPLOADS.get(upload_id)
        if pending is None or pending["team"] != member.team_id:
            raise HTTPException(404, "upload not found")
        return PENDING_UPLOADS.pop(upload_id)


@app.post("/api/uploads")
def start_upload(body: StartUploadBody, member: Member = Depends(current_member)) -> dict[str, Any]:
    _require_r2()
    upload_id = uuid.uuid4().hex[:12]
    try:
        info = uploads.start(upload_id, body.filename, body.size, body.contentType, member.team_id)
    except uploads.UploadError as e:
        raise HTTPException(400, str(e)) from e
    with _UPLOADS_LOCK:
        PENDING_UPLOADS[upload_id] = {"team": member.team_id, "key": info["key"], "r2UploadId": info["r2UploadId"]}
    return {"uploadId": upload_id, "partSize": info["partSize"], "partUrls": info["partUrls"]}


@app.post("/api/uploads/{upload_id}/complete")
def complete_upload(upload_id: str, body: CompleteUploadBody,
                    member: Member = Depends(current_member)) -> dict[str, str]:
    _require_r2()
    pending = _take_pending(upload_id, member)
    try:
        uploads.complete(pending["key"], pending["r2UploadId"], [p.model_dump() for p in body.parts])
    except Exception as e:  # noqa: BLE001
        print(f"[uploads] complete failed for {upload_id}: {e}")
        raise HTTPException(502, "Upload failed. Check your connection and try again.") from e
    job_id = uuid.uuid4().hex[:12]
    job = Job(id=job_id, url=f"{uploads.PREFIX}{upload_id}", team_id=member.team_id,
              created_by=member.user_id, language_requested=body.language, brand_kit=member.brand_kit,
              content_type=body.contentType, clip_length=body.clipLength,
              campaign=CampaignState(preset=body.campaign).model_dump(),
              mode=body.mode, ranking=_initial_ranking(body.ranking) if body.mode == "ranking" else {})
    JOBS[job_id] = job
    _start_thread(_run_pipeline, job, groq_key=member.groq_key, groq_backup_key=member.groq_backup_key)
    return {"job_id": job_id}


@app.delete("/api/uploads/{upload_id}", status_code=204)
def abort_upload(upload_id: str, member: Member = Depends(current_member)) -> Response:
    pending = _take_pending(upload_id, member)
    try:
        uploads.abort(pending["key"], pending["r2UploadId"])
    except Exception as e:  # noqa: BLE001  the lifecycle rule cleans up anyway
        print(f"[uploads] abort failed for {upload_id}: {e}")
    return Response(status_code=204)


def _team_owns_upload(member: Member, source: str) -> bool:
    if any(j.url == source and j.team_id == member.team_id for j in list(JOBS.values())):
        return True
    row = db.find_job_by_url(source)
    return row is not None and row.get("team_id") == member.team_id


@app.get("/api/uploads/{upload_id}/thumb.jpg")
def get_upload_thumb(upload_id: str, member: Member = Depends(current_member)) -> StreamingResponse:
    source = f"{uploads.PREFIX}{upload_id}"
    try:
        uploads.upload_id_of(source)
    except ValueError as e:
        raise HTTPException(404, "not found") from e
    if not _team_owns_upload(member, source):
        raise HTTPException(404, "not found")
    try:
        body = uploads.open_thumb(upload_id)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(404, "not found") from e
    return StreamingResponse(body, media_type="image/jpeg",
                             headers={"Cache-Control": storage.MEDIA_CACHE_CONTROL})


@app.post("/api/jobs/{job_id}/select")
def retry_selection(job_id: str, partial: bool = False, member: Member = Depends(current_member)) -> dict[str, str]:
    """Re-run clip selection from the stored transcript after it failed
    (usually Groq's daily limit). Download and transcription are skipped,
    and ranker windows already answered are reused (Job.selection_state).
    `partial=true` finishes with what can be analysed now instead of
    pausing again at the daily limit."""
    check_id(job_id, "job id")
    _require_job(member, job_id)
    with _SELECTION_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            row = db.get_job(job_id)
            if row is None:
                raise HTTPException(404, "job not found")
            # Built locally and only installed into JOBS (below, still under
            # the lock) once the status check passes: installing first would
            # leave e.g. a done job in memory with no clips, or an
            # interrupted one reported as still processing. The lock is what
            # stops a racing second request from re-passing the check.
            job = _job_from_row(row)
        if job.status != "selection_failed":
            raise HTTPException(409, "Clip selection can only be retried after it failed.")
        previous_error = job.error
        job.status, job.error, job.selection_note, job.clips = "analyzing", None, None, []
        job.selection_report = None
        job.progress = {"stage": "analyzing", "percent": None, "note": "picking clips…"}
        job.brand_kit = member.brand_kit
        JOBS[job_id] = job
        _persist_job(job)

    # The Supabase round trip runs outside the lock so it can't block other
    # requests; a missing transcript just puts the job back where it was.
    stored = db.get_transcript(job_id)
    if not stored or not stored.get("segments"):
        with _SELECTION_LOCK:
            job.status, job.error = "selection_failed", previous_error
            _persist_job(job)
        raise HTTPException(409, "This video's transcript wasn't saved. Submit the video again.")
    _start_thread(_run_selection_retry, job, stored, partial, groq_key=member.groq_key,
                  groq_backup_key=member.groq_backup_key)
    return {"job_id": job_id}


@app.get("/api/status/{job_id}")
def status(job_id: str, member: Member = Depends(current_member)) -> dict[str, Any]:
    check_id(job_id, "job id")
    _require_job(member, job_id)
    job = JOBS.get(job_id)
    if job is not None:
        clips_out, alternates_left = _status_clips(job.clips, job.alternates)
        return {
            "id": job.id,
            "status": job.status,
            "error": job.error,
            "videoMeta": job.video_meta,
            "transcriptSource": job.transcript_source,
            "language": job.language_used,
            "languageNote": job.language_note,
            "selectionNote": job.selection_note,
            "selectionReport": job.selection_report,
            "contentType": job.content_type,
            "clipLength": job.clip_length,
            "lengthLimits": _job_length_limits(job.mode, job.clip_length, (job.campaign or {}).get("preset")),
            "campaign": job.campaign or CampaignState().model_dump(),
            "source": job.source or _source_info(job.url),
            "clips": _with_vod_times(clips_out, job.source),
            "progress": job.progress,
            "alternatesLeft": alternates_left,
            "mode": job.mode,
            "ranking": ranking_view(job.mode, job.ranking, job.clips),
        }

    # Not in memory (e.g. the backend restarted): rebuild it from Supabase.
    row = db.get_job(job_id)
    if row is None:
        raise HTTPException(404, "job not found")
    status_value, error = row["status"], row.get("error")
    if status_value not in ("done", "error", "selection_failed"):
        # Its worker thread died with the old process; it will never finish.
        status_value, error = "error", projects.INTERRUPTED_ERROR
    video_meta = _video_meta_from_row(row)
    clips = []
    for r in db.list_clips_for_job(job_id):
        c = _clip_row_to_api(r)
        # Its action thread died with the old process too, but unlike the
        # job status above this doesn't fail the whole job — just that one
        # clip, which is safe to retry.
        _clear_orphaned_pending_action(r, c)
        clips.append(c)
    clips_out, alternates_left = _status_clips(clips, row.get("alternates") or [])
    clip_length = ((row.get("selection_state") or {}).get("options") or {}).get("clipLength") or "standard"
    campaign = _campaign_of(row)
    return {
        "id": row["id"],
        "status": status_value,
        "error": error,
        "videoMeta": video_meta,
        "transcriptSource": row.get("transcript_source"),
        "language": row.get("language_used"),
        "languageNote": row.get("language_note"),
        "selectionNote": row.get("selection_note"),
        "selectionReport": row.get("selection_report"),
        "contentType": row.get("content_type") or "auto",
        "clipLength": clip_length,
        "lengthLimits": _job_length_limits(_mode_of(row), clip_length, campaign["preset"]),
        "campaign": campaign,
        "source": _source_of(row),
        "clips": _with_vod_times(clips_out, _source_of(row)),
        "progress": {},
        "alternatesLeft": alternates_left,
        "mode": _mode_of(row),
        "ranking": ranking_view(_mode_of(row), _ranking_of(row), clips),
    }


@app.get("/api/jobs")
def list_projects(
    limit: int = Query(100, ge=1, le=200),
    q: str | None = None,
    status: Literal["processing", "done", "error"] | None = None,
    member: Member = Depends(current_member),
) -> list[dict[str, Any]]:
    """Every submitted video for the Home and Projects pages, newest first."""
    rows = db.list_jobs(member.team_id, limit=200)
    counts = db.count_clips_by_job([r["id"] for r in rows])
    memory = [projects.from_job(job) for job in list(JOBS.values()) if job.team_id == member.team_id]
    return projects.build_projects(memory, rows, counts, q=q, status=status, limit=limit)


def _purge_job(job_id: str, *, keep_upload: bool = False) -> None:
    """Delete a job's rows (clips, transcript and renders cascade) and its
    media in R2 and on local disk, including an uploaded original unless
    keep_upload (a retry reuses it). Raises if the database delete fails; the
    media goes only after that succeeds, so a failure leaves the project
    intact and a later media failure only costs space."""
    job = JOBS.get(job_id)
    source = job.url if job is not None else (db.get_job(job_id) or {}).get("url")
    rows = db.list_clips_for_job(job_id)
    keys = {r["storage_key"] for r in rows if r.get("storage_key")}
    # Earlier versions kept for Undo have their own media.
    keys |= {v["storage_key"] for r in rows for v in (r.get("revisions") or []) if v.get("storage_key")}
    if job is not None:
        keys |= {c["storageKey"] for c in job.clips if c.get("storageKey")}
        keys |= {v["storage_key"] for c in job.clips for v in (c.get("revisions") or []) if v.get("storage_key")}
    render_keys = db.list_render_keys_for_job(job_id)

    db.delete_job(job_id)
    JOBS.pop(job_id, None)

    for key in keys:
        for k in (key, storage.thumb_filename(key), storage.shots_filename(key)):
            storage.delete_clip(k)
    for key in render_keys:
        storage.delete_clip(key)
    shutil.rmtree(os.path.join(CLIPS_DIR, job_id), ignore_errors=True)
    if not keep_upload and uploads.is_upload(source):
        try:
            uploads.delete_upload(uploads.upload_id_of(source))
        except ValueError:
            pass


@app.delete("/api/jobs/{job_id}", status_code=204)
def delete_project(job_id: str, member: Member = Depends(current_member)) -> Response:
    """Permanently delete a project: its clips, transcript and exports, plus
    the media in R2 and on local disk. A video still processing can't be
    deleted, since its worker would keep writing into it."""
    check_id(job_id, "job id")
    _require_job(member, job_id)
    job = JOBS.get(job_id)
    if job is not None and job.status in projects.PROCESSING_STATUSES:
        raise HTTPException(409, "This video is still processing. Wait for it to finish, then delete it.")
    try:
        _purge_job(job_id)
    except Exception as e:  # noqa: BLE001
        print(f"[supabase] delete_job failed for {job_id}: {e}")
        raise HTTPException(500, "Couldn't delete the project. Try again.") from e
    return Response(status_code=204)


@app.post("/api/jobs/{job_id}/retry")
def retry_failed(job_id: str, member: Member = Depends(current_member)) -> dict[str, str]:
    """Run a failed video again from scratch: starts a new job for the same
    link and language, then removes the failed one so the list doesn't show
    both. (A job whose clip selection failed has its own, cheaper retry:
    POST /api/jobs/{id}/select.)"""
    check_id(job_id, "job id")
    _require_job(member, job_id)
    job = JOBS.get(job_id)
    if job is not None:
        status, url, language = job.status, job.url, job.language_requested
        source = job.source
    else:
        row = db.get_job(job_id) or {}
        # A row left mid-processing by a dead process is listed as failed.
        status = "error" if row.get("status") not in ("done", "selection_failed") else row["status"]
        url, language = row.get("url"), row.get("language_requested")
        source = _source_of(row)
    if status != "error":
        raise HTTPException(409, "Only a failed video can be retried.")
    if not url:
        raise HTTPException(409, "This video's link wasn't saved. Submit it again.")

    new_id = uuid.uuid4().hex[:12]
    new_job = Job(id=new_id, url=url, team_id=member.team_id, created_by=member.user_id,
                  language_requested=language if language in ("hinglish", "english") else "hinglish",
                  brand_kit=member.brand_kit,
                  source={k: v for k, v in (source or {}).items() if k in ("platform", "kind", "url", "rangeStartS", "rangeEndS")})
    JOBS[new_id] = new_job
    _start_thread(_run_pipeline, new_job, groq_key=member.groq_key, groq_backup_key=member.groq_backup_key)
    try:
        _purge_job(job_id, keep_upload=True)  # the new job reads the same upload
    except Exception as e:  # noqa: BLE001
        print(f"[retry] couldn't remove failed job {job_id}: {e}")
    return {"job_id": new_id}


@app.get("/api/clips")
def list_all_clips(limit: int = 100, member: Member = Depends(current_member)) -> list[dict[str, Any]]:
    """Every clip the user has generated, newest first, with its parent
    video's title/channel attached (kept for API consumers; the Library
    tab was replaced by Projects). Requires Supabase (db.py); returns []
    if it isn't configured, same as the other list endpoints, since
    there's nowhere else this history is durably tracked (the in-memory
    JOBS dict is lost on restart)."""
    out = []
    for r in db.list_clips(member.team_id, limit=limit):
        job_info = r.get("jobs") or {}
        record = _with_source_url(_clip_row_to_api(r))
        record.update({
            "videoTitle": job_info.get("video_title"),
            "videoChannel": job_info.get("video_channel"),
            "videoUrl": job_info.get("url"),
        })
        out.append(record)
    return out


# Declared before /api/clips/{job_id}/{filename} so "captions.srt" isn't
# taken as a clip filename (both routes have two path segments; Starlette
# matches whichever route was registered first).
@app.get("/api/clips/{clip_id}/captions.srt")
def get_captions_srt(clip_id: str, member: Member = Depends(current_member)) -> Response:
    spec = _clip_for_style(clip_id, member)["spec"]
    return Response(
        srt.build_srt(spec), media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="highlyte-{clip_id}.srt"'},
    )


@app.put("/api/jobs/{job_id}/campaign")
def save_campaign(job_id: str, body: CampaignState = Body(...), member: Member = Depends(current_member)) -> dict[str, Any]:
    """The project's campaign preset and post text (disclosure, hashtags and
    each clip's caption), shown in the export queue's checklist."""
    check_id(job_id, "job id")
    _require_job(member, job_id)
    with _SELECTION_LOCK:
        job = _load_done_job(job_id)
        job.campaign = body.model_dump()
        _persist_job(job)
    return {"campaign": job.campaign,
            "lengthLimits": _job_length_limits(job.mode, job.clip_length, body.preset)}


# Declared before /api/clips/{job_id}/{filename}, which would match it.
@app.get("/api/clips/{clip_id}/alternatives")
def get_clip_alternatives(clip_id: str, member: Member = Depends(current_member)) -> dict[str, Any]:
    check_id(clip_id, "clip id")
    job_id = _job_id_of_clip(clip_id)
    _require_job(member, job_id)
    with _SELECTION_LOCK:
        job = _load_done_job(job_id)
        record = next((c for c in job.clips if c["id"] == clip_id), None)
        if record is None:
            raise HTTPException(404, "clip not found")
        items = clip_alternatives(job, record)
        undo = len(record.get("revisions") or [])
    groq_context.set_groq_keys(member.groq_key, member.groq_backup_key)
    # A ranking moment can't be re-cut by the clip finder (Regenerate is a
    # clip-mode action); its alternatives are the other ranked moments.
    can_find_new = job.mode != "ranking" and groq_llm.build_chat() is not None
    return {"alternatives": items, "canFindNew": can_find_new, "undoCount": undo}


@app.get("/api/clips/{job_id}/{filename}")
def get_clip(job_id: str, filename: str, member: Member = Depends(current_member)):
    # This path is what's persisted as each clip's downloadUrl, so it
    # stays stable regardless of where the bytes actually live — R2 or
    # local disk — and regardless of a presigned URL's expiry, since a
    # fresh one is generated per request here rather than stored.
    check_id(job_id, "job id")
    check_clip_filename(filename)
    _require_job(member, job_id)
    path = os.path.join(CLIPS_DIR, job_id, filename)
    if storage.is_enabled():
        key = storage.clip_key(job_id, filename)
        # clip_url() doesn't verify the object exists (a presigned URL is
        # just a signed request, not a lookup), so check first — otherwise
        # an upload that failed and fell back to the local copy would
        # still redirect to a 404 in the bucket instead of falling
        # through to that local copy below.
        if storage.clip_exists(key):
            url = storage.clip_url(key)
            if url is not None:
                # Lets the browser reuse the redirect for a few minutes
                # instead of asking again per video element; kept below a
                # cached presigned URL's minimum remaining life.
                return RedirectResponse(url, headers={"Cache-Control": f"private, max-age={CLIP_REDIRECT_MAX_AGE_S}"})
    if not os.path.exists(path):
        raise HTTPException(404, "clip not found")
    if filename.endswith(".jpg"):
        return FileResponse(path, media_type="image/jpeg")
    return FileResponse(path, media_type="video/mp4", filename=filename)


@app.patch("/api/clips/{clip_id}/style")
def update_style(clip_id: str, style: ClipStyle = Body(...), member: Member = Depends(current_member)) -> dict[str, Any]:
    record = _clip_for_style(clip_id, member)
    if record.get("pendingAction"):
        raise HTTPException(409, "This clip is being replaced. Wait for it to finish.")
    return _save_style(record, style)


class CaptionsBody(BaseModel):
    words: list[dict[str, Any]]


def _captions_reply(record: dict[str, Any]) -> dict[str, Any]:
    return {"words": record["spec"]["words"], "captionsEdited": record.get("wordsOriginal") is not None}


@app.put("/api/clips/{clip_id}/captions")
def save_captions(clip_id: str, body: CaptionsBody = Body(...), member: Member = Depends(current_member)) -> dict[str, Any]:
    record = _clip_for_style(clip_id, member)
    if record.get("pendingAction"):
        raise HTTPException(409, "This clip is being replaced. Wait for it to finish.")
    spec = record["spec"]
    try:
        words = captions.validate_words(body.words, window_duration(spec) or (spec["end"] - spec["start"]))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    words_original = record["wordsOriginal"] if record.get("wordsOriginal") is not None else spec["words"]
    new_spec = {**spec, "words": [w.model_dump() for w in words]}
    try:
        db.update_clip_checked(record["id"], {"spec": new_spec, "words_original": words_original})
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, "Couldn't save captions. Try again.") from e
    record["wordsOriginal"] = words_original  # kept from the first edit, for Reset
    record["spec"] = new_spec
    record["captionsEdited"] = record.get("wordsOriginal") is not None
    return _captions_reply(record)


@app.post("/api/clips/{clip_id}/captions/reset")
def reset_captions(clip_id: str, member: Member = Depends(current_member)) -> dict[str, Any]:
    record = _clip_for_style(clip_id, member)
    if record.get("pendingAction"):
        raise HTTPException(409, "This clip is being replaced. Wait for it to finish.")
    if record.get("wordsOriginal") is not None:
        new_spec = {**record["spec"], "words": record["wordsOriginal"]}
        try:
            db.update_clip_checked(record["id"], {"spec": new_spec, "words_original": None})
        except Exception as e:  # noqa: BLE001
            raise HTTPException(503, "Couldn't save captions. Try again.") from e
        record["spec"] = new_spec
        record["wordsOriginal"] = None
        record["captionsEdited"] = record.get("wordsOriginal") is not None
    return _captions_reply(record)


class BoundsBody(BaseModel):
    start: float
    end: float


def _bounds_reply(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "start": record["spec"]["start"],
        "end": record["spec"]["end"],
        "boundsEdited": record.get("boundsOriginal") is not None,
    }


def _apply_bounds(record: dict[str, Any], new_start: float, new_end: float, bounds_original: dict[str, float] | None) -> None:
    """Move the spec's window to new_start/new_end, shifting the record's
    source-time start/end by the same deltas, and persist. Shared by the
    PATCH and reset handlers, which differ only in what they pass here."""
    spec = record["spec"]
    old_start, old_end = spec["start"], spec["end"]
    new_spec = {**spec, "start": new_start, "end": new_end}
    new_record_start = record["start"] + (new_start - old_start)
    new_record_end = record["end"] + (new_end - old_end)
    fields = {
        "spec": new_spec,
        "bounds_original": bounds_original,
        "start_s": new_record_start,
        "end_s": new_record_end,
    }
    try:
        db.update_clip_checked(record["id"], fields)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, "Couldn't save the trim. Try again.") from e
    record["spec"] = new_spec
    record["boundsOriginal"] = bounds_original
    record["boundsEdited"] = bounds_original is not None
    record["start"] = new_record_start
    record["end"] = new_record_end
    record["startLabel"] = ingest.duration_label(new_record_start)
    record["endLabel"] = ingest.duration_label(new_record_end)
    record["durationLabel"] = ingest.duration_label(new_record_end - new_record_start)


@app.patch("/api/clips/{clip_id}/bounds")
def update_bounds(clip_id: str, body: BoundsBody = Body(...), member: Member = Depends(current_member)) -> dict[str, Any]:
    record = _clip_for_style(clip_id, member)
    spec = record["spec"]
    window = window_duration(spec)
    if window is None:
        raise HTTPException(409, "Re-run the video to trim this clip.")
    if record.get("pendingAction"):
        raise HTTPException(409, "This clip is being replaced. Wait for it to finish.")
    start, end = body.start, body.end
    if not (math.isfinite(start) and math.isfinite(end)) or not (0 <= start < end <= window + 1e-6):
        raise HTTPException(422, "That is outside the spare video.")
    length = end - start
    lo, hi = ((RANKING_MIN_CLIP_S, RANKING_MAX_CLIP_S) if _job_mode(_job_id_of_clip(clip_id)) == "ranking"
              else (MIN_CLIP_S, MAX_CLIP_S))
    if length < lo:
        raise HTTPException(422, f"Clips must be at least {lo:g} s.")
    if length > hi:
        raise HTTPException(422, f"Clips can be at most {hi:g} s.")
    start, end = round(start, 3), round(end, 3)
    bounds_original = record.get("boundsOriginal") or {"start": spec["start"], "end": spec["end"]}
    _apply_bounds(record, start, end, bounds_original)
    return _bounds_reply(record)


@app.post("/api/clips/{clip_id}/bounds/reset")
def reset_bounds(clip_id: str, member: Member = Depends(current_member)) -> dict[str, Any]:
    record = _clip_for_style(clip_id, member)
    if record.get("pendingAction"):
        raise HTTPException(409, "This clip is being replaced. Wait for it to finish.")
    original = record.get("boundsOriginal")
    if original is not None:
        _apply_bounds(record, original["start"], original["end"], None)
    return _bounds_reply(record)


def pick_alternate(
    alternates: list[dict[str, Any]], current: tuple[float, float], others: list[tuple[float, float]],
) -> int | None:
    """Index of the best saved runner-up (list is best first) that isn't
    substantially the clip it would replace, and doesn't clash with any of
    the job's other clips."""
    for i, a in enumerate(alternates):
        span = (a["start"], a["end"])
        if scoring.span_overlap(span, current) >= selection.SAME_MOMENT_OVERLAP:
            continue
        if any(scoring.span_overlap(span, o) >= scoring.MAX_OVERLAP for o in others):
            continue
        return i
    return None


def swaps_left(alternates: list[dict[str, Any]], clips: list[dict[str, Any]]) -> dict[str, int]:
    """For each clip, how many saved alternates Swap could actually use: not
    the same moment as that clip and not clashing with any other clip (the
    same test pick_alternate applies). A plain len(alternates) counts ones
    that every clip would refuse, so the button looked usable and then 409'd."""
    out: dict[str, int] = {}
    clips = [c for c in clips if c.get("start") is not None and c.get("end") is not None]
    for c in clips:
        current = (c["start"], c["end"])
        others = [(o["start"], o["end"]) for o in clips if o["id"] != c["id"]]
        n = 0
        for a in alternates:
            span = (a["start"], a["end"])
            if scoring.span_overlap(span, current) >= selection.SAME_MOMENT_OVERLAP:
                continue
            if any(scoring.span_overlap(span, o) >= scoring.MAX_OVERLAP for o in others):
                continue
            n += 1
        out[c["id"]] = n
    return out


def _status_clips(clips: list[dict[str, Any]], alternates: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Clips as the status endpoint sends them, each with its own swapsLeft,
    and the job-level count of alternates at least one clip could use."""
    left = swaps_left(alternates, clips)
    out = []
    for c in clips:
        api = _with_source_url(c)
        api["swapsLeft"] = left.get(c["id"], 0)
        out.append(api)
    usable = sum(1 for a in alternates if any(swaps_left([a], clips).values()))
    return out, (usable if clips else len(alternates))


def _load_done_job(job_id: str) -> Job:
    """The job, rebuilt from Supabase when it is not in memory. Caller holds
    _SELECTION_LOCK."""
    job = JOBS.get(job_id)
    if job is None:
        row = db.get_job(job_id)
        if row is None:
            raise HTTPException(404, "job not found")
        # Only installed into JOBS once it is known to be done, with its
        # clips loaded: a job whose worker died with the old process
        # must keep being reported by the status fallback as
        # interrupted, not as still processing.
        if row.get("status") != "done":
            raise HTTPException(409, "Clips can be changed once the video is done.")
        job = _job_from_row(row)
        new_clips = []
        for r in db.list_clips_for_job(job_id):
            c = _clip_row_to_api(r)
            _clear_orphaned_pending_action(r, c)
            new_clips.append(c)
        job.clips = new_clips
        JOBS[job_id] = job
    if job.status != "done":
        raise HTTPException(409, "Clips can be changed once the video is done.")
    return job


def _usable_alternate(a: dict[str, Any], current: tuple[float, float], others: list[tuple[float, float]]) -> bool:
    span = (a["start"], a["end"])
    if scoring.span_overlap(span, current) >= selection.SAME_MOMENT_OVERLAP:
        return False
    return all(scoring.span_overlap(span, o) < scoring.MAX_OVERLAP for o in others)


def _find_alternate(alternates: list[dict[str, Any]], choice: dict[str, float]) -> int | None:
    """Index of the alternate the Replace panel showed, matched by its span
    (indexes shift when another clip uses one up)."""
    for i, a in enumerate(alternates):
        if abs(a["start"] - choice["start"]) < 0.01 and abs(a["end"] - choice["end"]) < 0.01:
            return i
    return None


def _start_clip_action(clip_id: str, kind: str, member: Member, choice: dict[str, float] | None = None) -> dict[str, Any]:
    """kind: "swap" (the best saved alternate), "replace" (the alternate the
    user picked in the Replace panel, `choice`) or "regenerate" (a new take
    near this moment, one Groq call)."""
    check_id(clip_id, "clip id")
    job_id = _job_id_of_clip(clip_id)
    _require_job(member, job_id)
    with _SELECTION_LOCK:
        job = _load_done_job(job_id)
        record = next((c for c in job.clips if c["id"] == clip_id), None)
        if record is None:
            raise HTTPException(404, "clip not found")
        if not record.get("spec"):
            raise HTTPException(409, "This clip has no vertical version. Re-run the video.")
        if record.get("pendingAction"):
            raise HTTPException(409, "This clip is already being replaced.")
        if any(c.get("pendingAction") for c in job.clips if c["id"] != clip_id):
            raise HTTPException(409, "Another clip is being replaced. Wait for it to finish.")
        current = (record["start"], record["end"])
        others = [(c["start"], c["end"]) for c in job.clips if c["id"] != clip_id]
        if kind == "swap":
            if pick_alternate(job.alternates, current, others) is None:
                raise HTTPException(409, "No other moments left to swap in.")
        elif kind == "replace":
            i = _find_alternate(job.alternates, choice or {"start": -1, "end": -1})
            if i is None:
                raise HTTPException(409, "That moment is no longer available. Refresh the list.")
            if not _usable_alternate(job.alternates[i], current, others):
                raise HTTPException(409, "That moment overlaps another clip.")
        else:
            if job.mode == "ranking":
                raise HTTPException(409, "Ranking moments can't be re-found this way. Use Replace moment to pick another.")
            groq_context.set_groq_keys(member.groq_key, member.groq_backup_key)
            if groq_llm.build_chat() is None:
                raise HTTPException(409, "Finding a new take needs a Groq key. Add yours under Settings.")
        record["pendingAction"] = kind
        record["actionError"] = None
    try:
        db.update_clip(clip_id, {"pending_action": kind, "action_error": None})
    except Exception:
        record["pendingAction"] = None
        raise
    _start_thread(_run_clip_action, job, clip_id, kind, choice,
                  groq_key=member.groq_key, groq_backup_key=member.groq_backup_key)
    return {"clipId": clip_id, "pendingAction": kind}


def _delete_clip_media(job_id: str, filename: str, storage_key: str | None) -> None:
    """Best-effort removal of a clip segment's local file and R2 object.
    Never raises: a leftover file only costs space, while raising here
    would fail an action whose result is already saved."""
    try:
        if validation.CLIP_FILENAME_RE.fullmatch(filename or ""):
            path = os.path.join(CLIPS_DIR, job_id, filename)
            if os.path.exists(path):
                os.remove(path)
    except Exception as e:  # noqa: BLE001
        print(f"[clips] couldn't delete {job_id}/{filename}: {e}")
    try:
        if validation.CLIP_FILENAME_RE.fullmatch(filename or ""):
            for still in (storage.thumb_filename(filename), storage.shots_filename(filename)):
                thumb = os.path.join(CLIPS_DIR, job_id, still)
                if os.path.exists(thumb):
                    os.remove(thumb)
    except Exception as e:  # noqa: BLE001
        print(f"[clips] couldn't delete poster for {job_id}/{filename}: {e}")
    if storage_key:
        for key in (storage_key, storage.thumb_filename(storage_key), storage.shots_filename(storage_key)):
            try:
                storage.delete_clip(key)
            except Exception as e:  # noqa: BLE001
                print(f"[r2] couldn't delete {key}: {e}")


# Earlier versions kept per clip for Undo (their media is kept too).
MAX_REVISIONS = int(os.environ.get("HIGHLYTE_MAX_REVISIONS", "3"))
_REVISION_META = ("alternate", "kind", "at")


def _action_meta(job: Job) -> ingest.VideoMeta:
    """The job's video as SectionSource needs it, from what the job already
    saved: no yt-dlp call, so a replacement cuts from the cached download
    (data/cache, kept CACHE_TTL_DAYS / CACHE_MAX_GB). Falls back to ingest
    for jobs saved without a video id or duration."""
    meta = job.video_meta or {}
    video_id = meta.get("videoId") or projects.youtube_id(job.url)
    duration = float(meta.get("duration") or 0)
    if (video_id or uploads.is_upload(job.url)) and duration > 0:
        return ingest.VideoMeta(video_id=video_id or "", title=meta.get("title") or "", channel=meta.get("channel") or "",
                                duration=duration, audio_path="", thumbnail_url=None)
    return _ingest(job)


def _revision_snapshot(job_id: str, idx: int, record: dict[str, Any]) -> dict[str, Any]:
    """The clip as a row, everything Undo needs to put it back as it was,
    edits included."""
    row = {k: v for k, v in _clip_row(job_id, idx, record).items() if k not in ("id", "job_id", "idx")}
    row["words_original"] = record.get("wordsOriginal")
    row["bounds_original"] = record.get("boundsOriginal")
    return row


def _media_of(entry: dict[str, Any]) -> tuple[str, str | None]:
    """(file name, R2 key) of a clip record or a revision row."""
    path = entry.get("downloadUrl") or entry.get("download_path") or ""
    key = entry.get("storageKey") if "storageKey" in entry else entry.get("storage_key")
    return path.rsplit("/", 1)[-1], key


def _layout_allowed(layout: str, reframe: dict[str, Any]) -> bool:
    """Mirrors frontend utils/clipStyle.js layoutAllowed."""
    faces = len(reframe.get("faces") or [])
    if layout == "fit":
        return True
    if layout == "split":
        shots = reframe.get("shots") or []
        return any(sh.get("kind") == "two" for sh in shots) if shots else faces >= 2
    return faces >= 1


def preserved_style(old: dict[str, Any], new: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """A replaced clip keeps the look the user chose (captions, colours,
    fonts, shape, zoom, tighten, cutaways, and the layout when the new
    moment can use it). The hook title belongs to the moment, so it comes
    from the new clip."""
    out = {**new, **{k: v for k, v in old.items() if k not in ("layout", "hookTitle", "showHook")}}
    layout = old.get("layout")
    out["layout"] = layout if layout and _layout_allowed(layout, spec.get("reframe") or {}) else new["layout"]
    if out["layout"] == "split":
        out["captionPosition"] = "middle"
    out["hookTitle"] = new.get("hookTitle")
    out["showHook"] = bool(new.get("hookTitle")) and (old.get("showHook", True) or not old.get("hookTitle"))
    return out


def _run_clip_action(job: Job, clip_id: str, kind: str, choice: dict[str, float] | None = None) -> None:
    record = next((c for c in job.clips if c["id"] == clip_id), None)
    idx = int(clip_id.rsplit("-", 1)[1])
    verb = {"swap": "swap", "replace": "replace", "regenerate": "find a new take for"}.get(kind, "replace")

    def fail(message: str) -> None:
        if record is not None:
            record["pendingAction"] = None
            record["actionError"] = message
        db.update_clip(clip_id, {"pending_action": None, "action_error": message})

    picked_alt: dict[str, Any] | None = None
    new_record: dict[str, Any] | None = None
    prepared: clipprep.PreparedClip | None = None
    # The replacement is cut to its own file name / R2 key, so the current
    # clip keeps playing (and rendering) from untouched media until the new
    # one is committed, and a failure leaves it exactly as it was. Revision
    # numbers only grow (Undo never reuses one), so names never collide.
    revs = record.get("revisions") or [] if record is not None else []
    top = max([record.get("revision") or 0 if record is not None else 0] + [r.get("revision") or 0 for r in revs])
    new_revision = top + 1
    new_filename = clipprep.clip_filename(idx, new_revision)
    try:
        stored = db.get_transcript(job.id)
        if stored is None:
            fail("This video's transcript wasn't saved. Submit the video again.")
            return
        segs = [segment_from_dict(d) for d in stored["segments"]]
        current = (record["start"], record["end"])
        others = [(c["start"], c["end"]) for c in job.clips if c["id"] != clip_id]

        if kind in ("swap", "replace"):
            if kind == "replace" and choice is not None:
                alt_idx = _find_alternate(job.alternates, choice)
                if alt_idx is not None and not _usable_alternate(job.alternates[alt_idx], current, others):
                    alt_idx = None
            else:
                alt_idx = pick_alternate(job.alternates, current, others)
            if alt_idx is None:
                fail("No other moments left to swap in." if kind == "swap" else "That moment is no longer available.")
                return
            # Captured by value rather than by this index: removing by value
            # is cheap insurance against ever popping the wrong alternate.
            picked_alt = job.alternates[alt_idx]
            if job.mode == "ranking":
                # Ranking alternates carry their own label (the hook title).
                theme = ranking.theme_for((job.ranking or {}).get("theme") or "oops", (job.ranking or {}).get("prompt"))
                new_clip = ranking.alternate_to_clip(picked_alt, theme)
            else:
                new_clip = selection.alternate_to_clip(picked_alt)
                # Alternates were saved without a hook title (only the winners
                # got the titles call): one small call when a key is set.
                new_clip = selection.with_titles(new_clip)
        else:
            try:
                new_clip = selection.regenerate(segs, stored.get("loudness") or [], current, others,
                                                options=_selection_options(job, segs))
            except selection.SelectionFailed as e:
                fail(str(e))
                return
            if new_clip is None:
                fail("No better take found around this moment.")
                return

        try:
            meta = _action_meta(job)
        except Exception as e:  # noqa: BLE001
            fail(f"Couldn't fetch the video again: {e}.")
            return

        prepared = clipprep.prepare_clip(
            job_id=job.id, idx=idx, clip=new_clip, fetch_section=_section_source(job, meta, report=False),
            video_duration=meta.duration, segments=transcript.word_segments(segs),
            clips_dir=CLIPS_DIR, models_dir=MODELS_DIR, on_step=lambda s: None,
            revision=new_revision,
        )
        new_record = _clip_record(job.id, idx, new_clip, prepared, revision=new_revision,
                                  stream=job.content_type == "stream")
        new_record["style"] = preserved_style(record["style"], new_record["style"], new_record["spec"])
        # The old version, edits included, becomes a revision Undo can bring back.
        snapshot = {**_revision_snapshot(job.id, idx, record), "alternate": picked_alt, "kind": kind,
                    "at": datetime.now(timezone.utc).isoformat()}
        revisions = list(record.get("revisions") or []) + [snapshot]
        if MAX_REVISIONS > 0:
            pruned, revisions = revisions[:-MAX_REVISIONS], revisions[-MAX_REVISIONS:]
        else:
            pruned, revisions = revisions, []
        new_record["revisions"] = revisions
        fields = {k: v for k, v in _clip_row(job.id, idx, new_record).items() if k != "id"}
        fields |= {"words_original": None, "bounds_original": None, "pending_action": None, "action_error": None,
                   "revisions": revisions}
        db.update_clip_checked(clip_id, fields)
    except Exception as e:  # noqa: BLE001
        # Never committed: drop the half-made replacement; the old clip's
        # own file and object were never touched.
        _delete_clip_media(job.id, new_filename, prepared.storage_key if prepared is not None else None)
        fail(f"Couldn't {verb} this clip: {e}")
        return

    for pos, c in enumerate(job.clips):
        if c["id"] == clip_id:
            job.clips[pos] = new_record
            break
    # Revisions that fell off the end take their media with them, unless
    # something still kept points at the same file.
    in_use = {_media_of(new_record)} | {_media_of(r) for r in revisions}
    for old in pruned:
        media = _media_of(old)
        if media not in in_use and media[0]:
            _delete_clip_media(job.id, media[0], media[1])
    if job.mode == "ranking":
        # The new moment's label replaces the old one's.
        job.ranking.setdefault("labels", {})[clip_id] = new_record.get("hookTitle") or ""
    if picked_alt is not None:
        try:
            job.alternates.remove(picked_alt)
        except ValueError:
            pass  # already gone somehow; nothing left to remove
        _persist_job(job)


def clip_alternatives(job: Job, record: dict[str, Any], limit: int = 8) -> list[dict[str, Any]]:
    """What the Replace panel lists: the saved runners-up this clip could
    become (not the same moment, not clashing with the job's other clips),
    best first, with a way to preview each."""
    current = (record["start"], record["end"])
    others = [(c["start"], c["end"]) for c in job.clips if c["id"] != record["id"]]
    spec = record.get("spec") or {}
    seg_start = record["start"] - float(spec.get("start") or 0)
    seg_len = float((spec.get("source") or {}).get("duration") or 0)
    yt = projects.youtube_id(job.url)
    out: list[dict[str, Any]] = []
    for a in job.alternates:
        if not _usable_alternate(a, current, others):
            continue
        text = " ".join((a.get("text") or "").split())
        item = {
            "start": a["start"], "end": a["end"], "duration": round(a["end"] - a["start"], 1),
            "startLabel": ingest.duration_label(a["start"]),
            "text": text if len(text) <= 320 else text[:317].rstrip() + "…",
            "score": round(float(a.get("score") or 0), 1), "reason": a.get("reason") or "", "tag": a.get("tag") or "",
            "weak": "weak_pick" in (a.get("flags") or []),
        }
        if seg_len and seg_start - 0.01 <= a["start"] and a["end"] <= seg_start + seg_len + 0.01:
            # Inside this clip's own spare video: play that part of it.
            url = record.get("downloadUrl") or ""
            rev = record.get("revision") or 0
            item["preview"] = {"kind": "clip", "url": f"{url}?r={rev}" if rev else url,
                               "from": round(a["start"] - seg_start, 2), "to": round(a["end"] - seg_start, 2)}
        elif yt:
            item["preview"] = {"kind": "youtube",
                               "url": f"https://www.youtube-nocookie.com/embed/{yt}?start={int(a['start'])}&end={int(math.ceil(a['end']))}&autoplay=1"}
        out.append(item)
        if len(out) >= limit:
            break
    return out


class ReplaceBody(BaseModel):
    start: float
    end: float


@app.post("/api/clips/{clip_id}/replace")
def replace_clip(clip_id: str, body: ReplaceBody = Body(...), member: Member = Depends(current_member)) -> dict[str, Any]:
    return _start_clip_action(clip_id, "replace", member, {"start": body.start, "end": body.end})


@app.post("/api/clips/{clip_id}/undo")
def undo_clip(clip_id: str, member: Member = Depends(current_member)) -> dict[str, Any]:
    """Put back the version this clip had before its last replacement, edits
    included. The undone version's moment goes back on the alternates list."""
    check_id(clip_id, "clip id")
    job_id = _job_id_of_clip(clip_id)
    _require_job(member, job_id)
    idx = int(clip_id.rsplit("-", 1)[1])
    with _SELECTION_LOCK:
        job = _load_done_job(job_id)
        pos, record = next(((i, c) for i, c in enumerate(job.clips) if c["id"] == clip_id), (None, None))
        if record is None:
            raise HTTPException(404, "clip not found")
        if record.get("pendingAction"):
            raise HTTPException(409, "This clip is being replaced. Wait for it to finish.")
        revisions = list(record.get("revisions") or [])
        if not revisions:
            raise HTTPException(409, "Nothing to undo.")
        rev, rest = revisions[-1], revisions[:-1]
        row = {k: v for k, v in rev.items() if k not in _REVISION_META}
        try:
            db.update_clip_checked(clip_id, {**row, "revisions": rest, "pending_action": None, "action_error": None})
        except Exception as e:  # noqa: BLE001
            raise HTTPException(503, "Couldn't undo. Try again.") from e
        restored = _clip_row_to_api({**row, "id": clip_id, "job_id": job_id, "idx": idx, "revisions": rest})
        job.clips[pos] = restored
        undone_media = _media_of(record)
        if undone_media not in {_media_of(restored)} | {_media_of(r) for r in rest} and undone_media[0]:
            _delete_clip_media(job_id, undone_media[0], undone_media[1])
        alt = rev.get("alternate")
        changed = False
        if alt and _find_alternate(job.alternates, alt) is None:
            job.alternates.append(alt)
            job.alternates.sort(key=lambda a: float(a.get("score") or 0), reverse=True)
            changed = True
        if job.mode == "ranking":
            job.ranking.setdefault("labels", {})[clip_id] = restored.get("hookTitle") or ""
            changed = True
        if changed:
            _persist_job(job)
    return {"clipId": clip_id, "undoCount": len(rest)}


@app.post("/api/clips/{clip_id}/swap")
def swap_clip(clip_id: str, member: Member = Depends(current_member)) -> dict[str, Any]:
    return _start_clip_action(clip_id, "swap", member)


@app.post("/api/clips/{clip_id}/regenerate")
def regenerate_clip(clip_id: str, member: Member = Depends(current_member)) -> dict[str, Any]:
    return _start_clip_action(clip_id, "regenerate", member)


@app.post("/api/clips/{clip_id}/render")
def start_render(
    clip_id: str, style: ClipStyle = Body(...), member: Member = Depends(current_member),
    save_style: bool = Query(True),
) -> dict[str, Any]:
    """Render the clip in `style`. The export bar's extra shapes pass
    save_style=false: the same clip in another shape, without changing the
    style the clip is saved with."""
    record = _clip_for_style(clip_id, member)
    if record.get("pendingAction"):
        raise HTTPException(409, "This clip is being replaced. Wait for it to finish.")
    if RENDER_SERVICE is None:
        raise HTTPException(503, "Rendering not configured")
    if RENDER_MODE == "local":
        if _local_clip_path(record) is None and not (record.get("storageKey") and storage.is_enabled()):
            raise HTTPException(409, "This clip's video file is gone. Re-run the video.")
    elif not record.get("storageKey"):
        raise HTTPException(409, "This clip's source isn't in R2, which Lambda rendering needs.")
    if save_style:
        _save_style(record, style)
    try:
        words = [Word.model_validate(w) for w in record["spec"]["words"]]
    except (KeyError, TypeError, ValidationError):
        raise HTTPException(409, "This clip's captions can't be read. Re-run the video.")
    spec = record["spec"]
    return RENDER_SERVICE.request(clip_id, style, words, bounds=(spec["start"], spec["end"])).to_api()


def _get_render(render_id: str, member: Member) -> render.Render:
    check_id(render_id, "render id")
    if RENDER_SERVICE is None:
        raise HTTPException(503, "Rendering not configured")
    existing = RENDER_SERVICE.store.get(render_id)
    if existing is None:
        raise HTTPException(404, "render not found")
    # Checked before refresh() so another team can't even advance the render.
    _require_job(member, _job_id_of_clip(existing.clip_id))
    return RENDER_SERVICE.refresh(render_id)


def _open_render(r: render.Render):
    """The finished export's bytes: a local file or its R2 object."""
    if r.storage_key.startswith(render.LOCAL_KEY_PREFIX):
        return open(render.local_output_path(RENDERS_DIR, r.storage_key), "rb")
    return storage.open_object(r.storage_key)


def render_zip_name(r: render.Render) -> str:
    """highlyte-<clip>.mp4 for 9:16, highlyte-<clip>-4x5.mp4 and so on for
    other shapes, so one clip's shapes don't overwrite each other. A ranking
    video is highlyte-<job>-top<N>.mp4."""
    aspect = (r.style or {}).get("aspect") or "9:16"
    suffix = "" if aspect == "9:16" else "-" + aspect.replace(":", "x")
    if r.is_ranking:
        return f"highlyte-{_job_id_of_clip(r.clip_id)}-top{len((r.style or {}).get('order') or [])}{suffix}.mp4"
    return f"highlyte-{r.clip_id}{suffix}.mp4"


# Declared before /api/renders/{render_id} so "zip" isn't taken as an id.
@app.get("/api/renders/zip")
def renders_zip(ids: str = Query(...), member: Member = Depends(current_member)) -> StreamingResponse:
    render_ids = [i for i in ids.split(",") if i][:MAX_ZIP_RENDERS]
    renders = [_get_render(i, member) for i in render_ids]
    if not renders or any(r.status != "done" for r in renders):
        raise HTTPException(409, "all renders must be finished")
    # Spools to disk past 64 MB; mp4s are already compressed, so store them as-is.
    buf = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        srt_written: set[str] = set()
        for r in renders:
            with zf.open(render_zip_name(r), "w") as dest, contextlib.closing(_open_render(r)) as src:
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    dest.write(chunk)
            if r.clip_id in srt_written or r.is_ranking:
                continue  # one caption file per clip, whatever its shapes
            srt_written.add(r.clip_id)
            clip_record = _find_clip(r.clip_id)
            if clip_record is not None and clip_record.get("spec"):
                zf.writestr(f"highlyte-{r.clip_id}.srt", srt.build_srt(clip_record["spec"]))
    buf.seek(0)

    def stream():
        try:
            yield from iter(lambda: buf.read(1024 * 1024), b"")
        finally:
            buf.close()

    return StreamingResponse(
        stream(), media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="highlyte-clips.zip"'},
    )


@app.get("/api/renders/{render_id}")
def get_render(render_id: str, member: Member = Depends(current_member)) -> dict[str, Any]:
    return _get_render(render_id, member).to_api()


@app.get("/api/renders/{render_id}/file")
def get_render_file(render_id: str, member: Member = Depends(current_member)):
    r = _get_render(render_id, member)
    if r.status != "done" or not r.storage_key:
        raise HTTPException(409, "render not finished")
    if r.storage_key.startswith(render.LOCAL_KEY_PREFIX):
        path = render.local_output_path(RENDERS_DIR, r.storage_key)
        if not os.path.isfile(path):
            raise HTTPException(410, "This export's file is gone. Export it again.")
        return FileResponse(path, media_type="video/mp4", filename=render_zip_name(r))
    url = storage.clip_url(r.storage_key)
    if url is None:
        raise HTTPException(503, "R2 not configured")
    return RedirectResponse(url)



# --- ranking videos: the countdown editor and its export ----------------------

def ranking_view(mode: str, settings: dict[str, Any] | None, clips: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A ranking job's settings as the job page needs them: the countdown
    order (only clips that still exist; #N first), each entry's label and
    length, the moments left out, and the video's total length."""
    if mode != "ranking":
        return None
    r = dict(settings or {})
    by_id = {c["id"]: c for c in clips}
    order = [cid for cid in (r.get("order") or []) if cid in by_id]
    if not order and not r.get("order"):
        order = [c["id"] for c in clips]
    labels = r.get("labels") or {}
    entries = []
    for i, cid in enumerate(order):
        c = by_id[cid]
        spec = c.get("spec") or {}
        length = float(spec.get("end", c.get("end", 0)) or 0) - float(spec.get("start", c.get("start", 0)) or 0)
        label = labels.get(cid)
        entries.append({"clipId": cid, "rank": len(order) - i,
                        "label": (c.get("hookTitle") or "") if label is None else label,
                        "lengthS": round(max(0.0, length), 2)})
    total = ranking.total_seconds([e["lengthS"] for e in entries], bool(r.get("showIntro", True)),
                                  bool(r.get("showOutro", False)))
    return {
        "title": r.get("title") or "", "theme": r.get("theme") or "oops", "prompt": r.get("prompt"),
        "count": r.get("count") or len(order), "aspect": r.get("aspect") or "9:16",
        "showIntro": bool(r.get("showIntro", True)), "showOutro": bool(r.get("showOutro", False)),
        "outroText": r.get("outroText") if r.get("outroText") is not None else RANKING_DEFAULT_OUTRO,
        "showLabels": bool(r.get("showLabels", True)), "captionPreset": r.get("captionPreset") or "own",
        "order": order, "removed": [c["id"] for c in clips if c["id"] not in order], "entries": entries,
        "labels": {cid: e["label"] for cid, e in zip(order, entries)},
        "totalS": total, "shortsWarnS": ranking.SHORTS_WARN_S, "maxTotalS": ranking.MAX_TOTAL_S,
        "maxEntries": ranking.MAX_COUNT, "report": r.get("report"),
        "timing": {"introS": ranking.INTRO_S, "cardS": ranking.CARD_S, "overlapS": ranking.CARD_OVERLAP_S,
                   "outroS": ranking.OUTRO_S},
    }


class RankingEdit(BaseModel):
    """Changes from the ranking editor; fields left out stay as they are."""
    title: str | None = Field(None, max_length=80)
    order: list[str] | None = Field(None, max_length=ranking.MAX_COUNT)
    labels: dict[str, str] | None = None
    aspect: RankingAspect | None = None
    showIntro: bool | None = None
    showOutro: bool | None = None
    outroText: str | None = Field(None, max_length=80)
    showLabels: bool | None = None
    # One caption preset for every entry, or "own" for each clip's own.
    captionPreset: CaptionPreset | Literal["own"] | None = None


def _apply_ranking_edit(job: Job, body: RankingEdit) -> None:
    r = job.ranking
    ids = {c["id"] for c in job.clips}
    if body.order is not None:
        if not body.order:
            raise HTTPException(422, "Keep at least one moment in the ranking.")
        if len(set(body.order)) != len(body.order) or any(cid not in ids for cid in body.order):
            raise HTTPException(422, "That order doesn't match this project's moments. Refresh and try again.")
        r["order"] = list(body.order)
    if body.labels is not None:
        labels = dict(r.get("labels") or {})
        for cid, text in body.labels.items():
            if cid not in ids:
                raise HTTPException(422, "That label is for a moment this project doesn't have.")
            labels[cid] = " ".join(text.split())[:60]
        r["labels"] = labels
    if body.title is not None:
        r["title"], r["titleAuto"] = " ".join(body.title.split())[:80], False
    for key in ("aspect", "showIntro", "showOutro", "showLabels", "captionPreset"):
        value = getattr(body, key)
        if value is not None:
            r[key] = value
    if body.outroText is not None:
        r["outroText"] = " ".join(body.outroText.split())[:80]


def _ranking_job(job_id: str, member: Member) -> Job:
    check_id(job_id, "job id")
    _require_job(member, job_id)
    job = _load_done_job(job_id)
    if job.mode != "ranking":
        raise HTTPException(409, "This project isn't a ranking video.")
    return job


@app.put("/api/jobs/{job_id}/ranking")
def save_ranking(job_id: str, body: RankingEdit = Body(...), member: Member = Depends(current_member)) -> dict[str, Any]:
    with _SELECTION_LOCK:
        job = _ranking_job(job_id, member)
        _apply_ranking_edit(job, body)
        _persist_job(job)
        return ranking_view(job.mode, job.ranking, job.clips)


@app.post("/api/jobs/{job_id}/ranking/render")
def render_ranking(job_id: str, body: RankingEdit | None = Body(None),
                   member: Member = Depends(current_member)) -> dict[str, Any]:
    """Render the whole countdown as one video (Remotion "Ranking"
    composition), after saving any edits sent with it. Polled and downloaded
    like any other export (/api/renders/{id})."""
    with _SELECTION_LOCK:
        job = _ranking_job(job_id, member)
        if body is not None:
            _apply_ranking_edit(job, body)
            _persist_job(job)
        view = ranking_view(job.mode, job.ranking, job.clips)
        by_id = {c["id"]: c for c in job.clips}
        order = view["order"]
        if not order:
            raise HTTPException(422, "Keep at least one moment in the ranking.")
        for cid in order:
            record = by_id[cid]
            if record.get("pendingAction"):
                raise HTTPException(409, "A moment is being replaced. Wait for it to finish.")
            if not record.get("spec"):
                raise HTTPException(409, "A moment has no video. Re-run the video.")
        if view["totalS"] > ranking.MAX_TOTAL_S:
            raise HTTPException(422, f"The video would be {view['totalS']:.0f} s long; the most is "
                                     f"{ranking.MAX_TOTAL_S:.0f} s. Remove or trim a moment.")
        if RENDER_SERVICE is None:
            raise HTTPException(503, "Rendering not configured")
        for cid in order:
            record = by_id[cid]
            if RENDER_MODE == "local":
                if _local_clip_path(record) is None and not (record.get("storageKey") and storage.is_enabled()):
                    raise HTTPException(409, "A moment's video file is gone. Re-run the video.")
            elif not record.get("storageKey"):
                raise HTTPException(409, "A moment's source isn't in R2, which Lambda rendering needs.")
        settings = {k: view[k] for k in ("title", "aspect", "showIntro", "showOutro", "outroText", "showLabels",
                                         "captionPreset", "order", "labels")}
        settings["accent"] = RANKING_ACCENT
        # Any clip row of the job anchors the render (renders.clip_id must be a clip).
        anchor = job.clips[0]["id"]
        build = _build_ranking_props_local if RENDER_MODE == "local" else _build_ranking_props
        try:
            props, _ = build(anchor, settings)
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e
    out = RENDER_SERVICE.request_ranking(anchor, settings, render.ranking_hash(props)).to_api()
    return {**out, "totalS": view["totalS"]}

