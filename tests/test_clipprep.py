import pytest
import os

import numpy as np

from backend.pipeline import clipprep, cut, face_detect
from backend.pipeline.selection import Clip
from backend.pipeline.reframe import Detection
from backend.pipeline.transcript import TranscriptSegment as Seg




@pytest.fixture(autouse=True)
def _eight_second_pad(monkeypatch):
    # These tests were written for an 8 s spare window; the default is 20 s.
    monkeypatch.setattr(clipprep, "SEGMENT_PAD_S", 8.0)


def test_default_spare_window_is_twenty_seconds():
    import importlib
    import os
    os.environ.pop("HIGHLYTE_SEGMENT_PAD_S", None)
    assert importlib.reload(clipprep).SEGMENT_PAD_S == 20.0

def test_segment_bounds_pads_and_clamps():
    assert clipprep.segment_bounds(11.0, 40.0, 100.0) == (3.0, 48.0)
    assert clipprep.segment_bounds(0.4, 20.0, 20.5) == (0.0, 20.5)
    assert clipprep.segment_bounds(5.0, 20.0, 0.0) == (0.0, 28.0)  # unknown duration: no clamp


def _patch_media(monkeypatch, detect):
    def fake_reencode(src, out):
        assert src.endswith(".src.mp4") and os.path.exists(src)
        open(out, "wb").close()
        return out

    def fake_thumb(src, at_s, out):
        open(out, "wb").close()
        return out

    monkeypatch.setattr(cut, "reencode_segment", fake_reencode)
    monkeypatch.setattr(cut, "make_thumbnail", fake_thumb)
    monkeypatch.setattr(cut, "probe_video", lambda p: (1920, 1080, 30.0))
    monkeypatch.setattr(face_detect, "ensure_model", lambda d: "model")
    monkeypatch.setattr(face_detect, "sample_detections", detect)


SECTIONS = []


def fake_fetch(start, end, out):
    SECTIONS.append((start, end))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "wb").write(b"raw")
    return out


def _prepare(tmp_path):
    SECTIONS.clear()
    clip = Clip(start=11.0, end=25.0, text="t", score=12.3, tag="Key insight", hook_title="Hook", emphasis=["hey"])
    return clipprep.prepare_clip(
        job_id="abc123def456", idx=0, clip=clip,
        fetch_section=fake_fetch, video_duration=100.0,
        segments=[Seg(11.2, 11.5, "hey"), Seg(11.5, 11.9, "there")],
        clips_dir=str(tmp_path), models_dir=str(tmp_path),
        on_step=lambda s: None,
    )


def test_prepare_clip_builds_spec(tmp_path, monkeypatch):
    # segment starts at 3.0, so the clip starts 8.0 s into it
    times = [round(i / 5, 3) for i in range(80)]  # 0-16 s of the segment
    frames = [[Detection(0.5, 0.4, 0.2, 0.3, 0.1)] for _ in times]
    thumbs = [np.zeros((18, 32), dtype=np.float32) for _ in times]
    _patch_media(monkeypatch, lambda path, model, sample_fps=5.0: (frames, times, thumbs))

    prepared = _prepare(tmp_path)
    spec = prepared.spec
    assert spec.clipId == "abc123def456-0"
    assert spec.version == 2
    assert (spec.start, spec.end) == (8.0, 22.0)
    assert spec.source.duration == 30.0          # segment 3.0-33.0
    assert spec.source.width == 1920 and spec.source.url == ""
    assert [(w.text, w.start, w.emphasis) for w in spec.words] == [("hey", 8.2, 2), ("there", 8.5, 0)]
    assert spec.wordsApprox is False
    assert spec.hookTitle == "Hook"
    assert spec.viralityScore == 10.0  # clamped
    assert spec.reframe.auto == "follow"
    track = spec.reframe.faces[0].track
    assert track[0].t == 0.0 and track[-1].t > 14.0  # whole window, file time (no longer trimmed to the clip)
    assert prepared.storage_key is None  # R2 disabled in tests
    assert os.path.exists(os.path.join(tmp_path, "abc123def456", "clip_0.mp4"))
    assert [s.kind for s in spec.reframe.shots] == ["one"]


def test_prepare_clip_detects_a_camera_cut(tmp_path, monkeypatch):
    times = [round(i / 5, 3) for i in range(80)]
    frames = [[Detection(0.3, 0.4, 0.12, 0.25, 0.1), Detection(0.72, 0.4, 0.12, 0.25, 0.1)] if t < 9 else
              [Detection(0.5, 0.4, 0.25, 0.45, 0.1)] for t in times]
    thumbs = [np.full((18, 32), 0.2 if t < 9 else 0.7, dtype=np.float32) for t in times]
    _patch_media(monkeypatch, lambda path, model, sample_fps=5.0: (frames, times, thumbs))
    shots = _prepare(tmp_path).spec.reframe.shots
    assert [s.kind for s in shots] == ["two", "one"]
    # cut sample at segment time 9.0, previous sample at 8.8 -> midpoint 8.9 (file time)
    assert shots[1].start == 8.9


def test_prepare_clip_survives_face_detection_failure(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no mediapipe")

    _patch_media(monkeypatch, boom)
    assert _prepare(tmp_path).spec.reframe.auto == "fit"


def test_prepare_clip_reports_a_face_at_the_start(tmp_path, monkeypatch):
    times = [round(i / 5, 3) for i in range(80)]
    frames = [[Detection(0.5, 0.4, 0.2, 0.3, 0.1)] for _ in times]
    thumbs = [np.zeros((18, 32), dtype=np.float32) for _ in times]
    _patch_media(monkeypatch, lambda path, model, sample_fps=5.0: (frames, times, thumbs))
    assert _prepare(tmp_path).face_at_start is True


def test_prepare_clip_reports_no_face_at_the_start(tmp_path, monkeypatch):
    # clip starts at segment time 8.0; no face until segment time 10.0
    times = [round(i / 5, 3) for i in range(80)]
    frames = [[] if t < 10.0 else [Detection(0.5, 0.4, 0.2, 0.3, 0.1)] for t in times]
    thumbs = [np.zeros((18, 32), dtype=np.float32) for _ in times]
    _patch_media(monkeypatch, lambda path, model, sample_fps=5.0: (frames, times, thumbs))
    assert _prepare(tmp_path).face_at_start is False


def test_prepare_clip_face_unknown_when_detection_fails(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no mediapipe")

    _patch_media(monkeypatch, boom)
    assert _prepare(tmp_path).face_at_start is None


def test_clip_filename_keeps_revision_zero_names():
    assert clipprep.clip_filename(3) == "clip_3.mp4"
    assert clipprep.clip_filename(3, 0) == "clip_3.mp4"
    assert clipprep.clip_filename(3, 2) == "clip_3_r2.mp4"


def test_prepare_clip_revision_writes_its_own_file_and_key(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no mediapipe")

    _patch_media(monkeypatch, boom)
    uploads = []
    monkeypatch.setattr(clipprep.storage, "is_enabled", lambda: True)
    monkeypatch.setattr(clipprep.storage, "upload_clip", lambda path, key: uploads.append((os.path.basename(path), key)))
    monkeypatch.setattr(clipprep.storage, "upload_thumb", lambda path, key: uploads.append((os.path.basename(path), key)))
    old = os.path.join(tmp_path, "abc123def456", "clip_0.mp4")
    os.makedirs(os.path.dirname(old))
    open(old, "wb").write(b"old")
    clip = Clip(start=11.0, end=25.0, text="t", score=5.0, tag="Key insight")
    prepared = clipprep.prepare_clip(
        job_id="abc123def456", idx=0, clip=clip, fetch_section=fake_fetch, video_duration=100.0,
        segments=[], clips_dir=str(tmp_path), models_dir=str(tmp_path), on_step=lambda s: None, revision=2,
    )
    assert prepared.filename == "clip_0_r2.mp4"
    assert prepared.storage_key == "abc123def456/clip_0_r2.mp4"
    assert uploads == [("clip_0_r2.mp4", "abc123def456/clip_0_r2.mp4"), ("clip_0_r2.jpg", "abc123def456/clip_0_r2.jpg")]
    assert not os.path.exists(os.path.join(tmp_path, "abc123def456", "clip_0_r2.jpg"))  # uploaded, so not kept
    assert open(old, "rb").read() == b"old"  # the current clip's file is untouched


def test_prepare_clip_makes_a_poster_at_the_clip_start(tmp_path, monkeypatch):
    _patch_media(monkeypatch, lambda *a, **k: ([], [], []))
    calls = []

    def fake_thumb(src, at_s, out):
        calls.append((os.path.basename(src), at_s, os.path.basename(out)))
        open(out, "wb").close()
        return out

    monkeypatch.setattr(cut, "make_thumbnail", fake_thumb)
    _prepare(tmp_path)
    assert calls == [("clip_0.mp4", 8.0, "clip_0.jpg")]
    assert os.path.exists(os.path.join(tmp_path, "abc123def456", "clip_0.jpg"))  # R2 off: served from disk


def test_prepare_clip_survives_a_poster_failure(tmp_path, monkeypatch):
    _patch_media(monkeypatch, lambda *a, **k: ([], [], []))

    def boom(*a, **k):
        raise RuntimeError("ffmpeg failed")

    monkeypatch.setattr(cut, "make_thumbnail", boom)
    assert _prepare(tmp_path).spec.clipId == "abc123def456-0"


def test_prepare_clip_downloads_only_the_padded_section(tmp_path, monkeypatch):
    _patch_media(monkeypatch, lambda *a, **k: ([], [], []))
    _prepare(tmp_path)
    assert SECTIONS == [(3.0, 33.0)]  # clip 11-25 with 8 s either side
    leftovers = os.listdir(os.path.join(tmp_path, "abc123def456"))
    assert not any(n.endswith(".src.mp4") for n in leftovers)


def test_prepare_clip_removes_raw_download_when_cut_fails(tmp_path, monkeypatch):
    _patch_media(monkeypatch, lambda *a, **k: ([], [], []))

    def boom(src, out):
        raise RuntimeError("ffmpeg failed")

    monkeypatch.setattr(cut, "reencode_segment", boom)
    try:
        _prepare(tmp_path)
    except RuntimeError:
        pass
    assert not any(n.endswith(".src.mp4") for n in os.listdir(os.path.join(tmp_path, "abc123def456")))


def test_audio_peaks_follow_the_loudness(tmp_path):
    import subprocess
    from backend.pipeline import cut
    path = str(tmp_path / "a.mp4")
    # 1 s of silence then 1 s of tone.
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=1",
                    "-f", "lavfi", "-i", "sine=f=440:d=1:r=16000", "-filter_complex", "[0][1]concat=n=2:v=0:a=1",
                    "-c:a", "aac", path], check=True)
    peaks = cut.audio_peaks(path)
    assert 38 <= len(peaks) <= 42
    assert max(peaks[:15]) < 10 and min(peaks[25:38]) > 80
