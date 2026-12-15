import io
import json
import os
import sys
import textwrap
import time
import zipfile

import pytest

from backend import main, render
from backend.spec import ClipSpec, default_style
from tests.support import TEST_TEAM_ID, api_client

FIXTURE = os.path.join(os.path.dirname(__file__), "..", "renderer", "src", "__fixtures__", "clip-spec.json")
JOB_ID = "abc123def456"
CLIP_ID = f"{JOB_ID}-0"
client = api_client()

# Stands in for `node render-local.mjs`: a Python script that reads the same
# arguments, writes the same progress file and the output mp4. The props'
# hookTitle picks the behaviour: ok, error, crash or slow.
FAKE_SCRIPT = textwrap.dedent('''
    import json, sys, time
    a = sys.argv[1:]
    arg = lambda k: a[a.index(k) + 1] if k in a else None
    props = json.load(open(arg("--props")))
    title = props["style"].get("hookTitle", "")
    prog = arg("--progress")
    def write(**kw):
        json.dump({"pid": 1, "updatedAt": time.time() * 1000, **kw}, open(prog, "w"))
    open(arg("--props") + ".args", "w").write(json.dumps({"args": a, "url": props["spec"]["source"]["url"]}))
    if title == "crash":
        sys.stderr.write("boom: out of memory")
        sys.exit(3)
    if title == "error":
        write(state="error", progress=0, message="Chrome failed to start")
        sys.exit(1)
    if title == "slow":
        write(state="rendering", progress=0.5, message="rendering")
        time.sleep(5)
        sys.exit(0)
    write(state="rendering", progress=0.5, message="rendering")
    open(arg("--out"), "wb").write(b"mp4-bytes")
    write(state="done", progress=1, message="done")
''')


@pytest.fixture
def fake_renderer_dir(tmp_path):
    root = tmp_path / "renderer"
    (root / "scripts").mkdir(parents=True)
    (root / "node_modules" / "@remotion" / "renderer").mkdir(parents=True)
    (root / "scripts" / "render-local.mjs").write_text(FAKE_SCRIPT, encoding="utf-8")
    return str(root)


def _props(title="ok", url="local:/data/clips/x/clip_0.mp4"):
    with open(FIXTURE, encoding="utf-8") as f:
        spec = json.load(f)
    spec["source"]["url"] = url
    return {"spec": spec, "style": {"hookTitle": title}}


def _wait(r, render_id, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        try:
            p = r.progress(render_id, "local")
        except RuntimeError:
            p = None
        if p and (p["done"] or p["fatal"]):
            return p
        time.sleep(0.05)
    raise AssertionError("render did not finish")


def test_mode_defaults_to_lambda_only_when_it_is_fully_configured(monkeypatch):
    monkeypatch.delenv("HIGHLYTE_RENDER_MODE", raising=False)
    for k in ("REMOTION_AWS_ACCESS_KEY_ID", "REMOTION_AWS_SECRET_ACCESS_KEY", "REMOTION_AWS_REGION",
              "REMOTION_FUNCTION_NAME", "REMOTION_SERVE_URL"):
        monkeypatch.setenv(k, "x")
    assert render.render_mode() == "lambda"
    monkeypatch.setenv("REMOTION_SERVE_URL", "")
    assert render.render_mode() == "local"
    monkeypatch.setenv("HIGHLYTE_RENDER_MODE", "LOCAL")
    for k in ("REMOTION_AWS_ACCESS_KEY_ID", "REMOTION_SERVE_URL"):
        monkeypatch.setenv(k, "x")
    assert render.render_mode() == "local"  # the switch wins over a complete Lambda setup
    monkeypatch.setenv("HIGHLYTE_RENDER_MODE", "lambda")
    monkeypatch.setenv("REMOTION_SERVE_URL", "")
    assert render.render_mode() == "lambda"
    monkeypatch.setenv("HIGHLYTE_RENDER_MODE", "gpu")
    assert render.render_mode() == "local"  # junk is ignored


def test_build_service_follows_the_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("HIGHLYTE_RENDER_MODE", "lambda")
    assert render.build_service(lambda *a: None, lambda *a: None, build_props_local=lambda *a: None, renders_dir=str(tmp_path)) is None
    monkeypatch.setenv("HIGHLYTE_RENDER_MODE", "local")
    monkeypatch.setenv("HIGHLYTE_RENDER_CONCURRENCY", "3")
    svc = render.build_service(lambda *a: None, lambda *a: None, build_props_local=lambda *a: None, renders_dir=str(tmp_path))
    assert isinstance(svc.renderer, render.LocalRenderer) and svc.renderer.concurrency == 3
    assert svc.key_for("abc") == "local/abc.mp4" and svc.stuck_after_s == render.LOCAL_STUCK_AFTER_S


def test_problems_are_explained(tmp_path, fake_renderer_dir):
    no_node = render.LocalRenderer(str(tmp_path / "w"), renderer_dir=fake_renderer_dir, node="")
    no_node.node = None
    assert "Node.js was not found" in no_node.problem()
    with pytest.raises(RuntimeError, match="Node.js"):
        no_node.start(_props(), 8)
    no_pkgs = render.LocalRenderer(str(tmp_path / "w"), renderer_dir=str(tmp_path), node=sys.executable)
    assert "npm install" in no_pkgs.problem()
    assert render.LocalRenderer(str(tmp_path / "w"), renderer_dir=fake_renderer_dir, node=sys.executable).problem() is None


def test_a_render_runs_reports_progress_and_finishes(tmp_path, fake_renderer_dir):
    r = render.LocalRenderer(str(tmp_path / "w"), renderer_dir=fake_renderer_dir, node=sys.executable, concurrency=2)
    render_id, bucket = r.start(_props(), 8)
    assert bucket == "local"
    p = _wait(r, render_id)
    assert p["done"] and not p["fatal"] and p["overallProgress"] == 1.0
    sent = json.load(open(os.path.join(tmp_path, "w", render_id, "props.json.args")))
    assert sent["url"] == "pending"  # the local file travels as --source, not in the props
    assert sent["args"][sent["args"].index("--source") + 1] == "/data/clips/x/clip_0.mp4"
    assert sent["args"][sent["args"].index("--concurrency") + 1] == "2"
    with r.fetch_output(bucket, p["outKey"]) as f:
        assert f.read() == b"mp4-bytes"
    r.delete_output(bucket, p["outKey"])
    assert not os.path.exists(os.path.join(tmp_path, "w", render_id))


def test_a_web_source_is_left_in_the_props_for_the_script_to_download(tmp_path, fake_renderer_dir):
    r = render.LocalRenderer(str(tmp_path / "w"), renderer_dir=fake_renderer_dir, node=sys.executable)
    render_id, _ = r.start(_props(url="https://r2.example/x.mp4"), 8)
    _wait(r, render_id)
    sent = json.load(open(os.path.join(tmp_path, "w", render_id, "props.json.args")))
    assert sent["url"] == "https://r2.example/x.mp4" and "--source" not in sent["args"]


def test_failures_surface_their_reason(tmp_path, fake_renderer_dir):
    r = render.LocalRenderer(str(tmp_path / "w"), renderer_dir=fake_renderer_dir, node=sys.executable)
    reported = _wait(r, r.start(_props("error"), 8)[0])
    assert reported["fatal"] and "Chrome failed to start" in reported["errors"][0]
    crashed = _wait(r, r.start(_props("crash"), 8)[0])
    assert crashed["fatal"] and "out of memory" in crashed["errors"][0]


def test_progress_of_a_running_render_stays_below_done(tmp_path, fake_renderer_dir):
    r = render.LocalRenderer(str(tmp_path / "w"), renderer_dir=fake_renderer_dir, node=sys.executable)
    render_id, _ = r.start(_props("slow"), 8)
    end = time.time() + 5
    while time.time() < end:
        p = r.progress(render_id, "local")
        if p["overallProgress"] > 0:
            break
        time.sleep(0.05)
    assert 0.4 < p["overallProgress"] < 0.5 and not p["done"] and not p["fatal"]
    r._procs[render_id].kill()


def test_a_render_from_before_a_restart_that_went_quiet_is_failed(tmp_path, fake_renderer_dir):
    r = render.LocalRenderer(str(tmp_path / "w"), renderer_dir=fake_renderer_dir, node=sys.executable)
    folder = tmp_path / "w" / "oldrender000"
    folder.mkdir(parents=True)
    (folder / "progress.json").write_text(json.dumps({"state": "rendering", "progress": 0.3, "updatedAt": (time.time() - 600) * 1000}))
    p = r.progress("oldrender000", "local")
    assert p["fatal"] and "Export again" in p["errors"][0]
    (folder / "progress.json").write_text(json.dumps({"state": "rendering", "progress": 0.3, "updatedAt": time.time() * 1000}))
    assert not r.progress("oldrender000", "local")["fatal"]


# --- through the API ------------------------------------------------------

STYLE = {"layout": "follow", "captionPreset": "pop", "showHook": True, "hookTitle": "ok",
         "accent": "#00FFAA", "captionPosition": "lower"}


@pytest.fixture
def env(monkeypatch, tmp_path, fake_renderer_dir):
    renders = tmp_path / "renders"
    clips = tmp_path / "clips"
    (clips / JOB_ID).mkdir(parents=True)
    (clips / JOB_ID / "clip_0.mp4").write_bytes(b"clip")
    monkeypatch.setattr(main, "RENDERS_DIR", str(renders))
    monkeypatch.setattr(main, "CLIPS_DIR", str(clips))
    monkeypatch.setattr(main, "RENDER_MODE", "local")
    monkeypatch.setenv("HIGHLYTE_RENDER_MODE", "local")
    monkeypatch.setattr(render, "RENDERER_DIR", fake_renderer_dir)
    svc = render.build_service(main._build_props, main.storage.upload_fileobj,
                               build_props_local=main._build_props_local, renders_dir=str(renders))
    svc.renderer.node = sys.executable
    svc.renderer.work_dir = str(tmp_path / "work")
    svc.renderer.renderer_dir = fake_renderer_dir
    monkeypatch.setattr(main, "RENDER_SERVICE", svc)
    with open(FIXTURE, encoding="utf-8") as f:
        spec = ClipSpec.model_validate(json.load(f)).model_copy(update={"clipId": CLIP_ID})
    record = {
        "id": CLIP_ID, "start": 10.0, "end": 18.0, "text": "t", "tag": "Key insight", "score": 8.2,
        "hookTitle": spec.hookTitle, "viralityScore": spec.viralityScore,
        "downloadUrl": f"/api/clips/{JOB_ID}/clip_0.mp4", "storageProvider": "local", "storageKey": None,
        "spec": spec.model_dump(), "style": default_style(spec).model_dump(),
    }
    main.JOBS[JOB_ID] = main.Job(id=JOB_ID, url="u", status="done", clips=[record], team_id=TEST_TEAM_ID)
    yield record, renders
    main.JOBS.pop(JOB_ID, None)


def _poll_done(render_id, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(f"/api/renders/{render_id}").json()
        if body["status"] in ("done", "error"):
            return body
        time.sleep(0.1)
    raise AssertionError("not finished")


def test_health_reports_the_mode(env):
    h = client.get("/api/health").json()
    assert h["rendering"] is True and h["renderMode"] == "local"


def test_a_local_export_end_to_end(env):
    record, renders = env
    # No R2 key at all: the clip file on disk is enough in local mode.
    started = client.post(f"/api/clips/{CLIP_ID}/render", json=STYLE)
    assert started.status_code == 200 and started.json()["status"] == "rendering"
    body = _poll_done(started.json()["id"])
    assert body["status"] == "done" and body["progress"] == 100.0
    assert (renders / f"{body['id']}.mp4").read_bytes() == b"mp4-bytes"

    f = client.get(body["downloadUrl"])
    assert f.status_code == 200 and f.content == b"mp4-bytes" and f.headers["content-type"] == "video/mp4"
    assert f'highlyte-{CLIP_ID}.mp4' in f.headers["content-disposition"]

    z = client.get(f"/api/renders/zip?ids={body['id']}")
    assert z.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    assert zf.namelist() == [f"highlyte-{CLIP_ID}.mp4", f"highlyte-{CLIP_ID}.srt"]
    assert zf.read(f"highlyte-{CLIP_ID}.mp4") == b"mp4-bytes"


def test_a_failed_local_export_reports_its_error(env):
    started = client.post(f"/api/clips/{CLIP_ID}/render", json={**STYLE, "hookTitle": "error"}).json()
    body = _poll_done(started["id"])
    assert body["status"] == "error" and "Chrome failed to start" in body["error"]


def test_a_missing_clip_file_is_refused_in_local_mode(env, monkeypatch):
    record, _ = env
    os.remove(os.path.join(main.CLIPS_DIR, JOB_ID, "clip_0.mp4"))
    r = client.post(f"/api/clips/{CLIP_ID}/render", json=STYLE)
    assert r.status_code == 409 and "video file is gone" in r.json()["detail"]


def test_local_mode_falls_back_to_the_r2_copy(env, monkeypatch):
    record, _ = env
    os.remove(os.path.join(main.CLIPS_DIR, JOB_ID, "clip_0.mp4"))
    record["storageKey"] = f"{JOB_ID}/clip_0.mp4"
    monkeypatch.setattr(main.storage, "is_enabled", lambda: True)
    monkeypatch.setattr(main.storage, "clip_url", lambda key: f"https://r2.example/{key}")
    props, seconds = main._build_props_local(CLIP_ID, STYLE)
    assert props["spec"]["source"]["url"] == f"https://r2.example/{JOB_ID}/clip_0.mp4" and seconds == 8.0


def test_the_local_props_point_at_the_clip_file(env):
    props, _ = main._build_props_local(CLIP_ID, STYLE)
    url = props["spec"]["source"]["url"]
    assert url.startswith(render.LOCAL_SOURCE_PREFIX) and url.endswith("clip_0.mp4")
    assert os.path.isfile(url[len(render.LOCAL_SOURCE_PREFIX):])


def test_the_render_script_exists_and_the_packages_are_declared():
    root = os.path.join(os.path.dirname(__file__), "..", "renderer")
    assert os.path.isfile(os.path.join(root, "scripts", "render-local.mjs"))
    deps = json.load(open(os.path.join(root, "package.json"), encoding="utf-8"))["dependencies"]
    assert deps["@remotion/renderer"] == deps["remotion"] == deps["@remotion/bundler"]
