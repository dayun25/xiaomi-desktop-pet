"""Pure-logic update checker for the desktop pet (Pages manifest + GitHub API fallback)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from app.version import APP_VERSION

logger = logging.getLogger("xiaomi_pet")

PAGES_BASE_URL = "https://dayun25.github.io/xiaomi-desktop-pet/"
PAGES_MANIFEST_URL = "https://dayun25.github.io/xiaomi-desktop-pet/downloads/manifest.json"
GITHUB_LATEST_RELEASE_URL = "https://api.github.com/repos/dayun25/xiaomi-desktop-pet/releases/latest"
RELEASE_PAGE_URL = PAGES_BASE_URL
DEFAULT_TIMEOUT_SEC = 7.0
DEFAULT_GITHUB_PROXY_PREFIXES: tuple[str, ...] = (
    "https://ghfast.top/",
    "https://gh-proxy.com/",
)

_VERSION_RE = re.compile(r"^[vV]?\s*(\d+(?:\.\d+)*)")


@dataclass(frozen=True)
class ReleaseInfo:
    """Normalized release metadata parsed from Pages manifest or GitHub API."""

    version: str
    tag_name: str
    name: str
    notes: str
    published_at: str
    download_url: str
    page_url: str
    asset_name: str = ""
    source: str = "pages"
    sha256: str = ""
    fallback_download_url: str = ""
    size_bytes: int = 0
    mirror_urls: tuple[str, ...] = ()


@dataclass(frozen=True)
class InstallTarget:
    """Detected packaged installation target eligible for in-place self-update."""

    platform_kind: str  # "windows" | "macos"
    target_path: Path  # Windows install dir containing 小咪.exe, or macOS 小咪.app bundle
    executable_name: str  # e.g. "小咪.exe" or "小咪"
    writable: bool


class UpdateError(RuntimeError):
    """User-facing error raised during update download, verification, or staging."""


class UpdateCancelledError(UpdateError):
    """Raised when the user cancels an active update download."""


class SlowDownloadError(UpdateError):
    """Raised when a mirror sustains crawling throughput so caller can auto-switch mirrors."""


PROBE_TIMEOUT_SEC = 3.5
SLOW_SWITCH_WARMUP_SEC = 4.0
SLOW_SWITCH_WINDOW_SEC = 10.0
SLOW_SWITCH_MIN_BYTES_PER_SEC = 32 * 1024


@dataclass(frozen=True)
class UpdateCheckResult:
    """Structured result of an update check."""

    status: str  # "available" | "up_to_date" | "ignored" | "error"
    current_version: str
    release: ReleaseInfo | None = None
    error: str | None = None

    @property
    def has_update(self) -> bool:
        return self.status == "available" and self.release is not None


def normalize_version(raw: str | None) -> str:
    """Strip whitespace and leading v/V prefix from a version string."""
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip()
    if cleaned.startswith(("v", "V")):
        cleaned = cleaned[1:].strip()
    return cleaned


def parse_version(raw: str | None) -> tuple[int, ...]:
    """Parse a semver-like string ('v1.3.3', '1.10.2') into a tuple of ints."""
    if not isinstance(raw, str):
        return ()
    match = _VERSION_RE.match(raw.strip())
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def compare_versions(v1: str | None, v2: str | None) -> int:
    """Compare two version strings numerically; returns -1, 0, or 1."""
    p1 = parse_version(v1)
    p2 = parse_version(v2)
    if not p1 and not p2:
        n1, n2 = normalize_version(v1), normalize_version(v2)
        if n1 == n2:
            return 0
        return -1 if n1 < n2 else 1
    if not p1:
        return -1
    if not p2:
        return 1
    max_len = max(len(p1), len(p2))
    padded1 = p1 + (0,) * (max_len - len(p1))
    padded2 = p2 + (0,) * (max_len - len(p2))
    if padded1 < padded2:
        return -1
    if padded1 > padded2:
        return 1
    return 0


def is_newer_version(latest: str | None, current: str | None) -> bool:
    """Return True if `latest` is a valid version strictly greater than `current`."""
    if not parse_version(latest):
        return False
    return compare_versions(latest, current) > 0


def is_same_version(v1: str | None, v2: str | None) -> bool:
    """Return True if two non-empty versions represent the same release."""
    n1 = normalize_version(v1)
    n2 = normalize_version(v2)
    if not n1 or not n2:
        return False
    p1 = parse_version(n1)
    p2 = parse_version(n2)
    if p1 and p2:
        return compare_versions(n1, n2) == 0
    return n1.lower() == n2.lower()


def detect_platform_asset_suffix(
    platform_name: str | None = None,
    machine: str | None = None,
) -> str | None:
    """Return the expected release asset suffix for the current OS and CPU architecture."""
    plat = (platform_name if platform_name is not None else sys.platform).strip().lower()
    arch = (machine if machine is not None else platform.machine()).strip().lower()

    if plat.startswith("win"):
        return "Windows-x64.zip"
    if plat == "darwin":
        if arch in ("arm64", "aarch64"):
            return "macOS-AppleSilicon.zip"
        if arch in ("x86_64", "amd64", "i386", "x86"):
            return "macOS-Intel.zip"
        return "macOS-AppleSilicon.zip"
    return None


def resolve_mirror_url(raw_url: str | None, pages_base_url: str = PAGES_BASE_URL) -> str | None:
    """Resolve a relative Pages mirror_url (e.g. './downloads/...') into an absolute URL."""
    if not isinstance(raw_url, str):
        return None
    trimmed = raw_url.strip()
    if not trimmed:
        return None
    lower = trimmed.lower()
    if lower.startswith("https://") or lower.startswith("http://"):
        return trimmed
    base = pages_base_url.rstrip("/") + "/"
    if trimmed.startswith("./"):
        trimmed = trimmed[2:]
    relative = trimmed.lstrip("/")
    if not relative:
        return None
    return base + relative


def summarize_release_notes(body: str | None, max_chars: int = 480) -> str:
    """Compact markdown release body into a readable summary for update dialogs."""
    if not isinstance(body, str) or not body.strip():
        return "包含最新体验优化与问题修复。"
    lines: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Strip leading markdown heading markers while keeping readable text
        cleaned = re.sub(r"^#{1,6}\s*", "", line)
        if cleaned:
            lines.append(cleaned)
    text = "\n".join(lines).strip()
    if not text:
        return "包含最新体验优化与问题修复。"
    if len(text) > max_chars:
        return text[: max_chars - 1].rstrip() + "…"
    return text


def normalize_sha256(raw: str | None) -> str:
    """Normalize an optional 'sha256:<hex>' digest string into lowercase 64-char hex."""
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip().lower()
    if cleaned.startswith("sha256:"):
        cleaned = cleaned[7:].strip()
    if len(cleaned) == 64 and all(ch in "0123456789abcdef" for ch in cleaned):
        return cleaned
    return ""


def compute_file_sha256(file_path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of a file using streaming reads."""
    hasher = hashlib.sha256()
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def verify_file_sha256(file_path: Path, expected_digest: str | None) -> bool:
    """Return True if expected_digest is empty or matches the file's SHA-256 digest."""
    expected = normalize_sha256(expected_digest)
    if not expected:
        return True
    actual = compute_file_sha256(file_path)
    return hmac.compare_digest(actual, expected)


def select_asset_download(
    assets: Any,
    *,
    platform_name: str | None = None,
    machine: str | None = None,
    pages_base_url: str = PAGES_BASE_URL,
) -> tuple[str, str]:
    """Select the best download URL and asset name for the current desktop platform."""
    url, name, _sha, _fallback, _size = select_asset_metadata(
        assets,
        platform_name=platform_name,
        machine=machine,
        pages_base_url=pages_base_url,
    )
    return (url, name)


def normalize_mirror_urls(raw_urls: Any) -> tuple[str, ...]:
    """Filter explicit mirror_urls to unique HTTPS URLs preserving order."""
    if not isinstance(raw_urls, (list, tuple)):
        return ()
    seen: set[str] = set()
    result: list[str] = []
    for item in raw_urls:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if not cleaned.lower().startswith("https://"):
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return tuple(result)


def build_download_candidates(release: ReleaseInfo) -> list[str]:
    """Build ordered, deduplicated download URL candidates for a release.

    Priority:
      1. Explicit ``mirror_urls`` from manifest.json (HTTPS only)
      2. Lightweight CN GitHub proxy candidates when a ``https://github.com/...`` release URL exists
      3. Primary ``download_url`` (GitHub Pages)
      4. Direct ``fallback_download_url`` (GitHub Releases)
    """
    candidates: list[str] = []
    seen: set[str] = set()

    def _add(raw_url: str | None, *, require_https: bool = False) -> None:
        if not isinstance(raw_url, str):
            return
        cleaned = raw_url.strip()
        if not cleaned:
            return
        lower = cleaned.lower()
        if require_https:
            if not lower.startswith("https://"):
                return
        elif not (lower.startswith("https://") or lower.startswith("http://")):
            return
        if cleaned not in seen:
            seen.add(cleaned)
            candidates.append(cleaned)

    for mirror in release.mirror_urls:
        _add(mirror, require_https=True)

    github_url = ""
    for candidate_gh in (release.fallback_download_url, release.download_url):
        if isinstance(candidate_gh, str) and candidate_gh.strip().lower().startswith("https://github.com/"):
            github_url = candidate_gh.strip()
            break
    if github_url:
        for prefix in DEFAULT_GITHUB_PROXY_PREFIXES:
            _add(f"{prefix.rstrip('/')}/{github_url}", require_https=True)

    _add(release.download_url)
    _add(release.fallback_download_url)
    return candidates


def _select_asset_record(
    assets: Any,
    *,
    platform_name: str | None = None,
    machine: str | None = None,
    pages_base_url: str = PAGES_BASE_URL,
) -> tuple[str, str, str, str, int, tuple[str, ...]]:
    """Return (primary_url, asset_name, sha256, fallback_url, size_bytes, mirror_urls)."""
    suffix = detect_platform_asset_suffix(platform_name=platform_name, machine=machine)
    if not suffix or not isinstance(assets, list):
        return ("", "", "", "", 0, ())

    suffix_lower = suffix.lower()
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.strip().lower().endswith(suffix_lower):
            continue
        mirror = resolve_mirror_url(item.get("mirror_url"), pages_base_url=pages_base_url)
        raw_browser = item.get("browser_download_url")
        browser_url = (
            raw_browser.strip()
            if isinstance(raw_browser, str)
            and raw_browser.strip().lower().startswith(("http://", "https://"))
            else ""
        )
        sha256 = normalize_sha256(item.get("digest"))
        raw_size = item.get("size")
        size_bytes = int(raw_size) if isinstance(raw_size, int) and raw_size > 0 else 0
        mirror_urls = normalize_mirror_urls(item.get("mirror_urls"))
        if mirror:
            fallback = browser_url if browser_url and browser_url != mirror else ""
            return (mirror, name.strip(), sha256, fallback, size_bytes, mirror_urls)
        if browser_url:
            return (browser_url, name.strip(), sha256, "", size_bytes, mirror_urls)
    return ("", "", "", "", 0, ())


def select_asset_metadata(
    assets: Any,
    *,
    platform_name: str | None = None,
    machine: str | None = None,
    pages_base_url: str = PAGES_BASE_URL,
) -> tuple[str, str, str, str, int]:
    """Return (primary_url, asset_name, sha256, fallback_url, size_bytes) for this platform."""
    url, name, sha256, fallback, size_bytes, _mirrors = _select_asset_record(
        assets,
        platform_name=platform_name,
        machine=machine,
        pages_base_url=pages_base_url,
    )
    return (url, name, sha256, fallback, size_bytes)


def parse_release_payload(
    data: Any,
    *,
    source: str,
    platform_name: str | None = None,
    machine: str | None = None,
    pages_base_url: str = PAGES_BASE_URL,
) -> ReleaseInfo | None:
    """Parse Pages manifest.json or GitHub releases/latest payload into ReleaseInfo."""
    if not isinstance(data, dict):
        return None
    raw_tag = data.get("tag_name")
    if not isinstance(raw_tag, str) or not parse_version(raw_tag):
        return None

    tag_name = raw_tag.strip()
    version = normalize_version(tag_name)
    raw_name = data.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else f"v{version}"
    published_at = data.get("published_at")
    published = published_at.strip() if isinstance(published_at, str) else ""
    notes = summarize_release_notes(data.get("body"))

    download_url, asset_name, sha256, fallback_url, size_bytes, mirror_urls = _select_asset_record(
        data.get("assets"),
        platform_name=platform_name,
        machine=machine,
        pages_base_url=pages_base_url,
    )
    if not download_url:
        download_url = RELEASE_PAGE_URL

    return ReleaseInfo(
        version=version,
        tag_name=tag_name,
        name=name,
        notes=notes,
        published_at=published,
        download_url=download_url,
        page_url=RELEASE_PAGE_URL,
        asset_name=asset_name,
        source=source,
        sha256=sha256,
        fallback_download_url=fallback_url,
        size_bytes=size_bytes,
        mirror_urls=mirror_urls,
    )


def fetch_json(url: str, timeout: float = DEFAULT_TIMEOUT_SEC) -> dict[str, Any]:
    """Fetch JSON document over HTTPS with a short timeout."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"XiaoMi-Desktop-Pet/{APP_VERSION}",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Release payload root is not a JSON object")
    return parsed


def check_for_update(
    *,
    current_version: str = APP_VERSION,
    ignored_version: str = "",
    respect_ignored: bool = False,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    fetcher: Callable[[str, float], dict[str, Any]] | None = None,
    platform_name: str | None = None,
    machine: str | None = None,
    pages_manifest_url: str = PAGES_MANIFEST_URL,
    github_api_url: str = GITHUB_LATEST_RELEASE_URL,
    pages_base_url: str = PAGES_BASE_URL,
) -> UpdateCheckResult:
    """Check for a newer release using Pages manifest first, falling back to GitHub API.

    Never raises network or parsing exceptions.
    """
    http_get = fetcher if fetcher is not None else fetch_json
    clean_current = normalize_version(current_version) or APP_VERSION
    sources = (
        ("pages", pages_manifest_url),
        ("github", github_api_url),
    )

    last_error: str = ""
    release: ReleaseInfo | None = None
    for source_name, url in sources:
        try:
            payload = http_get(url, timeout)
            parsed = parse_release_payload(
                payload,
                source=source_name,
                platform_name=platform_name,
                machine=machine,
                pages_base_url=pages_base_url,
            )
            if parsed is not None:
                release = parsed
                break
            last_error = f"{source_name} 更新清单格式无效"
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
            logger.info("Update source '%s' failed: %s", source_name, exc)
            last_error = str(exc) or exc.__class__.__name__
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.info("Unexpected error from update source '%s': %s", source_name, exc)
            last_error = str(exc) or exc.__class__.__name__

    if release is None:
        return UpdateCheckResult(
            status="error",
            current_version=clean_current,
            release=None,
            error=last_error or "无法连接更新服务器",
        )

    if not is_newer_version(release.version, clean_current):
        return UpdateCheckResult(
            status="up_to_date",
            current_version=clean_current,
            release=release,
        )

    if respect_ignored and is_same_version(release.version, ignored_version):
        return UpdateCheckResult(
            status="ignored",
            current_version=clean_current,
            release=release,
        )

    return UpdateCheckResult(
        status="available",
        current_version=clean_current,
        release=release,
    )


def _is_dir_writable(directory: Path) -> bool:
    try:
        if not directory.is_dir():
            return False
        probe = directory / f".xiaomi_write_probe_{os.getpid()}"
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def detect_install_target(
    *,
    frozen: bool | None = None,
    executable: str | Path | None = None,
    platform_name: str | None = None,
) -> InstallTarget | None:
    """Detect whether the app is running as a packaged Windows/macOS install that can self-update."""
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    if not is_frozen:
        return None
    plat = (platform_name if platform_name is not None else sys.platform).strip().lower()
    exe_path = Path(executable if executable is not None else sys.executable).resolve()

    if plat.startswith("win"):
        install_dir = exe_path.parent
        return InstallTarget(
            platform_kind="windows",
            target_path=install_dir,
            executable_name=exe_path.name,
            writable=_is_dir_writable(install_dir),
        )

    if plat == "darwin":
        for parent in exe_path.parents:
            if parent.suffix == ".app":
                return InstallTarget(
                    platform_kind="macos",
                    target_path=parent,
                    executable_name=exe_path.name,
                    writable=_is_dir_writable(parent.parent),
                )
    return None


def can_self_update(
    release: ReleaseInfo | None = None,
    *,
    frozen: bool | None = None,
    executable: str | Path | None = None,
    platform_name: str | None = None,
) -> bool:
    """Return True if this running build supports one-click in-app download & self-replace."""
    target = detect_install_target(
        frozen=frozen,
        executable=executable,
        platform_name=platform_name,
    )
    if target is None or not target.writable:
        return False
    if release is not None:
        url = (release.download_url or "").strip().lower()
        name = (release.asset_name or "").strip().lower()
        if not (url.endswith(".zip") or name.endswith(".zip")):
            return False
    return True


def _probe_single_url_latency(url: str, timeout: float = PROBE_TIMEOUT_SEC) -> float | None:
    """Measure HEAD latency in seconds for a candidate URL; return None if unreachable."""
    t0 = time.monotonic()
    req = urllib.request.Request(
        url,
        method="HEAD",
        headers={
            "User-Agent": f"XiaoMi-Desktop-Pet/{APP_VERSION}",
            "Accept": "*/*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if 200 <= status < 400:
                return max(0.001, time.monotonic() - t0)
    except Exception:
        return None
    return None


def rank_download_candidates(
    urls: list[str],
    *,
    timeout: float = PROBE_TIMEOUT_SEC,
    probe_fn: Callable[[str, float], float | None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[str]:
    """Concurrently probe candidate download URLs and put the fastest healthy mirrors first."""
    if len(urls) <= 1:
        return list(urls)
    if cancel_event is not None and cancel_event.is_set():
        return list(urls)
    prober = probe_fn if probe_fn is not None else _probe_single_url_latency
    latencies: dict[str, float] = {}
    max_workers = min(len(urls), 6)
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {pool.submit(prober, url, timeout): url for url in urls}
        for fut in as_completed(future_map):
            url = future_map[fut]
            try:
                lat = fut.result()
            except Exception:
                lat = None
            if lat is not None and lat >= 0.0:
                latencies[url] = float(lat)

    healthy = sorted(
        (u for u in urls if u in latencies),
        key=lambda u: latencies[u],
    )
    fallback = [u for u in urls if u not in latencies]
    return healthy + fallback


def _download_single_url(
    url: str,
    dest_path: Path,
    *,
    expected_size: int = 0,
    timeout: float = 60.0,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    allow_slow_switch: bool = False,
) -> None:
    existing = dest_path.stat().st_size if dest_path.is_file() else 0
    if expected_size > 0 and existing == expected_size:
        if progress_cb is not None:
            progress_cb(existing, expected_size)
        return
    if expected_size > 0 and existing > expected_size:
        dest_path.unlink(missing_ok=True)
        existing = 0

    headers = {
        "User-Agent": f"XiaoMi-Desktop-Pet/{APP_VERSION}",
        "Accept": "*/*",
    }
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        resumed = (status == 206) and existing > 0
        start_offset = existing if resumed else 0
        raw_len = resp.headers.get("Content-Length")
        content_range = resp.headers.get("Content-Range") or ""
        total = 0
        if "/" in content_range:
            tail = content_range.rsplit("/", 1)[-1].strip()
            if tail.isdigit():
                total = int(tail)
        if total <= 0 and raw_len and raw_len.isdigit():
            total = start_offset + int(raw_len)
        if total <= 0:
            total = max(0, int(expected_size))
        downloaded = start_offset
        if progress_cb is not None:
            progress_cb(downloaded, total)
        mode = "ab" if resumed else "wb"
        started_at = time.monotonic()
        window_start = started_at
        window_bytes = 0
        with dest_path.open(mode) as out_fh:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise UpdateCancelledError("已取消下载更新")
                chunk = resp.read(65536)
                if not chunk:
                    break
                out_fh.write(chunk)
                chunk_len = len(chunk)
                downloaded += chunk_len
                if progress_cb is not None:
                    progress_cb(downloaded, total)
                if allow_slow_switch:
                    now = time.monotonic()
                    if now - started_at >= SLOW_SWITCH_WARMUP_SEC:
                        window_bytes += chunk_len
                        elapsed_win = now - window_start
                        if elapsed_win >= SLOW_SWITCH_WINDOW_SEC:
                            bps = window_bytes / max(0.1, elapsed_win)
                            if bps < SLOW_SWITCH_MIN_BYTES_PER_SEC:
                                raise SlowDownloadError(
                                    f"当前线路速度较慢（{bps / 1024:.1f} KB/s），自动切换备用镜像"
                                )
                            window_start = now
                            window_bytes = 0
                    else:
                        window_start = now
                        window_bytes = 0
        if downloaded <= 0:
            raise UpdateError("下载到的安装包为空")
        if total > 0 and downloaded < total:
            raise UpdateError(f"连接提前中断（已下载 {downloaded} / {total} 字节）")


def download_release_asset(
    release: ReleaseInfo,
    staging_dir: Path,
    *,
    timeout: float = 60.0,
    max_attempts_per_url: int = 4,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    downloader: Callable[..., None] | None = None,
) -> Path:
    """Download the release zip into staging_dir with Range resume, retries, mirror fallback & SHA-256."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(release.asset_name or f"XiaoMi-Pet-v{release.version}.zip").name
    if not safe_name.lower().endswith(".zip"):
        safe_name = f"XiaoMi-Pet-v{release.version}.zip"
    zip_path = staging_dir / safe_name

    # Fast path: reuse already-downloaded & SHA-256 verified archive if present.
    if (
        zip_path.is_file()
        and zip_path.stat().st_size > 0
        and release.sha256
        and verify_file_sha256(zip_path, release.sha256)
    ):
        cached_size = zip_path.stat().st_size
        if progress_cb is not None:
            progress_cb(cached_size, cached_size)
        return zip_path

    urls = build_download_candidates(release)
    if not urls:
        raise UpdateError("未找到可用的安装包下载地址")

    if downloader is None and len(urls) > 1:
        urls = rank_download_candidates(urls, cancel_event=cancel_event)

    dl_fn = downloader if downloader is not None else _download_single_url
    max_rounds = 1 if downloader is not None else max(1, int(max_attempts_per_url))
    last_exc: Exception | None = None
    sha_mismatch_exc: UpdateError | None = None
    blacklisted: set[str] = set()

    for round_idx in range(1, max_rounds + 1):
        round_urls = [u for u in urls if u not in blacklisted]
        if not round_urls:
            break
        for idx, url in enumerate(round_urls):
            if cancel_event is not None and cancel_event.is_set():
                zip_path.unlink(missing_ok=True)
                raise UpdateCancelledError("已取消下载更新")
            had_partial_before = zip_path.is_file() and zip_path.stat().st_size > 0
            has_backup = (idx + 1 < len(round_urls)) or (round_idx < max_rounds and len(round_urls) > 1)
            try:
                if downloader is not None:
                    dl_fn(
                        url,
                        zip_path,
                        expected_size=release.size_bytes,
                        timeout=timeout,
                        progress_cb=progress_cb,
                        cancel_event=cancel_event,
                    )
                else:
                    dl_fn(
                        url,
                        zip_path,
                        expected_size=release.size_bytes,
                        timeout=timeout,
                        progress_cb=progress_cb,
                        cancel_event=cancel_event,
                        allow_slow_switch=has_backup and round_idx == 1,
                    )
            except UpdateCancelledError:
                zip_path.unlink(missing_ok=True)
                raise
            except SlowDownloadError as exc:
                last_exc = exc
                logger.info("Auto-switching from slow mirror %s: %s", url, exc)
                continue
            except Exception as exc:
                last_exc = exc
                logger.info("Download source %s round %d/%d failed: %s", url, round_idx, max_rounds, exc)
                if cancel_event is None or not cancel_event.is_set():
                    if has_backup:
                        time.sleep(0.3)
                continue

            if not zip_path.is_file() or zip_path.stat().st_size <= 0:
                zip_path.unlink(missing_ok=True)
                last_exc = UpdateError("下载到的安装包为空")
                blacklisted.add(url)
                continue

            if verify_file_sha256(zip_path, release.sha256):
                return zip_path

            # Mandatory SHA-256 enforcement: immediately delete corrupt/tampered file and try next source.
            zip_path.unlink(missing_ok=True)
            sha_mismatch_exc = UpdateError("安装包 SHA-256 校验失败，已终止更新以保障安全。")
            last_exc = sha_mismatch_exc
            logger.warning("Download source %s failed SHA-256 verification; deleting file and switching source", url)
            if not had_partial_before:
                blacklisted.add(url)
            continue

        if round_idx < max_rounds and (cancel_event is None or not cancel_event.is_set()):
            time.sleep(0.8)

    if sha_mismatch_exc is not None and (last_exc is sha_mismatch_exc or last_exc is None):
        raise sha_mismatch_exc
    raise UpdateError(f"下载更新包失败：{last_exc or '网络异常'}")


def _safe_extract_zip(zip_path: Path, extract_dir: Path) -> None:
    """Safely extract a zip archive preventing Zip-Slip path traversal."""
    extract_dir.mkdir(parents=True, exist_ok=True)
    root_resolved = extract_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            dest = (extract_dir / member.filename).resolve()
            if root_resolved != dest and root_resolved not in dest.parents:
                raise UpdateError(f"安装包包含非法路径：{member.filename}")
        zf.extractall(extract_dir)


def extract_and_locate_payload(
    zip_path: Path,
    extract_dir: Path,
    target: InstallTarget,
) -> Path:
    """Extract release zip and locate the Windows install dir or macOS .app bundle."""
    extract_dir.mkdir(parents=True, exist_ok=True)
    if target.platform_kind == "macos":
        # Use macOS `ditto` when available to preserve Qt framework symlinks & executable bits.
        ditto_bin = shutil.which("ditto")
        if ditto_bin:
            proc = subprocess.run(
                [ditto_bin, "-x", "-k", str(zip_path), str(extract_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise UpdateError(f"解压 macOS 安装包失败：{proc.stderr.strip() or proc.returncode}")
        else:
            _safe_extract_zip(zip_path, extract_dir)

        for candidate in sorted(extract_dir.rglob("*.app")):
            if candidate.is_dir() and (candidate / "Contents" / "MacOS").is_dir():
                return candidate
        raise UpdateError("安装包中未找到有效的 .app 应用包")

    _safe_extract_zip(zip_path, extract_dir)
    preferred_exe = target.executable_name.lower()
    for exe in sorted(extract_dir.rglob("*.exe")):
        if exe.name.lower() == preferred_exe:
            return exe.parent
    for exe in sorted(extract_dir.rglob("*.exe")):
        if (exe.parent / "_internal").is_dir():
            return exe.parent
    raise UpdateError(f"安装包中未找到 {target.executable_name}")


def build_windows_updater_script(
    *,
    wait_pid: int,
    source_dir: Path,
    target_dir: Path,
    executable_name: str,
    staging_dir: Path,
) -> str:
    """Generate a UTF-8 PowerShell script that waits for exit, mirrors files, and relaunches."""
    def _ps_quote(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    return (
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        f"$waitPid = {int(wait_pid)}\n"
        f"$src = {_ps_quote(str(source_dir))}\n"
        f"$dst = {_ps_quote(str(target_dir))}\n"
        f"$exeName = {_ps_quote(executable_name)}\n"
        f"$staging = {_ps_quote(str(staging_dir))}\n"
        "for ($i = 0; $i -lt 100; $i++) {\n"
        "  if (-not (Get-Process -Id $waitPid -ErrorAction SilentlyContinue)) { break }\n"
        "  Start-Sleep -Milliseconds 300\n"
        "}\n"
        "Start-Sleep -Milliseconds 400\n"
        "& robocopy $src $dst /MIR /R:6 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null\n"
        "$exePath = Join-Path $dst $exeName\n"
        "if (Test-Path -LiteralPath $exePath) {\n"
        "  Start-Process -FilePath $exePath -WorkingDirectory $dst\n"
        "}\n"
        "Start-Sleep -Seconds 2\n"
        "Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue\n"
    )


def build_macos_updater_script(
    *,
    wait_pid: int,
    new_app: Path,
    target_app: Path,
    staging_dir: Path,
) -> str:
    """Generate a POSIX shell script that clears quarantine, atomically replaces .app, and relaunches."""
    q_new = shlex.quote(str(new_app))
    q_target = shlex.quote(str(target_app))
    q_backup = shlex.quote(str(target_app.parent / f".{target_app.name}.old.{int(wait_pid)}"))
    q_stage = shlex.quote(str(staging_dir))
    return (
        "#!/bin/sh\n"
        "set -u\n"
        f"WAIT_PID={int(wait_pid)}\n"
        f"NEW_APP={q_new}\n"
        f"TARGET_APP={q_target}\n"
        f"BACKUP_APP={q_backup}\n"
        f"STAGING_DIR={q_stage}\n"
        "i=0\n"
        "while [ \"$i\" -lt 100 ]; do\n"
        "  if ! kill -0 \"$WAIT_PID\" 2>/dev/null; then\n"
        "    break\n"
        "  fi\n"
        "  sleep 0.3\n"
        "  i=$((i + 1))\n"
        "done\n"
        "sleep 0.4\n"
        "xattr -cr \"$NEW_APP\" 2>/dev/null || true\n"
        "rm -rf \"$BACKUP_APP\" 2>/dev/null || true\n"
        "if [ -d \"$TARGET_APP\" ]; then\n"
        "  mv \"$TARGET_APP\" \"$BACKUP_APP\" || exit 1\n"
        "fi\n"
        "if ditto \"$NEW_APP\" \"$TARGET_APP\"; then\n"
        "  xattr -cr \"$TARGET_APP\" 2>/dev/null || true\n"
        "  rm -rf \"$BACKUP_APP\" 2>/dev/null || true\n"
        "  open -n \"$TARGET_APP\"\n"
        "else\n"
        "  rm -rf \"$TARGET_APP\" 2>/dev/null || true\n"
        "  if [ -d \"$BACKUP_APP\" ]; then\n"
        "    mv \"$BACKUP_APP\" \"$TARGET_APP\" 2>/dev/null || true\n"
        "  fi\n"
        "fi\n"
        "sleep 1\n"
        "rm -rf \"$STAGING_DIR\" 2>/dev/null || true\n"
    )


def stage_and_prepare_self_update(
    release: ReleaseInfo,
    *,
    target: InstallTarget | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    staging_root: Path | None = None,
    downloader: Callable[..., None] | None = None,
) -> tuple[Path, Path, InstallTarget]:
    """Download, verify SHA-256, extract, and return (staging_dir, payload_path, install_target)."""
    resolved_target = target if target is not None else detect_install_target()
    if resolved_target is None:
        raise UpdateError("当前为源码运行模式，请通过发布页下载打包版更新。")
    if not resolved_target.writable:
        raise UpdateError("当前安装目录没有写入权限，请改为浏览器下载后手动覆盖。")

    base_tmp = str(staging_root) if staging_root is not None else None
    staging_dir = Path(tempfile.mkdtemp(prefix="xiaomi_pet_update_", dir=base_tmp))
    try:
        zip_path = download_release_asset(
            release,
            staging_dir,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            downloader=downloader,
        )
        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCancelledError("已取消下载更新")
        payload_path = extract_and_locate_payload(zip_path, staging_dir / "extracted", resolved_target)
        return (staging_dir, payload_path, resolved_target)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def launch_staged_self_update(
    staging_dir: Path,
    payload_path: Path,
    target: InstallTarget,
    *,
    wait_pid: int | None = None,
) -> Path:
    """Write and spawn the detached OS updater script; caller should exit immediately afterward."""
    pid = os.getpid() if wait_pid is None else int(wait_pid)
    if target.platform_kind == "windows":
        script_path = staging_dir / "apply_update.ps1"
        script_text = build_windows_updater_script(
            wait_pid=pid,
            source_dir=payload_path,
            target_dir=target.target_path,
            executable_name=target.executable_name,
            staging_dir=staging_dir,
        )
        # UTF-8 with BOM ensures Windows PowerShell 5.1 parses Chinese paths (小咪.exe) cleanly!
        script_path.write_text(script_text, encoding="utf-8-sig")
        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(script_path),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )
        return script_path

    script_path = staging_dir / "apply_update.sh"
    script_text = build_macos_updater_script(
        wait_pid=pid,
        new_app=payload_path,
        target_app=target.target_path,
        staging_dir=staging_dir,
    )
    script_path.write_text(script_text, encoding="utf-8", newline="\n")
    os.chmod(script_path, 0o700)
    subprocess.Popen(
        ["/bin/sh", str(script_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )
    return script_path
