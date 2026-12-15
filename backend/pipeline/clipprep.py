"""Everything that happens to one clip after it's picked: download its
padded 16:9 segment (only that part of the video, never the whole thing), time its words, analyse faces, upload the segment,
and describe the result as a ClipSpec. The renderer (Remotion) draws the
final 9:16 short from that spec; no finished video is made here. The
segment carries a spare window either side of the clip (SEGMENT_PAD_S, 20 s
by default), so trimming and extending in the editor never need a re-cut.
"""
from __future__ import annotations

import os
import traceback
from dataclasses import dataclass
from typing import Callable

from .. import storage
from ..spec import ClipSpec, Source
from . import cut, cutdetect, face_detect, reframe, shots, words
from .selection import Clip
from .transcript import TranscriptSegment

# Spare source video either side of the clip: nudges and "include the
# next sentence" stay inside it, so they never need a re-cut.
SEGMENT_PAD_S = float(os.environ.get("HIGHLYTE_SEGMENT_PAD_S", "20"))

# A face must show within this long of the clip start, or the clip gets a
# "No face at start" QA flag.
FACE_START_S = 1.0


@dataclass
class PreparedClip:
    spec: ClipSpec
    storage_key: str | None
    face_at_start: bool | None = None
    filename: str | None = None


def clip_filename(idx: int, revision: int = 0) -> str:
    """The segment's file name (and R2 key suffix). Revision 0 keeps the
    original clip_{idx}.mp4, so clips made before Swap/Regenerate existed
    still resolve; a replacement gets its own name, so preparing it never
    touches the file or object the current clip still points at."""
    return f"clip_{idx}.mp4" if revision <= 0 else f"clip_{idx}_r{revision}.mp4"


def segment_bounds(clip_start: float, clip_end: float, video_duration: float) -> tuple[float, float]:
    seg_start = max(0.0, clip_start - SEGMENT_PAD_S)
    seg_end = clip_end + SEGMENT_PAD_S
    if video_duration:
        seg_end = min(seg_end, video_duration)
    return seg_start, seg_end


def make_poster(segment_path: str, at_s: float) -> str | None:
    """The clip card's still image, next to the segment. Best effort: a
    card without one just shows a plain play button."""
    out = os.path.join(os.path.dirname(segment_path), storage.thumb_filename(os.path.basename(segment_path)))
    try:
        return cut.make_thumbnail(segment_path, at_s, out)
    except Exception as e:  # noqa: BLE001
        print(f"[poster] failed for {segment_path}: {e}")
        return None


SHOT_POSTER_W, SHOT_POSTER_H = 72, 128   # 9:16, like the render's cover-cropped background
SHOT_POSTER_BLUR = 4.0                    # sigma, in poster pixels
MAX_SHOT_POSTERS = 60


def make_shot_posters(segment_path: str, reframe_result) -> str | None:
    """One blurred, centre-cropped 9:16 still per shot (from its middle),
    side by side in clip_N.shots.jpg. The browser preview can't run a second
    blurred video behind fit frames, and the single clip poster showed the
    wrong picture behind B-roll; this strip gives each shot its own. Sets
    each shot's `poster` index and `reframe.posters`. Best effort."""
    shots_ = reframe_result.shots
    if not shots_ or len(shots_) > MAX_SHOT_POSTERS:
        return None
    out = os.path.join(os.path.dirname(segment_path), storage.shots_filename(os.path.basename(segment_path)))
    try:
        import cv2
        import numpy as np

        cap = cv2.VideoCapture(segment_path)
        stills = []
        try:
            for sh in shots_:
                cap.set(cv2.CAP_PROP_POS_MSEC, (sh.start + sh.end) / 2 * 1000.0)
                ok, frame = cap.read()
                if not ok:
                    raise RuntimeError(f"no frame at {(sh.start + sh.end) / 2:.2f}s")
                h, w = frame.shape[:2]
                cw = min(w, int(h * 9 / 16))
                x0 = (w - cw) // 2
                small = cv2.resize(frame[:, x0:x0 + cw], (SHOT_POSTER_W, SHOT_POSTER_H), interpolation=cv2.INTER_AREA)
                stills.append(cv2.GaussianBlur(small, (0, 0), SHOT_POSTER_BLUR))
        finally:
            cap.release()
        if not cv2.imwrite(out, np.hstack(stills), [cv2.IMWRITE_JPEG_QUALITY, 80]):
            raise RuntimeError("could not write the strip")
    except Exception as e:  # noqa: BLE001
        print(f"[poster] shot strip failed for {segment_path}: {e}")
        return None
    for i, sh in enumerate(shots_):
        sh.poster = i
    reframe_result.posters = len(shots_)
    return out


def _reframe(path: str, fps: float, frames, times, thumbs, duration: float):
    """Frame-accurate shots (cutdetect) when the frame scan works, else the
    older 5 fps sample cuts."""
    try:
        scan = cutdetect.scan(path, fps)
        end = scan.times[-1] + 1.0 / fps if scan.times else duration
        return reframe.analyze_exact(frames, times, cutdetect.cut_times(scan), round(end, 4), scan)
    except Exception as e:  # noqa: BLE001
        print(f"[cutdetect] frame scan failed for {path}, using sampled cuts: {e}")
        return reframe.analyze(frames, times, shots.cut_times(thumbs, times))


def prepare_clip(
    *,
    job_id: str,
    idx: int,
    clip: Clip,
    fetch_section: Callable[[float, float, str], str],
    video_duration: float,
    segments: list[TranscriptSegment],
    clips_dir: str,
    models_dir: str,
    on_step: Callable[[str], None],
    revision: int = 0,
) -> PreparedClip:
    clip_id = f"{job_id}-{idx}"
    filename = clip_filename(idx, revision)
    local_path = os.path.join(clips_dir, job_id, filename)
    seg_start, seg_end = segment_bounds(clip.start, clip.end, video_duration)
    offset = clip.start - seg_start
    duration = clip.end - clip.start

    on_step("downloading")
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    raw_path = os.path.join(os.path.dirname(local_path), os.path.splitext(filename)[0] + ".src.mp4")
    try:
        # Starts exactly at seg_start (the download re-encodes at the cut),
        # so `offset` below is where the clip begins inside it.
        fetch_section(seg_start, seg_end, raw_path)
        on_step("cutting")
        # Streaming settings (keyframe every second, index up front) for
        # the browser preview and Lambda chunks.
        cut.reencode_segment(raw_path, local_path)
    finally:
        if os.path.exists(raw_path):
            os.remove(raw_path)
    width, height, fps = cut.probe_video(local_path)
    silences = cut.detect_silences(local_path)
    try:
        peaks = cut.audio_peaks(local_path)
    except Exception as e:  # noqa: BLE001
        print(f"[peaks] waveform failed for {filename}: {e}")
        peaks = []
    thumb_path = make_poster(local_path, offset)

    on_step("timing captions")
    clip_word_list = words.clip_words(segments, seg_start, seg_end, clip.emphasis)

    on_step("framing")
    face_at_start: bool | None = None
    try:
        frames, times, thumbs = face_detect.sample_detections(local_path, face_detect.ensure_model(models_dir))
        opening = [f for t, f in zip(times, frames) if offset <= t <= offset + FACE_START_S]
        face_at_start = any(len(f) > 0 for f in opening) if opening else None
        reframe_result = _reframe(local_path, fps, frames, times, thumbs, seg_end - seg_start)
    except Exception as e:  # noqa: BLE001
        print(f"[reframe] face analysis failed for {clip_id}, using fit: {e}")
        traceback.print_exc()
        reframe_result = reframe.fallback()
    shots_path = make_shot_posters(local_path, reframe_result)

    on_step("uploading")
    storage_key = None
    if storage.is_enabled():
        try:
            key = storage.clip_key(job_id, filename)
            storage.upload_clip(local_path, key)
            os.remove(local_path)
            storage_key = key
        except Exception as e:  # noqa: BLE001
            print(f"[r2] upload failed for {job_id}/{filename}, keeping local copy: {e}")
        for still in (thumb_path, shots_path):
            if still is None:
                continue
            try:
                storage.upload_thumb(still, storage.clip_key(job_id, os.path.basename(still)))
                os.remove(still)
            except Exception as e:  # noqa: BLE001
                print(f"[r2] poster upload failed for {job_id}/{os.path.basename(still)}, keeping local copy: {e}")

    spec = ClipSpec(
        version=2,
        clipId=clip_id,
        source=Source(url="", width=width, height=height, fps=fps, duration=round(seg_end - seg_start, 3)),
        start=round(offset, 3),
        end=round(offset + duration, 3),
        words=clip_word_list,
        wordsApprox=False,
        hookTitle=clip.hook_title,
        viralityScore=max(0.0, min(10.0, round(clip.score, 1))),
        reframe=reframe_result,
        silences=silences,
        peaks=peaks,
    )
    return PreparedClip(spec=spec, storage_key=storage_key, face_at_start=face_at_start, filename=filename)
