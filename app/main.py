"""Application entry point, single-instance guard, and global exception logging."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, pyqtSignal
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
from app.models import ManifestError, ManifestLoader, PetState
from app.pet_window import PetWindow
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
        description="「小咪」轻量专属桌面宠物（Windows / macOS）",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="指定素材清单路径（默认：assets/manifest.json）",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="指定运行期数据目录（默认：data/）",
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
    """Launch the XiaoMi desktop pet application."""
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
        app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    guard = SingleInstanceGuard(SINGLE_INSTANCE_KEY)
    if not guard.acquire():
        logger.info("Existing XiaoMi instance detected; sent recall signal and exiting.")
        return 0

    try:
        manifest = ManifestLoader.load(paths.manifest_path)
    except ManifestError as exc:
        logger.error("Failed to load manifest: %s", exc)
        print(str(exc), file=sys.stderr)
        if not _is_headless_platform():
            QMessageBox.warning(None, f"{APP_NAME} - 素材未就绪", str(exc))
        guard.close()
        return 1

    config = UserConfig.load(paths.config_path)
    if not paths.config_path.is_file():
        config.scale = manifest.default_scale
    pet_state = PetState.load(paths.state_path)

    window = PetWindow(
        manifest=manifest,
        config=config,
        pet_state=pet_state,
        config_path=paths.config_path,
        state_path=paths.state_path,
    )
    controller = TrayAndMenuController(window)

    guard.recall_requested.connect(lambda: window.recall_to_corner(announce=True))

    def _on_about_to_quit() -> None:
        window.save_all()
        controller.cleanup()
        guard.close()

    app.aboutToQuit.connect(_on_about_to_quit)
    window.show()
    logger.info("XiaoMi started with manifest=%s", paths.manifest_path)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
