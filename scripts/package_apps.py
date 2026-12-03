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


def copy_runtime_assets(dest_assets: Path) -> None:
    """Copy manifest.json and runtime sprites for legacy + multi-cat pets (excluding debug/raw files)."""
    if dest_assets.exists():
        shutil.rmtree(dest_assets)
    dest_assets.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ASSETS_DIR / "manifest.json", dest_assets / "manifest.json")

    src_sprites = ASSETS_DIR / "sprites"
    dst_sprites = dest_assets / "sprites"
    shutil.copytree(
        src_sprites,
        dst_sprites,
        ignore=shutil.ignore_patterns("contact_sheet.png"),
    )

    pets_src = ASSETS_DIR / "pets"
    if pets_src.is_dir():
        for pet_dir in sorted(pets_src.iterdir()):
            if not pet_dir.is_dir():
                continue
            manifest_file = pet_dir / "manifest.json"
            pet_sprites = pet_dir / "sprites"
            if not manifest_file.is_file() or not pet_sprites.is_dir():
                continue
            dst_pet = dest_assets / "pets" / pet_dir.name
            dst_pet.mkdir(parents=True, exist_ok=True)
            shutil.copy2(manifest_file, dst_pet / "manifest.json")
            meta_file = pet_dir / "pet_meta.json"
            if meta_file.is_file():
                shutil.copy2(meta_file, dst_pet / "pet_meta.json")
            shutil.copytree(
                pet_sprites,
                dst_pet / "sprites",
                ignore=shutil.ignore_patterns("contact_sheet.png"),
            )

    duo_src = ASSETS_DIR / "duo"
    if (duo_src / "manifest.json").is_file():
        shutil.copytree(
            duo_src,
            dest_assets / "duo",
            ignore=shutil.ignore_patterns("contact_sheet.png"),
        )

    sfx_src = ASSETS_DIR / "sfx"
    if sfx_src.is_dir():
        shutil.copytree(sfx_src, dest_assets / "sfx")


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

    readme = (
        "「小咪」多猫桌面宠物 v1.3.0 — Windows 独立版使用说明\n"
        "==================================================\n\n"
        "1. 启动方式（无需安装 Python 或任何环境）：\n"
        "   • 解压整个压缩包后，直接双击「小咪.exe」即可同时召唤小咪与小灰。\n"
        "   • 请不要把「小咪.exe」单独拖离本文件夹（需与旁边的 _internal 文件夹放在一起）；\n"
        "     如需放桌面，请右键「小咪.exe」→「发送到」→「桌面快捷方式」。\n\n"
        "2. 如果 Windows Defender 弹出“Windows 已保护你的电脑”：\n"
        "   • 这是未签名个人软件的常规提示，点击「更多信息」→「仍要运行」即可。\n\n"
        "3. 基本玩法与 v1.3.0 新功能：\n"
        "   • 方案一（全比例接触互动）：任意 1%–200% 独立体型组合下支持接触锚点对齐、面对面镜像翻转与前后层级轻度交叠（舔毛、打闹、挨着窝睡、并排干饭）\n"
        "   • 方案二（合体双猫互动彩蛋）：当双猫体型比例接近（0.85–1.15）时可触发合体彩蛋层，点击/改体型/开低打扰瞬切回独立双猫；右键「陪它玩」→「💕 双猫互动彩蛋」可手动召唤\n"
        "   • 平滑躲藏动画、追鼠标小游戏、每猫 0%–200%（步长 1%）体型调整与一键低打扰模式\n"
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
    <string>1.3.0</string>
    <key>CFBundleShortVersionString</key>
    <string>1.3.0</string>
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
