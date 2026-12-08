"""Frame-accurate camera cuts (Phase 2).

Face sampling runs at 5 fps, so cuts found from those samples are only
known to within 0.2 s, and the layout used to switch at the midpoint
between two samples: up to three frames of the new shot were drawn with the
old shot's framing (B-roll cropped to where a face had been, or a face
shot letterboxed) before the switch. Here every frame is decoded by ffmpeg
at 32x18 grayscale, a cut is placed on the first frame of the new shot, and
its time is snapped to the frame grid the renderer draws on (k / fps).

Hard cuts: one frame differs from the previous one far more than the
frames around it. Dissolves and fades: no single frame jumps, but the
picture a third of a second apart has changed while it was steady before
and after; the cut goes in the middle of the change.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

import numpy as np

THUMB_W, THUMB_H = 32, 18
# Mean absolute change of a 0..1 grayscale thumbnail. Ordinary movement
# changes one frame by ~0.005-0.02; real cuts by 0.15-0.3 (see shots.py).
HARD_THRESHOLD = 0.08
# A frame must also change this many times more than the median frame
# around it, so fast gameplay or a moving camera doesn't read as cuts.
HARD_RATIO = 4.0
LOCAL_WINDOW_S = 0.5
GRADUAL_SPAN_S = 0.33     # compare frames this far apart for dissolves
GRADUAL_THRESHOLD = 0.15
STEADY_THRESHOLD = 0.04   # before and after a dissolve the picture is steady
MIN_GAP_S = 0.25          # two cuts closer than this are one transition
MAX_GRADUAL_S = 1.5       # a slower change is camera movement, not a dissolve

_PTS_RE = re.compile(r"pts_time:\s*([-\d.]+)")


@dataclass
class FrameScan:
    thumbs: np.ndarray        # (n, THUMB_H, THUMB_W) float32 in 0..1
    times: list[float]        # each frame's start, snapped to k / fps
    fps: float


def snap(t: float, fps: float) -> float:
    return round(round(t * fps) / fps, 4)


def scan(video_path: str, fps: float) -> FrameScan:
    """Every frame of the video as a tiny grayscale thumbnail with its
    presentation time (ffmpeg showinfo), snapped to the k / fps grid."""
    cmd = [
        "ffmpeg", "-hide_banner", "-nostats", "-loglevel", "info", "-i", video_path, "-map", "0:v:0",
        "-vf", f"scale={THUMB_W}:{THUMB_H}:flags=area,format=gray,showinfo",
        "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=True)
    size = THUMB_W * THUMB_H
    n = len(proc.stdout) // size
    thumbs = np.frombuffer(proc.stdout[: n * size], dtype=np.uint8).reshape(n, THUMB_H, THUMB_W)
    pts = [float(m.group(1)) for m in _PTS_RE.finditer(proc.stderr.decode("utf-8", "replace"))]
    if len(pts) != n:
        pts = [i / fps for i in range(n)]   # no usable timestamps: assume constant frame rate
    return FrameScan(thumbs.astype(np.float32) / 255.0, [snap(t, fps) for t in pts], fps)


def frame_diffs(thumbs: np.ndarray) -> np.ndarray:
    """diff[i] = change from frame i-1 to frame i (diff[0] = 0)."""
    if len(thumbs) < 2:
        return np.zeros(len(thumbs), dtype=np.float32)
    d = np.abs(thumbs[1:] - thumbs[:-1]).mean(axis=(1, 2))
    return np.concatenate([[0.0], d]).astype(np.float32)


def hard_cuts(thumbs: np.ndarray, fps: float) -> list[int]:
    d = frame_diffs(thumbs)
    w = max(2, int(round(LOCAL_WINDOW_S * fps)))
    out: list[int] = []
    for i in range(1, len(d)):
        if d[i] <= HARD_THRESHOLD:
            continue
        around = np.concatenate([d[max(1, i - w):i], d[i + 1:i + 1 + w]])
        local = float(np.median(around)) if len(around) else 0.0
        if d[i] < HARD_RATIO * local:
            continue
        if d[i] < d[max(1, i - 2):i + 3].max():   # the biggest jump of a 2-frame transition
            continue
        out.append(i)
    return out


def gradual_cuts(thumbs: np.ndarray, fps: float, hard: list[int]) -> list[int]:
    """Middles of dissolves and fades: steady, then a change spread over a
    few frames (up to MAX_GRADUAL_S), then steady again, with no hard cut
    inside. The cut goes on the frame halfway between the two pictures."""
    k = max(2, int(round(GRADUAL_SPAN_S * fps)))
    n = len(thumbs)
    if n < 3 * k:
        return []

    def change(a: int, b: int) -> float:
        return float(np.abs(thumbs[b] - thumbs[a]).mean())

    span = [change(i - k, i) if i >= k else 0.0 for i in range(n)]
    out: list[int] = []
    i = k
    while i < n:
        if span[i] <= GRADUAL_THRESHOLD:
            i += 1
            continue
        j = i
        while j + 1 < n and span[j + 1] > GRADUAL_THRESHOLD:
            j += 1
        start, end = max(0, i - k), j          # the change happens inside [start, end]
        i = j + 1
        if end - start > MAX_GRADUAL_S * fps or any(start <= h <= end for h in hard):
            continue
        before, after = max(0, start - k), min(n - 1, end + k)
        if change(before, start) > STEADY_THRESHOLD or change(end, after) > STEADY_THRESHOLD:
            continue
        if change(start, end) <= GRADUAL_THRESHOLD:
            continue
        a, b = thumbs[start], thumbs[end]
        mid = min(range(start, end + 1),
                  key=lambda m: abs(float(np.abs(thumbs[m] - a).mean()) - float(np.abs(thumbs[m] - b).mean())))
        out.append(mid)
    return out


def cut_frames(thumbs: np.ndarray, fps: float) -> list[int]:
    """Frame indices that start a new shot, in order."""
    hard = hard_cuts(thumbs, fps)
    allc = sorted(set(hard) | set(gradual_cuts(thumbs, fps, hard)))
    gap = max(1, int(round(MIN_GAP_S * fps)))
    out: list[int] = []
    for i in allc:
        if out and i - out[-1] < gap:
            continue
        out.append(i)
    return out


def cut_times(scan_: FrameScan) -> list[float]:
    """Start times (k / fps) of the first frame of each new shot."""
    return [scan_.times[i] for i in cut_frames(scan_.thumbs, scan_.fps)]


def mean_thumb(scan_: FrameScan, start: float, end: float) -> np.ndarray | None:
    """The average thumbnail of the frames in [start, end); None if none."""
    idx = [i for i, t in enumerate(scan_.times) if start <= t < end]
    if not idx:
        return None
    return scan_.thumbs[idx].mean(axis=0)
