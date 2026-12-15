"""Make a glitch-test video: a talking-head video with B-roll cutaways
dropped in at known frames (the audio keeps playing underneath, like a
podcast edit). Upload the output to Highlyte and check, frame by frame,
that the framing switches on exactly the printed frames.

    python -m backend.eval.make_cutaway_test talking.mp4 out.mp4 \
        [--broll other.mp4] [--at 8 11.5 20 21]

--at takes start/end pairs in seconds (default: a 3.5 s cutaway at 8 s, a
1 s one at 20 s). Times are moved onto the frame grid. Without --broll the
cutaway is ffmpeg's moving test pattern (no face in it).
"""
from __future__ import annotations

import argparse
import json
import subprocess
from fractions import Fraction


def probe(path: str) -> tuple[int, int, Fraction]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,r_frame_rate", "-of", "json", path],
        check=True, capture_output=True, text=True).stdout
    s = json.loads(out)["streams"][0]
    return int(s["width"]), int(s["height"]), Fraction(s["r_frame_rate"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("talking")
    ap.add_argument("out")
    ap.add_argument("--broll")
    ap.add_argument("--at", type=float, nargs="+", default=[8, 11.5, 20, 21])
    a = ap.parse_args()
    if len(a.at) % 2:
        ap.error("--at needs start/end pairs")
    w, h, fps = probe(a.talking)
    pairs = []
    for s, e in zip(a.at[::2], a.at[1::2]):
        fs, fe = round(s * fps), round(e * fps)
        pairs.append((fs, fe))
    enable = "+".join(f"between(n,{fs},{fe - 1})" for fs, fe in pairs)
    if a.broll:
        inputs = ["-stream_loop", "-1", "-i", a.broll]
    else:
        inputs = ["-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate={fps}"]
    graph = (f"[1:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
             f"fps={fps},setpts=PTS-STARTPTS[b];"
             f"[0:v][b]overlay=0:0:shortest=1:enable='{enable}'[v]")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", a.talking, *inputs,
         "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
         "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy", a.out],
        check=True)
    print(f"{a.out}: {w}x{h} @ {float(fps):.3f} fps")
    for fs, fe in pairs:
        print(f"  B-roll from frame {fs} ({float(fs / fps):.3f} s) "
              f"back to the speaker at frame {fe} ({float(fe / fps):.3f} s)")


if __name__ == "__main__":
    main()
