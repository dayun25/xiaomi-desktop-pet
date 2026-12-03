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

DEFAULT_APPEARANCE_DESC = (
    "Keep the exact brown mackerel-tabby and white cat markings strictly consistent "
    "(white forehead speck, white right front leg with brown toe patch, tabby left front leg with white paw)."
)

STUDIO_LOCK_PREFIX = (
    "Fixed completely stationary locked camera, solid flat uniform medium-grey seamless studio "
    "backdrop (#888888) with zero camera movement, zero zoom, and zero background shift. "
    "No human hands, no props, no text, no extra objects. "
)

STUDIO_LOOP_SUFFIX = (
    " Crisp photorealistic studio pet photography, seamless loop returning cleanly to the exact starting frame. "
)


def build_studio_prefix(appearance_desc: str | None = None) -> str:
    desc = (
        appearance_desc.strip()
        if isinstance(appearance_desc, str) and appearance_desc.strip()
        else DEFAULT_APPEARANCE_DESC
    )
    return STUDIO_LOCK_PREFIX + desc + STUDIO_LOOP_SUFFIX


BASE_STUDIO_PREFIX = build_studio_prefix()

STATE_MOTION_PROMPTS: dict[str, str] = {
    "walk": (
        "The cat performs a smooth, continuous in-place feline walk cycle facing right: all four "
        "legs alternate smoothly step by step with paws lifting and planting naturally on the flat "
        "ground, shoulders shifting gently, fluffy tail swaying softly."
    ),
    "stand": (
        "The sitting cat stays peacefully in place on the flat ground: it blinks its big round eyes "
        "naturally once or twice, its ears subtly twitch, its fluffy chest gently rises and "
        "falls with calm breathing, and its curled tail swishes slowly at its side."
    ),
    "patpat": (
        "The sitting cat stays in place with eyes blissfully squinted shut as if enjoying gentle "
        "invisible head scratches (strictly NO human hand visible): it softly tilts and leans its "
        "head with a content happy purring expression, whiskers twitching lightly, chest rising "
        "gently, then settles back to the exact starting pose."
    ),
    "feed": (
        "The sitting cat stays in place looking happily at camera, smoothly licking its nose and "
        "lips twice with its cute little pink tongue in delight after eating a tasty treat, slight "
        "happy head bob and whisker movement, returning cleanly to the starting pose."
    ),
    "sleep": (
        "The curled-up sleeping cat stays peacefully asleep on the flat ground with eyes tightly "
        "closed: its torso and belly rise and fall slowly in deep calm breathing, with a tiny gentle "
        "ear twitch and subtle tail-tip relaxation."
    ),
    "drag": (
        "The cat remains gently suspended mid-air in the center of the frame (strictly NO human "
        "hands or strings visible): its bewildered big round eyes blink innocently, its front and "
        "hind paws gently paddle and dangle slightly in the air, and its fluffy tail sways softly "
        "from side to side."
    ),
    "sulk": (
        "The grumpy crouched cat stays in place with flattened airplane ears: it gives a tiny annoyed "
        "slow blink, subtle ear flick and tail-tip twitch, staying compact and returning cleanly to the start."
    ),
    "fall": (
        "The airborne cat stays centered mid-air preparing to land: legs gently reach downward, "
        "fluffy tail sways slightly for balance, ears stay steady, returning cleanly to the starting pose."
    ),
    "beg": (
        "The sitting cat stays in place on the flat ground looking up expectantly at the camera "
        "with big round hopeful eyes and ears perked forward: it gently tilts its head slightly "
        "upward and smoothly raises one front paw toward chest level in an adorable begging gesture "
        "for treats, gives a tiny eager lip lick, then smoothly lowers its front paw back onto the "
        "ground and settles cleanly into the exact starting sitting pose."
    ),
    "pounce_leap": (
        "The side-profile cat facing right performs an energetic, athletic feline pounce leap "
        "staying strictly centered in the middle of the frame with generous empty margin around "
        "its entire body and fluffy tail on all four sides: it first coils in place into a low "
        "hunting crouch with hindquarters tensed and ears forward, then springs powerfully upward "
        "and slightly forward in side profile with its body stretched long, both front paws "
        "reaching far forward and upward into empty air, hind legs extended back and fluffy tail "
        "curved behind inside the frame, then swipes its front paws downward at the peak and "
        "smoothly tucks its legs back down to land cleanly in the exact starting pose. Empty studio "
        "air only, nothing near the paws."
    ),
    "pounce_reach": (
        "The side-profile cat facing right performs a playful upright high-reach jump swat "
        "staying strictly centered in the middle of the frame with generous empty margin around "
        "its entire body and tail: it shifts weight onto its hind legs, rears up tall in 3/4 side "
        "profile looking eagerly upward, springs off the ground into mid-air while batting and "
        "pawing rapidly upward into empty air with both front paws (one paw higher than the other), "
        "fluffy tail curved for balance, then gently drops back onto all four paws returning cleanly "
        "to the exact starting pose. Empty studio air only, nothing near the paws."
    ),
    "groom_side": (
        "The sitting cat remains locked in strict 90-degree flat profile facing strictly right "
        "throughout EVERY SINGLE FRAME (nose pointing strictly 3 o'clock right, only one side eye "
        "visible in profile, NEVER turning head or glancing toward the camera even slightly), "
        "centered with generous empty margin around its body and tail: it gently leans its head "
        "and neck straight forward to the right with eyes softly squinted shut, makes two gentle "
        "affectionate forward nuzzling/licking motions strictly to the right into empty studio air "
        "as if affectionately grooming a cat sitting directly to its right, then smoothly pulls its "
        "head straight back to the exact starting profile pose. Empty studio air only, no other cat, "
        "nothing near the nose or paws."
    ),
    "play_fight_side": (
        "The sitting cat remains locked in strict 90-degree flat profile facing strictly right "
        "throughout EVERY SINGLE FRAME (nose pointing strictly 3 o'clock right, NEVER turning toward "
        "the camera), centered with generous empty margin around its body and tail: leaning slightly "
        "back on its haunches in a playful sparring stance, it smoothly and continuously alternates "
        "left and right front-paw playful swats forward to the right across the loop and smoothly "
        "returns to the exact starting paw and tail pose at the end. Keep its fluffy tail curled "
        "compactly near its hindquarters inside the middle of the frame (NEVER straightening or "
        "reaching toward the left frame edge). Empty studio air only, no other cat, nothing near the paws."
    ),
    "beg_side": (
        "The sitting cat remains strictly in 90-degree side profile facing right throughout the entire "
        "loop (head and gaze strictly toward the right edge, NEVER turning toward the camera), "
        "centered with generous empty margin around its body and tail: it leans attentively forward "
        "to the right with bright expectant eyes and perked ears looking strictly to the right, "
        "smoothly lifts one front paw slightly forward-right in an eager begging gesture and gives "
        "a cute little eager lip lick facing right, then gently lowers its paw back onto the floor "
        "returning cleanly to the exact starting side-profile sitting pose. Empty studio air only, "
        "no bowls, no food, nothing near the paws."
    ),
}

STATE_VIDEO_PROMPTS: dict[str, str] = {
    k: BASE_STUDIO_PREFIX + v for k, v in STATE_MOTION_PROMPTS.items()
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


def _load_appearance_from_meta(base_dir: Path) -> str | None:
    meta_path = base_dir / "pet_meta.json"
    if not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            val = data.get("appearance_prompt")
            if isinstance(val, str) and val.strip():
                return val.strip()
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    return None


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
    appearance_desc: str | None = None,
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

    motion_prompt = STATE_MOTION_PROMPTS.get(state)
    if not motion_prompt:
        return state, False, f"no prompt defined for state '{state}'"
    prompt = build_studio_prefix(appearance_desc) + motion_prompt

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
    parser = argparse.ArgumentParser(description="Generate seamless FLF2V loop videos for desktop pets.")
    parser.add_argument(
        "--pet-id",
        default="",
        help="Optional pet workspace ID under assets/pets/<pet-id> (auto-sets directories and appearance prompt)",
    )
    parser.add_argument(
        "--states",
        default="walk,stand,patpat,feed,sleep,drag",
        help="Comma-separated state names to generate",
    )
    parser.add_argument("--generated-dir", default=None)
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--appearance", default=None, help="Custom cat appearance prompt override")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--duration", type=int, default=DEFAULT_DURATION)
    parser.add_argument("--resolution", default=DEFAULT_RESOLUTION)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--max-workers", type=int, default=6)
    args = parser.parse_args(argv)

    env = load_env(Path(args.env_file))
    base_url = env.get("VIDEO_GATEWAY_BASE_URL", "").rstrip("/")
    api_key = env.get("VIDEO_GATEWAY_API_KEY", "")
    if not base_url or not api_key:
        print("Missing VIDEO_GATEWAY_BASE_URL or VIDEO_GATEWAY_API_KEY in .env", file=sys.stderr)
        return 1

    pet_id = args.pet_id.strip()
    if pet_id and pet_id != "xiaomi":
        pet_base = Path("assets") / "pets" / pet_id
        gen_dir = Path(args.generated_dir) if args.generated_dir else (pet_base / "generated_raw")
        out_dir = Path(args.out_dir) if args.out_dir else (pet_base / "generated_videos")
        appearance_desc = args.appearance or _load_appearance_from_meta(pet_base)
    else:
        gen_dir = Path(args.generated_dir) if args.generated_dir else Path("assets/generated_raw")
        out_dir = Path(args.out_dir) if args.out_dir else Path("assets/generated_videos")
        appearance_desc = args.appearance or _load_appearance_from_meta(gen_dir.parent)

    states = [s.strip() for s in args.states.split(",") if s.strip()]
    if not states:
        print("No states specified.", file=sys.stderr)
        return 1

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
                appearance_desc=appearance_desc,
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
