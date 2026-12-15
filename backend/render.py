"""Rendering clips to mp4 with Remotion, on AWS Lambda or on this machine.

HIGHLYTE_RENDER_MODE picks where: "lambda" or "local". Unset, it is Lambda
when every REMOTION_* variable is set and local otherwise.

Lambda: the Remotion composition lives in renderer/ and is deployed as a
"site" to S3; FastAPI starts renders with Remotion's Python client and polls
their progress. Finished files are copied into R2 (the permanent clip
library, free to download from) and the S3 copy is deleted.

Local: LocalRenderer runs renderer/scripts/render-local.mjs (Node,
@remotion/renderer, headless Chrome) as a child process per export and reads
its progress file. Nothing leaves the machine: the clip is read from
data/clips (or downloaded from R2 when only R2 has it) and the finished mp4 is
kept in data/renders, unless HIGHLYTE_RENDER_UPLOAD=1 copies it to R2 like a
Lambda render.

There is no background worker: renders advance whenever someone polls
/api/renders/{id} (the frontend does, every 2 s, while a render is
running). At most MAX_ACTIVE renders run at once — new AWS accounts often
have a 10-concurrent-Lambda limit, and each render uses about 5.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from . import db, storage
from .spec import ClipStyle, Word, render_hash, style_hash

FPS = 30
# Each render uses an orchestrator Lambda plus about 4 chunk Lambdas, and
# accounts start at a 10-concurrent-Lambda limit, so 1 is the safe default.
# Raise RENDER_MAX_ACTIVE after AWS grants a higher concurrency quota.
MAX_ACTIVE = max(1, int(os.environ.get("RENDER_MAX_ACTIVE", "1")))
STUCK_AFTER_S = 30 * 60
MAX_FRAMES_PER_LAMBDA = 200
THROTTLE_MAX_ATTEMPTS = 5
THROTTLE_BACKOFF_S = 15
THROTTLE_MARKERS = (
    "TooManyRequests", "Rate Exceeded", "ConcurrentInvocationLimitExceeded", "Throttl", "Concurrency limit",
)
LIVE_STATUSES = ("queued", "rendering", "done")
# A local render that has not rewritten its progress file for this long has died.
LOCAL_STALE_S = 90
# Local renders on a laptop are slow: allow two hours before calling one stuck.
LOCAL_STUCK_AFTER_S = 2 * 60 * 60
LOCAL_KEY_PREFIX = "local/"
LOCAL_SOURCE_PREFIX = "local:"
# Ranking videos: the Remotion composition, and Render.style["kind"].
RANKING_KIND = "ranking"
RANKING_COMPOSITION = "Ranking"
RANKING_HASH_PREFIX = "rk"


def ranking_hash(props: dict[str, Any]) -> str:
    """Fingerprint of a ranking video's props, without the entries' source
    URLs (presigned links change on every call): the same settings, moments,
    trims, captions and styles reuse one render."""
    clean = json.loads(json.dumps(props))
    for e in clean.get("entries") or []:
        ((e.get("spec") or {}).get("source") or {}).pop("url", None)
    payload = json.dumps(clean, sort_keys=True, separators=(",", ":"))
    return RANKING_HASH_PREFIX + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:14]
RENDERER_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "renderer")


@dataclass
class Render:
    id: str
    clip_id: str
    style: dict[str, Any]
    style_hash: str
    status: str = "queued"  # queued|rendering|done|error
    progress: float = 0.0
    lambda_render_id: str | None = None
    lambda_bucket: str | None = None
    storage_key: str | None = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    attempts: int = 0
    retry_at: float = 0.0

    @property
    def is_ranking(self) -> bool:
        """A whole ranking video (style holds its settings, clip_id is any
        of its job's clips) rather than one clip."""
        return (self.style or {}).get("kind") == RANKING_KIND

    def to_api(self) -> dict[str, Any]:
        out = {
            "id": self.id,
            "clipId": self.clip_id,
            "status": self.status,
            "progress": self.progress,
            "error": self.error,
            "downloadUrl": f"/api/renders/{self.id}/file" if self.status == "done" else None,
        }
        if self.is_ranking:
            out["kind"] = RANKING_KIND
        return out

    def to_row(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "clip_id": self.clip_id,
            "style": self.style,
            "style_hash": self.style_hash,
            "status": self.status,
            "progress": self.progress,
            "lambda_render_id": self.lambda_render_id,
            "lambda_bucket": self.lambda_bucket,
            "storage_key": self.storage_key,
            "error": self.error,
            "started_epoch": self.started_at,
            "attempts": self.attempts,
        }

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Render":
        return cls(
            id=row["id"],
            clip_id=row["clip_id"],
            style=row["style"],
            style_hash=row["style_hash"],
            status=row["status"],
            progress=float(row.get("progress") or 0),
            lambda_render_id=row.get("lambda_render_id"),
            lambda_bucket=row.get("lambda_bucket"),
            storage_key=row.get("storage_key"),
            error=row.get("error"),
            started_at=row.get("started_epoch"),
            attempts=int(row.get("attempts") or 0),
        )


class RenderStore:
    """In-memory renders, written through to Supabase when configured, so
    the app works without Supabase and survives restarts with it."""

    def __init__(self) -> None:
        self._items: dict[str, Render] = {}

    def put(self, r: Render) -> None:
        self._items[r.id] = r
        db.upsert_render(r.to_row())

    def get(self, render_id: str) -> Render | None:
        r = self._items.get(render_id)
        if r is None:
            row = db.get_render(render_id)
            if row is not None:
                r = Render.from_row(row)
                self._items[r.id] = r
        return r

    def find(self, clip_id: str, hash_value: str) -> Render | None:
        for r in sorted(self._items.values(), key=lambda r: r.created_at, reverse=True):
            if r.clip_id == clip_id and r.style_hash == hash_value and r.status in LIVE_STATUSES:
                return r
        row = db.find_render(clip_id, hash_value)
        if row is None:
            return None
        r = Render.from_row(row)
        self._items[r.id] = r
        return r

    def by_status(self, status: str) -> list[Render]:
        return sorted((r for r in self._items.values() if r.status == status), key=lambda r: r.created_at)


class RenderService:
    def __init__(
        self,
        renderer: Any,
        store: RenderStore,
        build_props: Callable[[str, dict[str, Any]], tuple[dict[str, Any], float]],
        upload_output: Callable[[Any, str, str], None],
        now: Callable[[], float] = time.time,
        stuck_after_s: float = STUCK_AFTER_S,
        key_for: Callable[[str], str] = storage.render_key,
        build_ranking_props: Callable[[str, dict[str, Any]], tuple[dict[str, Any], float]] | None = None,
    ) -> None:
        self.build_ranking_props = build_ranking_props
        self.stuck_after_s = stuck_after_s
        self.key_for = key_for
        self.renderer = renderer
        self.store = store
        self.build_props = build_props
        self.upload_output = upload_output
        self.now = now
        self._lock = threading.Lock()

    def request(
        self, clip_id: str, style: ClipStyle, words: list[Word] | None = None,
        bounds: tuple[float, float] | None = None,
    ) -> Render:
        hash_value = style_hash(style) if words is None else render_hash(style, words, bounds)
        with self._lock:
            existing = self.store.find(clip_id, hash_value)
            if existing is not None:
                return existing
            r = Render(
                id=uuid.uuid4().hex[:12], clip_id=clip_id, style=style.model_dump(),
                style_hash=hash_value, created_at=self.now(),
            )
            self.store.put(r)
            self._pump()
            return r

    def request_ranking(self, anchor_clip_id: str, settings: dict[str, Any], hash_value: str) -> Render:
        """A whole ranking video. The settings (title, order, labels, shape...)
        are kept as the render's style; hash_value is ranking_hash of the
        props they make now, checked again when the render starts."""
        with self._lock:
            existing = self.store.find(anchor_clip_id, hash_value)
            if existing is not None:
                return existing
            r = Render(
                id=uuid.uuid4().hex[:12], clip_id=anchor_clip_id, style={**settings, "kind": RANKING_KIND},
                style_hash=hash_value, created_at=self.now(),
            )
            self.store.put(r)
            self._pump()
            return r

    def refresh(self, render_id: str) -> Render | None:
        with self._lock:
            r = self.store.get(render_id)
            if r is None:
                return None
            if r.status == "rendering":
                self._poll(r)
            self._pump()
            return r

    def _pump(self) -> None:
        active = len(self.store.by_status("rendering"))
        for r in self.store.by_status("queued"):
            if active >= MAX_ACTIVE:
                break
            if r.retry_at > self.now():
                continue
            if self._start(r):
                active += 1

    def _start(self, r: Render) -> bool:
        try:
            if r.is_ranking:
                return self._start_ranking(r)
            props, duration_s = self.build_props(r.clip_id, r.style)
            style = ClipStyle(**r.style)
            if r.style_hash != style_hash(style):
                # This render was requested with words (render_hash), so if
                # the live spec.words no longer match, captions were saved
                # while it sat in the queue: the mp4 would show new text but
                # be cached under the old hash. Fail instead of rendering it.
                words = [Word(**w) for w in props["spec"]["words"]]
                bounds = (props["spec"]["start"], props["spec"]["end"])
                if r.style_hash not in (render_hash(style, words, bounds), render_hash(style, words)):
                    r.status, r.error = "error", "Captions or trim changed after this export was requested. Export again."
                    self.store.put(r)
                    return False
            lambda_id, bucket = self.renderer.start(props, duration_s)
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if any(m in msg for m in THROTTLE_MARKERS) and r.attempts + 1 < THROTTLE_MAX_ATTEMPTS:
                r.attempts += 1
                r.retry_at = self.now() + THROTTLE_BACKOFF_S * r.attempts
                self.store.put(r)
                return False
            r.status, r.error = "error", msg[:500]
            self.store.put(r)
            return False
        r.status = "rendering"
        r.lambda_render_id, r.lambda_bucket = lambda_id, bucket
        r.started_at = self.now()
        self.store.put(r)
        return True

    def _start_ranking(self, r: Render) -> bool:
        if self.build_ranking_props is None:
            raise RuntimeError("ranking videos can't be rendered here")
        settings = {k: v for k, v in r.style.items() if k != "kind"}
        props, duration_s = self.build_ranking_props(r.clip_id, settings)
        if ranking_hash(props) != r.style_hash:
            # A moment was trimmed, replaced or restyled while this waited.
            r.status, r.error = "error", "The ranking changed after this export was requested. Export again."
            self.store.put(r)
            return False
        lambda_id, bucket = self.renderer.start(props, duration_s, composition=RANKING_COMPOSITION)
        r.status = "rendering"
        r.lambda_render_id, r.lambda_bucket = lambda_id, bucket
        r.started_at = self.now()
        self.store.put(r)
        return True

    def _poll(self, r: Render) -> None:
        # Check actual progress before the stuck-timeout: a render that
        # finished on Lambda while nobody was polling must win the race
        # against the 30-minute check, not be reported as timed out.
        try:
            p = self.renderer.progress(r.lambda_render_id, r.lambda_bucket)
        except Exception as e:  # noqa: BLE001
            print(f"[render] progress check failed for {r.id}, will retry: {e}")
            self._apply_stuck_timeout(r)
            self.store.put(r)
            return
        if p["fatal"]:
            messages = [str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in p["errors"]]
            text = "; ".join(messages)
            if any(m in text for m in THROTTLE_MARKERS) and r.attempts + 1 < THROTTLE_MAX_ATTEMPTS:
                # Lambda hit the account's concurrency limit mid-render
                # (not at start). Queue it again and let _pump retry later.
                r.attempts += 1
                r.status, r.progress = "queued", 0.0
                r.lambda_render_id = r.lambda_bucket = r.started_at = None
                r.retry_at = self.now() + THROTTLE_BACKOFF_S * r.attempts
                self.store.put(r)
                return
            r.status, r.error = "error", (text or "render failed")[:500]
            self.store.put(r)
            return
        r.progress = round(float(p["overallProgress"]) * 100, 1)
        if p["done"]:
            self._finish(r, p)
            return
        self._apply_stuck_timeout(r)
        self.store.put(r)

    def _apply_stuck_timeout(self, r: Render) -> None:
        if r.started_at is not None and self.now() - r.started_at > self.stuck_after_s:
            r.status, r.error = "error", "timed out"

    def _finish(self, r: Render, p: dict[str, Any]) -> None:
        key = self.key_for(r.id)
        try:
            body = self.renderer.fetch_output(r.lambda_bucket, p["outKey"])
            with contextlib.closing(body):
                name = f"highlyte-ranking-{r.clip_id.rsplit('-', 1)[0]}.mp4" if r.is_ranking else f"highlyte-{r.clip_id}.mp4"
                self.upload_output(body, key, name)
        except Exception as e:  # noqa: BLE001
            # Leave the render "rendering" (with its updated progress) so the
            # next poll retries the copy instead of surfacing a 500.
            print(f"[render] failed to copy output for {r.id}, will retry: {e}")
            self.store.put(r)
            return
        r.status, r.progress, r.storage_key = "done", 100.0, key
        self.store.put(r)
        try:
            # The S3 lifecycle rule is the backstop, so a failed delete here
            # is only worth logging, never worth losing the finished render.
            self.renderer.delete_output(r.lambda_bucket, p["outKey"])
        except Exception as e:  # noqa: BLE001
            print(f"[render] delete_output failed for {r.id}: {e}")


class LambdaRenderer:
    """Thin wrapper over Remotion's Python client plus the S3 calls needed
    to move the output into R2."""

    def __init__(self, region: str, serve_url: str, function_name: str, access_key: str, secret_key: str) -> None:
        import boto3
        from remotion_lambda import RemotionClient

        self.session = boto3.Session(
            aws_access_key_id=access_key, aws_secret_access_key=secret_key, region_name=region,
        )
        self.client = RemotionClient(
            region=region, serve_url=serve_url, function_name=function_name, session=self.session,
        )
        self.s3 = self.session.client("s3")

    def start(self, input_props: dict[str, Any], duration_s: float, composition: str = "Clip") -> tuple[str, str]:
        from remotion_lambda import Privacy, RenderMediaParams

        frames = max(1, round(duration_s * FPS))
        params = RenderMediaParams(
            composition=composition,
            input_props=input_props,
            codec="h264",
            crf=20,
            privacy=Privacy.PRIVATE,
            # About 4 renderer Lambdas per clip (plus the orchestrator), so
            # two concurrent renders fit a new account's 10-Lambda limit.
            # Capped so a long clip gets more, smaller chunks instead of
            # ones too slow to finish inside the function timeout.
            frames_per_lambda=min(MAX_FRAMES_PER_LAMBDA, max(60, math.ceil(frames / 4))),
            max_retries=1,
        )
        resp = self.client.render_media_on_lambda(params)
        if resp is None:
            raise RuntimeError("Lambda returned no render id")
        return resp.render_id, resp.bucket_name

    def progress(self, render_id: str, bucket: str) -> dict[str, Any]:
        p = self.client.get_render_progress(render_id=render_id, bucket_name=bucket)
        if p is None:
            raise RuntimeError("no progress response")
        return {
            "overallProgress": p.overallProgress,
            "done": p.done,
            "fatal": p.fatalErrorEncountered,
            "errors": p.errors,
            "outKey": p.outKey,
        }

    def fetch_output(self, bucket: str, key: str):
        return self.s3.get_object(Bucket=bucket, Key=key)["Body"]

    def delete_output(self, bucket: str, key: str) -> None:
        self.s3.delete_object(Bucket=bucket, Key=key)


class LocalRenderer:
    """Renders on this machine: one Node child process per export (see
    renderer/scripts/render-local.mjs). Same four calls as LambdaRenderer, so
    RenderService works unchanged. Each render has a folder under `work_dir`
    with its props, progress file, log and finished mp4."""

    def __init__(self, work_dir: str, renderer_dir: str = RENDERER_DIR, node: str | None = None,
                 concurrency: int | None = None) -> None:
        self.work_dir = work_dir
        self.renderer_dir = renderer_dir
        self.node = node or os.environ.get("HIGHLYTE_NODE") or shutil.which("node")
        self.concurrency = concurrency
        self._procs: dict[str, subprocess.Popen] = {}

    @property
    def script(self) -> str:
        return os.path.join(self.renderer_dir, "scripts", "render-local.mjs")

    def problem(self) -> str | None:
        """Why local rendering can't run here, or None."""
        if not self.node:
            return "Node.js was not found. Install Node 20+ (or set HIGHLYTE_NODE to its path)."
        if not os.path.isdir(os.path.join(self.renderer_dir, "node_modules", "@remotion", "renderer")):
            return "The renderer's packages are missing. Run `npm install` in the renderer folder."
        return None

    def _spawn(self, args: list[str], log_path: str) -> subprocess.Popen:
        log = open(log_path, "ab")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        try:
            return subprocess.Popen([self.node, self.script, *args], cwd=self.renderer_dir, stdout=log, stderr=log,
                                    stdin=subprocess.DEVNULL, creationflags=flags)
        finally:
            log.close()

    def prepare(self) -> None:
        """Build the bundle and download Chrome now, in the background, so the
        first export doesn't wait for them. Best effort."""
        if self.problem():
            print(f"[render] local rendering is not ready: {self.problem()}")
            return
        os.makedirs(self.work_dir, exist_ok=True)
        try:
            self._procs["prepare"] = self._spawn(["--prepare"], os.path.join(self.work_dir, "prepare.log"))
        except OSError as e:
            print(f"[render] could not start the renderer warm-up: {e}")

    def start(self, input_props: dict[str, Any], duration_s: float, composition: str = "Clip") -> tuple[str, str]:
        problem = self.problem()
        if problem:
            raise RuntimeError(problem)
        render_id = uuid.uuid4().hex[:12]
        folder = os.path.join(self.work_dir, render_id)
        os.makedirs(folder, exist_ok=True)
        props = json.loads(json.dumps(input_props))
        args = ["--props", os.path.join(folder, "props.json"), "--out", os.path.join(folder, "out.mp4"),
                "--progress", os.path.join(folder, "progress.json")]
        if composition != "Clip":
            # Several clips (a ranking video): the script serves each entry's
            # "local:" file itself, or downloads its link.
            args += ["--composition", composition]
        else:
            url = props["spec"]["source"]["url"]
            if url.startswith(LOCAL_SOURCE_PREFIX):
                args += ["--source", url[len(LOCAL_SOURCE_PREFIX):]]
                props["spec"]["source"]["url"] = "pending"
        if self.concurrency:
            args += ["--concurrency", str(self.concurrency)]
        with open(os.path.join(folder, "props.json"), "w", encoding="utf-8") as f:
            json.dump(props, f)
        self._write_progress(folder, {"state": "preparing", "progress": 0, "message": "starting", "updatedAt": time.time() * 1000})
        self._procs[render_id] = self._spawn(args, os.path.join(folder, "render.log"))
        return render_id, "local"

    @staticmethod
    def _write_progress(folder: str, data: dict[str, Any]) -> None:
        with open(os.path.join(folder, "progress.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def _read_progress(self, folder: str) -> dict[str, Any] | None:
        for _ in range(3):  # the Node side may be rewriting it
            try:
                with open(os.path.join(folder, "progress.json"), encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                time.sleep(0.05)
        return None

    def _log_tail(self, folder: str) -> str:
        try:
            with open(os.path.join(folder, "render.log"), "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 1500))
                return f.read().decode("utf-8", "replace").strip()
        except OSError:
            return ""

    def progress(self, render_id: str, bucket: str) -> dict[str, Any]:
        folder = os.path.join(self.work_dir, render_id)
        out = os.path.join(folder, "out.mp4")
        data = self._read_progress(folder)
        proc = self._procs.get(render_id)
        base = {"overallProgress": 0.0, "done": False, "fatal": False, "errors": [], "outKey": out}
        if data is None:
            if proc is not None and proc.poll() is not None:
                return {**base, "fatal": True, "errors": [self._log_tail(folder) or "the render process stopped"]}
            raise RuntimeError("no progress yet")
        state = data.get("state")
        if state == "done" and os.path.exists(out):
            return {**base, "overallProgress": 1.0, "done": True}
        if state == "error":
            return {**base, "fatal": True, "errors": [str(data.get("message") or "render failed")]}
        if proc is not None and proc.poll() is not None:
            # It exited without saying it was done (killed, out of memory).
            if self._read_progress(folder) == data:
                return {**base, "fatal": True, "errors": [self._log_tail(folder) or f"the render process exited with code {proc.returncode}"]}
        elif proc is None and time.time() * 1000 - float(data.get("updatedAt") or 0) > LOCAL_STALE_S * 1000:
            # A render from before a backend restart that stopped reporting.
            return {**base, "fatal": True, "errors": ["the render stopped (the server was restarted?). Export again."]}
        return {**base, "overallProgress": float(data.get("progress") or 0) * (0.98 if state == "rendering" else 0.0)}

    def fetch_output(self, bucket: str, key: str):
        return open(key, "rb")

    def delete_output(self, bucket: str, key: str) -> None:
        folder = os.path.dirname(key)  # work_dir/<render id>/out.mp4
        shutil.rmtree(folder, ignore_errors=True)
        self._procs.pop(os.path.basename(folder), None)


def render_mode() -> str:
    """"lambda" or "local": HIGHLYTE_RENDER_MODE, else Lambda when it is fully
    configured and local when it isn't."""
    mode = (os.environ.get("HIGHLYTE_RENDER_MODE") or "").strip().lower()
    if mode in ("local", "lambda"):
        return mode
    if mode:
        print(f"[render] HIGHLYTE_RENDER_MODE={mode!r} is not 'local' or 'lambda'; ignoring it")
    return "lambda" if lambda_config() is not None else "local"


def local_output_path(renders_dir: str, key: str) -> str:
    """Where a finished local render's mp4 lives, from its storage key."""
    return os.path.join(renders_dir, os.path.basename(key))


def lambda_config() -> dict[str, str] | None:
    values = {
        "access_key": os.environ.get("REMOTION_AWS_ACCESS_KEY_ID"),
        "secret_key": os.environ.get("REMOTION_AWS_SECRET_ACCESS_KEY"),
        "region": os.environ.get("REMOTION_AWS_REGION"),
        "function_name": os.environ.get("REMOTION_FUNCTION_NAME"),
        "serve_url": os.environ.get("REMOTION_SERVE_URL"),
    }
    if not all(values.values()):
        return None
    return values  # type: ignore[return-value]


def build_service(
    build_props: Callable[[str, dict[str, Any]], tuple[dict[str, Any], float]],
    upload_output: Callable[[Any, str, str], None],
    *,
    build_props_local: Callable[[str, dict[str, Any]], tuple[dict[str, Any], float]] | None = None,
    renders_dir: str | None = None,
    build_ranking_props: Callable[[str, dict[str, Any]], tuple[dict[str, Any], float]] | None = None,
    build_ranking_props_local: Callable[[str, dict[str, Any]], tuple[dict[str, Any], float]] | None = None,
) -> RenderService | None:
    """The render service for the current mode. Lambda: None unless both Lambda
    and R2 are configured — renders need R2 for their source segment and their
    output. Local: always available (a problem such as a missing Node shows
    as the render's error)."""
    if render_mode() == "local" and build_props_local is not None and renders_dir is not None:
        raw = os.environ.get("HIGHLYTE_RENDER_CONCURRENCY")
        renderer = LocalRenderer(os.path.join(renders_dir, "work"), concurrency=int(raw) if raw and raw.isdigit() else None)
        if os.environ.get("HIGHLYTE_RENDER_UPLOAD") == "1" and storage.is_enabled():
            store, key_for = upload_output, storage.render_key
        else:
            def store(body: Any, key: str, name: str) -> None:
                os.makedirs(renders_dir, exist_ok=True)
                target = local_output_path(renders_dir, key)
                with open(target + ".part", "wb") as dest:
                    shutil.copyfileobj(body, dest, 1024 * 1024)
                os.replace(target + ".part", target)

            def key_for(render_id: str) -> str:
                return f"{LOCAL_KEY_PREFIX}{render_id}.mp4"
        return RenderService(renderer, RenderStore(), build_props_local, store, stuck_after_s=LOCAL_STUCK_AFTER_S, key_for=key_for,
                             build_ranking_props=build_ranking_props_local)
    cfg = lambda_config()
    if render_mode() == "local" or cfg is None or not storage.is_enabled():
        return None
    return RenderService(LambdaRenderer(**cfg), RenderStore(), build_props, upload_output,
                         build_ranking_props=build_ranking_props)


def check_versions(package_json_path: str, function_name: str | None) -> list[str]:
    """Remotion requires the Python client, the npm packages the site was
    built with, and the deployed function to be the exact same version."""
    from remotion_lambda import VERSION

    problems: list[str] = []
    try:
        with open(package_json_path, encoding="utf-8") as f:
            npm_version = json.load(f).get("dependencies", {}).get("remotion")
    except OSError:
        npm_version = None
    if npm_version != VERSION:
        problems.append(f"renderer/package.json remotion is {npm_version}, Python remotion-lambda is {VERSION}")
    if function_name and VERSION.replace(".", "-") not in function_name:
        problems.append(f"Lambda function {function_name} was not deployed with Remotion {VERSION}")
    return problems
