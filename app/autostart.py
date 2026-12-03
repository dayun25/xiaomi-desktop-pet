"""Cross-platform login autostart helpers (Windows HKCU Run & macOS LaunchAgents)."""

from __future__ import annotations

import plistlib
import shlex
import sys
from pathlib import Path
from typing import Protocol, runtime_checkable

DEFAULT_APP_NAME = "XiaomiDesktopPet"
WINDOWS_RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
MACOS_LAUNCH_AGENT_LABEL = "com.xiaomi.desktoppet"


@runtime_checkable
class RegistryBackend(Protocol):
    """Minimal HKCU registry interface for production winreg and test fakes."""

    def get_value(self, key_path: str, name: str) -> str | None: ...

    def set_value(self, key_path: str, name: str, value: str) -> None: ...

    def delete_value(self, key_path: str, name: str) -> None: ...


class _WinregBackend:
    """Standard-library `winreg` backend operating strictly on HKCU (no admin required)."""

    def get_value(self, key_path: str, name: str) -> str | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
                value, _reg_type = winreg.QueryValueEx(key, name)
                return str(value) if value is not None else None
        except FileNotFoundError:
            return None

    def set_value(self, key_path: str, name: str, value: str) -> None:
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            key_path,
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, str(value))

    def delete_value(self, key_path: str, name: str) -> None:
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                key_path,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            return


def _resolve_windows_python_executable(exe_path: Path) -> Path:
    """Prefer `pythonw.exe` next to `python.exe` to avoid flashing a console window."""
    if exe_path.name.lower() == "python.exe":
        candidate = exe_path.with_name("pythonw.exe")
        if candidate.is_file():
            return candidate
    return exe_path


def _default_macos_plist_path(label: str = MACOS_LAUNCH_AGENT_LABEL) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"


def build_autostart_command(
    *,
    executable: str | Path | None = None,
    frozen: bool | None = None,
    platform: str | None = None,
) -> str:
    """Build the command string used to launch Xiaomi Desktop Pet at user login.

    - Frozen builds (`sys.frozen`): invoke the packaged executable directly.
    - Source runs on Windows: prefer sibling `pythonw.exe` + `-m app.main`.
    - Source runs on macOS/other: invoke `sys.executable` + `-m app.main`.
    """
    plat = sys.platform if platform is None else platform
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    raw_exe = sys.executable if executable is None else executable

    if is_frozen:
        if plat == "win32":
            return f'"{raw_exe}"'
        return shlex.quote(str(raw_exe))

    if plat == "win32":
        py_exe = _resolve_windows_python_executable(Path(raw_exe))
        return f'"{py_exe}" -m app.main'

    return f"{shlex.quote(str(raw_exe))} -m app.main"


def _command_to_program_arguments(command: str, *, platform: str) -> list[str]:
    if platform == "win32":
        parts = shlex.split(command, posix=False)
        return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]
    return shlex.split(command, posix=True)


def is_autostart_enabled(
    app_name: str = DEFAULT_APP_NAME,
    *,
    platform: str | None = None,
    registry_backend: RegistryBackend | None = None,
    plist_path: Path | None = None,
) -> bool:
    """Return True if login autostart is currently enabled for this user."""
    plat = sys.platform if platform is None else platform

    if plat == "win32":
        backend = registry_backend if registry_backend is not None else _WinregBackend()
        try:
            value = backend.get_value(WINDOWS_RUN_KEY_PATH, app_name)
        except Exception:
            return False
        return bool(value and str(value).strip())

    if plat == "darwin":
        target = plist_path if plist_path is not None else _default_macos_plist_path()
        if not target.is_file():
            return False
        try:
            with target.open("rb") as fh:
                data = plistlib.load(fh)
        except Exception:
            return False
        if not isinstance(data, dict):
            return False
        args = data.get("ProgramArguments")
        run_at_load = data.get("RunAtLoad", True)
        return bool(run_at_load) and isinstance(args, list) and len(args) > 0

    return False


def set_autostart_enabled(
    enabled: bool,
    *,
    command: str | None = None,
    app_name: str = DEFAULT_APP_NAME,
    platform: str | None = None,
    registry_backend: RegistryBackend | None = None,
    plist_path: Path | None = None,
    launch_agent_label: str = MACOS_LAUNCH_AGENT_LABEL,
) -> bool:
    """Enable or disable user-level login autostart. Returns True on success."""
    plat = sys.platform if platform is None else platform
    want_enabled = bool(enabled)

    if plat == "win32":
        backend = registry_backend if registry_backend is not None else _WinregBackend()
        try:
            if want_enabled:
                cmd = (
                    command.strip()
                    if isinstance(command, str) and command.strip()
                    else build_autostart_command(platform=plat)
                )
                backend.set_value(WINDOWS_RUN_KEY_PATH, app_name, cmd)
            else:
                backend.delete_value(WINDOWS_RUN_KEY_PATH, app_name)
            return True
        except Exception:
            return False

    if plat == "darwin":
        target = (
            plist_path
            if plist_path is not None
            else _default_macos_plist_path(launch_agent_label)
        )
        try:
            if want_enabled:
                cmd = (
                    command.strip()
                    if isinstance(command, str) and command.strip()
                    else build_autostart_command(platform=plat)
                )
                program_args = _command_to_program_arguments(cmd, platform=plat)
                if not program_args:
                    return False
                payload = {
                    "Label": launch_agent_label,
                    "ProgramArguments": program_args,
                    "RunAtLoad": True,
                    "KeepAlive": False,
                }
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("wb") as fh:
                    plistlib.dump(payload, fh, fmt=plistlib.FMT_XML)
            else:
                if target.exists():
                    target.unlink()
            return True
        except Exception:
            return False

    return False


__all__ = [
    "DEFAULT_APP_NAME",
    "MACOS_LAUNCH_AGENT_LABEL",
    "WINDOWS_RUN_KEY_PATH",
    "RegistryBackend",
    "build_autostart_command",
    "is_autostart_enabled",
    "set_autostart_enabled",
]
