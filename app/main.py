"""Application entry point, single-instance guard, and global exception logging."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from PyQt6.QtCore import QT_VERSION, QObject, Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QMessageBox

from app.config import (
    APP_NAME,
    SINGLE_INSTANCE_KEY,
    UserConfig,
    resolve_paths,
    setup_logging,
)
from app.models import ManifestError
from app.pet_manager import PetManager
from app.tray_and_tools import TrayAndMenuController


class SingleInstanceGuard(QObject):
    """Prevents multiple XiaoMi instances and forwards recall requests to the primary one."""

    recall_requested = pyqtSignal()

    def __init__(
        self,
        server_name: str = SINGLE_INSTANCE_KEY,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.server_name = server_name
        self._server: QLocalServer | None = None

    def acquire(self) -> bool:
        """Return True if this process owns the instance; False if another was signaled."""
        probe = QLocalSocket(self)
        probe.connectToServer(self.server_name)
        if probe.waitForConnected(250):
            probe.write(b"RECALL\n")
            probe.flush()
            probe.waitForBytesWritten(250)
            probe.disconnectFromServer()
            return False

        QLocalServer.removeServer(self.server_name)
        server = QLocalServer(self)
        server.newConnection.connect(self._on_new_connection)
        if server.listen(self.server_name):
            self._server = server
        return True

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            client = self._server.nextPendingConnection()
            if client is None:
                continue
            client.waitForReadyRead(200)
            payload = bytes(client.readAll()).decode("utf-8", errors="ignore").strip()
            client.disconnectFromServer()
            client.deleteLater()
            if not payload or payload.upper() == "RECALL":
                self.recall_requested.emit()

    def close(self) -> None:
        if self._server is not None:
            self._server.close()
            QLocalServer.removeServer(self.server_name)
            self._server = None


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xiaomi-pet",
        description="「小咪」多猫写实轻量桌面宠物（Windows / macOS）",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="指定单只猫咪素材清单路径（默认自动发现 assets/ 与 assets/pets/ 全部猫咪）",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="指定运行期数据目录（默认：data/）",
    )
    parser.add_argument(
        "--manager",
        action="store_true",
        help="启动时直接打开「猫咪管理中心」页面",
    )
    parser.add_argument(
        "--pipeline",
        action="store_true",
        help="启动时直接打开「生成流水线」页面",
    )
    return parser


def _install_exception_hook(logger: logging.Logger) -> None:
    def _hook(exc_type, exc_value, exc_tb) -> None:
        logger.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


def _is_headless_platform() -> bool:
    platform = os.environ.get("QT_QPA_PLATFORM", "").lower()
    return platform in ("offscreen", "minimal", "minimalegl")


def main(argv: list[str] | None = None) -> int:
    """Launch the desktop pet application with multi-cat support and management center."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    paths = resolve_paths(manifest_path=args.manifest, data_dir=args.data_dir)
    logger = setup_logging(paths.log_path)
    _install_exception_hook(logger)

    app = QApplication.instance()
    if app is None:
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        qt_args = sys.argv
        if (
            sys.platform == "win32" and QT_VERSION >= 0x060800
            and not os.environ.get("QT_QPA_PLATFORM") and "-platform" not in qt_args
        ):
            # The native GDI font database avoids retaining the larger DirectWrite
            # catalog after the Chinese management UI has first been displayed.
            qt_args = [*qt_args, "-platform", "windows:fontengine=gdi"]
        app = QApplication(qt_args)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    guard = SingleInstanceGuard(SINGLE_INSTANCE_KEY)
    if not guard.acquire():
        logger.info("Existing XiaoMi instance detected; sent recall signal and exiting.")
        return 0

    config = UserConfig.load(paths.config_path)
    pet_manager = PetManager(
        paths=paths,
        config=config,
        primary_manifest_only=(args.manifest is not None),
    )

    try:
        loaded_ids = pet_manager.load_all()
    except ManifestError as exc:
        logger.error("Failed to load manifest: %s", exc)
        print(str(exc), file=sys.stderr)
        if not _is_headless_platform():
            QMessageBox.warning(None, f"{APP_NAME} - 素材未就绪", str(exc))
        guard.close()
        return 1

    primary_window = pet_manager.primary_window()
    assert primary_window is not None
    if not paths.config_path.is_file():
        config.scale = primary_window.manifest.default_scale

    center_window = None

    def get_center():
        nonlocal center_window
        if center_window is None:
            from app.manager_window import PetCenterWindow

            center_window = PetCenterWindow(pet_manager=pet_manager, app_icon=primary_window.windowIcon())
            # The center normally ignores close events to keep the pets alive.
            controller.quit_requested.connect(center_window.hide)
        return center_window

    controller = TrayAndMenuController(
        primary_window,
        pet_manager=pet_manager,
        open_manager_callback=lambda: get_center().open_management_tab(),
        open_pipeline_callback=lambda pet_id=None: get_center().open_pipeline_tab(pet_id),
    )

    guard.recall_requested.connect(lambda: pet_manager.recall_all_pets(announce=True))

    def _on_about_to_quit() -> None:
        pet_manager.save_all()
        if center_window is not None:
            center_window.hide()
        controller.cleanup()
        pet_manager.cleanup()
        guard.close()

    app.aboutToQuit.connect(_on_about_to_quit)
    pet_manager.show_initial_pets()
    if args.pipeline:
        get_center().open_pipeline_tab()
    elif args.manager:
        get_center().open_management_tab()

    logger.info("Desktop pets started: %s", ", ".join(loaded_ids))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
