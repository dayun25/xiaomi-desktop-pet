"""Pure-logic update checker for the desktop pet (Pages manifest + GitHub API fallback)."""

from __future__ import annotations

import json
import logging
import platform
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from app.version import APP_VERSION

logger = logging.getLogger("xiaomi_pet")

PAGES_BASE_URL = "https://dayun25.github.io/xiaomi-desktop-pet/"
PAGES_MANIFEST_URL = "https://dayun25.github.io/xiaomi-desktop-pet/downloads/manifest.json"
GITHUB_LATEST_RELEASE_URL = "https://api.github.com/repos/dayun25/xiaomi-desktop-pet/releases/latest"
RELEASE_PAGE_URL = PAGES_BASE_URL
DEFAULT_TIMEOUT_SEC = 7.0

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


def select_asset_download(
    assets: Any,
    *,
    platform_name: str | None = None,
    machine: str | None = None,
    pages_base_url: str = PAGES_BASE_URL,
) -> tuple[str, str]:
    """Select the best download URL and asset name for the current desktop platform."""
    suffix = detect_platform_asset_suffix(platform_name=platform_name, machine=machine)
    if not suffix or not isinstance(assets, list):
        return ("", "")

    suffix_lower = suffix.lower()
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.strip().lower().endswith(suffix_lower):
            continue
        mirror = resolve_mirror_url(item.get("mirror_url"), pages_base_url=pages_base_url)
        if mirror:
            return (mirror, name.strip())
        browser_url = item.get("browser_download_url")
        if isinstance(browser_url, str) and browser_url.strip().lower().startswith(("http://", "https://")):
            return (browser_url.strip(), name.strip())
    return ("", "")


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

    download_url, asset_name = select_asset_download(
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
