"""Frame-accurate cuts (Phase 2) on synthetic videos with known cut frames."""
import shutil
import subprocess

import numpy as np
import pytest

from backend.pipeline import cutdetect, reframe
from backend.pipeline.reframe import Detection

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

SOURCES = ["testsrc2", "smptebars", "rgbtestsrc", "testsrc"]


def _video(tmp_path, name, parts, rate="30", transition=None):
    """Concatenate lavfi sources (each `seconds` long) into one H.264 file.
    `transition` = seconds of crossfade between the first two parts."""
    out = str(tmp_path / f"{name}.mp4")
    inputs = []
    for src, seconds in parts:
        sep = ":" if "=" in src else "="
        inputs += ["-f", "lavfi", "-i", f"{src}{sep}size=320x180:rate={rate}:duration={seconds}"]
    if transition:
        filt = f"[0][1]xfade=transition=fade:duration={transition}:offset={parts[0][1] - transition},format=yuv420p"
    else:
        filt = "".join(f"[{i}]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=0,format=yuv420p"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", filt,
                    "-c:v", "libx264", "-preset", "veryfast", "-g", "30", out], check=True)
    return out


@pytest.mark.parametrize("rate,fps", [("30", 30.0), ("25", 25.0), ("30000/1001", 30000 / 1001)])
def test_hard_cuts_land_on_the_first_frame_of_each_shot(tmp_path, rate, fps):
    # Shots of 2.0 s, 1.5 s, 2.2 s and 1.0 s: cuts at frames round(2.0 fps), ...
    lengths = [2.0, 1.5, 2.2, 1.0]
    path = _video(tmp_path, "hard", list(zip(SOURCES, lengths)), rate)
    scan = cutdetect.scan(path, fps)
    frames_per = [round(x * fps) for x in lengths]
    expected = list(np.cumsum(frames_per)[:-1])
    got = cutdetect.cut_frames(scan.thumbs, fps)
    assert len(got) == len(expected)
    assert all(abs(g - e) <= 1 for g, e in zip(got, expected))
    for t, e in zip(cutdetect.cut_times(scan), expected):
        assert abs(t - e / fps) <= 1 / fps + 1e-6
        assert abs(t * fps - round(t * fps)) < 1e-2          # on the frame grid


def test_a_dissolve_is_cut_in_its_middle(tmp_path):
    path = _video(tmp_path, "fade", [("color=c=0x202020", 3), ("color=c=0xE0E0E0", 3)], transition=0.4)
    scan = cutdetect.scan(path, 30.0)
    (frame,) = cutdetect.cut_frames(scan.thumbs, 30.0)
    assert abs(frame - (2.6 * 30 + 6)) <= 1                 # fade runs 2.6-3.0 s


def test_motion_is_not_a_cut(tmp_path):
    out = str(tmp_path / "motion.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=30:duration=4", "-vf", "scroll=h=0.02,format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", out], check=True)
    assert cutdetect.cut_times(cutdetect.scan(out, 30.0)) == []


def _samples(duration, face_spans, fps=30.0, sample_fps=5.0):
    """5 fps samples as face_detect makes them: a face in `face_spans`,
    none elsewhere (a no-face detector outside them)."""
    step = round(fps / sample_fps)
    times = [round(k / fps, 3) for k in range(0, int(duration * fps), step)]
    face = Detection(cx=0.5, cy=0.4, w=0.25, h=0.4, jaw=0.1)
    frames = [[face] if any(a <= t < b for a, b in face_spans) else [] for t in times]
    return frames, times


def test_face_shot_broll_face_shot_switches_exactly_on_the_cuts(tmp_path):
    # A talking head (testsrc2), 1.5 s of B-roll (smptebars), the head again.
    path = _video(tmp_path, "broll", [("testsrc2", 2.0), ("smptebars", 1.5), ("testsrc2", 2.0)])
    scan = cutdetect.scan(path, 30.0)
    frames, times = _samples(5.5, [(0, 2.0), (3.5, 5.5)])
    rf = reframe.analyze_exact(frames, times, cutdetect.cut_times(scan), 5.5, scan)
    assert rf.cutsExact
    assert [s.kind for s in rf.shots] == ["one", "none", "one"]
    assert abs(rf.shots[1].start - 2.0) <= 1 / 30 + 1e-6 and abs(rf.shots[2].start - 3.5) <= 1 / 30 + 1e-6
    assert rf.shots[0].end == rf.shots[1].start


def test_a_flash_makes_no_extra_shot_and_no_cutaway(tmp_path):
    # One continuous shot with 0.1 s of white at 2.0 s and the face missed
    # in the samples around it.
    path = _video(tmp_path, "flash", [("testsrc2", 2.0), ("color=c=white", 0.1), ("testsrc2", 2.0)])
    scan = cutdetect.scan(path, 30.0)
    frames, times = _samples(4.1, [(0, 1.99), (2.5, 4.1)])
    rf = reframe.analyze_exact(frames, times, cutdetect.cut_times(scan), 4.1, scan)
    assert all(s.kind == "one" for s in rf.shots)


def test_analyze_exact_without_a_scan_still_uses_the_cut_times():
    frames, times = _samples(6.0, [(0, 2.0), (4.0, 6.0)])
    rf = reframe.analyze_exact(frames, times, [2.0, 4.0], 6.0)
    assert [(s.start, s.end, s.kind) for s in rf.shots] == [(0.0, 2.0, "one"), (2.0, 4.0, "none"), (4.0, 6.0, "one")]


def test_a_short_no_face_blink_takes_the_previous_framing():
    # 2.0-2.4 s: the same camera (no scan says otherwise), two samples where
    # the detector found no face. Not a cutaway: no switch to fit.
    frames, times = _samples(6.0, [(0, 2.0), (2.4, 6.0)])
    rf = reframe.analyze_exact(frames, times, [2.0, 2.4, 4.0], 6.0)
    assert "none" not in [s.kind for s in rf.shots]
    assert rf.shots[0].end == 2.4


def test_a_short_real_cutaway_stays_a_cutaway(tmp_path):
    path = _video(tmp_path, "flashcut", [("testsrc2", 2.0), ("smptebars", 0.4), ("testsrc2", 2.0)])
    scan = cutdetect.scan(path, 30.0)
    frames, times = _samples(4.4, [(0, 2.0), (2.4, 4.4)])
    rf = reframe.analyze_exact(frames, times, cutdetect.cut_times(scan), 4.4, scan)
    assert [s.kind for s in rf.shots] == ["one", "none", "one"]


def test_shot_poster_strip_has_one_blurred_still_per_shot(tmp_path):
    import cv2

    from backend.pipeline import clipprep
    path = _video(tmp_path, "clip_0", [("testsrc2", 2.0), ("smptebars", 1.5), ("testsrc2", 2.0)])
    scan = cutdetect.scan(path, 30.0)
    frames, times = _samples(5.5, [(0, 2.0), (3.5, 5.5)])
    rf = reframe.analyze_exact(frames, times, cutdetect.cut_times(scan), 5.5, scan)
    out = clipprep.make_shot_posters(path, rf)
    assert out.endswith("clip_0.shots.jpg")
    img = cv2.imread(out)
    assert img.shape[:2] == (clipprep.SHOT_POSTER_H, clipprep.SHOT_POSTER_W * 3)
    assert rf.posters == 3 and [s.poster for s in rf.shots] == [0, 1, 2]
    # The B-roll still is not the talking head's.
    w = clipprep.SHOT_POSTER_W
    assert float(abs(img[:, w:2 * w].astype(float) - img[:, :w].astype(float)).mean()) > 10


def test_shot_strip_is_servable():
    from backend.validation import CLIP_MEDIA_RE
    assert CLIP_MEDIA_RE.fullmatch("clip_0.shots.jpg") and CLIP_MEDIA_RE.fullmatch("clip_3_r2.shots.jpg")
    assert not CLIP_MEDIA_RE.fullmatch("clip_0.shots.mp4")
