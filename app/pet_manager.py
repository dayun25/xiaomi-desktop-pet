"""Multi-cat asset discovery, workspace management, and runtime PetManager."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, QPoint, pyqtSignal

from app.config import AppPaths, UserConfig
from app.models import ManifestError, ManifestLoader, PetManifest, PetState
from app.pet_window import PetWindow
from app.social import SocialCoordinator

logger = logging.getLogger("xiaomi_pet")

IMAGE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp"})
VIDEO_EXTS: frozenset[str] = frozenset({".mp4", ".mov", ".webm"})
PET_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

PIPELINE_POSE_KEYS: tuple[tuple[str, str, bool], ...] = (
    ("stand", "发呆端坐", True),
    ("walk", "侧面散步", True),
    ("patpat", "摸头眯眼", True),
    ("sleep", "蜷缩打盹", True),
    ("drag", "悬空拎起", True),
    ("fall", "空中下落", True),
    ("feed", "舔嘴干饭", True),
    ("sulk", "飞机耳生闷气", False),
    ("easter_pillow", "彩蛋·枕头/帽子", False),
    ("easter_belly", "彩蛋·翻肚皮", False),
    ("easter_sploot", "彩蛋·大字趴/摊平", False),
)

VIDEO_STATE_KEYS: tuple[str, ...] = ("walk", "stand", "patpat", "feed", "sleep", "drag")


@dataclass(frozen=True)
class PetDescriptor:
    """Discovered playable pet manifest on disk."""

    pet_id: str
    manifest_path: Path
    root_dir: Path
    is_legacy: bool = False


@dataclass(frozen=True)
class WorkspaceDescriptor:
    """Discovered pet workspace (playable or draft) for the pipeline UI."""

    pet_id: str
    pet_name: str
    root_dir: Path
    raw_dir: Path
    generated_dir: Path
    videos_dir: Path
    sprites_dir: Path
    manifest_path: Path
    meta_path: Path
    contact_sheet_path: Path
    is_legacy: bool
    has_manifest: bool
    meta: dict[str, Any]


def sanitize_pet_id(raw: str) -> str:
    """Normalize a user-provided ID into a safe lowercase ASCII directory slug."""
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", raw.strip().lower()).strip("_-")
    return cleaned[:32]


def is_valid_pet_id(pet_id: str) -> bool:
    return bool(PET_ID_PATTERN.match(pet_id))


def load_pet_meta(root_dir: Path) -> dict[str, Any]:
    meta_path = root_dir / "pet_meta.json"
    if not meta_path.is_file():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def save_pet_meta(root_dir: Path, meta: dict[str, Any]) -> Path:
    root_dir.mkdir(parents=True, exist_ok=True)
    meta_path = root_dir / "pet_meta.json"
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return meta_path


def _read_manifest_name(manifest_path: Path) -> str | None:
    if not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("pet_name"), str) and data["pet_name"].strip():
            return data["pet_name"].strip()
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return None


def discover_pets(
    assets_dir: Path,
    *,
    primary_manifest: Path | None = None,
) -> list[PetDescriptor]:
    """Discover legacy root manifest + all multi-cat manifests under assets/pets/<pet_id>/."""
    resolved_assets = Path(assets_dir).resolve()
    entries: list[PetDescriptor] = []
    seen_ids: set[str] = set()

    root_manifest = (
        Path(primary_manifest).resolve()
        if primary_manifest is not None
        else (resolved_assets / "manifest.json")
    )
    if root_manifest.is_file():
        is_legacy = root_manifest.parent == resolved_assets
        pet_id = "xiaomi" if is_legacy else sanitize_pet_id(root_manifest.parent.name) or "pet_1"
        entries.append(
            PetDescriptor(
                pet_id=pet_id,
                manifest_path=root_manifest,
                root_dir=root_manifest.parent,
                is_legacy=is_legacy,
            )
        )
        seen_ids.add(pet_id)

    pets_dir = resolved_assets / "pets"
    if pets_dir.is_dir():
        for child in sorted(pets_dir.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir():
                continue
            manifest_path = child / "manifest.json"
            if not manifest_path.is_file():
                continue
            pet_id = child.name.strip()
            if not pet_id or pet_id in seen_ids:
                continue
            entries.append(
                PetDescriptor(
                    pet_id=pet_id,
                    manifest_path=manifest_path.resolve(),
                    root_dir=child.resolve(),
                    is_legacy=False,
                )
            )
            seen_ids.add(pet_id)

    return entries


def discover_workspaces(assets_dir: Path) -> list[WorkspaceDescriptor]:
    """Discover all pet workspaces (including drafts without manifest.json yet)."""
    resolved_assets = Path(assets_dir).resolve()
    workspaces: list[WorkspaceDescriptor] = []
    seen_ids: set[str] = set()

    def _build_ws(pet_id: str, root_dir: Path, *, is_legacy: bool) -> WorkspaceDescriptor:
        meta = load_pet_meta(root_dir)
        manifest_path = root_dir / "manifest.json"
        pet_name = (
            str(meta["pet_name"]).strip()
            if isinstance(meta.get("pet_name"), str) and str(meta["pet_name"]).strip()
            else (_read_manifest_name(manifest_path) or ("小咪" if is_legacy else pet_id))
        )
        return WorkspaceDescriptor(
            pet_id=pet_id,
            pet_name=pet_name,
            root_dir=root_dir,
            raw_dir=root_dir / "raw_photos",
            generated_dir=root_dir / "generated_raw",
            videos_dir=root_dir / "generated_videos",
            sprites_dir=root_dir / "sprites",
            manifest_path=manifest_path,
            meta_path=root_dir / "pet_meta.json",
            contact_sheet_path=root_dir / "sprites" / "contact_sheet.png",
            is_legacy=is_legacy,
            has_manifest=manifest_path.is_file(),
            meta=meta,
        )

    if (
        (resolved_assets / "manifest.json").is_file()
        or (resolved_assets / "raw_photos").is_dir()
        or (resolved_assets / "generated_raw").is_dir()
    ):
        workspaces.append(_build_ws("xiaomi", resolved_assets, is_legacy=True))
        seen_ids.add("xiaomi")

    pets_dir = resolved_assets / "pets"
    if pets_dir.is_dir():
        for child in sorted(pets_dir.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir():
                continue
            pid = child.name.strip()
            if not pid or pid in seen_ids or pid.startswith("."):
                continue
            workspaces.append(_build_ws(pid, child.resolve(), is_legacy=False))
            seen_ids.add(pid)

    return workspaces


def create_pet_workspace(
    assets_dir: Path,
    *,
    pet_id: str,
    pet_name: str,
    breed: str = "",
    appearance_prompt: str = "",
    notes: str = "",
) -> WorkspaceDescriptor:
    """Create a new multi-cat workspace directory tree and pet_meta.json."""
    pid = sanitize_pet_id(pet_id)
    if not is_valid_pet_id(pid) or pid == "xiaomi":
        raise ValueError(
            "猫咪 ID 仅支持小写字母、数字、下划线或短横线（1-32 位），且不能与 xiaomi 重名。"
        )
    name = pet_name.strip()
    if not name:
        raise ValueError("请填写猫咪中文名或昵称。")

    root_dir = Path(assets_dir).resolve() / "pets" / pid
    for sub in ("raw_photos", "generated_raw", "generated_videos", "sprites"):
        (root_dir / sub).mkdir(parents=True, exist_ok=True)

    meta = load_pet_meta(root_dir)
    meta.update(
        {
            "pet_id": pid,
            "pet_name": name,
            "breed": breed.strip(),
            "appearance_prompt": appearance_prompt.strip(),
            "notes": notes.strip(),
        }
    )
    save_pet_meta(root_dir, meta)

    return WorkspaceDescriptor(
        pet_id=pid,
        pet_name=name,
        root_dir=root_dir,
        raw_dir=root_dir / "raw_photos",
        generated_dir=root_dir / "generated_raw",
        videos_dir=root_dir / "generated_videos",
        sprites_dir=root_dir / "sprites",
        manifest_path=root_dir / "manifest.json",
        meta_path=root_dir / "pet_meta.json",
        contact_sheet_path=root_dir / "sprites" / "contact_sheet.png",
        is_legacy=False,
        has_manifest=(root_dir / "manifest.json").is_file(),
        meta=meta,
    )


def find_pose_image(generated_dir: Path, stem: str) -> Path | None:
    if not generated_dir.is_dir():
        return None
    for ext in (".jpg", ".png", ".jpeg", ".webp"):
        candidate = generated_dir / f"{stem}{ext}"
        if candidate.is_file():
            return candidate
    return None


def find_video_file(videos_dir: Path, stem: str) -> Path | None:
    if not videos_dir.is_dir():
        return None
    for ext in (".mp4", ".mov", ".webm"):
        candidate = videos_dir / f"{stem}{ext}"
        if candidate.is_file():
            return candidate
    return None


def list_media_files(directory: Path, exts: frozenset[str] = IMAGE_EXTS) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        (p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in exts),
        key=lambda p: p.name.lower(),
    )


class PetManager(QObject):
    """Coordinates multiple desktop PetWindow instances, visibility, and config persistence."""

    pets_changed = pyqtSignal()
    pet_visibility_changed = pyqtSignal(str, bool)
    pet_context_menu_requested = pyqtSignal(str, QPoint)
    pet_stats_changed = pyqtSignal(str)
    pet_state_changed = pyqtSignal(str, str)

    def __init__(
        self,
        paths: AppPaths,
        config: UserConfig,
        *,
        primary_manifest_only: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.paths = paths
        self.config = config
        self.primary_manifest_only = primary_manifest_only
        self.descriptors: dict[str, PetDescriptor] = {}
        self.windows: dict[str, PetWindow] = {}
        self.social_coordinator = SocialCoordinator(self, config=self.config, parent=self)
        self.pet_visibility_changed.connect(
            self.social_coordinator.on_pet_visibility_changed
        )

    def _state_path_for(self, desc: PetDescriptor) -> Path:
        if desc.is_legacy:
            return self.paths.state_path
        return self.paths.data_dir / "pets" / desc.pet_id / "state.json"

    def _corner_offset_for_index(self, index: int) -> int:
        # Stagger multiple cats horizontally along the taskbar so they sit side by side
        return 32 + index * 210

    def _discover(self) -> list[PetDescriptor]:
        if self.primary_manifest_only:
            if not self.paths.manifest_path.is_file():
                return []
            return [
                PetDescriptor(
                    pet_id="xiaomi",
                    manifest_path=self.paths.manifest_path,
                    root_dir=self.paths.manifest_path.parent,
                    is_legacy=True,
                )
            ]
        return discover_pets(self.paths.assets_dir, primary_manifest=self.paths.manifest_path)

    def load_all(self) -> list[str]:
        """Discover and instantiate all playable pets. Raises ManifestError if none load."""
        discovered = self._discover()
        if not discovered:
            # Delegate to ManifestLoader to raise the standard friendly ManifestNotFoundError
            ManifestLoader.load(self.paths.manifest_path)

        loaded_ids: list[str] = []
        last_error: ManifestError | None = None
        for idx, desc in enumerate(discovered):
            try:
                manifest = ManifestLoader.load(desc.manifest_path)
            except ManifestError as exc:
                logger.warning("Skipping pet '%s' due to manifest error: %s", desc.pet_id, exc)
                last_error = exc
                continue
            self._register_window(desc, manifest, index=idx, present_if_visible=False)
            loaded_ids.append(desc.pet_id)

        if not loaded_ids:
            if last_error is not None:
                raise last_error
            ManifestLoader.load(self.paths.manifest_path)

        self.pets_changed.emit()
        self.social_coordinator.start()
        return loaded_ids

    def _register_window(
        self,
        desc: PetDescriptor,
        manifest: PetManifest,
        *,
        index: int,
        present_if_visible: bool,
    ) -> PetWindow:
        state_path = self._state_path_for(desc)
        pet_state = PetState.load(state_path)
        window = PetWindow(
            manifest=manifest,
            config=self.config,
            pet_state=pet_state,
            config_path=self.paths.config_path,
            state_path=state_path,
            pet_id=desc.pet_id,
            corner_offset_x=self._corner_offset_for_index(index),
        )
        pid = desc.pet_id
        window.context_menu_requested.connect(
            lambda pos, p=pid: self.pet_context_menu_requested.emit(p, pos)
        )
        window.pet_stats_changed.connect(
            lambda p=pid: self.pet_stats_changed.emit(p)
        )
        window.state_changed.connect(
            lambda st, p=pid: self.pet_state_changed.emit(p, st)
        )
        window.state_changed.connect(
            lambda st, p=pid: self.social_coordinator.on_pet_state_changed(p, st)
        )
        window.pat_triggered.connect(
            lambda p=pid: self.social_coordinator.on_pet_patted(p)
        )
        window.feed_triggered.connect(
            lambda snack, p=pid: self.social_coordinator.on_pet_fed(p, snack)
        )
        window.drag_started.connect(
            lambda p=pid: self.social_coordinator.on_pet_drag_started(p)
        )
        self.descriptors[pid] = desc
        self.windows[pid] = window

        if present_if_visible and self.is_pet_visible(pid):
            window.set_pet_visible(True, persist=False)
        return window

    def show_initial_pets(self) -> None:
        """Show all pets marked visible in UserConfig."""
        for pid, win in self.windows.items():
            if self.is_pet_visible(pid):
                win.set_pet_visible(True, persist=False)
            else:
                win.set_pet_visible(False, persist=False)
        self.social_coordinator.start()

    def reload_pets(self, *, auto_show_new: bool = True) -> tuple[list[str], list[str]]:
        """Rescan assets/ and assets/pets/, adding new cats and hot-reloading existing ones."""
        discovered = self._discover()
        added: list[str] = []
        updated: list[str] = []
        discovered_ids = {d.pet_id for d in discovered}

        # Remove pets whose manifest disappeared from disk
        for stale_id in [pid for pid in list(self.windows.keys()) if pid not in discovered_ids]:
            self.social_coordinator.on_pet_visibility_changed(stale_id, False)
            win = self.windows.pop(stale_id)
            self.descriptors.pop(stale_id, None)
            win.save_all()
            win.bubble.close()
            win.close()

        for idx, desc in enumerate(discovered):
            try:
                manifest = ManifestLoader.load(desc.manifest_path)
            except ManifestError as exc:
                logger.warning("Reload skipped '%s': %s", desc.pet_id, exc)
                continue

            if desc.pet_id in self.windows:
                self.descriptors[desc.pet_id] = desc
                self.windows[desc.pet_id].reload_manifest(manifest)
                updated.append(desc.pet_id)
            else:
                if auto_show_new and desc.pet_id not in self.config.pets:
                    self.config.set_pet_visible(desc.pet_id, True)
                self._register_window(desc, manifest, index=idx, present_if_visible=True)
                added.append(desc.pet_id)

        self.save_config()
        self.pets_changed.emit()
        return added, updated

    def pet_ids(self) -> list[str]:
        return list(self.windows.keys())

    def get_window(self, pet_id: str) -> PetWindow | None:
        return self.windows.get(pet_id)

    def primary_window(self) -> PetWindow | None:
        if "xiaomi" in self.windows:
            return self.windows["xiaomi"]
        return next(iter(self.windows.values()), None)

    def visible_pet_ids(self) -> list[str]:
        return [pid for pid in self.windows if self.is_pet_visible(pid)]

    def is_pet_visible(self, pet_id: str) -> bool:
        return self.config.is_pet_visible(pet_id, default=True)

    def set_pet_visible(self, pet_id: str, visible: bool) -> bool:
        win = self.windows.get(pet_id)
        if win is None:
            return False
        target = bool(visible)
        win.set_pet_visible(target, persist=True)
        self.pet_visibility_changed.emit(pet_id, target)
        return True

    def toggle_pet_visibility(self, pet_id: str) -> bool:
        current = self.is_pet_visible(pet_id)
        self.set_pet_visible(pet_id, not current)
        return not current

    def show_all_pets(self) -> None:
        for pid in list(self.windows.keys()):
            self.set_pet_visible(pid, True)

    def hide_all_pets(self) -> None:
        for pid in list(self.windows.keys()):
            self.set_pet_visible(pid, False)

    def set_pet_scale(self, pet_id: str, scale: float) -> None:
        win = self.windows.get(pet_id)
        if win is not None:
            win.set_scale(scale)

    def set_always_on_top(self, enabled: bool) -> None:
        self.config.always_on_top = bool(enabled)
        for win in self.windows.values():
            win.set_always_on_top(enabled)
        self.save_config()

    def set_social_interactions_enabled(self, enabled: bool) -> None:
        flag = bool(enabled)
        self.config.social_interactions_enabled = flag
        self.social_coordinator.set_enabled(flag)
        self.save_config()

    def recall_pet(self, pet_id: str, *, announce: bool = True) -> None:
        win = self.windows.get(pet_id)
        if win is not None:
            self.config.set_pet_visible(pet_id, True)
            win.recall_to_corner(announce=announce, present=True)
            self.pet_visibility_changed.emit(pet_id, True)

    def recall_all_pets(self, *, announce: bool = True) -> None:
        targets = self.visible_pet_ids()
        if not targets and self.windows:
            targets = [next(iter(self.windows.keys()))]
        for idx, pid in enumerate(targets):
            win = self.windows[pid]
            win.corner_offset_x = self._corner_offset_for_index(idx)
            self.config.set_pet_visible(pid, True)
            win.recall_to_corner(announce=announce, present=True)
            self.pet_visibility_changed.emit(pid, True)

    def save_config(self) -> None:
        try:
            self.config.save(self.paths.config_path)
        except OSError:
            pass

    def save_all(self) -> None:
        for pid, win in self.windows.items():
            self.config.set_pet_last_pos(pid, [win.x(), win.y()])
            win.save_state()
        self.save_config()

    def cleanup(self) -> None:
        self.social_coordinator.stop()
        for win in self.windows.values():
            win.bubble.close()
            win.close()
