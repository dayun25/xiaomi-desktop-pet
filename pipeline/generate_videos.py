"""Generate seamless First-Last-Frame (FLF2V) loop videos via Stage/QAT ai-mcp gateway."""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Sequence

from PIL import Image

DEFAULT_MODEL = "wan3.0-prime"
DEFAULT_DURATION = 3
DEFAULT_RESOLUTION = "720p"

BASE_STUDIO_PREFIX = (
    "Fixed completely stationary locked camera, solid flat uniform medium-grey seamless studio "
    "backdrop (#888888) with zero camera movement, zero zoom, and zero background shift. "
    "No human hands, no props, no text, no extra objects. Keep the exact brown mackerel-tabby "
    "and white cat markings strictly consistent (white forehead speck, white right front leg "
    "with brown toe patch, tabby left front leg with white paw). Crisp photorealistic studio "
    "pet photography, seamless loop returning cleanly to the exact starting frame. "
)

STATE_VIDEO_PROMPTS: dict[str, str] = {
    "walk": (
        BASE_STUDIO_PREFIX
        + "The cat performs a smooth, continuous in-place feline walk cycle facing right: all four "
        "legs alternate smoothly step by step with paws lifting and planting naturally on the flat "
        "ground, shoulders shifting gently, fluffy dark-tipped tail swaying softly."
    ),
    "stand": (
        BASE_STUDIO_PREFIX
        + "The sitting cat stays peacefully in place on the flat ground: it blinks its big round eyes "
        "naturally once or twice, its ears subtly twitch, its fluffy white chest gently rises and "
        "falls with calm breathing, and its curled dark-tipped tail swishes slowly at its side."
    ),
    "patpat": (
        BASE_STUDIO_PREFIX
        + "The sitting cat stays in place with eyes blissfully squinted shut as if enjoying gentle "
        "invisible head scratches (strictly NO human hand visible): it softly tilts and leans its "
        "head with a content happy purring expression, whiskers twitching lightly, chest rising "
        "gently, then settles back to the exact starting pose."
    ),
    "feed": (
        BASE_STUDIO_PREFIX
        + "The sitting cat stays in place looking happily at camera, smoothly licking its nose and "
        "lips twice with its cute little pink tongue in delight after eating a tasty treat, slight "
        "happy head bob and whisker movement, returning cleanly to the starting pose."
    ),
    "sleep": (
        BASE_STUDIO_PREFIX
        + "The curled-up sleeping cat stays peacefully asleep on the flat ground with eyes tightly "
        "closed: its torso and belly rise and fall slowly in deep calm breathing, with a tiny gentle "
        "ear twitch and subtle tail-tip relaxation."
    ),
    "drag": (
        BASE_STUDIO_PREFIX
        + "The cat remains gently suspended mid-air in the center of the frame (strictly NO human "
        "hands or strings visible): its bewildered big round eyes blink innocently, its front and "
        "hind paws gently paddle and dangle slightly in the air, and its fluffy tail sways softly "
        "from side to side."
    ),
}


def load_env(env_path: Path) -> dict[str, str]:
    env: dict[str, str] = dict(os.environ)
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env.setdefault(k.strip(), v.strip())
    return env


def image_to_data_uri(img_path: Path, max_side: int = 1024) -> str:
    with Image.open(img_path) as im:
        im = im.convert("RGB")
        if max(im.size) > max_side:
            im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=92)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def _http_json(
    url: str,
    api_key: str,
    payload: dict | None = None,
    timeout: int = 45,
) -> tuple[int, dict]:
    headers = {"X-API-Key": api_key}
    data = None
    method = "GET"
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
        method = "POST"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


def generate_one_state(
    state: str,
    *,
    base_url: str,
    api_key: str,
    generated_dir: Path,
    out_dir: Path,
    model: str = DEFAULT_MODEL,
    duration: int = DEFAULT_DURATION,
    resolution: str = DEFAULT_RESOLUTION,
    force: bool = False,
) -> tuple[str, bool, str]:
    out_path = out_dir / f"{state}.mp4"
    if out_path.is_file() and not force:
        return state, True, f"cached ({out_path.stat().st_size} bytes)"

    src_img = None
    for ext in (".jpg", ".png", ".jpeg"):
        candidate = generated_dir / f"{state}{ext}"
        if candidate.is_file():
            src_img = candidate
            break
    if src_img is None:
        return state, False, f"source image not found in {generated_dir}"

    prompt = STATE_VIDEO_PROMPTS.get(state)
    if not prompt:
        return state, False, f"no prompt defined for state '{state}'"

    data_uri = image_to_data_uri(src_img)
    payload = {
        "model": model,
        "prompt": prompt,
        "duration": duration,
        "resolution": resolution,
        "aspectRatio": "adaptive",
        "generateAudio": False,
        "watermark": False,
        "firstFrameImageUrl": data_uri,
        "lastFrameImageUrl": data_uri,
        "userId": 1,
        "userName": "xiaomi",
        "projectName": "xiaomi-desktop-pet",
    }

    status, body = _http_json(f"{base_url}/api/v1/video/generate", api_key, payload)
    if status != 200 or not body.get("success", True):
        return state, False, f"submit failed http={status}: {json.dumps(body, ensure_ascii=False)[:300]}"

    data = body.get("data") if isinstance(body.get("data"), dict) else body
    task_id = data.get("taskId") or data.get("task_id")
    if not task_id:
        return state, False, f"missing taskId: {json.dumps(body, ensure_ascii=False)[:300]}"

    print(f"[{state}] submitted task_id={task_id}", flush=True)

    for attempt in range(1, 80):
        time.sleep(5)
        q_status, q_body = _http_json(f"{base_url}/api/v1/video/status/{task_id}", api_key, timeout=30)
        q_data = q_body.get("data") if isinstance(q_body.get("data"), dict) else q_body
        st = str(q_data.get("status") or q_data.get("state") or "").upper()
        if attempt % 4 == 0 or st not in {"PENDING", "RUNNING", "PROCESSING", "QUEUED"}:
            print(f"[{state}] poll #{attempt} http={q_status} state={st}", flush=True)
        if st in {"COMPLETED", "SUCCESS", "SUCCEEDED"}:
            video_url = (
                (q_data.get("videoList") or [{}])[0].get("url")
                or q_data.get("videoUrl")
                or q_data.get("url")
            )
            if not video_url:
                return state, False, f"completed without video url: {json.dumps(q_data, ensure_ascii=False)[:300]}"
            out_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = out_dir / f"{state}.tmp.mp4"
            urllib.request.urlretrieve(video_url, tmp_path)
            tmp_path.replace(out_path)
            return state, True, f"downloaded {out_path.stat().st_size} bytes (task={task_id})"
        if st in {"FAILED", "CANCELLED", "ERROR"}:
            return state, False, f"task failed: {json.dumps(q_body, ensure_ascii=False)[:300]}"

    return state, False, f"timed out polling task={task_id}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate seamless FLF2V loop videos for XiaoMi.")
    parser.add_argument(
        "--states",
        default="stand,patpat,feed,sleep,drag",
        help="Comma-separated state names to generate",
    )
    parser.add_argument("--generated-dir", default="assets/generated_raw")
    parser.add_argument("--out-dir", default="assets/generated_videos")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--duration", type=int, default=DEFAULT_DURATION)
    parser.add_argument("--resolution", default=DEFAULT_RESOLUTION)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--max-workers", type=int, default=5)
    args = parser.parse_args(argv)

    env = load_env(Path(args.env_file))
    base_url = env.get("VIDEO_GATEWAY_BASE_URL", "").rstrip("/")
    api_key = env.get("VIDEO_GATEWAY_API_KEY", "")
    if not base_url or not api_key:
        print("Missing VIDEO_GATEWAY_BASE_URL or VIDEO_GATEWAY_API_KEY in .env", file=sys.stderr)
        return 1

    states = [s.strip() for s in args.states.split(",") if s.strip()]
    gen_dir = Path(args.generated_dir)
    out_dir = Path(args.out_dir)

    failures = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(args.max_workers, len(states))) as pool:
        futs = [
            pool.submit(
                generate_one_state,
                st,
                base_url=base_url,
                api_key=api_key,
                generated_dir=gen_dir,
                out_dir=out_dir,
                model=args.model,
                duration=args.duration,
                resolution=args.resolution,
                force=args.force,
            )
            for st in states
        ]
        for fut in concurrent.futures.as_completed(futs):
            st, ok, msg = fut.result()
            tag = "OK" if ok else "FAIL"
            print(f"[{tag}] {st}: {msg}", flush=True)
            if not ok:
                failures += 1

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
