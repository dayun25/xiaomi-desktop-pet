"""Generate seamless First-Last-Frame (FLF2V) loop videos via Stage/QAT ai-mcp gateway."""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import io
import json
import math
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence

from PIL import Image, ImageOps

from app.motion_graph import MULTI_HUB_TRANSITION_EDGES

DEFAULT_MODEL = "wan3.0-prime"
DEFAULT_DURATION = 3
DEFAULT_RESOLUTION = "720p"
STUDIO_GREY_RGB: tuple[int, int, int] = (136, 136, 136)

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

STUDIO_TRANSITION_SUFFIX = (
    " Crisp photorealistic studio pet photography, smooth natural continuous posture transition from "
    "the exact starting pose in the first frame to the exact target pose in the final frame. "
)


def build_studio_prefix(appearance_desc: str | None = None) -> str:
    desc = (
        appearance_desc.strip()
        if isinstance(appearance_desc, str) and appearance_desc.strip()
        else DEFAULT_APPEARANCE_DESC
    )
    return STUDIO_LOCK_PREFIX + desc + STUDIO_LOOP_SUFFIX


def build_transition_prefix(appearance_desc: str | None = None, *, pillow: bool = False) -> str:
    desc = (
        appearance_desc.strip()
        if isinstance(appearance_desc, str) and appearance_desc.strip()
        else DEFAULT_APPEARANCE_DESC
    )
    lock = STUDIO_LOCK_PREFIX
    if pillow:
        lock = lock.replace("no props", "only the exact chin support shown in the target reference")
        lock += (
            "Bring the reference support into view continuously before chin contact. "
            "Keep it visible as the head settles; no last-frame cut or object pop-in. "
        )
    return lock + desc + STUDIO_TRANSITION_SUFFIX


BASE_STUDIO_PREFIX = build_studio_prefix()

STAR_TRANSITION_EDGES: tuple[tuple[str, str], ...] = (
    ("stand", "walk_right"),
    ("stand", "sleep"),
    ("stand", "easter_sploot"),
    ("stand", "easter_belly"),
    ("stand", "easter_pillow"),
    ("walk_left", "walk_right"),
)

TRANSITION_PRESETS: dict[str, tuple[tuple[str, str], ...]] = {
    "star": STAR_TRANSITION_EDGES,
    "multi-hub": tuple((edge.from_state, edge.to_state) for edge in MULTI_HUB_TRANSITION_EDGES),
}

TRANSITION_MOTION_PROMPTS: dict[str, str] = {
    "stand->walk_right": (
        "Starting seated calmly on the flat studio floor, the cat smoothly shifts its weight forward, "
        "rises gracefully onto all four legs, turns its body to face right, and takes a fluid first "
        "walking stride into the right-facing walk pose on the solid #888888 grey backdrop."
    ),
    "stand->sleep": (
        "Starting seated upright on the flat floor, the cat smoothly lowers its chest and shoulders, "
        "tucks its front and hind paws underneath, curls its tail neatly around its body, lowers its "
        "head, and gently closes its eyes into the curled sleeping pose."
    ),
    "stand->easter_sploot": (
        "Starting seated upright on the flat floor, the cat leans forward gently, stretches its front "
        "paws out ahead, slides its belly flat onto the ground, and extends its hind legs backward "
        "into a relaxed full-body sploot pose."
    ),
    "stand->easter_belly": (
        "Starting seated calmly on the flat floor, the cat lowers its shoulder softly, flops over onto "
        "its side, and playfully rolls onto its back with paws curled upward to expose its fluffy belly "
        "in the final belly-up pose."
    ),
    "stand->easter_pillow": (
        "Starting seated upright on the flat floor, the cat folds its front legs softly, lowers its "
        "body down comfortably, rests its chin down in cozy relaxation, and narrows its eyes into "
        "the content pillow-chill pose."
    ),
    "walk_left->walk_right": (
        "Starting in a left-facing standing walk stance on the flat floor, the cat performs a natural "
        "in-place 180-degree turnaround by stepping smoothly with its front and hind paws and curving "
        "its spine and tail until it stands facing cleanly right."
    ),
    "easter_sploot->sleep": (
        "Starting stretched flat in a relaxed sploot on the floor, the cat softly draws its outstretched "
        "paws inward, curls its torso and tail snugly into a warm ball, lowers its head, and shuts its "
        "eyes peacefully into the sleeping pose."
    ),
    "easter_sploot->easter_belly": (
        "Starting lying flat on its stomach in a sploot pose, the cat lazily twists its shoulders and "
        "hips to roll sideways onto its back, relaxing all four paws upward to show its soft belly in "
        "the belly-up pose."
    ),
    "easter_sploot->easter_pillow": (
        "Starting lying flat on the floor in a sploot pose, the cat tucks its front paws closer, shifts "
        "into a cozy loaf-like rest, settles its chin comfortably forward, and half-closes its eyes "
        "into the pillow-chill pose."
    ),
    "easter_sploot->walk_right": (
        "Starting stretched flat on the floor in a sploot pose, the cat pulls its paws under its chest, "
        "pushes smoothly up onto all four legs, turns to face right, and steps cleanly into the "
        "right-facing walk stance."
    ),
    "stand->drag": (
        "Starting seated on the flat floor with strictly NO human hands or strings visible, the cat is "
        "gently lifted upward off the ground into a suspended mid-air dangle pose with wide curious eyes "
        "and softly hanging paws."
    ),
    "fall->stand": (
        "Starting suspended mid-air preparing to land, the cat smoothly descends onto the flat studio "
        "floor, touches down lightly on its paws with a soft cushioning bend, gathers its hind legs, "
        "and settles neatly into the upright seated pose."
    ),
}

RAW_EASTER_FALLBACK_STEMS: dict[str, str] = {
    "easter_sploot": "01_sploot_front",
    "easter_belly": "03_desk_belly_up",
    "easter_pillow": "05_desk_pillow_chill",
}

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


def pil_image_to_data_uri(im: Image.Image, max_side: int = 1024) -> str:
    rgb = im.convert("RGB")
    if max(rgb.size) > max_side:
        rgb = rgb.copy()
        rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=92)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def image_to_data_uri(img_path: Path, max_side: int = 1024) -> str:
    with Image.open(img_path) as im:
        im.load()
        oriented = ImageOps.exif_transpose(im)
        return pil_image_to_data_uri(oriented, max_side=max_side)


def _has_meaningful_alpha(img: Image.Image) -> bool:
    if img.mode != "RGBA":
        return False
    min_alpha, _ = img.getchannel("A").getextrema()
    return min_alpha < 250


def is_studio_grey_background(
    img: Image.Image,
    *,
    tolerance: float = 18.0,
    max_std: float = 10.0,
) -> bool:
    """Detect whether all 4 corners already match a uniform #888888 studio backdrop."""
    if _has_meaningful_alpha(img):
        return False
    rgb = img.convert("RGB")
    w, h = rgb.size
    patch = max(2, min(16, min(w, h) // 16))
    boxes = (
        (0, 0, patch, patch),
        (max(0, w - patch), 0, w, patch),
        (0, max(0, h - patch), patch, h),
        (max(0, w - patch), max(0, h - patch), w, h),
    )
    tr, tg, tb = STUDIO_GREY_RGB
    for box in boxes:
        crop = rgb.crop(box)
        raw = crop.tobytes()
        n = len(raw) // 3
        if n <= 0:
            return False
        mr = sum(raw[0::3]) / float(n)
        mg = sum(raw[1::3]) / float(n)
        mb = sum(raw[2::3]) / float(n)
        if max(abs(mr - tr), abs(mg - tg), abs(mb - tb)) > tolerance:
            return False
        var = (
            sum(
                (raw[i] - mr) ** 2 + (raw[i + 1] - mg) ** 2 + (raw[i + 2] - mb) ** 2
                for i in range(0, len(raw), 3)
            )
            / (n * 3.0)
        )
        if math.sqrt(var) > max_std:
            return False
    return True


def _import_rembg_lazy() -> Any:
    import rembg  # type: ignore[import-untyped]

    return rembg


def prepare_studio_grey_frame(
    img_path: Path | str | Image.Image,
    *,
    skip_rembg: bool = False,
    session: Any = None,
    session_factory: Callable[[], Any] | None = None,
    mirror: bool = False,
    canvas_size: int = 1024,
    fill_ratio: float = 0.84,
) -> Image.Image:
    """Normalize any pose image (studio grey, RGBA cutout, or real photo) onto solid #888888."""
    if isinstance(img_path, Image.Image):
        im = img_path.copy()
    else:
        with Image.open(img_path) as opened:
            opened.load()
            im = ImageOps.exif_transpose(opened).copy()

    if is_studio_grey_background(im):
        rgb = im.convert("RGB")
        if mirror:
            rgb = ImageOps.mirror(rgb)
        if max(rgb.size) > canvas_size:
            rgb = rgb.copy()
            rgb.thumbnail((canvas_size, canvas_size), Image.Resampling.LANCZOS)
        return rgb

    if _has_meaningful_alpha(im):
        cutout = im.convert("RGBA")
    elif not skip_rembg:
        rembg_mod = _import_rembg_lazy()
        active_session = session if session is not None else (
            session_factory() if session_factory else rembg_mod.new_session("birefnet-general")
        )
        cutout = rembg_mod.remove(im, session=active_session).convert("RGBA")
    else:
        cutout = im.convert("RGBA")

    if mirror:
        cutout = ImageOps.mirror(cutout)

    alpha = cutout.getchannel("A")
    clean_mask = alpha.point(lambda a: 255 if a > 12 else 0)
    bbox = clean_mask.getbbox() or alpha.getbbox()
    subject = cutout.crop(bbox) if bbox is not None else cutout

    side = max(64, int(canvas_size))
    max_inner = max(32, int(round(side * fill_ratio)))
    scale = min(max_inner / max(1, subject.width), max_inner / max(1, subject.height))
    new_w = max(1, int(round(subject.width * scale)))
    new_h = max(1, int(round(subject.height * scale)))
    resized = subject.resize((new_w, new_h), Image.Resampling.LANCZOS)

    canvas = Image.new("RGB", (side, side), STUDIO_GREY_RGB)
    px = (side - new_w) // 2
    py = (side - new_h) // 2
    canvas.paste(resized, (px, py), resized)
    return canvas


def _transition_endpoint_loader(skip_rembg: bool, session: Any = None) -> Callable[[Path, bool], str]:
    cache: dict[tuple[Path, bool], str] = {}
    lock = threading.Lock()

    def get_session() -> Any:
        nonlocal session
        if session is None:
            session = _import_rembg_lazy().new_session("birefnet-general")
        return session

    def load(path: Path, mirror: bool) -> str:
        key = (path, mirror)
        with lock:
            if key not in cache:
                frame = prepare_studio_grey_frame(
                    path, mirror=mirror, skip_rembg=skip_rembg, session_factory=get_session,
                )
                cache[key] = pil_image_to_data_uri(frame)
            return cache[key]

    return load


def find_transition_source_image(
    generated_dir: Path,
    state_name: str,
    *,
    raw_dir: Path | None = None,
) -> tuple[Path | None, bool]:
    """Locate source image for a transition endpoint and return (path, needs_mirror)."""

    def _find_in(directory: Path, stem: str) -> Path | None:
        if not directory.is_dir():
            return None
        for ext in (".jpg", ".png", ".jpeg"):
            candidate = directory / f"{stem}{ext}"
            if candidate.is_file():
                return candidate
        return None

    if state_name == "walk_right":
        found = _find_in(generated_dir, "walk_right") or _find_in(generated_dir, "walk")
        return found, False

    if state_name == "walk_left":
        direct = _find_in(generated_dir, "walk_left")
        if direct is not None:
            return direct, False
        walk_base = _find_in(generated_dir, "walk")
        return walk_base, (walk_base is not None)

    found = _find_in(generated_dir, state_name)
    if found is not None:
        return found, False

    if raw_dir is not None and state_name in RAW_EASTER_FALLBACK_STEMS:
        fallback = _find_in(raw_dir, RAW_EASTER_FALLBACK_STEMS[state_name])
        if fallback is not None:
            return fallback, False

    return None, False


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


def _submit_and_download_video(
    label: str,
    *,
    base_url: str,
    api_key: str,
    payload: dict[str, Any],
    out_path: Path,
) -> tuple[str, bool, str]:
    status, body = _http_json(f"{base_url}/api/v1/video/generate", api_key, payload)
    if status != 200 or not body.get("success", True):
        return label, False, f"submit failed http={status}: {json.dumps(body, ensure_ascii=False)[:300]}"

    data = body.get("data") if isinstance(body.get("data"), dict) else body
    task_id = data.get("taskId") or data.get("task_id")
    if not task_id:
        return label, False, f"missing taskId: {json.dumps(body, ensure_ascii=False)[:300]}"

    print(f"[{label}] submitted task_id={task_id}", flush=True)

    for attempt in range(1, 80):
        time.sleep(5)
        q_status, q_body = _http_json(f"{base_url}/api/v1/video/status/{task_id}", api_key, timeout=30)
        q_data = q_body.get("data") if isinstance(q_body.get("data"), dict) else q_body
        st = str(q_data.get("status") or q_data.get("state") or "").upper()
        if attempt % 4 == 0 or st not in {"PENDING", "RUNNING", "PROCESSING", "QUEUED"}:
            print(f"[{label}] poll #{attempt} http={q_status} state={st}", flush=True)
        if st in {"COMPLETED", "SUCCESS", "SUCCEEDED"}:
            video_url = (
                (q_data.get("videoList") or [{}])[0].get("url")
                or q_data.get("videoUrl")
                or q_data.get("url")
            )
            if not video_url:
                return label, False, f"completed without video url: {json.dumps(q_data, ensure_ascii=False)[:300]}"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".download-", dir=out_path.parent) as tmp:
                tmp_path = Path(tmp) / out_path.name
                urllib.request.urlretrieve(video_url, tmp_path)
                if not tmp_path.stat().st_size:
                    return label, False, f"downloaded empty video (task={task_id})"
                tmp_path.replace(out_path)
            return label, True, f"downloaded {out_path.stat().st_size} bytes (task={task_id})"
        if st in {"FAILED", "CANCELLED", "ERROR"}:
            return label, False, f"task failed: {json.dumps(q_body, ensure_ascii=False)[:300]}"

    return label, False, f"timed out polling task={task_id}"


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
    if not force and out_path.is_file() and out_path.stat().st_size:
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
    return _submit_and_download_video(
        state,
        base_url=base_url,
        api_key=api_key,
        payload=payload,
        out_path=out_path,
    )


def generate_one_transition(
    from_state: str,
    to_state: str,
    *,
    base_url: str,
    api_key: str,
    generated_dir: Path,
    out_dir: Path,
    raw_dir: Path | None = None,
    model: str = DEFAULT_MODEL,
    duration: int = DEFAULT_DURATION,
    resolution: str = DEFAULT_RESOLUTION,
    force: bool = False,
    appearance_desc: str | None = None,
    skip_rembg: bool = False,
    session: Any = None,
    endpoint_uri: Callable[[Path, bool], str] | None = None,
) -> tuple[str, bool, str]:
    """Generate a single directed FLF2V transition video into out_dir/transitions/<from>__to__<to>.mp4."""
    key = f"{from_state}->{to_state}"
    out_path = out_dir / "transitions" / f"{from_state}__to__{to_state}.mp4"
    if not force and out_path.is_file() and out_path.stat().st_size:
        return key, True, f"cached ({out_path.stat().st_size} bytes)"

    first_src, first_mirror = find_transition_source_image(generated_dir, from_state, raw_dir=raw_dir)
    if first_src is None:
        return key, False, f"source image for from_state '{from_state}' not found in {generated_dir}"

    last_src, last_mirror = find_transition_source_image(generated_dir, to_state, raw_dir=raw_dir)
    if last_src is None:
        return key, False, f"source image for to_state '{to_state}' not found in {generated_dir}"

    motion_prompt = TRANSITION_MOTION_PROMPTS.get(key)
    if not motion_prompt:
        return key, False, f"no transition prompt defined for '{key}'"
    prompt = build_transition_prefix(appearance_desc, pillow=to_state == "easter_pillow") + motion_prompt

    if endpoint_uri is None:
        endpoint_uri = _transition_endpoint_loader(skip_rembg, session)
    payload = {
        "model": model,
        "prompt": prompt,
        "duration": duration,
        "resolution": resolution,
        "aspectRatio": "adaptive",
        "generateAudio": False,
        "watermark": False,
        "firstFrameImageUrl": endpoint_uri(first_src, first_mirror),
        "lastFrameImageUrl": endpoint_uri(last_src, last_mirror),
        "userId": 1,
        "userName": "xiaomi",
        "projectName": "xiaomi-desktop-pet",
    }
    return _submit_and_download_video(
        key,
        base_url=base_url,
        api_key=api_key,
        payload=payload,
        out_path=out_path,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate seamless FLF2V loop and transition videos for desktop pets.")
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
    parser.add_argument("--raw-dir", default=None)
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--appearance", default=None, help="Custom cat appearance prompt override")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--duration", type=int, default=DEFAULT_DURATION)
    parser.add_argument("--resolution", default=DEFAULT_RESOLUTION)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--max-workers", type=int, default=6)
    parser.add_argument(
        "--transitions",
        action="store_true",
        help="Also generate FLF2V transition videos into <out-dir>/transitions/",
    )
    parser.add_argument(
        "--transition-preset",
        choices=tuple(TRANSITION_PRESETS.keys()),
        default="multi-hub",
        help="Transition preset edge set: 'multi-hub' (12 edges) or 'star' (6 edges)",
    )
    parser.add_argument(
        "--transitions-only",
        action="store_true",
        help="Only generate transition videos without running base loop state videos",
    )
    parser.add_argument(
        "--skip-rembg",
        action="store_true",
        help="Skip rembg during non-grey photo preprocessing",
    )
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
        raw_dir = Path(args.raw_dir) if args.raw_dir else (pet_base / "raw_photos")
        out_dir = Path(args.out_dir) if args.out_dir else (pet_base / "generated_videos")
        appearance_desc = args.appearance or _load_appearance_from_meta(pet_base)
    else:
        gen_dir = Path(args.generated_dir) if args.generated_dir else Path("assets/generated_raw")
        raw_dir = Path(args.raw_dir) if args.raw_dir else Path("assets/raw_photos")
        out_dir = Path(args.out_dir) if args.out_dir else Path("assets/generated_videos")
        appearance_desc = args.appearance or _load_appearance_from_meta(gen_dir.parent)

    run_transitions = bool(args.transitions or args.transitions_only)
    states = [] if args.transitions_only else [s.strip() for s in args.states.split(",") if s.strip()]
    transition_edges = list(TRANSITION_PRESETS[args.transition_preset]) if run_transitions else []

    if not states and not transition_edges:
        print("No states or transitions specified.", file=sys.stderr)
        return 1

    failures = 0
    total_jobs = len(states) + len(transition_edges)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(args.max_workers, total_jobs))) as pool:
        futs = {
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
            ): st
            for st in states
        }
        endpoint_uri = _transition_endpoint_loader(args.skip_rembg)
        for from_state, to_state in transition_edges:
            future = pool.submit(
                generate_one_transition,
                from_state,
                to_state,
                base_url=base_url,
                api_key=api_key,
                generated_dir=gen_dir,
                raw_dir=raw_dir,
                out_dir=out_dir,
                model=args.model,
                duration=args.duration,
                resolution=args.resolution,
                force=args.force,
                appearance_desc=appearance_desc,
                endpoint_uri=endpoint_uri,
            )
            futs[future] = f"{from_state}->{to_state}"
        for fut in concurrent.futures.as_completed(futs):
            try:
                label, ok, msg = fut.result()
            except Exception as exc:
                label, ok, msg = futs[fut], False, str(exc)
            tag = "OK" if ok else "FAIL"
            print(f"[{tag}] {label}: {msg}", flush=True)
            if not ok:
                failures += 1

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
