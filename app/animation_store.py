"""Pure-PyQt6 transparent animated WebP & PNG frame store with clip-level LRU caching."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from typing import TypeAlias

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage, QImageReader, QPixmap

from app.models import PetManifest, StateSpec, TransitionSpec

ClipSpec: TypeAlias = StateSpec | TransitionSpec
ScaledCacheKey: TypeAlias = tuple[str, int, int, int, bool]


class ClipFrameStore:
    """Decode and cache animation frames from v1 PNG sequences and v2 animated WebP clips.

    Derived specs (`mirror_of`, `reverse_of`) resolve to their root clip and share
    a single LRU slot and decoded frame buffer with zero duplicate decoding.
    """

    def __init__(self, manifest: PetManifest, *, max_cached_clips: int = 4) -> None:
        if isinstance(max_cached_clips, bool) or int(max_cached_clips) < 1:
            raise ValueError("max_cached_clips must be >= 1")
        self._manifest: PetManifest = manifest
        self._max_cached_clips: int = int(max_cached_clips)
        self._clip_cache: OrderedDict[str, list[QImage]] = OrderedDict()
        self._scaled_cache: dict[ScaledCacheKey, QPixmap] = {}
        self._scaled_keys_by_source: dict[str, set[ScaledCacheKey]] = {}
        self._frame_counts: dict[str, int] = {}

    @property
    def max_cached_clips(self) -> int:
        return self._max_cached_clips

    def set_manifest(self, manifest: PetManifest) -> None:
        """Switch active manifest and drop all cached frames and scaled pixmaps."""
        self._manifest = manifest
        self.clear()

    def clear(self) -> None:
        """Release all decoded clip frames, scaled pixmaps, and frame-count metadata."""
        self._clip_cache.clear()
        self._scaled_cache.clear()
        self._scaled_keys_by_source.clear()
        self._frame_counts.clear()

    def cached_clip_keys(self) -> list[str]:
        """Return currently cached root clip keys in LRU order (oldest to newest)."""
        return list(self._clip_cache.keys())

    def scaled_cache_size(self) -> int:
        """Return number of cached scaled QPixmap entries across all clips."""
        return len(self._scaled_cache)

    def _resolve_source(self, spec: ClipSpec) -> tuple[str, ClipSpec, bool, bool]:
        """Resolve `mirror_of` / `reverse_of` chains to `(source_key, root_spec, reverse, mirror)`."""
        if isinstance(spec, StateSpec):
            current: StateSpec = spec
            inherent_mirror = False
            visited: set[str] = {current.name}
            while current.mirror_of is not None:
                target_name = current.mirror_of
                if target_name in visited:
                    break
                target = self._manifest.states.get(target_name)
                if target is None:
                    break
                visited.add(target_name)
                inherent_mirror = not inherent_mirror
                current = target
            return (f"state:{current.name}", current, False, inherent_mirror)

        current_t: TransitionSpec = spec
        inherent_reverse = False
        inherent_mirror = False
        visited_t: set[str] = {current_t.key}
        while True:
            rev_key = current_t.reverse_of
            mir_key = current_t.mirror_of
            if rev_key is None and mir_key is None:
                break
            if rev_key is not None and mir_key is not None and rev_key != mir_key:
                break
            next_key = rev_key if rev_key is not None else mir_key
            if next_key is None or next_key in visited_t:
                break
            target_t = self._manifest.transition_by_key(next_key)
            if target_t is None:
                break
            visited_t.add(next_key)
            if rev_key is not None:
                inherent_reverse = not inherent_reverse
            if mir_key is not None:
                inherent_mirror = not inherent_mirror
            current_t = target_t
        return (f"transition:{current_t.key}", current_t, inherent_reverse, inherent_mirror)

    @staticmethod
    def _ensure_rgba_image(image: QImage) -> QImage:
        if image.format() != QImage.Format.Format_RGBA8888:
            return image.convertToFormat(QImage.Format.Format_RGBA8888)
        return image

    @classmethod
    def _decode_clip_file(cls, clip_path: Path) -> list[QImage]:
        frames: list[QImage] = []
        reader = QImageReader(str(clip_path))
        try:
            expected = reader.imageCount()
            if expected > 0:
                for _ in range(expected):
                    img = reader.read()
                    if img.isNull():
                        break
                    frames.append(cls._ensure_rgba_image(img))
            else:
                while reader.canRead():
                    img = reader.read()
                    if img.isNull():
                        break
                    frames.append(cls._ensure_rgba_image(img))
        finally:
            device = reader.device()
            if device is not None:
                device.close()
        return frames

    @classmethod
    def _decode_frame_files(cls, frame_paths: tuple[Path, ...]) -> list[QImage]:
        frames: list[QImage] = []
        for path in frame_paths:
            reader = QImageReader(str(path))
            try:
                img = reader.read()
                if not img.isNull():
                    frames.append(cls._ensure_rgba_image(img))
            finally:
                device = reader.device()
                if device is not None:
                    device.close()
        return frames

    @classmethod
    def _decode_root(cls, root: ClipSpec) -> list[QImage]:
        if root.clip is not None and root.clip.is_file():
            return cls._decode_clip_file(root.clip)
        if root.frames:
            return cls._decode_frame_files(root.frames)
        return []

    @staticmethod
    def _probe_clip_frame_count(clip_path: Path) -> int:
        reader = QImageReader(str(clip_path))
        try:
            count = reader.imageCount()
            return count if count > 0 else 0
        finally:
            device = reader.device()
            if device is not None:
                device.close()

    def _evict_scaled_for_source(self, source_key: str) -> None:
        keys = self._scaled_keys_by_source.pop(source_key, None)
        if not keys:
            return
        for cache_key in keys:
            self._scaled_cache.pop(cache_key, None)

    def _ensure_loaded(self, source_key: str, root: ClipSpec) -> list[QImage]:
        cached = self._clip_cache.get(source_key)
        if cached is not None:
            self._clip_cache.move_to_end(source_key)
            return cached

        frames = self._decode_root(root)
        if not frames:
            return frames

        self._clip_cache[source_key] = frames
        self._clip_cache.move_to_end(source_key)
        self._frame_counts[source_key] = len(frames)

        while len(self._clip_cache) > self._max_cached_clips:
            evicted_key, _ = self._clip_cache.popitem(last=False)
            self._evict_scaled_for_source(evicted_key)

        return frames

    def preload(self, spec: ClipSpec) -> int:
        """Eagerly decode the underlying root clip into the LRU cache and return frame count."""
        source_key, root, _, _ = self._resolve_source(spec)
        frames = self._ensure_loaded(source_key, root)
        return len(frames)

    def frame_count(self, spec: ClipSpec) -> int:
        """Return frame count for `spec`, probing animated WebP headers or decoding on demand."""
        source_key, root, _, _ = self._resolve_source(spec)
        cached = self._clip_cache.get(source_key)
        if cached is not None:
            return len(cached)
        if source_key in self._frame_counts:
            return self._frame_counts[source_key]
        if root.frames:
            count = len(root.frames)
            self._frame_counts[source_key] = count
            return count
        if root.frame_count > 0:
            self._frame_counts[source_key] = root.frame_count
            return root.frame_count
        if root.clip is not None and root.clip.is_file():
            probed = self._probe_clip_frame_count(root.clip)
            if probed > 0:
                self._frame_counts[source_key] = probed
                return probed
            frames = self._ensure_loaded(source_key, root)
            return len(frames)
        return 0

    def get_pixmap(
        self,
        spec: ClipSpec,
        frame_index: int,
        target_size: tuple[int, int],
        *,
        reverse: bool = False,
        mirror: bool = False,
    ) -> QPixmap:
        """Return a scaled QPixmap for `spec` at `frame_index`, applying reverse/mirror XOR."""
        source_key, root, inherent_reverse, inherent_mirror = self._resolve_source(spec)
        frames = self._ensure_loaded(source_key, root)
        if not frames:
            return QPixmap()

        count = len(frames)
        effective_reverse = bool(reverse) ^ inherent_reverse
        effective_mirror = bool(mirror) ^ inherent_mirror

        normalized_index = frame_index % count
        resolved_index = (count - 1 - normalized_index) if effective_reverse else normalized_index

        target_w = max(1, int(target_size[0]))
        target_h = max(1, int(target_size[1]))
        cache_key: ScaledCacheKey = (
            source_key,
            resolved_index,
            target_w,
            target_h,
            effective_mirror,
        )
        cached_pixmap = self._scaled_cache.get(cache_key)
        if cached_pixmap is not None:
            return cached_pixmap

        img = frames[resolved_index]
        if effective_mirror:
            img = img.mirrored(True, False)
        if img.width() != target_w or img.height() != target_h:
            img = img.scaled(
                target_w,
                target_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

        pixmap = QPixmap.fromImage(img)
        self._scaled_cache[cache_key] = pixmap
        self._scaled_keys_by_source.setdefault(source_key, set()).add(cache_key)
        return pixmap
