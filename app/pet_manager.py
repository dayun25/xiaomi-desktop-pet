"""Multi-cat asset discovery, workspace management, and runtime PetManager."""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, QPoint, QTimer, pyqtSignal
from PyQt6.QtGui import QCursor

from app.accessories import (
    CompanionStats,
    get_accessory_spec,
    is_accessory_unlocked,
    normalize_interaction_fx,
)
from app.config import AppPaths, UserConfig, scale_to_pct
from app.context_awareness import (
    FullscreenDndStatus,
    FullscreenDndTracker,
    is_foreground_fullscreen,
)
from app.duo_window import DuoManifest, DuoSceneWindow, load_duo_manifest
from app.edge_hide import (
    ANCHOR_LEFT_EDGE,
    ANCHOR_RIGHT_EDGE,
    EDGE_ANCHORS,
    choose_nearest_free_anchor,
    nearest_side_edge_anchor,
)
from app.feather_wand import FeatherWandOverlay
from app.models import ManifestError, ManifestLoader, PetManifest, PetState
from app.mouse_chase import DualMouseChaseCoordinator, is_escape_key_pressed
from app.pet_window import PetWindow
from app.social import SocialCoordinator
from app.social_anchors import can_trigger_duo_easter, duo_average_scale
from app.sound_fx import SoundFxPlayer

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
    companion_stats_changed = pyqtSignal()
    touch_interactive_changed = pyqtSignal(bool)
    feather_wand_changed = pyqtSignal(bool)
    accessory_changed = pyqtSignal(str, str)
    interaction_fx_changed = pyqtSignal(str)
    sound_fx_changed = pyqtSignal(bool)
    window_perch_changed = pyqtSignal(bool)
    auto_hide_fullscreen_changed = pyqtSignal(bool)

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

        # v1.4.0 hub components: sound effects, companion stats, feather wand, fullscreen DND
        self.sound_fx = SoundFxPlayer(
            enabled=bool(self.config.sound_fx_enabled),
            custom_dir=self.paths.data_dir / "sfx",
            builtin_dir=self.paths.assets_dir / "sfx",
            low_disturbance=bool(self.config.low_disturbance_mode),
        )
        self._companion_stats: CompanionStats = (
            self.config.get_companion_stats().with_date_rollover()
        )
        self.config.set_companion_stats(self._companion_stats)

        self.feather_wand_overlay: FeatherWandOverlay | None = None
        self._dual_chase_coordinator: DualMouseChaseCoordinator | None = None
        self._feather_wand_pet_ids: list[str] = []
        self._feather_wand_catch_counter: int = 0
        self._feather_wand_timer = QTimer(self)
        self._feather_wand_timer.setInterval(20)
        self._feather_wand_timer.timeout.connect(self._on_feather_wand_tick)
        self._escape_key_poller = is_escape_key_pressed

        self._duo_fadeout_timer = QTimer(self)
        self._duo_fadeout_timer.setSingleShot(True)
        self._duo_fadeout_timer.timeout.connect(
            lambda: self.stop_duo_easter_scene("completed")
        )

        self._fullscreen_tracker = FullscreenDndTracker(confirm_ticks=2)
        self._fullscreen_detector: Callable[[], bool] = is_foreground_fullscreen
        self._fullscreen_hidden_pet_ids: set[str] = set()
        self._fullscreen_poll_timer = QTimer(self)
        self._fullscreen_poll_timer.setInterval(1000)
        self._fullscreen_poll_timer.timeout.connect(self._on_fullscreen_poll_tick)

        if self.duo_manifest is not None:
            self.duo_window = DuoSceneWindow(
                self.duo_manifest,
                always_on_top=self.config.always_on_top,
            )
            self.duo_window.set_click_through(not bool(self.config.touch_interactive))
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
        window._exclude_hwnds_provider = self.all_window_hwnds
        window._side_occupied_ranges_provider = (
            lambda anchor, p=pid: self.occupied_side_y_ranges(p, anchor)
        )
        window.set_click_through(not bool(self.config.touch_interactive))
        window.set_accessory(self.config.get_pet_accessory_id(pid), persist=False)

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
            lambda snack, p=pid: self._on_window_fed(p, snack)
        )
        window.patted.connect(
            lambda p=pid: self._on_window_patted(p)
        )
        window.begged.connect(
            lambda p=pid: self._on_window_begged(p)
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
            lambda reason, p=pid: self._on_window_mouse_game_finished(p, reason)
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

    def _on_window_patted(self, pet_id: str) -> None:
        self.social.on_pet_patted(pet_id)
        self.record_companion_interaction("pat")
        self.sound_fx.play("purr")

    def _on_window_fed(self, pet_id: str, snack_type: str) -> None:
        self.social.on_pet_fed(pet_id, snack_type=snack_type)
        self.record_companion_interaction("feed")
        self.sound_fx.play("crunch")

    def _on_window_begged(self, pet_id: str) -> None:
        _ = pet_id
        self.sound_fx.play("meow_soft")

    def _on_window_mouse_game_finished(self, pet_id: str, reason: str) -> None:
        self.social.on_mouse_game_ended(pet_id)
        if pet_id in self._feather_wand_pet_ids:
            if reason in ("escape", "esc") or not any(
                self.windows[pid].mouse_chase.is_active
                for pid in self._feather_wand_pet_ids
                if pid in self.windows
            ):
                self.stop_feather_wand_chase(reason)

    @property
    def companion_stats(self) -> CompanionStats:
        rolled = self._companion_stats.with_date_rollover()
        if rolled != self._companion_stats:
            self._companion_stats = rolled
            self.config.set_companion_stats(rolled)
        return self._companion_stats

    def record_companion_interaction(self, kind: str) -> CompanionStats:
        """Record a 'pat', 'feed', or 'catch' interaction into CompanionStats and persist."""
        updated = self._companion_stats.record_interaction(kind)
        self._companion_stats = updated
        self.config.set_companion_stats(updated)
        self.save_config()
        self.companion_stats_changed.emit()
        return updated

    def all_window_hwnds(self) -> set[int]:
        """Collect native window IDs of all managed pet/duo/wand windows to exclude from perch."""
        hwnds: set[int] = set()
        for win in self.windows.values():
            try:
                hwnds.add(int(win.winId()))
            except Exception:
                pass
            try:
                hwnds.add(int(win.bubble.winId()))
            except Exception:
                pass
        if self.duo_window is not None:
            try:
                hwnds.add(int(self.duo_window.winId()))
            except Exception:
                pass
        if self.feather_wand_overlay is not None:
            try:
                hwnds.add(int(self.feather_wand_overlay.winId()))
            except Exception:
                pass
        return hwnds

    def set_touch_interactive(self, enabled: bool) -> None:
        """Toggle desktop mouse interactivity (False = OS-level click-through)."""
        flag = bool(enabled)
        self.config.touch_interactive = flag
        click_through = not flag
        for win in self.windows.values():
            win.set_click_through(click_through)
        if self.duo_window is not None:
            self.duo_window.set_click_through(click_through)
        self.save_config()
        self.touch_interactive_changed.emit(flag)

    def set_window_perch_enabled(self, enabled: bool) -> None:
        """Toggle whether cats can perch on external window top edges."""
        flag = bool(enabled)
        self.config.window_perch_enabled = flag
        if not flag:
            for win in self.windows.values():
                if win.is_perched:
                    win.clear_perch_state()
                    win.start_fall()
        self.save_config()
        self.window_perch_changed.emit(flag)

    def set_auto_hide_fullscreen(self, enabled: bool) -> None:
        """Toggle automatic side-edge hiding when another app goes fullscreen."""
        flag = bool(enabled)
        self.config.auto_hide_fullscreen = flag
        if not flag and self._fullscreen_tracker.active:
            self._fullscreen_tracker.reset()
            self._exit_fullscreen_dnd()
        self.save_config()
        self.auto_hide_fullscreen_changed.emit(flag)

    def set_sound_fx_enabled(self, enabled: bool) -> None:
        """Toggle lightweight pet sound effects (off by default)."""
        flag = bool(enabled)
        self.config.sound_fx_enabled = flag
        self.sound_fx.enabled = flag
        self.save_config()
        self.sound_fx_changed.emit(flag)

    def set_interaction_fx(self, fx_id: str) -> str:
        """Select floating interaction FX style (all 4 unlocked by default)."""
        resolved = normalize_interaction_fx(fx_id)
        self.config.interaction_fx = resolved
        self.save_config()
        self.interaction_fx_changed.emit(resolved)
        for win in self.windows.values():
            if win.isVisible():
                win.spawn_hearts(count=2)
        return resolved

    def trigger_duo_interaction(self, preferred_duo_key: str | None = None) -> bool:
        """Trigger a manual dual-cat interaction (random or specific duo scene key)."""
        primary_id = self.primary_pet_id or next(iter(self.windows.keys()), "")
        if not primary_id:
            return False
        return self.social.trigger_manual_duo_interaction(
            primary_id, preferred_duo_key=preferred_duo_key
        )

    def get_pet_accessory(self, pet_id: str) -> str:
        win = self.windows.get(pet_id)
        if win is not None:
            return win.accessory_id
        return self.config.get_pet_accessory_id(pet_id)

    def set_pet_accessory(self, pet_id: str, accessory_id: str) -> bool:
        """Set a cat's sticker accessory if unlocked by the current affinity level."""
        resolved = get_accessory_spec(accessory_id).id
        level = self.companion_stats.affinity_tier().level
        if not is_accessory_unlocked(resolved, level):
            return False
        self.config.set_pet_accessory_id(pet_id, resolved)
        win = self.windows.get(pet_id)
        if win is not None:
            win.set_accessory(resolved, persist=False)
        self.save_config()
        self.accessory_changed.emit(pet_id, resolved)
        return True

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
        self._fullscreen_poll_timer.start()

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
        *,
        fade_duration_ms: int = 150,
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
            self.stop_duo_easter_scene("restarted", fade_duration_ms=0)

        a_left, _, a_right, a_bottom = win_a.visible_body_bounds()
        b_left, _, b_right, b_bottom = win_b.visible_body_bounds()
        center_x = 0.5 * (0.5 * (a_left + a_right) + 0.5 * (b_left + b_right))
        ground_y = round(max(a_bottom, b_bottom))
        avg_scale = duo_average_scale(scale_pct_a, scale_pct_b)
        avail = win_a._current_screen_geometry()

        fade_ms = max(0, int(fade_duration_ms))
        ok = self.duo_window.start_scene(
            scene_key,
            center_x=center_x,
            ground_y=ground_y,
            scale=avg_scale,
            avail_rect=avail,
            duration_sec=duration_sec,
            initial_opacity=0.0 if fade_ms > 0 else 1.0,
        )
        if not ok:
            return False

        self._active_duo_pair = (primary_id, partner_id)
        self._active_duo_center_x = center_x
        self.duo_window.fade_in(fade_ms)
        win_a.set_duo_hidden(True, fade_duration_ms=fade_ms)
        win_b.set_duo_hidden(True, fade_duration_ms=fade_ms)
        self._duo_fadeout_timer.stop()
        if fade_ms > 0:
            dur_ms = round(max(0.1, float(duration_sec)) * 1000.0)
            if dur_ms > fade_ms + 50:
                self._duo_fadeout_timer.start(dur_ms - fade_ms)
        return True

    def stop_duo_easter_scene(
        self,
        reason: str = "completed",
        *,
        fade_duration_ms: int = 150,
    ) -> None:
        """Stop active DuoSceneWindow with crossfade and restore both solo windows."""
        self._duo_fadeout_timer.stop()
        effective_fade = 0 if reason in ("restarted", "stopped") else max(0, int(fade_duration_ms))
        if self.duo_window is not None and self.duo_window.is_active:
            if effective_fade > 0:
                self.duo_window.begin_fade_out(effective_fade)
                self._on_duo_window_finished(reason, fade_duration_ms=effective_fade)
            else:
                self.duo_window.stop_scene(reason)
            return
        if self._active_duo_pair is not None:
            self._on_duo_window_finished(reason, fade_duration_ms=effective_fade)

    def show_shared_bowl(
        self,
        center_x: float,
        ground_y: int,
        avg_scale: float,
        avail_rect: Any,
        duration_sec: float = 5.0,
    ) -> bool:
        """Display shared ceramic kibble bowl between two independent cats on extreme-ratio fallback."""
        if self.config.low_disturbance_mode:
            return False
        if self.duo_manifest is None or self.duo_window is None:
            return False
        bowl_path = self.duo_manifest.shared_bowl
        if bowl_path is None or not bowl_path.is_file():
            return False
        width_px = max(28, round(68.0 * max(0.35, float(avg_scale))))
        return self.duo_window.show_prop(
            bowl_path,
            center_x=center_x,
            ground_y=ground_y,
            width_px=width_px,
            avail_rect=avail_rect,
            duration_sec=duration_sec,
        )

    def hide_shared_bowl(self) -> None:
        """Hide any active shared floor bowl overlay."""
        if self.duo_window is not None:
            self.duo_window.hide_prop()

    def _on_duo_window_finished(
        self,
        reason: str,
        *,
        fade_duration_ms: int = 150,
    ) -> None:
        self._duo_fadeout_timer.stop()
        pair = self._active_duo_pair
        center_x = self._active_duo_center_x
        self._active_duo_pair = None
        restore_fade = 0 if reason in ("restarted", "stopped") else max(0, int(fade_duration_ms))
        if pair is not None:
            id_a, id_b = pair
            win_a = self.windows.get(id_a)
            win_b = self.windows.get(id_b)
            if win_a is not None and win_b is not None:
                if {id_a, id_b} == {"xiaomi", "xiaohui"}:
                    left_id = "xiaomi"
                    right_id = "xiaohui"
                    left_win = win_a if id_a == "xiaomi" else win_b
                    right_win = win_b if id_b == "xiaohui" else win_a
                elif win_a.x() <= win_b.x():
                    left_id, left_win, right_id, right_win = id_a, win_a, id_b, win_b
                else:
                    left_id, left_win, right_id, right_win = id_b, win_b, id_a, win_a

                avail = left_win._current_screen_geometry()
                for pid, win in ((left_id, left_win), (right_id, right_win)):
                    win.set_social_facing_flip(False)
                    if self.is_pet_visible(pid) and win.scale_pct > 0:
                        win.set_state("stand")

                # Align restored solo cats by their *visible* body edges (not padded 256px canvas
                # edges) right around duo center_x so they don't teleport apart on fade-out.
                _, _, l_body_right, _ = left_win.visible_body_bounds()
                r_body_left, _, _, _ = right_win.visible_body_bounds()
                l_body_right_local = l_body_right - float(left_win.x())
                r_body_left_local = r_body_left - float(right_win.x())
                body_gap_px = 6.0
                left_raw_x = round(center_x - body_gap_px * 0.5 - l_body_right_local)
                right_raw_x = round(center_x + body_gap_px * 0.5 - r_body_left_local)
                for pid, win, raw_x in (
                    (left_id, left_win, left_raw_x),
                    (right_id, right_win, right_raw_x),
                ):
                    if self.is_pet_visible(pid) and win.scale_pct > 0:
                        cx, cy = win._clamp_pos_to_rect(raw_x, win._ground_y_for(avail), avail)
                        win._set_position(cx, cy)
                    win.set_duo_hidden(False, fade_duration_ms=restore_fade)
            else:
                for pid, win in ((id_a, win_a), (id_b, win_b)):
                    if win is not None:
                        win.set_social_facing_flip(False)
                        if self.is_pet_visible(pid) and win.scale_pct > 0:
                            win.set_state("stand")
                        win.set_duo_hidden(False, fade_duration_ms=restore_fade)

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

    def occupied_side_y_ranges(self, target_pet_id: str, anchor: str) -> list[tuple[int, int]]:
        """Return vertical `[top, bottom]` ranges of sibling cats already hiding on `anchor`."""
        if anchor not in EDGE_ANCHORS:
            return []
        target_win = self.windows.get(target_pet_id)
        if target_win is None:
            return []
        target_screen = target_win.screen_key()
        ranges: list[tuple[int, int]] = []
        for pid, win in self.windows.items():
            if pid == target_pet_id:
                continue
            if not win.isVisible() or win.hide_anchor != anchor or win.screen_key() != target_screen:
                continue
            if win._hide_target_y is not None:
                top_y = int(win._hide_target_y)
            elif win._last_hide_placement is not None:
                top_y = int(win._last_hide_placement.window_y)
            else:
                top_y = int(win.y())
            ranges.append((top_y, top_y + max(1, int(win.height()))))
        return ranges

    def _choose_edge_anchor(
        self,
        pet_id: str,
        win: PetWindow,
        preferred_side: str | None = None,
    ) -> str:
        _ = pet_id
        avail = win._current_screen_geometry()
        avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
        blocked = win._blocked_edges()
        side = nearest_side_edge_anchor(
            float(win.x()),
            float(win.y()),
            float(win.width()),
            float(win.height()),
            avail_tuple,
            preferred_side=preferred_side,
            blocked_edges=blocked,
        )
        return ANCHOR_LEFT_EDGE if side == "left" else ANCHOR_RIGHT_EDGE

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
        if flag:
            if self.is_feather_wand_active:
                self.stop_feather_wand_chase("low_disturbance")
            if self._active_duo_pair is not None:
                self.stop_duo_easter_scene("low_disturbance")
        self.config.low_disturbance_mode = flag
        self.sound_fx.low_disturbance = flag or self._fullscreen_tracker.active
        self.save_config()
        self._apply_low_disturbance_to_windows(flag)
        self.low_disturbance_changed.emit(flag)

    # ------------------------------------------------------------------
    # v1.4.0: Feather Wand & Dual-Cat Simultaneous Chase Coordinator
    # ------------------------------------------------------------------

    @property
    def is_feather_wand_active(self) -> bool:
        return self.feather_wand_overlay is not None and bool(self._feather_wand_pet_ids)

    def start_feather_wand_chase(
        self,
        pet_ids: Sequence[str] | None = None,
    ) -> tuple[bool, str | None]:
        """Start single-cat or dual-cat feather wand play with shared FeatherWandOverlay."""
        if self.config.low_disturbance_mode:
            return (False, "低打扰模式已开启，请先关闭低打扰模式再使用羽毛逗猫棒。")
        if self._active_duo_pair is not None:
            self.stop_duo_easter_scene("feather_wand_started")
        if self.is_feather_wand_active:
            self.stop_feather_wand_chase("restarted")

        if pet_ids is None:
            candidates = [
                pid
                for pid, win in self.windows.items()
                if self.is_effectively_visible(pid) and win.isVisible()
            ]
        else:
            candidates = [
                pid
                for pid in pet_ids
                if pid in self.windows
                and self.is_effectively_visible(pid)
                and self.windows[pid].isVisible()
            ]

        if not candidates:
            return (False, "当前没有在桌面显示的猫咪，请先显示猫咪再使用羽毛逗猫棒。")

        active_ids: list[str] = []
        is_multi = len(candidates) >= 2
        for pid in candidates:
            win = self.windows[pid]
            win.clear_perch_state()
            if win.hide_anchor is not None:
                win.recall_from_hide(emit_interaction=False, animate=False)
            win.clear_social_override(wait_grounded_frame=False, resume_autonomous=False)
            self.social.on_mouse_game_started(pid)
            win.mouse_chase.wand_mode = True
            win.mouse_chase.continuous_mode = True
            win.mouse_chase.target_x_offset_px = 0.0
            win.mouse_chase.pounce_stagger_delay_sec = 0.0
            win.mouse_chase._on_catch = (
                None
                if is_multi
                else (lambda cx, cy, p=pid: self._on_feather_wand_catch(p, cx, cy))
            )
            win._external_chase_driver = True
            if win.mouse_chase.start():
                win.user_interacted.emit("feather_wand")
                win._sync_motion_timer()
                active_ids.append(pid)
            else:
                win._external_chase_driver = False
                win.mouse_chase.wand_mode = False
                win.mouse_chase.continuous_mode = False
                win.mouse_chase._on_catch = None
                self.social.on_mouse_game_ended(pid)

        if not active_ids:
            return (False, "当前无法启动羽毛逗猫棒。")

        overlay = FeatherWandOverlay()
        cpos = QCursor.pos()
        overlay.start((float(cpos.x()), float(cpos.y())))
        self.feather_wand_overlay = overlay
        self._feather_wand_pet_ids = active_ids
        self._feather_wand_catch_counter = 0

        if len(active_ids) >= 2:
            self._dual_chase_coordinator = DualMouseChaseCoordinator(
                {pid: self.windows[pid].mouse_chase for pid in active_ids},
                on_catch=self._on_feather_wand_catch,
            )
        else:
            self._dual_chase_coordinator = None
            only_pid = active_ids[0]
            self.windows[only_pid].mouse_chase._on_catch = (
                lambda cx, cy, p=only_pid: self._on_feather_wand_catch(p, cx, cy)
            )

        self._feather_wand_timer.start()
        self.feather_wand_changed.emit(True)
        return (True, None)

    def _on_feather_wand_catch(self, pet_id: str, catch_x: float, catch_y: float) -> None:
        _ = pet_id
        if self.feather_wand_overlay is not None:
            self.feather_wand_overlay.trigger_catch_burst(catch_x, catch_y)
        self._feather_wand_catch_counter += 1
        sfx_name = "bell_soft" if self._feather_wand_catch_counter % 2 == 1 else "meow_soft"
        if not self.sound_fx.play(sfx_name):
            alt = "meow_soft" if sfx_name == "bell_soft" else "bell_soft"
            self.sound_fx.play(alt)
        self.record_companion_interaction("catch")

    def step_feather_wand(
        self,
        dt: float,
        cursor_pos: tuple[float, float] | None = None,
        *,
        now: float | None = None,
    ) -> tuple[float, float] | None:
        """Advance shared feather wand physics and step participating cat chase controller(s)."""
        overlay = self.feather_wand_overlay
        if overlay is None or not self._feather_wand_pet_ids:
            return None

        if cursor_pos is None:
            cpos = QCursor.pos()
            cx, cy = float(cpos.x()), float(cpos.y())
        else:
            cx, cy = float(cursor_pos[0]), float(cursor_pos[1])

        tip_x, tip_y = overlay.update_target(cx, cy, dt)
        still_active = [
            pid
            for pid in self._feather_wand_pet_ids
            if pid in self.windows and self.windows[pid].mouse_chase.is_active
        ]
        if not still_active:
            self.stop_feather_wand_chase("ended")
            return (tip_x, tip_y)

        if self._dual_chase_coordinator is not None and len(still_active) >= 2:
            avail_rects: dict[str, tuple[int, int, int, int]] = {}
            for pid in still_active:
                a = self.windows[pid]._current_screen_geometry()
                avail_rects[pid] = (a.left(), a.top(), a.width(), a.height())
            self._dual_chase_coordinator.step(
                tip_x,
                tip_y,
                dt,
                avail_rects=avail_rects,
                window_is_foreground=True,
                now=now,
            )
        else:
            for pid in still_active:
                self.windows[pid].step_mouse_chase(
                    dt,
                    (tip_x, tip_y),
                    window_is_foreground=True,
                    now=now,
                )
        return (tip_x, tip_y)

    def _on_feather_wand_tick(self) -> None:
        if self._escape_key_poller():
            self.stop_feather_wand_chase("escape")
            return
        self.step_feather_wand(self._feather_wand_timer.interval() / 1000.0)

    def stop_feather_wand_chase(self, reason: str = "user_stopped") -> None:
        """Gracefully stop feather wand play and destroy the shared FeatherWandOverlay."""
        was_active = self.is_feather_wand_active
        self._feather_wand_timer.stop()
        overlay = self.feather_wand_overlay
        self.feather_wand_overlay = None
        if overlay is not None:
            overlay.stop()
            overlay.close()
            overlay.deleteLater()

        self._dual_chase_coordinator = None
        tracked = list(self._feather_wand_pet_ids)
        self._feather_wand_pet_ids.clear()
        for pid in tracked:
            win = self.windows.get(pid)
            if win is not None:
                win._external_chase_driver = False
                win.mouse_chase.wand_mode = False
                win.mouse_chase.continuous_mode = False
                win.mouse_chase.target_x_offset_px = 0.0
                win.mouse_chase.pounce_stagger_delay_sec = 0.0
                win.mouse_chase._on_catch = None
                if win.mouse_chase.is_active:
                    win.stop_mouse_chase(reason)
                win._sync_motion_timer()
            self.social.on_mouse_game_ended(pid)

        if was_active:
            self.feather_wand_changed.emit(False)

    # ------------------------------------------------------------------
    # v1.4.0: Fullscreen Auto-Hide DND Polling
    # ------------------------------------------------------------------

    @property
    def is_fullscreen_dnd_active(self) -> bool:
        return self._fullscreen_tracker.active

    def _on_fullscreen_poll_tick(self) -> None:
        qt_plat = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
        if (
            self._fullscreen_detector is is_foreground_fullscreen
            and qt_plat in ("offscreen", "minimal", "minimalegl")
        ):
            return
        self.poll_fullscreen_dnd()

    def poll_fullscreen_dnd(
        self,
        *,
        is_fullscreen: bool | None = None,
    ) -> FullscreenDndStatus | None:
        """Advance fullscreen DND tracker one tick; hide/restore cats cleanly on transitions."""
        if not bool(self.config.auto_hide_fullscreen):
            if self._fullscreen_tracker.active:
                self._fullscreen_tracker.reset()
                self._exit_fullscreen_dnd()
            return None

        detected = (
            bool(is_fullscreen)
            if is_fullscreen is not None
            else bool(self._fullscreen_detector())
        )
        status = self._fullscreen_tracker.update(detected)
        if status.entered:
            self._enter_fullscreen_dnd()
        elif status.exited:
            self._exit_fullscreen_dnd()
        return status

    def _enter_fullscreen_dnd(self) -> None:
        if self.is_feather_wand_active:
            self.stop_feather_wand_chase("fullscreen_dnd")
        if self._active_duo_pair is not None:
            self.stop_duo_easter_scene("fullscreen_dnd")
        self.sound_fx.low_disturbance = True
        if self.config.low_disturbance_mode:
            return
        for pid, win in self.windows.items():
            if not self.is_effectively_visible(pid) or not win.isVisible():
                continue
            if win.hide_anchor is not None:
                continue
            anchor = self._choose_edge_anchor(pid, win)
            win.hide_at_anchor(
                anchor,
                persist=False,
                low_disturbance=True,
                animate=True,
            )
            self._fullscreen_hidden_pet_ids.add(pid)

    def _exit_fullscreen_dnd(self) -> None:
        self.sound_fx.low_disturbance = bool(self.config.low_disturbance_mode)
        to_restore = list(self._fullscreen_hidden_pet_ids)
        self._fullscreen_hidden_pet_ids.clear()
        if self.config.low_disturbance_mode:
            return
        for pid in to_restore:
            win = self.windows.get(pid)
            if (
                win is not None
                and win.hide_anchor is not None
                and self.is_effectively_visible(pid)
                and win.isVisible()
            ):
                win.recall_from_hide(emit_interaction=False, animate=True)

    def start_mouse_chase(self, pet_id: str) -> tuple[bool, str | None]:
        """Start mouse-chase mini-game for a cat, enforcing DND guard and social priority."""
        if self.config.low_disturbance_mode:
            return (False, "低打扰模式已开启，请先关闭低打扰模式再玩追鼠标小游戏。")
        if self.is_feather_wand_active:
            self.stop_feather_wand_chase("mouse_game_started")
        if self._active_duo_pair is not None:
            self.stop_duo_easter_scene("mouse_game_started")
        win = self.windows.get(pet_id)
        if win is None:
            return (False, "未找到对应的猫咪窗口。")
        self.social.on_mouse_game_started(pet_id)
        win._external_chase_driver = False
        win.mouse_chase.wand_mode = False
        win.mouse_chase.continuous_mode = False
        win.mouse_chase._on_catch = lambda _cx, _cy: (
            self.sound_fx.play("meow_soft"),
            self.record_companion_interaction("catch"),
        )
        ok, err = win.start_mouse_chase()
        if not ok:
            win.mouse_chase._on_catch = None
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
        """Immediately stop social coordinator, active duo overlay, feather wand, and mouse-chase."""
        self._fullscreen_poll_timer.stop()
        self._duo_fadeout_timer.stop()
        self.stop_feather_wand_chase("stopped")
        self.stop_duo_easter_scene("stopped", fade_duration_ms=0)
        self.social.stop()
        for win in self.windows.values():
            win.clear_perch_state()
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
