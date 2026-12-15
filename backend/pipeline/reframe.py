"""Face-track logic for vertical reframing — pure functions, no video I/O
(face_detect.py produces the per-frame detections this module consumes).

Pipeline: per-sample face detections -> split into shots at camera cuts ->
tracks (a face followed across samples by horizontal position, restarting
at each shot) -> keep the main tracks -> smooth them -> work out who is
talking when (jaw movement) -> pick an automatic layout.
Everything the renderer needs is stored for every layout, so the team
can switch layouts in the preview without re-running analysis.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from . import shots as shot_ranges
from ..spec import FaceTrack, LayoutKind, Reframe, Shot, SpeakerTurn, TrackPoint

# A detection joins the track whose last position is within this much
# horizontal distance (fraction of frame width); otherwise it starts a new one.
MATCH_MAX_JUMP = 0.15
MIN_TRACK_PRESENCE = 0.10
MAX_TRACKS = 4
SMOOTH_WINDOW = 5  # samples (1 s at 5 fps)
# Crop centre only moves when the smoothed position shifts more than this,
# so small head movements don't make the frame wobble.
DEAD_ZONE = 0.02
ACTIVITY_WINDOW_S = 1.0
# Jaw-openness standard deviation below this counts as "not talking".
MIN_ACTIVITY = 0.01
MIN_HOLD_S = 1.5
FIT_MIN_FACE_FRACTION = 0.40
FIT_MIN_FACE_AREA = 0.03
# Lower than FIT_MIN_FACE_AREA: a wide two-person shot's faces (~0.03) must
# not be mistaken for a tiny webcam-corner face in a screen share (~0.0025).
FIT_MIN_FACE_AREA_SHOTS = 0.01
TWO_FACE_PRESENCE = 0.50


@dataclass
class Detection:
    cx: float
    cy: float
    w: float
    h: float
    jaw: float


@dataclass
class _Track:
    id: int
    points: list[tuple[float, Detection]] = field(default_factory=list)


def build_tracks(frames: list[list[Detection]], times: list[float]) -> list[_Track]:
    tracks: list[_Track] = []
    next_id = 0
    for t, dets in zip(times, frames):
        used: set[int] = set()
        for d in sorted(dets, key=lambda d: -(d.w * d.h)):
            best: _Track | None = None
            best_dist = MATCH_MAX_JUMP
            for tr in tracks:
                if tr.id in used:
                    continue
                dist = abs(tr.points[-1][1].cx - d.cx)
                if dist <= best_dist:
                    best, best_dist = tr, dist
            if best is None:
                best = _Track(id=next_id)
                next_id += 1
                tracks.append(best)
            best.points.append((t, d))
            used.add(best.id)
    return tracks


def keep_main_tracks(tracks: list[_Track], n_samples: int) -> list[_Track]:
    if n_samples == 0:
        return []
    kept = [tr for tr in tracks if len(tr.points) / n_samples >= MIN_TRACK_PRESENCE]
    kept.sort(key=lambda tr: len(tr.points), reverse=True)
    kept = kept[:MAX_TRACKS]
    for new_id, tr in enumerate(kept):
        tr.id = new_id
    return kept


def smooth(points: list[tuple[float, Detection]]) -> list[TrackPoint]:
    out: list[TrackPoint] = []
    half = SMOOTH_WINDOW // 2
    last_cx: float | None = None
    for i, (t, _) in enumerate(points):
        window = [d for _, d in points[max(0, i - half): i + half + 1]]
        cx = sum(d.cx for d in window) / len(window)
        if last_cx is not None and abs(cx - last_cx) < DEAD_ZONE:
            cx = last_cx
        last_cx = cx
        out.append(TrackPoint(
            t=round(t, 3),
            cx=round(cx, 4),
            cy=round(sum(d.cy for d in window) / len(window), 4),
            w=round(sum(d.w for d in window) / len(window), 4),
            h=round(sum(d.h for d in window) / len(window), 4),
        ))
    return out


def speaker_timeline(tracks: list[_Track], times: list[float]) -> list[SpeakerTurn]:
    """Change points of who is talking, judged by how much each face's jaw
    moves in a 1 s window. Turns shorter than MIN_HOLD_S are absorbed into
    the previous turn so the crop doesn't flick between speakers."""
    if not tracks or not times:
        return []
    main = tracks[:2]
    if len(main) < 2:
        return [SpeakerTurn(t=0.0, faceId=main[0].id)]

    current = main[0].id
    raw: list[tuple[float, int]] = []
    for t in times:
        best_id, best_act = None, MIN_ACTIVITY
        for tr in main:
            jaws = [d.jaw for pt, d in tr.points if abs(pt - t) <= ACTIVITY_WINDOW_S / 2]
            if len(jaws) < 2:
                continue
            act = statistics.pstdev(jaws)
            if act > best_act:
                best_id, best_act = tr.id, act
        if best_id is not None:
            current = best_id
        raw.append((t, current))

    turns: list[tuple[float, int]] = []
    for t, fid in raw:
        if not turns or turns[-1][1] != fid:
            turns.append((t, fid))

    held: list[tuple[float, int]] = []
    for i, (t, fid) in enumerate(turns):
        next_t = turns[i + 1][0] if i + 1 < len(turns) else float("inf")
        if held and next_t - t < MIN_HOLD_S:
            continue  # too short: the previous speaker keeps the frame
        if held and held[-1][1] == fid:
            continue
        held.append((t, fid))

    return [SpeakerTurn(t=0.0 if i == 0 else round(t, 3), faceId=fid) for i, (t, fid) in enumerate(held)]


def _needs_fit(frames: list[list[Detection]], tracks: list[_Track]) -> bool:
    n = len(frames)
    if n == 0 or not tracks:
        return True
    face_fraction = sum(1 for dets in frames if dets) / n
    main_area = statistics.median(d.w * d.h for _, d in tracks[0].points)
    return face_fraction < FIT_MIN_FACE_FRACTION or main_area < FIT_MIN_FACE_AREA


def choose_layout(
    frames: list[list[Detection]], tracks: list[_Track], timeline: list[SpeakerTurn]
) -> LayoutKind:
    if _needs_fit(frames, tracks):
        return "fit"
    n = len(frames)
    frequent = [tr for tr in tracks if len(tr.points) / n >= TWO_FACE_PRESENCE]
    if len(frequent) >= 2:
        return "speaker" if len(timeline) > 1 else "split"
    return "follow"


def _shot_kind(tracks: list[_Track], n_samples: int) -> tuple[str, list[int]]:
    if not tracks:
        return "none", []
    largest_area = max(statistics.median(d.w * d.h for _, d in tr.points) for tr in tracks)
    if largest_area < FIT_MIN_FACE_AREA_SHOTS:
        return "none", []
    frequent = [tr for tr in tracks if len(tr.points) / n_samples >= TWO_FACE_PRESENCE]
    if len(frequent) >= 2:
        pair = sorted(frequent[:2], key=lambda tr: statistics.median(d.cx for _, d in tr.points))
        return "two", [tr.id for tr in pair]
    return "one", [(frequent or tracks)[0].id]


def choose_auto(
    frames: list[list[Detection]], tracks: list[_Track], shots: list[Shot], speaker_switches: bool
) -> LayoutKind:
    n = len(frames)
    if n == 0 or not tracks:
        return "fit"
    face_fraction = sum(1 for dets in frames if dets) / n
    largest_area = max(statistics.median(d.w * d.h for _, d in tr.points) for tr in tracks)
    if face_fraction < FIT_MIN_FACE_FRACTION or largest_area < FIT_MIN_FACE_AREA_SHOTS:
        return "fit"
    total = sum(s.end - s.start for s in shots) or 1.0
    two = sum(s.end - s.start for s in shots if s.kind == "two")
    if two / total >= 0.5:
        return "split"
    if speaker_switches:
        return "speaker"
    return "follow"


# Phase 2, frame-accurate shots (cutdetect.py):
# a shot shorter than this joins the previous one (a flash or a transition
# frame, too short to reframe for).
MIN_EXACT_SHOT_S = 0.3
# Two shots whose pictures (mean thumbnails either side of the cut) differ
# less than this are the same camera: a flash, a lighting change.
SAME_SCENE = 0.04
# A no-face shot this close to its neighbour's picture, with fewer face
# samples than NONE_MIN_SAMPLES, is the same shot where the detector
# blinked (motion blur, a hand over the face), not a cutaway.
SAME_SCENE_LOOSE = 0.08
NONE_MIN_SAMPLES = 3
SCENE_PROBE_S = 0.5


def _shots_from_ranges(frames: list[list[Detection]], times: list[float],
                       ranges: list[tuple[int, int, float, float]]):
    """Tracks, timeline and shots for shot ranges (i0, i1, start, end):
    samples [i0, i1) belong to the shot from `start` to `end` seconds."""
    all_tracks: list[_Track] = []
    timeline: list[SpeakerTurn] = []
    shots: list[Shot] = []
    speaker_switches = False
    for i0, i1, start, end in ranges:
        ts = times[i0:i1]
        tracks = keep_main_tracks(build_tracks(frames[i0:i1], ts), len(ts)) if ts else []
        base = len(all_tracks)
        for tr in tracks:
            tr.id += base  # ids unique across the whole clip
        kind, face_ids = _shot_kind(tracks, len(ts)) if ts else ("none", [])
        shots.append(Shot(start=round(start, 4), end=round(end, 4), kind=kind, faceIds=face_ids))
        turns = speaker_timeline(tracks, ts)
        if kind == "two" and len(turns) > 1:
            speaker_switches = True
        for turn in turns:
            t = start if turn.t == 0.0 else turn.t
            if not timeline or timeline[-1].faceId != turn.faceId:
                timeline.append(SpeakerTurn(t=round(t, 3), faceId=turn.faceId))
        all_tracks.extend(tracks)
    return all_tracks, timeline, shots, speaker_switches


def _finish(frames, all_tracks, timeline, shots, speaker_switches, exact: bool = False) -> Reframe:
    all_tracks.sort(key=lambda tr: len(tr.points), reverse=True)
    return Reframe(
        auto=choose_auto(frames, all_tracks, shots, speaker_switches),
        faces=[FaceTrack(id=tr.id, track=smooth(tr.points)) for tr in all_tracks],
        speakerTimeline=timeline,
        shots=shots,
        cutsExact=exact,
    )


def analyze(frames: list[list[Detection]], times: list[float], cuts: list[float] | None = None) -> Reframe:
    """Reframe from 5 fps face samples. `cuts` are sample times (the old,
    sample-accurate path); see analyze_exact for frame-accurate cuts."""
    if cuts is None:
        tracks = keep_main_tracks(build_tracks(frames, times), len(times))
        timeline = speaker_timeline(tracks, times)
        return Reframe(
            auto=choose_layout(frames, tracks, timeline),
            faces=[FaceTrack(id=tr.id, track=smooth(tr.points)) for tr in tracks],
            speakerTimeline=timeline,
        )

    # A shot's layout should switch as close to the actual cut as possible,
    # not just at the next sample, which can lag the cut by up to one sample
    # gap (0.2 s at 5 fps). Start it at the midpoint between the sample just
    # before the cut and the cut sample itself.
    ranges: list[tuple[int, int, float, float]] = []
    split = shot_ranges.split_shots(times, cuts)
    for k, (i0, i1) in enumerate(split):
        start = 0.0 if k == 0 else round((times[i0 - 1] + times[i0]) / 2, 3)
        ranges.append((i0, i1, start, 0.0))
    for k, (i0, i1, start, _) in enumerate(ranges):
        end = ranges[k + 1][2] if k + 1 < len(ranges) else (times[i1] if i1 < len(times) else times[i1 - 1])
        ranges[k] = (i0, i1, start, end)
    tracks, timeline, shots, switches = _shots_from_ranges(frames, times, ranges)
    for k, sh in enumerate(shots):   # keep the old 3-decimal times on this path
        shots[k] = Shot(start=round(sh.start, 3), end=round(sh.end, 3), kind=sh.kind, faceIds=sh.faceIds)
    return _finish(frames, tracks, timeline, shots, switches)


def _scene_diff(scan, a_end: float, b_start: float, b_end: float, a_start: float) -> float | None:
    """How different the picture is either side of a cut at a_end == b_start:
    the last SCENE_PROBE_S of shot A against shot B after its first two
    frames (where a flash or transition sits). None without a scan."""
    if scan is None:
        return None
    from . import cutdetect
    step = 1.0 / scan.fps
    a = cutdetect.mean_thumb(scan, max(a_start, a_end - SCENE_PROBE_S), a_end)
    b = cutdetect.mean_thumb(scan, b_start + 2 * step, min(b_end, b_start + 2 * step + SCENE_PROBE_S))
    if a is None or b is None:
        return None
    return float(abs(a - b).mean())


def analyze_exact(frames: list[list[Detection]], times: list[float], cuts: list[float],
                  end_s: float, scan=None) -> Reframe:
    """Reframe with frame-accurate shots: each shot starts exactly on its
    cut (cutdetect.cut_times, k / fps), and face samples are assigned to
    shots by time. Then, so the frame doesn't flick:
      - a shot under MIN_EXACT_SHOT_S joins the previous one;
      - shots either side of a cut that show the same picture are merged;
      - a no-face shot with too few samples that looks like its neighbour
        takes the neighbour's framing (the detector blinked).
    `end_s` is where the last shot ends (the file's duration)."""
    bounds = [0.0] + sorted(c for c in cuts if 0.0 < c < end_s) + [end_s]
    spans = [[bounds[i], bounds[i + 1]] for i in range(len(bounds) - 1)]

    def merge_short(sp: list[list[float]]) -> list[list[float]]:
        out: list[list[float]] = []
        for a, b in sp:
            if out and b - a < MIN_EXACT_SHOT_S:
                out[-1][1] = b
            else:
                out.append([a, b])
        if len(out) > 1 and out[0][1] - out[0][0] < MIN_EXACT_SHOT_S:
            out[:2] = [[out[0][0], out[1][1]]]
        return out

    spans = merge_short(spans)
    same: list[list[float]] = []
    for a, b in spans:
        if same:
            d = _scene_diff(scan, same[-1][1], a, b, same[-1][0])
            if d is not None and d < SAME_SCENE:
                same[-1][1] = b
                continue
        same.append([a, b])
    spans = same

    def ranges_for(sp: list[list[float]]) -> list[tuple[int, int, float, float]]:
        out = []
        i = 0
        for a, b in sp:
            i0 = i
            # A sample's time is its frame's start; it belongs to the shot it falls in.
            while i < len(times) and times[i] < b - 1e-3:
                i += 1
            out.append((i0, i, a, b))
        if out:
            i0, _, a, b = out[-1]
            out[-1] = (i0, len(times), a, b)
        return out

    for _ in range(len(spans)):
        ranges = ranges_for(spans)
        tracks, timeline, shots, switches = _shots_from_ranges(frames, times, ranges)
        blink = None
        for k, sh in enumerate(shots):
            if sh.kind != "none" or k == 0 or shots[k - 1].kind == "none":
                continue
            i0, i1, a, b = ranges[k]
            empty = sum(1 for f in frames[i0:i1] if not f)
            if empty >= NONE_MIN_SAMPLES:
                continue
            d = _scene_diff(scan, a, a, b, spans[k - 1][0])
            if d is None or d < SAME_SCENE_LOOSE:
                blink = k
                break
        if blink is None:
            return _finish(frames, tracks, timeline, shots, switches, exact=True)
        spans[blink - 1][1] = spans[blink][1]
        del spans[blink]
    ranges = ranges_for(spans)
    return _finish(frames, *_shots_from_ranges(frames, times, ranges), exact=True)


def fallback() -> Reframe:
    return Reframe(auto="fit", faces=[], speakerTimeline=[])
