"""Unit tests for `app.autostart` (strictly isolated from host registry & LaunchAgents)."""

from __future__ import annotations

import plistlib
from pathlib import Path

from app.autostart import (
    DEFAULT_APP_NAME,
    MACOS_LAUNCH_AGENT_LABEL,
    WINDOWS_RUN_KEY_PATH,
    build_autostart_command,
    is_autostart_enabled,
    set_autostart_enabled,
)


class _FakeRegistryBackend:
    """In-memory HKCU registry double that never touches the real Windows registry."""

    def __init__(self, *, fail: bool = False) -> None:
        self.store: dict[tuple[str, str], str] = {}
        self.fail = fail

    def get_value(self, key_path: str, name: str) -> str | None:
        if self.fail:
            raise OSError("registry read failed")
        return self.store.get((key_path, name))

    def set_value(self, key_path: str, name: str, value: str) -> None:
        if self.fail:
            raise PermissionError("registry write denied")
        self.store[(key_path, name)] = value

    def delete_value(self, key_path: str, name: str) -> None:
        if self.fail:
            raise PermissionError("registry delete denied")
        self.store.pop((key_path, name), None)


def test_build_autostart_command_frozen_and_source_modes(tmp_path: Path) -> None:
    # Frozen Windows build points directly to the packaged exe
    win_frozen = build_autostart_command(
        executable=r"C:\Program Files\Xiaomi Pet\XiaomiPet.exe",
        frozen=True,
        platform="win32",
    )
    assert win_frozen == r'"C:\Program Files\Xiaomi Pet\XiaomiPet.exe"'

    # Source Windows build prefers sibling pythonw.exe if present
    py_dir = tmp_path / "venv" / "Scripts"
    py_dir.mkdir(parents=True)
    py_exe = py_dir / "python.exe"
    pyw_exe = py_dir / "pythonw.exe"
    py_exe.write_bytes(b"")
    pyw_exe.write_bytes(b"")

    win_src_pyw = build_autostart_command(executable=py_exe, frozen=False, platform="win32")
    assert win_src_pyw == f'"{pyw_exe}" -m app.main'

    # Source Windows build falls back to python.exe when pythonw.exe does not exist
    pyw_exe.unlink()
    win_src_py = build_autostart_command(executable=py_exe, frozen=False, platform="win32")
    assert win_src_py == f'"{py_exe}" -m app.main'

    # macOS frozen & source builds
    mac_frozen = build_autostart_command(
        executable="/Applications/XiaoMi Pet.app/Contents/MacOS/XiaoMi",
        frozen=True,
        platform="darwin",
    )
    assert mac_frozen == "'/Applications/XiaoMi Pet.app/Contents/MacOS/XiaoMi'"

    mac_src = build_autostart_command(
        executable="/usr/local/bin/python3",
        frozen=False,
        platform="darwin",
    )
    assert mac_src == "/usr/local/bin/python3 -m app.main"


def test_windows_autostart_lifecycle_with_fake_registry() -> None:
    backend = _FakeRegistryBackend()

    assert is_autostart_enabled(platform="win32", registry_backend=backend) is False

    custom_cmd = r'"C:\Apps\XiaomiPet.exe" --minimized'
    assert (
        set_autostart_enabled(
            True,
            command=custom_cmd,
            app_name=DEFAULT_APP_NAME,
            platform="win32",
            registry_backend=backend,
        )
        is True
    )
    assert backend.store[(WINDOWS_RUN_KEY_PATH, DEFAULT_APP_NAME)] == custom_cmd
    assert is_autostart_enabled(platform="win32", registry_backend=backend) is True

    # Disable removes the entry cleanly and is idempotent
    assert (
        set_autostart_enabled(False, platform="win32", registry_backend=backend) is True
    )
    assert is_autostart_enabled(platform="win32", registry_backend=backend) is False
    assert (
        set_autostart_enabled(False, platform="win32", registry_backend=backend) is True
    )

    # Backend exceptions fail gracefully without crashing
    broken = _FakeRegistryBackend(fail=True)
    assert is_autostart_enabled(platform="win32", registry_backend=broken) is False
    assert set_autostart_enabled(True, platform="win32", registry_backend=broken) is False
    assert set_autostart_enabled(False, platform="win32", registry_backend=broken) is False


def test_macos_autostart_lifecycle_with_tmp_plist(tmp_path: Path) -> None:
    plist_file = tmp_path / "Library" / "LaunchAgents" / f"{MACOS_LAUNCH_AGENT_LABEL}.plist"

    assert is_autostart_enabled(platform="darwin", plist_path=plist_file) is False

    cmd = "'/Applications/XiaoMi Pet.app/Contents/MacOS/XiaoMi' --silent"
    assert (
        set_autostart_enabled(
            True,
            command=cmd,
            platform="darwin",
            plist_path=plist_file,
        )
        is True
    )
    assert plist_file.is_file()
    assert is_autostart_enabled(platform="darwin", plist_path=plist_file) is True

    with plist_file.open("rb") as fh:
        payload = plistlib.load(fh)
    assert payload["Label"] == MACOS_LAUNCH_AGENT_LABEL
    assert payload["ProgramArguments"] == [
        "/Applications/XiaoMi Pet.app/Contents/MacOS/XiaoMi",
        "--silent",
    ]
    assert payload["RunAtLoad"] is True
    assert payload["KeepAlive"] is False

    # Disable removes the plist file cleanly and is idempotent
    assert set_autostart_enabled(False, platform="darwin", plist_path=plist_file) is True
    assert not plist_file.exists()
    assert is_autostart_enabled(platform="darwin", plist_path=plist_file) is False
    assert set_autostart_enabled(False, platform="darwin", plist_path=plist_file) is True

    # Corrupted plist is handled safely
    plist_file.parent.mkdir(parents=True, exist_ok=True)
    plist_file.write_text("not a valid plist", encoding="utf-8")
    assert is_autostart_enabled(platform="darwin", plist_path=plist_file) is False


def test_unsupported_platform_returns_false() -> None:
    assert is_autostart_enabled(platform="linux") is False
    assert set_autostart_enabled(True, platform="linux") is False
    assert set_autostart_enabled(False, platform="linux") is False
