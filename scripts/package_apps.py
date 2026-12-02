"""Package XiaoMi desktop pet for Windows (standalone PyInstaller .exe) and macOS (.app bundle)."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
DIST_DIR = ROOT / "dist"
ASSETS_DIR = ROOT / "assets"
ICON_PNG = ASSETS_DIR / "sprites" / "icon.png"

WIN_BUNDLE_NAME = "小咪桌宠-Windows"
MAC_BUNDLE_NAME = "小咪桌宠-macOS"
APP_EXE_NAME = "小咪"

EXCLUDED_MODULES = [
    "rembg",
    "onnxruntime",
    "scipy",
    "numpy",
    "skimage",
    "numba",
    "llvmlite",
    "pymatting",
    "imageio",
    "tifffile",
    "networkx",
    "pytest",
    "PIL",
    "tkinter",
    "matplotlib",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.QtMultimedia",
    "PyQt6.QtMultimediaWidgets",
    "PyQt6.QtQuick",
    "PyQt6.QtQml",
    "PyQt6.Qt3DCore",
    "PyQt6.QtBluetooth",
    "PyQt6.QtNfc",
    "PyQt6.QtPositioning",
    "PyQt6.QtSensors",
    "PyQt6.QtSerialPort",
    "PyQt6.QtSql",
    "PyQt6.QtSvg",
    "PyQt6.QtTest",
    "PyQt6.QtXml",
]


def prepare_icons() -> tuple[Path, Path]:
    """Generate Windows .ico and macOS .icns icons from assets/sprites/icon.png."""
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    ico_path = BUILD_DIR / "xiaomi.ico"
    icns_path = BUILD_DIR / "xiaomi.icns"

    with Image.open(ICON_PNG) as im:
        rgba = im.convert("RGBA")
        # Upscale cleanly to 256x256 for crisp desktop / Dock icons
        hi = rgba.resize((256, 256), Image.Resampling.LANCZOS)
        hi.save(
            ico_path,
            format="ICO",
            sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )
        hi.save(icns_path, format="ICNS")
    return ico_path, icns_path


def copy_runtime_assets(dest_assets: Path, *, assets_dir: Path | None = None) -> None:
    """Copy manifest.json and runtime sprites/clips for legacy + multi-cat pets (excluding debug/raw files)."""
    src_root = Path(assets_dir) if assets_dir is not None else ASSETS_DIR
    if dest_assets.exists():
        shutil.rmtree(dest_assets)
    dest_assets.mkdir(parents=True, exist_ok=True)
    root_manifest = src_root / "manifest.json"
    if root_manifest.is_file():
        shutil.copy2(root_manifest, dest_assets / "manifest.json")

    src_sprites = src_root / "sprites"
    if src_sprites.is_dir():
        shutil.copytree(
            src_sprites,
            dest_assets / "sprites",
            ignore=shutil.ignore_patterns("contact_sheet.png"),
        )

    src_clips = src_root / "clips"
    if src_clips.is_dir():
        shutil.copytree(
            src_clips,
            dest_assets / "clips",
            ignore=shutil.ignore_patterns("contact_sheet.png"),
        )

    pets_src = src_root / "pets"
    if pets_src.is_dir():
        for pet_dir in sorted(pets_src.iterdir()):
            if not pet_dir.is_dir():
                continue
            manifest_file = pet_dir / "manifest.json"
            pet_sprites = pet_dir / "sprites"
            pet_clips = pet_dir / "clips"
            if not manifest_file.is_file() or (not pet_sprites.is_dir() and not pet_clips.is_dir()):
                continue
            dst_pet = dest_assets / "pets" / pet_dir.name
            dst_pet.mkdir(parents=True, exist_ok=True)
            shutil.copy2(manifest_file, dst_pet / "manifest.json")
            meta_file = pet_dir / "pet_meta.json"
            if meta_file.is_file():
                shutil.copy2(meta_file, dst_pet / "pet_meta.json")
            if pet_sprites.is_dir():
                shutil.copytree(
                    pet_sprites,
                    dst_pet / "sprites",
                    ignore=shutil.ignore_patterns("contact_sheet.png"),
                )
            if pet_clips.is_dir():
                shutil.copytree(
                    pet_clips,
                    dst_pet / "clips",
                    ignore=shutil.ignore_patterns("contact_sheet.png"),
                )


def verify_qt_webp_plugin(bundle_root: Path | None = None) -> tuple[bool, str]:
    """Verify Qt imageformats contains the qwebp plugin (in a built bundle or active PyQt6 env)."""
    plugin_names = {"qwebp.dll", "libqwebp.dylib", "libqwebp.so"}
    if bundle_root is not None:
        root = Path(bundle_root)
        if not root.is_dir():
            return False, f"Bundle directory does not exist: {root}"
        found: list[Path] = []
        for img_dir in root.rglob("imageformats"):
            if not img_dir.is_dir():
                continue
            for item in img_dir.iterdir():
                if item.is_file() and item.name.lower() in plugin_names:
                    found.append(item)
        if found:
            rels = ", ".join(p.relative_to(root).as_posix() for p in sorted(found))
            return True, f"Found Qt WebP plugin(s): {rels}"
        return False, f"Missing Qt imageformats qwebp plugin under {root}"

    try:
        from PyQt6.QtCore import QLibraryInfo
        from PyQt6.QtGui import QImageReader
    except Exception as exc:
        return False, f"PyQt6 unavailable for WebP plugin check: {exc}"

    supported = {bytes(fmt).lower() for fmt in QImageReader.supportedImageFormats()}
    plugins_root = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath))
    img_dir = plugins_root / "imageformats"
    plugins = (
        sorted(p for p in img_dir.iterdir() if p.is_file() and p.name.lower() in plugin_names)
        if img_dir.is_dir()
        else []
    )
    if b"webp" not in supported:
        return False, "QImageReader.supportedImageFormats() does not include 'webp'."
    if not plugins:
        return False, f"No qwebp plugin file found in {img_dir}"
    return True, f"PyQt6 supports webp with plugin: {plugins[0]}"


def build_windows_bundle(ico_path: Path) -> tuple[Path, Path]:
    """Build standalone Windows app using PyInstaller (--onedir --windowed) + zip."""
    staged_assets = BUILD_DIR / "staged_assets"
    copy_runtime_assets(staged_assets)

    pyi_dist = BUILD_DIR / "pyi_dist"
    pyi_work = BUILD_DIR / "pyi_work"
    pyi_spec = BUILD_DIR / "pyi_spec"
    for p in (pyi_dist, pyi_work, pyi_spec):
        if p.exists():
            shutil.rmtree(p)
        p.mkdir(parents=True, exist_ok=True)

    entry_script = BUILD_DIR / "run_xiaomi.py"
    entry_script.write_text(
        "from app.main import main\nif __name__ == '__main__':\n    raise SystemExit(main())\n",
        encoding="utf-8",
    )

    cmd = [
        "uv",
        "run",
        "--no-dev",
        "--with",
        "pyinstaller",
        "pyinstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name",
        APP_EXE_NAME,
        "--icon",
        str(ico_path),
        "--distpath",
        str(pyi_dist),
        "--workpath",
        str(pyi_work),
        "--specpath",
        str(pyi_spec),
        "--paths",
        str(ROOT),
        "--add-data",
        f"{staged_assets}{os.pathsep}assets",
    ]
    for mod in EXCLUDED_MODULES:
        cmd.extend(["--exclude-module", mod])
    cmd.append(str(entry_script))

    print("[package] Running PyInstaller for Windows...", flush=True)
    subprocess.run(cmd, cwd=str(ROOT), check=True)

    built_dir = pyi_dist / APP_EXE_NAME
    out_dir = DIST_DIR / WIN_BUNDLE_NAME
    if out_dir.exists():
        shutil.rmtree(out_dir)
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copytree(built_dir, out_dir)

    webp_ok, webp_msg = verify_qt_webp_plugin(out_dir)
    print(f"[package] Qt WebP plugin check: {webp_msg}", flush=True)
    if not webp_ok:
        raise RuntimeError(f"Windows bundle missing Qt WebP plugin: {webp_msg}")

    readme = (
        "「小咪」桌面宠物 — Windows 独立版使用说明\n"
        "==========================================\n\n"
        "1. 启动方式（无需安装 Python 或任何环境）：\n"
        "   • 解压整个压缩包后，直接双击「小咪.exe」即可运行。\n"
        "   • 请不要把「小咪.exe」单独拖离本文件夹（需与旁边的 _internal 文件夹放在一起）；\n"
        "     如需放桌面，请右键「小咪.exe」→「发送到」→「桌面快捷方式」。\n\n"
        "2. 如果 Windows Defender 弹出“Windows 已保护你的电脑”：\n"
        "   • 这是未签名个人软件的常规提示，点击「更多信息」→「仍要运行」即可。\n\n"
        "3. 基本玩法：\n"
        "   • 左键单击小咪：摸头（眯眼蹭蹭 + 飘小心心）\n"
        "   • 左键按住拖动：拎起小咪（松手后自由落体回弹）\n"
        "   • 左键双击小咪：随机触发彩蛋姿势（枕樱桃小枕头 / 大字趴 / 翻肚皮）\n"
        "   • 右键小咪或右下角系统托盘图标：喂食、切换姿势、调整大小、番茄钟/喝水提醒、退出\n"
    )
    (out_dir / "使用说明.txt").write_text(readme, encoding="utf-8")

    zip_path = DIST_DIR / f"{WIN_BUNDLE_NAME}.zip"
    if zip_path.exists():
        zip_path.unlink()
    _zip_directory(out_dir, zip_path, root_folder_name=WIN_BUNDLE_NAME, exec_rel_paths=set())
    print(f"[package] Windows bundle ready -> {zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB)", flush=True)
    return out_dir, zip_path


def build_macos_bundle(icns_path: Path) -> tuple[Path, Path]:
    """Build macOS .app bundle + standalone PyInstaller build helper + Unix-mode zip."""
    out_dir = DIST_DIR / MAC_BUNDLE_NAME
    if out_dir.exists():
        shutil.rmtree(out_dir)

    app_bundle = out_dir / f"{APP_EXE_NAME}.app"
    contents = app_bundle / "Contents"
    macos_dir = contents / "MacOS"
    res_dir = contents / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    # 1. Info.plist
    info_plist = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>
    <string>小咪</string>
    <key>CFBundleDisplayName</key>
    <string>小咪</string>
    <key>CFBundleIdentifier</key>
    <string>com.xiaomi.desktoppet</string>
    <key>CFBundleVersion</key>
    <string>1.0.0</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0.0</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleExecutable</key>
    <string>XiaoMi</string>
    <key>CFBundleIconFile</key>
    <string>xiaomi.icns</string>
    <key>LSMinimumSystemVersion</key>
    <string>12.0</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
"""
    (contents / "Info.plist").write_text(info_plist, encoding="utf-8", newline="\n")

    # 2. Icon + app source + runtime sprites
    shutil.copy2(icns_path, res_dir / "xiaomi.icns")
    shutil.copytree(
        ROOT / "app",
        res_dir / "app",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    copy_runtime_assets(res_dir / "assets")

    # 3. Executable launcher inside .app/Contents/MacOS/XiaoMi (LF line endings!)
    # Self-contained bootstrap: uses standalone uv + managed Python 3.12 (no Xcode / no system Python needed;
    # works automatically on both Apple Silicon M1-M4 and Intel Macs).
    launcher_sh = """#!/bin/bash
set -euo pipefail

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
RES_DIR="$(cd "$SCRIPT_DIR/../Resources" && pwd)"
DATA_DIR="$HOME/Library/Application Support/XiaoMi"
VENV_DIR="$DATA_DIR/venv"
UV_BIN="$DATA_DIR/bin/uv"
LOG_FILE="$DATA_DIR/launcher.log"

mkdir -p "$DATA_DIR/bin"

notify_err() {
    local msg="$1"
    echo "[XiaoMi] ERROR: $msg" >> "$LOG_FILE"
    /usr/bin/osascript -e "display alert \\"小咪启动失败\\" message \\"$msg\\" as warning" >/dev/null 2>&1 || true
}

ensure_runtime() {
    if [ -x "$VENV_DIR/bin/python" ] && "$VENV_DIR/bin/python" -c "import PyQt6" >/dev/null 2>&1; then
        return 0
    fi

    /usr/bin/osascript -e 'display notification "首次启动正在自动准备运行环境（约 15 秒，请稍候）…" with title "小咪"' >/dev/null 2>&1 || true

    local uv_cmd=""
    if command -v uv >/dev/null 2>&1; then
        uv_cmd="$(command -v uv)"
    elif [ -x "$UV_BIN" ]; then
        uv_cmd="$UV_BIN"
    else
        echo "[XiaoMi] Installing standalone uv into $DATA_DIR/bin..." >> "$LOG_FILE"
        if ! curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$DATA_DIR/bin" UV_NO_MODIFY_PATH=1 sh >> "$LOG_FILE" 2>&1; then
            notify_err "首次初始化需要联网下载运行组件，请检查网络后重试。详情日志：$LOG_FILE"
            exit 1
        fi
        uv_cmd="$UV_BIN"
    fi

    echo "[XiaoMi] Creating managed Python 3.12 + PyQt6 env..." >> "$LOG_FILE"
    if ! "$uv_cmd" venv --python 3.12 "$VENV_DIR" >> "$LOG_FILE" 2>&1; then
        notify_err "初始化 Python 环境失败，请检查网络连接。详情日志：$LOG_FILE"
        exit 1
    fi
    if ! "$uv_cmd" pip install --python "$VENV_DIR/bin/python" "PyQt6>=6.7.0" >> "$LOG_FILE" 2>&1; then
        notify_err "安装界面组件失败，请检查网络连接。详情日志：$LOG_FILE"
        exit 1
    fi
}

ensure_runtime

if ! "$VENV_DIR/bin/python" -c 'from PyQt6.QtGui import QImageReader; import sys; sys.exit(b"webp" not in map(bytes, QImageReader.supportedImageFormats()))' >> "$LOG_FILE" 2>&1; then
    notify_err "当前 Qt 环境无法读取 WebP 动画，请检查 qwebp 插件。详情日志：$LOG_FILE"
    exit 1
fi

export PYTHONPATH="$RES_DIR"
exec "$VENV_DIR/bin/python" -m app.main \\
    --manifest "$RES_DIR/assets/manifest.json" \\
    --data-dir "$DATA_DIR" >> "$LOG_FILE" 2>&1
"""
    (macos_dir / "XiaoMi").write_text(launcher_sh, encoding="utf-8", newline="\n")

    # 4. Single-click launcher that clears macOS Gatekeeper quarantine & launches 小咪.app
    command_sh = """#!/bin/bash
cd "$(dirname "$0")"
xattr -cr "小咪.app" 2>/dev/null || true
chmod +x "小咪.app/Contents/MacOS/XiaoMi"
echo "[小咪] 正在启动（首次运行需约 15 秒自动初始化，之后秒开）..."
open "小咪.app"
"""
    (out_dir / "首次点我启动小咪.command").write_text(
        command_sh, encoding="utf-8", newline="\n"
    )

    exec_rels = {
        f"{APP_EXE_NAME}.app/Contents/MacOS/XiaoMi",
        "首次点我启动小咪.command",
    }
    zip_path = DIST_DIR / f"{MAC_BUNDLE_NAME}.zip"
    if zip_path.exists():
        zip_path.unlink()
    _zip_directory(out_dir, zip_path, root_folder_name=MAC_BUNDLE_NAME, exec_rel_paths=exec_rels)
    print(f"[package] macOS bundle ready -> {zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB)", flush=True)
    return out_dir, zip_path


def _zip_directory(
    src_dir: Path,
    zip_path: Path,
    *,
    root_folder_name: str,
    exec_rel_paths: set[str],
) -> None:
    """Create a zip archive preserving POSIX executable bits for macOS scripts."""
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(src_dir.rglob("*")):
            if file_path.is_dir():
                continue
            rel = file_path.relative_to(src_dir).as_posix()
            arcname = f"{root_folder_name}/{rel}"
            info = zipfile.ZipInfo(arcname)
            info.compress_type = zipfile.ZIP_DEFLATED
            # Stamp clean Unix permissions so macOS preserves +x on launchers
            if rel in exec_rel_paths:
                info.external_attr = (stat.S_IFREG | 0o755) << 16
            else:
                info.external_attr = (stat.S_IFREG | 0o644) << 16
            zf.writestr(info, file_path.read_bytes())


def main() -> int:
    ico_path, icns_path = prepare_icons()
    if "--mac-only" not in sys.argv:
        build_windows_bundle(ico_path)
    if "--win-only" not in sys.argv:
        build_macos_bundle(icns_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
