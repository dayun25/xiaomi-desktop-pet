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

# Pixel payload limits (decoder work buffers are managed by Qt).
_SOURCE_BYTES_PER_CLIP = 1024 * 1024
_SCALED_BYTES_PER_STORE = 2 * 1024 * 1024


class _WebPKeyframes:
    """Index independent ANMF chunks in the pipeline's keyframe-only WebP layout."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.offsets: dict[int, tuple[int, int]] = {}
        with path.open("rb") as source:
            header = source.read(44)
            # Other layouts (e.g. an embedded color profile) use the normal Qt reader.
            if (
                len(header) != 44 or header[:4] != b"RIFF"
                or header[8:20] != b"WEBPVP8X\x0a\0\0\0"
                or header[30:38] != b"ANIM\x06\0\0\0"
                or header[20] not in (0x02, 0x12)
            ):
                return
            self.prefix = header[8:]
            full_rect = b"\0" * 6 + header[24:30]
            file_end = min(path.stat().st_size, 8 + int.from_bytes(header[4:8], "little"))
            canvas_is_clear = True
            index = 0
            while source.tell() + 24 <= file_end:
                offset = source.tell()
                frame = source.read(24)
                if len(frame) != 24 or frame[:4] != b"ANMF":
                    break
                size = int.from_bytes(frame[4:8], "little")
                chunk_size = 8 + size + (size & 1)
                if size < 16 or offset + chunk_size > file_end:
                    break
                # No blend + a full-canvas rectangle replaces every previous pixel.
                full_canvas = frame[8:20] == full_rect
                if canvas_is_clear or (frame[23] & 2 and full_canvas):
                    self.offsets[index] = (offset, chunk_size)
                canvas_is_clear = bool(frame[23] & 1) and (canvas_is_clear or full_canvas)
                source.seek(offset + chunk_size)
                index += 1

    def read(self, index: int) -> QImage:
        offset, size = self.offsets[index]
        with self.path.open("rb") as source:
            source.seek(offset)
            chunk = source.read(size)
        # A one-frame animation preserves the original canvas, alpha and offsets.
        length = (len(self.prefix) + len(chunk)).to_bytes(4, "little")
        return QImage.fromData(b"".join((b"RIFF", length, self.prefix, chunk)), b"WEBP")


class _ClipCursor:
    """Keep a sequential WebP reader and a small look-behind for reverse playback."""

    def __init__(self, spec: ClipSpec) -> None:
        self.spec = spec
        self.reader: QImageReader | None = None
        self.next_index = 0
        self.recent: OrderedDict[int, QImage] = OrderedDict()
        self.keyframes: _WebPKeyframes | None = None

    def _remember(self, index: int, image: QImage) -> None:
        if image.isNull() or image.sizeInBytes() > _SOURCE_BYTES_PER_CLIP:
            return
        self.recent[index] = image
        self.recent.move_to_end(index)
        while len(self.recent) > 8 or sum(i.sizeInBytes() for i in self.recent.values()) > _SOURCE_BYTES_PER_CLIP:
            self.recent.popitem(last=False)

    def read(self, index: int, *, reverse: bool = False) -> QImage:
        if index in self.recent:
            return self.recent[index]
        if self.spec.clip is None:
            frame = QImage(str(self.spec.frames[index]))
            self._remember(index, frame)
            return frame
        if reverse or index < self.next_index or (self.reader is None and index > 0):
            try:
                if self.keyframes is None:
                    self.keyframes = _WebPKeyframes(self.spec.clip)
                if index in self.keyframes.offsets:
                    frame = self.keyframes.read(index)
                    if not frame.isNull():
                        self.reader = None
                        self._remember(index, frame)
                        return frame
            except OSError:
                pass  # QImageReader reports an unavailable source as a null image.
        if self.reader is None or index < self.next_index:
            self.reader = QImageReader(str(self.spec.clip))
            self.next_index = 0
        while self.next_index <= index:
            frame = self.reader.read()
            if frame.isNull():
                self.reader = None
                return frame
            if self.next_index >= index - 7:
                self._remember(self.next_index, frame)
            self.next_index += 1
        return frame


class ClipFrameStore:
    """Decode and cache animation frames from v1 PNG sequences and v2 animated WebP clips.

    Mirror and reverse aliases share their root clip's LRU slot and source images.
    Reverse playback seeks independent WebP frames and replays dependent frames
    through Qt's sequential decoder when their composited pixels have been evicted.
    """

    def __init__(self, manifest: PetManifest, *, max_cached_clips: int = 4) -> None:
        if isinstance(max_cached_clips, bool) or int(max_cached_clips) < 1:
            raise ValueError("max_cached_clips must be >= 1")
        self._manifest: PetManifest = manifest
        self._max_cached_clips: int = int(max_cached_clips)
        self._clip_cache: OrderedDict[str, _ClipCursor] = OrderedDict()
        self._scaled_cache: OrderedDict[ScaledCacheKey, QPixmap] = OrderedDict()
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

    def _cursor(self, source_key: str, root: ClipSpec) -> _ClipCursor:
        if self._clip_cache:
            previous_key = next(reversed(self._clip_cache))
            if previous_key != source_key:
                # Only the active clip needs Qt's decoder and composition buffers.
                self._clip_cache[previous_key].reader = None
        if source_key not in self._clip_cache:
            if len(self._clip_cache) == self._max_cached_clips:
                evicted, _ = self._clip_cache.popitem(last=False)
                for key in list(self._scaled_cache):
                    if key[0] == evicted:
                        del self._scaled_cache[key]
            self._clip_cache[source_key] = _ClipCursor(root)
        self._clip_cache.move_to_end(source_key)
        return self._clip_cache[source_key]

    def preload(self, spec: ClipSpec) -> int:
        """Prime the first source frame and return the total frame count."""
        key, root, _, _ = self._resolve_source(spec)
        count = self.frame_count(spec)
        if count and not self._cursor(key, root).read(0).isNull():
            return count
        return 0

    def frame_count(self, spec: ClipSpec) -> int:
        key, root, _, _ = self._resolve_source(spec)
        if key not in self._frame_counts:
            if root.clip is not None:
                count = root.frame_count or QImageReader(str(root.clip)).imageCount()
            else:
                count = len(root.frames)
            self._frame_counts[key] = max(0, count)
        return self._frame_counts[key]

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
        count = self.frame_count(spec)
        if not count:
            return QPixmap()

        cursor = self._cursor(source_key, root)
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
            self._scaled_cache.move_to_end(cache_key)
            return cached_pixmap

        img = cursor.read(resolved_index, reverse=effective_reverse)
        if img.isNull():
            return QPixmap()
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
        if pixmap.width() * pixmap.height() * pixmap.depth() // 8 <= _SCALED_BYTES_PER_STORE:
            self._scaled_cache[cache_key] = pixmap
            while len(self._scaled_cache) > 12 or sum(
                p.width() * p.height() * p.depth() // 8 for p in self._scaled_cache.values()
            ) > _SCALED_BYTES_PER_STORE:
                self._scaled_cache.popitem(last=False)
        return pixmap
