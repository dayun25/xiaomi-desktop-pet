"""Multi-cat asset discovery, workspace management, and runtime PetManager."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, QPoint, pyqtSignal

from app.config import AppPaths, UserConfig, scale_to_pct
from app.duo_window import DuoManifest, DuoSceneWindow, load_duo_manifest
from app.edge_hide import (
    ANCHOR_LEFT_EDGE,
    ANCHOR_RIGHT_EDGE,
    EDGE_ANCHORS,
    choose_nearest_free_anchor,
)
from app.models import ManifestError, ManifestLoader, PetManifest, PetState
from app.pet_window import PetWindow
from app.social import SocialCoordinator
from app.social_anchors import can_trigger_duo_easter, duo_average_scale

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
    pet_scale_changed = pyqtSignal(str, int)
    low_disturbance_changed = pyqtSignal(bool)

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
        self.duo_manifest: DuoManifest | None = load_duo_manifest(self.paths.assets_dir)
        self.duo_window: DuoSceneWindow | None = None
        self._active_duo_pair: tuple[str, str] | None = None
        self._active_duo_center_x: float = 0.0
        if self.duo_manifest is not None:
            self.duo_window = DuoSceneWindow(
                self.duo_manifest,
                always_on_top=self.config.always_on_top,
            )
            self.duo_window.scene_finished.connect(self._on_duo_window_finished)
        self.social = SocialCoordinator(self, config=self.config, parent=self)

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
            lambda st, p=pid: self._on_window_state_changed(p, st)
        )
        window.drag_started.connect(
            lambda p=pid: self.social.on_pet_drag_started(p)
        )
        window.fed.connect(
            lambda snack, p=pid: self.social.on_pet_fed(p, snack_type=snack)
        )
        window.patted.connect(
            lambda p=pid: self.social.on_pet_patted(p)
        )
        window.visibility_changed.connect(
            lambda v, p=pid: self.social.on_pet_hidden(p) if not v else None
        )
        window.scale_changed.connect(
            lambda pct, p=pid: self._on_window_scale_changed(p, pct)
        )
        window.hide_state_changed.connect(
            lambda anchor, p=pid: self.social.on_pet_hidden(p) if anchor else None
        )
        window.user_interacted.connect(
            lambda reason, p=pid: self.social.on_user_interaction(p, reason)
        )
        window.mouse_game_finished.connect(
            lambda _reason, p=pid: self.social.on_mouse_game_ended(p)
        )
        self.descriptors[pid] = desc
        self.windows[pid] = window

        if present_if_visible and self.is_effectively_visible(pid):
            window.set_pet_visible(True, persist=False)
            if self.config.low_disturbance_mode:
                self._settle_single_pet_for_dnd(pid, window)
        return window

    def _on_window_state_changed(self, pet_id: str, state_name: str) -> None:
        self.pet_state_changed.emit(pet_id, state_name)
        self.social.on_pet_state_changed(pet_id, state_name)

    def _on_window_scale_changed(self, pet_id: str, scale_pct: int) -> None:
        self.pet_scale_changed.emit(pet_id, scale_pct)
        if scale_pct == 0:
            self.social.on_pet_hidden(pet_id)

    def show_initial_pets(self) -> None:
        """Show all effectively visible pets, apply DND or saved hide anchors, and start social."""
        for pid, win in self.windows.items():
            if self.is_effectively_visible(pid):
                win.set_pet_visible(True, persist=False)
            else:
                win.set_pet_visible(False, persist=False)

        if self.config.low_disturbance_mode:
            self._apply_low_disturbance_to_windows(True, animate=False)
        else:
            for pid, win in self.windows.items():
                if self.is_effectively_visible(pid) and win.isVisible():
                    saved_anchor = self.config.get_pet_hide_anchor(pid)
                    if saved_anchor is not None:
                        win.hide_at_anchor(
                            saved_anchor,
                            persist=False,
                            low_disturbance=False,
                            animate=False,
                        )

        self.social.start()

    def reload_pets(self, *, auto_show_new: bool = True) -> tuple[list[str], list[str]]:
        """Rescan assets/ and assets/pets/, adding new cats and hot-reloading existing ones."""
        discovered = self._discover()
        added: list[str] = []
        updated: list[str] = []
        discovered_ids = {d.pet_id for d in discovered}

        # Remove pets whose manifest disappeared from disk
        for stale_id in [pid for pid in list(self.windows.keys()) if pid not in discovered_ids]:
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

    def get_pet_scale_pct(self, pet_id: str) -> int:
        win = self.windows.get(pet_id)
        if win is not None:
            return win.scale_pct
        return self.config.get_pet_scale_pct(pet_id)

    def is_effectively_visible(self, pet_id: str) -> bool:
        return self.is_pet_visible(pet_id) and self.get_pet_scale_pct(pet_id) > 0

    def set_pet_visible(self, pet_id: str, visible: bool) -> bool:
        win = self.windows.get(pet_id)
        if win is None:
            return False
        if self._active_duo_pair is not None:
            self.stop_duo_easter_scene("visibility_changed")
        target = bool(visible)
        win.set_pet_visible(target, persist=True)
        if target and self.config.low_disturbance_mode and win.scale_pct > 0 and win.isVisible():
            self._settle_single_pet_for_dnd(pet_id, win)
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

    def set_pet_scale_pct(self, pet_id: str, pct: int) -> int:
        """Unified single entry point for setting a pet's integer scale percentage (0..200)."""
        if self._active_duo_pair is not None:
            self.stop_duo_easter_scene("scale_changed")
        win = self.windows.get(pet_id)
        if win is None:
            clamped = self.config.set_pet_scale_pct(pet_id, pct)
            self.save_config()
            self.pet_scale_changed.emit(pet_id, clamped)
            return clamped
        prev_pct = win.scale_pct
        clamped = win.set_scale_pct(pct, persist=True)
        if (
            prev_pct == 0
            and clamped > 0
            and self.config.low_disturbance_mode
            and self.is_pet_visible(pet_id)
            and win.isVisible()
        ):
            self._settle_single_pet_for_dnd(pet_id, win)
        return clamped

    def set_pet_scale(self, pet_id: str, scale: float) -> None:
        self.set_pet_scale_pct(pet_id, scale_to_pct(scale))

    def set_always_on_top(self, enabled: bool) -> None:
        self.config.always_on_top = bool(enabled)
        for win in self.windows.values():
            win.set_always_on_top(enabled)
        if self.duo_window is not None:
            self.duo_window.set_always_on_top(enabled)
        self.save_config()

    # ------------------------------------------------------------------
    # Plan 2: Combined Duo Easter Overlay Lifecycle
    # ------------------------------------------------------------------

    def start_duo_easter_scene(
        self,
        scene_key: str,
        primary_id: str,
        partner_id: str,
        duration_sec: float = 4.0,
    ) -> bool:
        """Launch Plan 2 DuoSceneWindow if scale ratio passes strict 0.85..1.15 guard."""
        if self.config.low_disturbance_mode:
            return False
        if self.duo_manifest is None or self.duo_window is None:
            return False
        if not self.duo_manifest.has_scene(scene_key):
            return False
        if primary_id == partner_id:
            return False

        win_a = self.windows.get(primary_id)
        win_b = self.windows.get(partner_id)
        if win_a is None or win_b is None:
            return False
        if not self.is_effectively_visible(primary_id) or not self.is_effectively_visible(partner_id):
            return False
        if (
            win_a.is_dragging
            or win_b.is_dragging
            or win_a.is_edge_hidden
            or win_b.is_edge_hidden
            or win_a.is_corner_hidden
            or win_b.is_corner_hidden
            or win_a.is_in_mouse_game
            or win_b.is_in_mouse_game
        ):
            return False
        if win_a.screen_key() != win_b.screen_key():
            return False

        scale_pct_a = self.get_pet_scale_pct(primary_id)
        scale_pct_b = self.get_pet_scale_pct(partner_id)
        if not can_trigger_duo_easter(
            scale_pct_a,
            scale_pct_b,
            min_ratio=self.duo_manifest.min_scale_ratio,
            max_ratio=self.duo_manifest.max_scale_ratio,
        ):
            return False

        if self._active_duo_pair is not None:
            self.stop_duo_easter_scene("restarted")

        a_left, _, a_right, a_bottom = win_a.visible_body_bounds()
        b_left, _, b_right, b_bottom = win_b.visible_body_bounds()
        center_x = 0.5 * (0.5 * (a_left + a_right) + 0.5 * (b_left + b_right))
        ground_y = round(max(a_bottom, b_bottom))
        avg_scale = duo_average_scale(scale_pct_a, scale_pct_b)
        avail = win_a._current_screen_geometry()

        ok = self.duo_window.start_scene(
            scene_key,
            center_x=center_x,
            ground_y=ground_y,
            scale=avg_scale,
            avail_rect=avail,
            duration_sec=duration_sec,
        )
        if not ok:
            return False

        self._active_duo_pair = (primary_id, partner_id)
        self._active_duo_center_x = center_x
        win_a.set_duo_hidden(True)
        win_b.set_duo_hidden(True)
        return True

    def stop_duo_easter_scene(self, reason: str = "completed") -> None:
        """Stop active DuoSceneWindow immediately and restore both solo windows."""
        if self.duo_window is not None and self.duo_window.is_active:
            self.duo_window.stop_scene(reason)
            return
        if self._active_duo_pair is not None:
            self._on_duo_window_finished(reason)

    def _on_duo_window_finished(self, reason: str) -> None:
        pair = self._active_duo_pair
        center_x = self._active_duo_center_x
        self._active_duo_pair = None
        if pair is not None:
            id_a, id_b = pair
            win_a = self.windows.get(id_a)
            win_b = self.windows.get(id_b)
            if win_a is not None and win_b is not None:
                if win_a.x() <= win_b.x():
                    left_id, left_win, right_id, right_win = id_a, win_a, id_b, win_b
                else:
                    left_id, left_win, right_id, right_win = id_b, win_b, id_a, win_a
                avail = left_win._current_screen_geometry()
                gap_px = 10.0
                left_raw_x = round(center_x - left_win.width() - gap_px * 0.5)
                right_raw_x = round(center_x + gap_px * 0.5)
                for pid, win, raw_x in (
                    (left_id, left_win, left_raw_x),
                    (right_id, right_win, right_raw_x),
                ):
                    win.set_social_facing_flip(False)
                    if self.is_pet_visible(pid) and win.scale_pct > 0:
                        cx, cy = win._clamp_pos_to_rect(raw_x, win._ground_y_for(avail), avail)
                        win._set_position(cx, cy)
                        win.set_state("stand")
                    win.set_duo_hidden(False)
            else:
                for pid, win in ((id_a, win_a), (id_b, win_b)):
                    if win is not None:
                        win.set_social_facing_flip(False)
                        if self.is_pet_visible(pid) and win.scale_pct > 0:
                            win.set_state("stand")
                        win.set_duo_hidden(False)

        self.social.on_duo_scene_finished(reason)

    def trigger_manual_duo_interaction(self, pet_id: str | None = None) -> bool:
        """Manually trigger a dual-cat interaction (Duo Easter if scales match, else Plan 1)."""
        target_id = pet_id
        if target_id is None or target_id not in self.windows:
            visible = [pid for pid in self.windows if self.is_effectively_visible(pid)]
            if len(visible) < 2:
                return False
            target_id = visible[0]
        return self.social.trigger_manual_duo_interaction(target_id)

    def _occupied_anchors_on_same_screen(self, target_pet_id: str) -> set[str]:
        target_win = self.windows.get(target_pet_id)
        if target_win is None:
            return set()
        target_screen = target_win.screen_key()
        occupied: set[str] = set()
        for pid, win in self.windows.items():
            if pid == target_pet_id:
                continue
            if win.isVisible() and win.hide_anchor is not None and win.screen_key() == target_screen:
                occupied.add(win.hide_anchor)
        return occupied

    def _choose_edge_anchor(
        self,
        pet_id: str,
        win: PetWindow,
        preferred_side: str | None = None,
    ) -> str:
        avail = win._current_screen_geometry()
        avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
        occupied = self._occupied_anchors_on_same_screen(pet_id)
        blocked = win._blocked_edges()

        if preferred_side in ("left", ANCHOR_LEFT_EDGE) and "left" not in blocked:
            return ANCHOR_LEFT_EDGE
        if preferred_side in ("right", ANCHOR_RIGHT_EDGE) and "right" not in blocked:
            return ANCHOR_RIGHT_EDGE

        cx = win.x() + win.width() * 0.5
        cy = win.y() + win.height() * 0.5
        free_edges = [
            a
            for a in EDGE_ANCHORS
            if a not in occupied
            and (("left" if a == ANCHOR_LEFT_EDGE else "right") not in blocked)
        ]
        if free_edges:
            return min(
                free_edges,
                key=lambda a: (
                    abs(cx - (avail.left() if a == ANCHOR_LEFT_EDGE else avail.right() + 1)),
                    EDGE_ANCHORS.index(a),
                ),
            )
        return choose_nearest_free_anchor(
            cx,
            cy,
            avail_tuple,
            occupied,
            blocked_edges=blocked,
            prefer_corner=False,
        )

    def hide_pet_at_edge(
        self,
        pet_id: str,
        preferred_side: str | None = None,
        *,
        animate: bool = True,
    ) -> str | None:
        """Tuck a visible cat onto an unoccupied, unblocked screen edge."""
        if self._active_duo_pair is not None:
            self.stop_duo_easter_scene("hide_edge")
        win = self.windows.get(pet_id)
        if win is None or not self.is_effectively_visible(pet_id):
            return None
        anchor = self._choose_edge_anchor(pet_id, win, preferred_side=preferred_side)
        win.hide_at_anchor(
            anchor,
            persist=not self.config.low_disturbance_mode,
            low_disturbance=self.config.low_disturbance_mode,
            animate=animate,
        )
        win.user_interacted.emit("hide_edge")
        return anchor

    def hide_pet_at_corner(self, pet_id: str, *, animate: bool = True) -> str | None:
        """Settle a visible cat into the nearest unoccupied bottom corner."""
        if self._active_duo_pair is not None:
            self.stop_duo_easter_scene("hide_corner")
        win = self.windows.get(pet_id)
        if win is None or not self.is_effectively_visible(pet_id):
            return None
        avail = win._current_screen_geometry()
        avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
        occupied = self._occupied_anchors_on_same_screen(pet_id)
        blocked = win._blocked_edges()
        cx = win.x() + win.width() * 0.5
        cy = win.y() + win.height() * 0.5
        anchor = choose_nearest_free_anchor(
            cx,
            cy,
            avail_tuple,
            occupied,
            blocked_edges=blocked,
            prefer_corner=True,
        )
        win.hide_at_anchor(
            anchor,
            persist=not self.config.low_disturbance_mode,
            low_disturbance=self.config.low_disturbance_mode,
            animate=animate,
        )
        win.user_interacted.emit("hide_corner")
        return anchor

    def _settle_single_pet_for_dnd(
        self,
        pet_id: str,
        win: PetWindow,
        *,
        animate: bool = True,
    ) -> None:
        avail = win._current_screen_geometry()
        avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
        occupied = self._occupied_anchors_on_same_screen(pet_id)
        blocked = win._blocked_edges()
        cx = win.x() + win.width() * 0.5
        cy = win.y() + win.height() * 0.5
        anchor = choose_nearest_free_anchor(
            cx,
            cy,
            avail_tuple,
            occupied,
            blocked_edges=blocked,
            prefer_corner=True,
        )
        win.set_low_disturbance_mode(True, settle_anchor=anchor, animate=animate)

    def _apply_low_disturbance_to_windows(self, enabled: bool, *, animate: bool = True) -> None:
        self.social.on_low_disturbance_changed(enabled)
        assigned_by_screen: dict[Any, set[str]] = {}
        for pid, win in self.windows.items():
            if enabled:
                if win.is_in_mouse_game:
                    win.stop_mouse_chase("low_disturbance")
                if not self.is_effectively_visible(pid) or not win.isVisible():
                    win.set_low_disturbance_mode(True, settle_anchor=None, animate=animate)
                    continue
                skey = win.screen_key()
                occupied = assigned_by_screen.setdefault(skey, set())
                avail = win._current_screen_geometry()
                avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
                blocked = win._blocked_edges()
                cx = win.x() + win.width() * 0.5
                cy = win.y() + win.height() * 0.5
                anchor = choose_nearest_free_anchor(
                    cx,
                    cy,
                    avail_tuple,
                    occupied,
                    blocked_edges=blocked,
                    prefer_corner=True,
                )
                occupied.add(anchor)
                win.set_low_disturbance_mode(True, settle_anchor=anchor, animate=animate)
            else:
                win.set_low_disturbance_mode(False)

    def set_low_disturbance_mode(self, enabled: bool) -> None:
        """Toggle device-wide low-disturbance mode, persist config, and settle visible cats."""
        flag = bool(enabled)
        if flag and self._active_duo_pair is not None:
            self.stop_duo_easter_scene("low_disturbance")
        self.config.low_disturbance_mode = flag
        self.save_config()
        self._apply_low_disturbance_to_windows(flag)
        self.low_disturbance_changed.emit(flag)

    def start_mouse_chase(self, pet_id: str) -> tuple[bool, str | None]:
        """Start mouse-chase mini-game for a cat, enforcing DND guard and social priority."""
        if self.config.low_disturbance_mode:
            return (False, "低打扰模式已开启，请先关闭低打扰模式再玩追鼠标小游戏。")
        if self._active_duo_pair is not None:
            self.stop_duo_easter_scene("mouse_game_started")
        win = self.windows.get(pet_id)
        if win is None:
            return (False, "未找到对应的猫咪窗口。")
        self.social.on_mouse_game_started(pet_id)
        ok, err = win.start_mouse_chase()
        if not ok:
            self.social.on_mouse_game_ended(pet_id)
        return (ok, err)

    def stop_mouse_chase(self, pet_id: str, reason: str = "user_stopped") -> None:
        win = self.windows.get(pet_id)
        if win is not None:
            win.stop_mouse_chase(reason)
        self.social.on_mouse_game_ended(pet_id)

    def recall_pet(self, pet_id: str, *, announce: bool = True, animate: bool = True) -> None:
        win = self.windows.get(pet_id)
        if win is None:
            return
        if win.hide_anchor is not None and self.is_effectively_visible(pet_id):
            win.recall_from_hide(emit_interaction=True, animate=animate)
            win.raise_()
            return
        self.config.set_pet_visible(pet_id, True)
        if win.scale_pct <= 0:
            self.save_config()
            self.pet_visibility_changed.emit(pet_id, True)
            return
        win.recall_to_corner(announce=announce, present=True)
        self.pet_visibility_changed.emit(pet_id, True)

    def recall_all_pets(self, *, announce: bool = True) -> None:
        targets = [pid for pid in self.windows if self.is_effectively_visible(pid)]
        if not targets:
            targets = [pid for pid in self.visible_pet_ids() if self.get_pet_scale_pct(pid) > 0]
        if not targets and self.windows:
            first_positive = next(
                (pid for pid in self.windows if self.get_pet_scale_pct(pid) > 0),
                None,
            )
            if first_positive is not None:
                targets = [first_positive]
        for idx, pid in enumerate(targets):
            win = self.windows[pid]
            win.corner_offset_x = self._corner_offset_for_index(idx)
            self.config.set_pet_visible(pid, True)
            win.recall_to_corner(announce=announce, present=True)
            self.pet_visibility_changed.emit(pid, True)

    def stop_all_interactions(self) -> None:
        """Immediately stop social coordinator, active duo overlay, and mouse-chase cursor holds."""
        self.stop_duo_easter_scene("stopped")
        self.social.stop()
        for win in self.windows.values():
            win.mouse_chase.handle_window_closed()

    def save_config(self) -> None:
        try:
            self.config.save(self.paths.config_path)
        except OSError:
            pass

    def save_all(self) -> None:
        for pid, win in self.windows.items():
            self.config.set_pet_last_pos(pid, win.standing_window_position())
            win.save_state()
        self.save_config()

    def cleanup(self) -> None:
        self.stop_all_interactions()
        if self.duo_window is not None:
            self.duo_window.close()
        for win in self.windows.values():
            win.bubble.close()
            win.close()
