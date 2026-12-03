"""System tray icon, shared Chinese context menu, and lightweight companion timers."""

from __future__ import annotations

import os
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, QPoint, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSlider,
    QSpinBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from app.behaviors import BehaviorScheduler
from app.config import APP_NAME, SCALE_PCT_MAX, SCALE_PCT_MIN
from app.pet_window import PetWindow
from app.updater import (
    RELEASE_PAGE_URL,
    ReleaseInfo,
    UpdateCancelledError,
    UpdateCheckResult,
    can_self_update,
    check_for_update,
    launch_staged_self_update,
    stage_and_prepare_self_update,
)
from app.version import APP_VERSION


def build_pet_icon(icon_path: Path | None) -> QIcon:
    """Load XiaoMi icon from disk or draw a cute circular fallback avatar."""
    if icon_path is not None and icon_path.is_file():
        pixmap = QPixmap(str(icon_path))
        if not pixmap.isNull():
            return QIcon(pixmap)

    size = 64
    canvas = QPixmap(size, size)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # Warm circular badge background
    painter.setPen(QPen(QColor(125, 102, 88), 2.5))
    painter.setBrush(QColor(246, 239, 230))
    painter.drawEllipse(3, 3, size - 6, size - 6)

    # Tabby ears
    left_ear = QPainterPath()
    left_ear.moveTo(15, 28)
    left_ear.lineTo(17, 12)
    left_ear.lineTo(29, 21)
    left_ear.closeSubpath()

    right_ear = QPainterPath()
    right_ear.moveTo(49, 28)
    right_ear.lineTo(47, 12)
    right_ear.lineTo(35, 21)
    right_ear.closeSubpath()

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(118, 98, 84))
    painter.drawPath(left_ear)
    painter.drawPath(right_ear)

    # Round tabby face + white muzzle
    painter.setBrush(QColor(142, 120, 104))
    painter.drawEllipse(13, 18, 38, 34)
    painter.setBrush(QColor(252, 250, 247))
    painter.drawEllipse(19, 32, 26, 18)

    # Tiny white forehead tuft (XiaoMi's signature mark)
    painter.drawEllipse(30, 22, 4, 5)

    # Big yellow-green eyes
    painter.setBrush(QColor(172, 196, 110))
    painter.drawEllipse(20, 27, 8, 8)
    painter.drawEllipse(36, 27, 8, 8)
    painter.setBrush(QColor(35, 30, 28))
    painter.drawEllipse(22, 29, 4, 4)
    painter.drawEllipse(38, 29, 4, 4)

    # Little black nose
    painter.drawEllipse(30, 36, 4, 3)

    # Fine white whiskers
    painter.setPen(QPen(QColor(255, 255, 255), 1.4))
    painter.drawLine(14, 38, 24, 39)
    painter.drawLine(14, 43, 24, 42)
    painter.drawLine(40, 39, 50, 38)
    painter.drawLine(40, 42, 50, 43)

    painter.end()
    return QIcon(canvas)


class CompanionTools(QObject):
    """Lightweight QTimer-based Pomodoro and hydration reminder controller."""

    reminder_triggered = pyqtSignal(str, str)
    status_changed = pyqtSignal()

    def __init__(
        self,
        scheduler: BehaviorScheduler,
        work_min: int = 25,
        break_min: int = 5,
        water_interval_min: int = 45,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.scheduler = scheduler
        self.work_min = max(1, int(work_min))
        self.break_min = max(1, int(break_min))
        self.water_interval_min = max(1, int(water_interval_min))

        self._pomodoro_phase: str = "idle"  # "idle" | "work" | "break"
        self._break_duration_ms: int = self.break_min * 60 * 1000
        self._water_enabled: bool = False

        self._pomodoro_timer = QTimer(self)
        self._pomodoro_timer.setSingleShot(True)
        self._pomodoro_timer.timeout.connect(self._on_pomodoro_timeout)

        self._water_timer = QTimer(self)
        self._water_timer.timeout.connect(self._on_water_timeout)

    @property
    def pomodoro_phase(self) -> str:
        return self._pomodoro_phase

    @property
    def pomodoro_active(self) -> bool:
        return self._pomodoro_phase != "idle"

    @property
    def water_enabled(self) -> bool:
        return self._water_enabled

    def start_pomodoro(
        self,
        *,
        work_sec: float | None = None,
        break_sec: float | None = None,
    ) -> None:
        """Start a work -> break Pomodoro cycle."""
        work_ms = max(10, round((work_sec if work_sec is not None else self.work_min * 60) * 1000))
        self._break_duration_ms = max(
            10, round((break_sec if break_sec is not None else self.break_min * 60) * 1000)
        )
        self._pomodoro_phase = "work"
        self._pomodoro_timer.start(work_ms)
        self.status_changed.emit()
        self.reminder_triggered.emit(
            "番茄钟开始",
            self.scheduler.pick_line("pomodoro_start"),
        )

    def cancel_pomodoro(self) -> None:
        """Cancel any active Pomodoro timer."""
        self._pomodoro_timer.stop()
        if self._pomodoro_phase != "idle":
            self._pomodoro_phase = "idle"
            self.status_changed.emit()

    def toggle_pomodoro(self) -> None:
        if self.pomodoro_active:
            self.cancel_pomodoro()
        else:
            self.start_pomodoro()

    def _on_pomodoro_timeout(self) -> None:
        if self._pomodoro_phase == "work":
            self._pomodoro_phase = "break"
            self._pomodoro_timer.start(self._break_duration_ms)
            self.status_changed.emit()
            self.reminder_triggered.emit(
                "专注结束",
                self.scheduler.pick_line("pomodoro_work_done"),
            )
        elif self._pomodoro_phase == "break":
            self._pomodoro_phase = "idle"
            self.status_changed.emit()
            self.reminder_triggered.emit(
                "休息结束",
                self.scheduler.pick_line("pomodoro_break_done"),
            )

    def set_water_reminder(
        self,
        enabled: bool,
        *,
        interval_sec: float | None = None,
    ) -> None:
        """Enable or disable periodic hydration reminder bubbles."""
        self._water_enabled = bool(enabled)
        if self._water_enabled:
            interval_ms = max(
                10,
                round(
                    (
                        interval_sec
                        if interval_sec is not None
                        else self.water_interval_min * 60
                    )
                    * 1000
                ),
            )
            self._water_timer.start(interval_ms)
        else:
            self._water_timer.stop()
        self.status_changed.emit()

    def _on_water_timeout(self) -> None:
        if not self._water_enabled:
            return
        self.reminder_triggered.emit(
            "喝水提醒",
            self.scheduler.pick_line("water_reminder"),
        )

    def stop_all(self) -> None:
        self._pomodoro_timer.stop()
        self._water_timer.stop()


def _is_headless_qt() -> bool:
    env = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    return env in ("offscreen", "minimal", "minimalegl")


class SizeAdjustPanel(QWidget):
    """Compact inline/dialog control for 0%..200% (step 1%) pet size adjustment."""

    scale_pct_changed = pyqtSignal(int)

    def __init__(
        self,
        pet_name: str,
        initial_pct: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._pet_name = pet_name
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        self.title_label = QLabel()
        self.title_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(self.title_label)

        row = QHBoxLayout()
        row.setSpacing(8)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(SCALE_PCT_MIN, SCALE_PCT_MAX)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(10)
        self.slider.setFixedWidth(150)
        self.slider.valueChanged.connect(self._on_slider_changed)
        row.addWidget(self.slider)

        self.spin = QSpinBox()
        self.spin.setRange(SCALE_PCT_MIN, SCALE_PCT_MAX)
        self.spin.setSingleStep(1)
        self.spin.setSuffix("%")
        self.spin.setFixedWidth(74)
        self.spin.valueChanged.connect(self._on_spin_changed)
        row.addWidget(self.spin)

        layout.addLayout(row)
        self.set_pet_info(pet_name, initial_pct)

    def _update_title(self, pct: int) -> None:
        self.title_label.setText(f"{self._pet_name} · 体型调整（{pct}%）")

    def set_pet_info(self, pet_name: str, pct: int) -> None:
        self._pet_name = pet_name
        self.set_pct(pct)

    def set_pct(self, pct: int) -> None:
        clamped = max(SCALE_PCT_MIN, min(SCALE_PCT_MAX, int(pct)))
        self.slider.blockSignals(True)
        self.slider.setValue(clamped)
        self.slider.blockSignals(False)
        self.spin.blockSignals(True)
        self.spin.setValue(clamped)
        self.spin.blockSignals(False)
        self._update_title(clamped)

    def _on_slider_changed(self, value: int) -> None:
        val = int(value)
        self.spin.blockSignals(True)
        self.spin.setValue(val)
        self.spin.blockSignals(False)
        self._update_title(val)
        self.scale_pct_changed.emit(val)

    def _on_spin_changed(self, value: int) -> None:
        val = int(value)
        self.slider.blockSignals(True)
        self.slider.setValue(val)
        self.slider.blockSignals(False)
        self._update_title(val)
        self.scale_pct_changed.emit(val)


class SizeAdjustDialog(QDialog):
    """Non-modal compact dialog for adjusting a specific cat's size (0%..200%)."""

    scale_pct_changed = pyqtSignal(str, int)

    def __init__(
        self,
        pet_id: str,
        pet_name: str,
        initial_pct: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.pet_id = pet_id
        self.setWindowTitle(f"体型调整 · {pet_name}")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        self.panel = SizeAdjustPanel(pet_name, initial_pct, self)
        self.panel.scale_pct_changed.connect(
            lambda pct: self.scale_pct_changed.emit(self.pet_id, pct)
        )
        layout.addWidget(self.panel)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.hide)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    def sync_pet(self, pet_id: str, pet_name: str, pct: int) -> None:
        self.pet_id = pet_id
        self.setWindowTitle(f"体型调整 · {pet_name}")
        self.panel.set_pet_info(pet_name, pct)


class TrayAndMenuController(QObject):
    """Manages system tray icon, multi-cat show/hide menus, and per-cat context menus."""

    quit_requested = pyqtSignal()
    _update_result_ready = pyqtSignal(object, bool)
    _update_download_progress = pyqtSignal(object, object)
    _update_download_ready = pyqtSignal(object, object, object, object)
    _update_download_failed = pyqtSignal(object, str, bool)

    def __init__(
        self,
        pet_window: PetWindow,
        tools: CompanionTools | None = None,
        parent: QObject | None = None,
        *,
        pet_manager: Any | None = None,
        open_manager_callback: Any | None = None,
        open_pipeline_callback: Any | None = None,
        update_checker: Any | None = None,
    ) -> None:
        super().__init__(parent)
        self.pet_window = pet_window
        self.pet_manager = pet_manager
        self._active_window: PetWindow = pet_window
        self._open_manager_callback = open_manager_callback
        self._open_pipeline_callback = open_pipeline_callback
        self._update_checker = update_checker if update_checker is not None else check_for_update
        self.last_notice_message: str | None = None
        self.last_update_result: UpdateCheckResult | None = None
        self._size_dialog: SizeAdjustDialog | None = None
        self._closed: bool = False
        self._update_check_in_progress: bool = False
        self._update_download_in_progress: bool = False
        self._update_cancel_event: threading.Event | None = None
        self._update_progress_dialog: QProgressDialog | None = None
        self._startup_update_timer: QTimer | None = None

        self.tools = (
            tools
            if tools is not None
            else CompanionTools(
                scheduler=pet_window.scheduler,
                work_min=pet_window.config.pomodoro_work_min,
                break_min=pet_window.config.pomodoro_break_min,
                water_interval_min=pet_window.config.water_interval_min,
                parent=self,
            )
        )
        self.icon = build_pet_icon(pet_window.manifest.icon)
        self.pet_window.setWindowIcon(self.icon)
        if self.pet_manager is not None:
            for win in self.pet_manager.windows.values():
                win.setWindowIcon(build_pet_icon(win.manifest.icon))

        self.menu = QMenu()
        self._pose_actions: dict[str, QAction] = {}
        self._size_adjust_menu: QMenu
        self._size_panel: SizeAdjustPanel
        self._per_pet_size_menu: QMenu | None = None
        self._per_pet_size_actions: dict[str, QAction] = {}
        self._play_menu: QMenu
        self._mouse_chase_action: QAction
        self._duo_easter_action: QAction | None = None
        self._edge_hide_action: QAction
        self._corner_hide_action: QAction
        self._low_disturbance_action: QAction
        self._always_on_top_action: QAction
        self._pomodoro_action: QAction
        self._water_action: QAction
        self._hide_active_action: QAction | None = None
        self._recall_action: QAction
        self._check_update_action: QAction
        self._auto_update_action: QAction
        self._pets_toggle_menu: QMenu | None = None
        self._active_header_action: QAction | None = None
        self._build_menu()
        self._update_result_ready.connect(self._on_update_result_ready)
        self._update_download_progress.connect(self._on_update_download_progress)
        self._update_download_ready.connect(self._on_update_download_ready)
        self._update_download_failed.connect(self._on_update_download_failed)

        self.tray_icon: QSystemTrayIcon | None = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon = QSystemTrayIcon(self.icon, self)
            self.tray_icon.setContextMenu(self.menu)
            self.tray_icon.activated.connect(self._on_tray_activated)
            self.tray_icon.show()

        if self.pet_manager is not None:
            self.pet_manager.pet_context_menu_requested.connect(self._on_pet_context_menu)
            self.pet_manager.pet_stats_changed.connect(lambda _pid: self.update_tooltip())
            self.pet_manager.pets_changed.connect(self._on_pets_changed)
            self.pet_manager.pet_visibility_changed.connect(lambda _pid, _v: self._on_pets_changed())
            self.pet_manager.pet_scale_changed.connect(self._on_pet_scale_changed)
            self.pet_manager.low_disturbance_changed.connect(self._sync_low_disturbance_action)
        else:
            self.pet_window.context_menu_requested.connect(self.show_context_menu)
            self.pet_window.pet_stats_changed.connect(self.update_tooltip)
            self.pet_window.scale_changed.connect(lambda _pct: self._sync_active_pet_actions())

        self.tools.status_changed.connect(self._sync_tool_actions)
        self.tools.reminder_triggered.connect(self._on_reminder)

        self.update_tooltip()
        self._sync_tool_actions()
        self._sync_multi_pet_menu()
        self._sync_per_pet_size_menu()
        self._sync_low_disturbance_action(bool(self.pet_window.config.low_disturbance_mode))

    def _target_window(self) -> PetWindow:
        if self.pet_manager is not None and self._active_window.pet_id in self.pet_manager.windows:
            return self.pet_manager.windows[self._active_window.pet_id]
        return self.pet_window

    def _build_menu(self) -> None:
        if self.pet_manager is not None:
            self._active_header_action = self.menu.addAction(
                f"当前猫咪：{self.pet_window.manifest.pet_name}"
            )
            self._active_header_action.setEnabled(False)
            self.menu.addSeparator()

        # 1. 喂食
        feed_menu = self.menu.addMenu("喂食")
        feed_fish = feed_menu.addAction("喂小鱼干")
        feed_fish.triggered.connect(lambda: self._target_window().feed("fish"))
        feed_treat = feed_menu.addAction("喂猫条")
        feed_treat.triggered.connect(lambda: self._target_window().feed("treat"))
        feed_cucumber = feed_menu.addAction("喂黄瓜粒")
        feed_cucumber.triggered.connect(lambda: self._target_window().feed("cucumber"))

        # 2. 陪它玩 (Block 03 & v1.3.0 Duo Easter)
        self._play_menu = self.menu.addMenu("陪它玩")
        self._mouse_chase_action = self._play_menu.addAction("追鼠标")
        self._mouse_chase_action.triggered.connect(self._toggle_mouse_chase)
        if self.pet_manager is not None:
            self._duo_easter_action = self._play_menu.addAction("💕 双猫互动彩蛋")
            self._duo_easter_action.triggered.connect(self._trigger_duo_easter)

        # 3. 切换姿势
        pose_menu = self.menu.addMenu("切换姿势")
        poses: tuple[tuple[str, str], ...] = (
            ("发呆", "stand"),
            ("散步", "walk_right"),
            ("睡觉", "sleep"),
            ("守嘴讨吃", "beg"),
            ("舔毛洗脸", "groom"),
            ("打闹扑腾", "play_fight"),
            ("枕小枕头", "easter_pillow"),
            ("大字趴", "easter_sploot"),
            ("翻肚皮", "easter_belly"),
            ("生闷气", "sulk"),
        )
        for label, state_key in poses:
            action = pose_menu.addAction(label)
            action.triggered.connect(
                lambda _checked=False, s=state_key: self._trigger_pose(s)
            )
            self._pose_actions[state_key] = action

        # 4. 猫咪管理与生成流水线
        if (
            self.pet_manager is not None
            or self._open_manager_callback is not None
            or self._open_pipeline_callback is not None
        ):
            self.menu.addSeparator()
            if self.pet_manager is not None:
                self._pets_toggle_menu = self.menu.addMenu("显示/隐藏猫咪")
            if self._open_manager_callback is not None:
                mgr_action = self.menu.addAction("🐱 猫咪管理中心")
                mgr_action.triggered.connect(self._open_manager_callback)
            if self._open_pipeline_callback is not None:
                pipe_action = self.menu.addAction("🛠️ 生成流水线")
                pipe_action.triggered.connect(lambda: self._open_pipeline_callback(None))

        # 5. 陪伴小工具
        tools_menu = self.menu.addMenu("陪伴小工具")
        self._pomodoro_action = tools_menu.addAction(
            f"开始番茄钟 ({self.tools.work_min}/{self.tools.break_min} 分钟)"
        )
        self._pomodoro_action.triggered.connect(self.tools.toggle_pomodoro)

        self._water_action = tools_menu.addAction(
            f"久坐喝水提醒 (每 {self.tools.water_interval_min} 分钟)"
        )
        self._water_action.setCheckable(True)
        self._water_action.setChecked(self.tools.water_enabled)
        self._water_action.toggled.connect(self.tools.set_water_reminder)

        # 6. 低打扰模式 (Block 07)
        self.menu.addSeparator()
        self._low_disturbance_action = self.menu.addAction("低打扰模式")
        self._low_disturbance_action.setCheckable(True)
        self._low_disturbance_action.setChecked(bool(self.pet_window.config.low_disturbance_mode))
        self._low_disturbance_action.toggled.connect(self._set_low_disturbance_mode)

        # 7. 显示与窗口 (Block 05 & Block 06)
        display_menu = self.menu.addMenu("显示与窗口")

        self._size_adjust_menu = display_menu.addMenu("体型调整")
        self._size_panel = SizeAdjustPanel(
            self.pet_window.manifest.pet_name,
            self.pet_window.scale_pct,
        )
        self._size_panel.scale_pct_changed.connect(self._on_inline_scale_pct_changed)
        size_widget_action = QWidgetAction(self._size_adjust_menu)
        size_widget_action.setDefaultWidget(self._size_panel)
        self._size_adjust_menu.addAction(size_widget_action)

        if self.pet_manager is not None:
            self._per_pet_size_menu = display_menu.addMenu("体型调整（按猫）")

        self._edge_hide_action = display_menu.addAction("贴边躲藏")
        self._edge_hide_action.triggered.connect(self._hide_at_edge)

        self._corner_hide_action = display_menu.addAction("到角落休息")
        self._corner_hide_action.triggered.connect(self._hide_at_corner)

        self._always_on_top_action = display_menu.addAction("始终置顶")
        self._always_on_top_action.setCheckable(True)
        self._always_on_top_action.setChecked(self.pet_window.config.always_on_top)
        self._always_on_top_action.toggled.connect(self._set_always_on_top)

        if self.pet_manager is not None:
            self._hide_active_action = display_menu.addAction("隐藏当前猫咪")
            self._hide_active_action.triggered.connect(self._hide_active_pet)

        self._recall_action = display_menu.addAction("把小咪召回桌面")
        self._recall_action.triggered.connect(self._recall_target)

        # 8. 检查更新
        self.menu.addSeparator()
        self._check_update_action = self.menu.addAction("检查更新")
        self._check_update_action.triggered.connect(self.check_for_updates_manual)

        self._auto_update_action = self.menu.addAction("启动时自动检查更新")
        self._auto_update_action.setCheckable(True)
        self._auto_update_action.setChecked(bool(self._config().auto_check_updates))
        self._auto_update_action.toggled.connect(self._set_auto_check_updates)

        self.menu.addSeparator()
        quit_label = (
            "退出全部桌宠"
            if self.pet_manager is not None and len(self.pet_manager.windows) > 1
            else "退出小咪"
        )
        quit_action = self.menu.addAction(quit_label)
        quit_action.triggered.connect(self._request_quit)

    def _on_pets_changed(self) -> None:
        if self.pet_manager is not None:
            for win in self.pet_manager.windows.values():
                win.setWindowIcon(build_pet_icon(win.manifest.icon))
        self._sync_multi_pet_menu()
        self._sync_per_pet_size_menu()
        self.update_tooltip()

    def _on_pet_scale_changed(self, pet_id: str, scale_pct: int) -> None:
        self._sync_per_pet_size_menu()
        target = self._target_window()
        if target.pet_id == pet_id:
            self._size_panel.set_pet_info(target.manifest.pet_name, scale_pct)
        if self._size_dialog is not None and self._size_dialog.pet_id == pet_id:
            self._size_dialog.panel.set_pct(scale_pct)
        self.update_tooltip()

    def _sync_duo_easter_action(self) -> None:
        if self._duo_easter_action is None or self.pet_manager is None:
            return
        visible_count = sum(
            1
            for pid in self.pet_manager.windows
            if self.pet_manager.is_effectively_visible(pid)
        )
        has_two = visible_count >= 2
        self._duo_easter_action.setVisible(has_two)
        self._duo_easter_action.setEnabled(
            has_two and not bool(self.pet_manager.config.low_disturbance_mode)
        )

    def _sync_multi_pet_menu(self) -> None:
        if self.pet_manager is None or self._pets_toggle_menu is None:
            return
        self._pets_toggle_menu.clear()
        for pid, win in self.pet_manager.windows.items():
            act = self._pets_toggle_menu.addAction(win.manifest.pet_name)
            act.setCheckable(True)
            act.setChecked(self.pet_manager.is_pet_visible(pid))
            act.toggled.connect(
                lambda checked, p=pid: self.pet_manager.set_pet_visible(p, checked)
            )
        self._pets_toggle_menu.addSeparator()
        show_all = self._pets_toggle_menu.addAction("全部显示")
        show_all.triggered.connect(self.pet_manager.show_all_pets)
        hide_all = self._pets_toggle_menu.addAction("全部隐藏")
        hide_all.triggered.connect(self.pet_manager.hide_all_pets)
        self._sync_duo_easter_action()

    def _sync_per_pet_size_menu(self) -> None:
        if self.pet_manager is None or self._per_pet_size_menu is None:
            return
        self._per_pet_size_menu.clear()
        self._per_pet_size_actions.clear()
        for pid, win in self.pet_manager.windows.items():
            pct = win.scale_pct
            act = self._per_pet_size_menu.addAction(f"{win.manifest.pet_name}（{pct}%）")
            act.triggered.connect(
                lambda _checked=False, p=pid: self.open_size_adjust_dialog(p)
            )
            self._per_pet_size_actions[pid] = act

    def open_size_adjust_dialog(self, pet_id: str | None = None) -> SizeAdjustDialog:
        """Open (or focus) the compact per-cat size adjustment dialog (0%..200%)."""
        if pet_id is not None and self.pet_manager is not None:
            target = self.pet_manager.get_window(pet_id) or self._target_window()
        else:
            target = self._target_window()

        if self._size_dialog is None:
            self._size_dialog = SizeAdjustDialog(
                target.pet_id,
                target.manifest.pet_name,
                target.scale_pct,
            )
            self._size_dialog.scale_pct_changed.connect(self._set_scale_pct_for_pet)
        else:
            self._size_dialog.sync_pet(
                target.pet_id,
                target.manifest.pet_name,
                target.scale_pct,
            )
        self._size_dialog.show()
        self._size_dialog.raise_()
        return self._size_dialog

    def _sync_low_disturbance_action(self, enabled: bool) -> None:
        self._low_disturbance_action.blockSignals(True)
        self._low_disturbance_action.setChecked(bool(enabled))
        self._low_disturbance_action.blockSignals(False)
        self._sync_duo_easter_action()

    def _sync_active_pet_actions(self) -> None:
        target = self._target_window()
        if self._active_header_action is not None:
            self._active_header_action.setText(f"当前猫咪：{target.manifest.pet_name}")
        if self._hide_active_action is not None:
            self._hide_active_action.setText(f"隐藏 {target.manifest.pet_name}")
        self._recall_action.setText(f"把{target.manifest.pet_name}召回桌面")
        self._mouse_chase_action.setText(
            "结束追鼠标" if target.is_in_mouse_game else "追鼠标"
        )
        self._size_panel.set_pet_info(target.manifest.pet_name, target.scale_pct)
        self._sync_duo_easter_action()

        for state_key, action in self._pose_actions.items():
            if state_key in target.manifest.states and state_key.startswith("easter_"):
                action.setText(target.manifest.states[state_key].label)

    def _trigger_pose(self, state_key: str) -> None:
        target = self._target_window()
        target.user_interacted.emit("pose")
        if not state_key.startswith("edge_peek_"):
            target.exit_hide_for_interaction()
        if state_key in ("easter_pillow", "easter_sploot", "easter_belly"):
            target.trigger_easter_egg(state_key)
        elif state_key == "sulk":
            target.set_state(
                "sulk",
                auto_return_sec=3.0,
                bubble_text=target.scheduler.pick_line("sulk"),
            )
        else:
            target.set_state(state_key)

    def _on_inline_scale_pct_changed(self, pct: int) -> None:
        target = self._target_window()
        self._set_scale_pct_for_pet(target.pet_id, pct)

    def _set_scale_pct_for_pet(self, pet_id: str, pct: int) -> None:
        if self.pet_manager is not None:
            self.pet_manager.set_pet_scale_pct(pet_id, pct)
        else:
            self.pet_window.set_scale_pct(pct, persist=True)

    def _set_low_disturbance_mode(self, enabled: bool) -> None:
        if self.pet_manager is not None:
            self.pet_manager.set_low_disturbance_mode(enabled)
        else:
            self.pet_window.config.low_disturbance_mode = bool(enabled)
            self.pet_window.save_config()
            self.pet_window.set_low_disturbance_mode(enabled)

    def _trigger_duo_easter(self) -> None:
        if self.pet_manager is None:
            return
        target = self._target_window()
        self.pet_manager.trigger_manual_duo_interaction(target.pet_id)

    def _toggle_mouse_chase(self) -> None:
        target = self._target_window()
        if target.is_in_mouse_game:
            if self.pet_manager is not None:
                self.pet_manager.stop_mouse_chase(target.pet_id, "user_stopped")
            else:
                target.stop_mouse_chase("user_stopped")
            self._sync_active_pet_actions()
            return

        if self.pet_manager is not None:
            ok, err = self.pet_manager.start_mouse_chase(target.pet_id)
        else:
            ok, err = target.start_mouse_chase()
        if not ok and err:
            self.last_notice_message = err
            if self.tray_icon is not None and self.tray_icon.isVisible():
                self.tray_icon.showMessage(
                    f"{target.manifest.pet_name} · 追鼠标",
                    err,
                    self.icon,
                    3500,
                )
            elif not _is_headless_qt():
                box = QMessageBox()
                box.setIcon(QMessageBox.Icon.Information)
                box.setWindowTitle("追鼠标小游戏")
                box.setText(err)
                box.setModal(False)
                box.show()
        self._sync_active_pet_actions()

    def _hide_at_edge(self) -> None:
        target = self._target_window()
        if self.pet_manager is not None:
            self.pet_manager.hide_pet_at_edge(target.pet_id)
        else:
            anchor = target._default_nearest_anchor(prefer_corner=False)
            target.hide_at_anchor(anchor, persist=True, low_disturbance=target.low_disturbance_mode)
            target.user_interacted.emit("hide_edge")

    def _hide_at_corner(self) -> None:
        target = self._target_window()
        if self.pet_manager is not None:
            self.pet_manager.hide_pet_at_corner(target.pet_id)
        else:
            anchor = target._default_nearest_anchor(prefer_corner=True)
            target.hide_at_anchor(anchor, persist=True, low_disturbance=target.low_disturbance_mode)
            target.user_interacted.emit("hide_corner")

    def _set_always_on_top(self, enabled: bool) -> None:
        if self.pet_manager is not None:
            self.pet_manager.set_always_on_top(enabled)
        else:
            self.pet_window.set_always_on_top(enabled)

    def _hide_active_pet(self) -> None:
        target = self._target_window()
        if self.pet_manager is not None:
            self.pet_manager.set_pet_visible(target.pet_id, False)
        else:
            target.set_pet_visible(False)

    def _recall_target(self) -> None:
        target = self._target_window()
        if self.pet_manager is not None:
            self.pet_manager.recall_pet(target.pet_id, announce=True)
        else:
            if target.hide_anchor is not None:
                target.recall_from_hide(emit_interaction=True)
            else:
                target.recall_to_corner(announce=True)

    def _sync_tool_actions(self) -> None:
        phase = self.tools.pomodoro_phase
        if phase == "work":
            self._pomodoro_action.setText("取消番茄钟（专注中）")
        elif phase == "break":
            self._pomodoro_action.setText("取消番茄钟（休息中）")
        else:
            self._pomodoro_action.setText(
                f"开始番茄钟 ({self.tools.work_min}/{self.tools.break_min} 分钟)"
            )
        self._water_action.blockSignals(True)
        self._water_action.setChecked(self.tools.water_enabled)
        self._water_action.blockSignals(False)

    def tooltip_text(self) -> str:
        if self.pet_manager is not None and len(self.pet_manager.windows) > 1:
            names = " / ".join(w.manifest.pet_name for w in self.pet_manager.windows.values())
            visible_n = sum(
                1 for pid in self.pet_manager.windows if self.pet_manager.is_effectively_visible(pid)
            )
            total_n = len(self.pet_manager.windows)
            return f"桌面宠物：{names}（显示 {visible_n}/{total_n} 只）"
        name = self.pet_window.manifest.pet_name or APP_NAME
        mood = self.pet_window.pet_state.mood
        hunger = self.pet_window.pet_state.hunger
        return f"{name} - 桌面宠物（心情 {mood} | 饱食 {hunger}）"

    def update_tooltip(self) -> None:
        if self.tray_icon is not None:
            self.tray_icon.setToolTip(self.tooltip_text())

    def _on_pet_context_menu(self, pet_id: str, global_pos: QPoint) -> None:
        if self.pet_manager is not None:
            win = self.pet_manager.get_window(pet_id)
            if win is not None:
                self._active_window = win
        self.show_context_menu(global_pos)

    def _config(self) -> Any:
        if self.pet_manager is not None:
            return self.pet_manager.config
        return self.pet_window.config

    def _save_config(self) -> None:
        if self.pet_manager is not None:
            self.pet_manager.save_config()
        else:
            self.pet_window.save_config()

    def _sync_auto_update_action(self) -> None:
        self._auto_update_action.blockSignals(True)
        self._auto_update_action.setChecked(bool(self._config().auto_check_updates))
        self._auto_update_action.blockSignals(False)

    def _set_auto_check_updates(self, enabled: bool) -> None:
        self._config().auto_check_updates = bool(enabled)
        self._save_config()

    def ignore_update_version(self, version: str) -> None:
        self._config().ignored_update_version = version.strip()
        self._save_config()

    def schedule_startup_update_check(self, delay_ms: int = 4000) -> None:
        """Schedule a one-shot background silent update check shortly after launch."""
        if self._closed or not self._config().auto_check_updates:
            return
        if self._startup_update_timer is None:
            self._startup_update_timer = QTimer(self)
            self._startup_update_timer.setSingleShot(True)
            self._startup_update_timer.timeout.connect(
                lambda: self.check_for_updates(manual=False)
            )
        self._startup_update_timer.start(max(100, int(delay_ms)))

    def check_for_updates_manual(self) -> None:
        self.check_for_updates(manual=True)

    def check_for_updates(self, *, manual: bool = False) -> bool:
        """Run an update check on a daemon thread without blocking the Qt main thread."""
        if self._closed:
            return False
        if self._update_check_in_progress:
            if manual:
                self.last_notice_message = "正在检查更新，请稍候…"
                if self.tray_icon is not None and self.tray_icon.isVisible():
                    self.tray_icon.showMessage(
                        f"{APP_NAME} · 检查更新",
                        self.last_notice_message,
                        self.icon,
                        2500,
                    )
            return False

        self._update_check_in_progress = True
        ignored_version = str(self._config().ignored_update_version or "")
        checker = self._update_checker

        def _worker() -> None:
            try:
                result = checker(
                    current_version=APP_VERSION,
                    ignored_version=ignored_version,
                    respect_ignored=not manual,
                )
            except Exception as exc:  # pragma: no cover - defensive guard
                result = UpdateCheckResult(
                    status="error",
                    current_version=APP_VERSION,
                    error=str(exc) or exc.__class__.__name__,
                )
            if not self._closed:
                try:
                    self._update_result_ready.emit(result, manual)
                except RuntimeError:
                    pass

        thread = threading.Thread(
            target=_worker,
            name="xiaomi-update-check",
            daemon=True,
        )
        thread.start()
        return True

    def _open_external_url(self, url: str) -> bool:
        if QDesktopServices.openUrl(QUrl(url)):
            return True
        try:
            return bool(webbrowser.open(url))
        except Exception:
            return False

    def _show_update_available_dialog(self, release: ReleaseInfo) -> None:
        if _is_headless_qt():
            return
        self_update_supported = can_self_update(release)
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowIcon(self.icon)
        box.setWindowTitle(f"{APP_NAME} · 发现新版本")
        box.setText(
            f"发现新版本：{release.name}\n"
            f"当前版本：v{APP_VERSION}  →  最新版本：v{release.version}"
        )
        box.setInformativeText(release.notes)
        btn_auto_update = None
        if self_update_supported:
            btn_auto_update = box.addButton("立即更新并重启", QMessageBox.ButtonRole.AcceptRole)
            btn_download = box.addButton("浏览器下载", QMessageBox.ButtonRole.ActionRole)
        else:
            btn_download = box.addButton("立即下载", QMessageBox.ButtonRole.AcceptRole)
        btn_ignore = box.addButton("忽略此版本", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("稍后再说", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_auto_update if btn_auto_update is not None else btn_download)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        box.exec()

        clicked = box.clickedButton()
        if btn_auto_update is not None and clicked == btn_auto_update:
            self._start_in_app_update(release)
        elif clicked == btn_download:
            self._open_external_url(release.download_url)
        elif clicked == btn_ignore:
            self.ignore_update_version(release.version)

    def _start_in_app_update(self, release: ReleaseInfo) -> None:
        if self._update_download_in_progress or self._closed:
            return
        self._update_download_in_progress = True
        cancel_event = threading.Event()
        self._update_cancel_event = cancel_event

        if not _is_headless_qt():
            dlg = QProgressDialog(
                f"正在下载 {APP_NAME} v{release.version} 安装包…",
                "取消",
                0,
                100,
            )
            dlg.setWindowTitle(f"{APP_NAME} · 正在更新")
            dlg.setWindowIcon(self.icon)
            dlg.setWindowModality(Qt.WindowModality.NonModal)
            dlg.setAutoClose(False)
            dlg.setAutoReset(False)
            dlg.setMinimumDuration(0)
            dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            dlg.setValue(0)
            dlg.canceled.connect(cancel_event.set)
            dlg.show()
            self._update_progress_dialog = dlg

        def _worker() -> None:
            def _progress(downloaded: int, total: int) -> None:
                if not self._closed:
                    try:
                        self._update_download_progress.emit(downloaded, total)
                    except RuntimeError:
                        pass

            try:
                staging_dir, payload_path, target = stage_and_prepare_self_update(
                    release,
                    progress_cb=_progress,
                    cancel_event=cancel_event,
                )
            except UpdateCancelledError:
                if not self._closed:
                    try:
                        self._update_download_failed.emit(release, "已取消更新下载。", True)
                    except RuntimeError:
                        pass
                return
            except Exception as exc:
                if not self._closed:
                    try:
                        self._update_download_failed.emit(
                            release,
                            str(exc) or exc.__class__.__name__,
                            False,
                        )
                    except RuntimeError:
                        pass
                return

            if not self._closed:
                try:
                    self._update_download_ready.emit(release, staging_dir, payload_path, target)
                except RuntimeError:
                    pass

        threading.Thread(
            target=_worker,
            name="xiaomi-update-download",
            daemon=True,
        ).start()

    def _close_update_progress_dialog(self) -> None:
        dlg = self._update_progress_dialog
        self._update_progress_dialog = None
        if dlg is not None:
            try:
                dlg.close()
                dlg.deleteLater()
            except RuntimeError:
                pass

    def _on_update_download_progress(self, downloaded: Any, total: Any) -> None:
        dlg = self._update_progress_dialog
        if dlg is None or self._closed:
            return
        dl = max(0, int(downloaded))
        tot = max(0, int(total))
        dl_mb = dl / (1024 * 1024)
        if tot > 0:
            pct = min(99, max(0, int(dl * 100 / tot)))
            tot_mb = tot / (1024 * 1024)
            dlg.setMaximum(100)
            dlg.setValue(pct)
            dlg.setLabelText(f"正在下载更新：{dl_mb:.1f} MB / {tot_mb:.1f} MB ({pct}%)")
        else:
            dlg.setMaximum(0)
            dlg.setLabelText(f"正在下载更新：{dl_mb:.1f} MB…")

    def _on_update_download_ready(
        self,
        release: ReleaseInfo,
        staging_dir: Path,
        payload_path: Path,
        target: Any,
    ) -> None:
        self._update_download_in_progress = False
        self._update_cancel_event = None
        if self._closed:
            return
        if self._update_progress_dialog is not None:
            self._update_progress_dialog.setMaximum(100)
            self._update_progress_dialog.setValue(100)
            self._update_progress_dialog.setLabelText("校验通过，正在应用更新并重启…")
        try:
            launch_staged_self_update(staging_dir, payload_path, target)
        except Exception as exc:
            self._close_update_progress_dialog()
            self._on_update_download_failed(release, f"启动更新程序失败：{exc}", False)
            return
        self._close_update_progress_dialog()
        self.last_notice_message = f"正在重启升级至 v{release.version}"
        self._request_quit()

    def _on_update_download_failed(self, release: ReleaseInfo, reason: str, cancelled: bool) -> None:
        self._update_download_in_progress = False
        self._update_cancel_event = None
        self._close_update_progress_dialog()
        if self._closed or cancelled:
            return
        self.last_notice_message = f"自动更新失败：{reason}"
        if _is_headless_qt():
            return
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowIcon(self.icon)
        box.setWindowTitle(f"{APP_NAME} · 更新失败")
        box.setText(f"自动更新至 v{release.version} 未能完成：\n{reason}")
        btn_browser = box.addButton("改为浏览器下载", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        box.exec()
        if box.clickedButton() == btn_browser:
            self._open_external_url(release.download_url)

    def _on_update_result_ready(self, result: UpdateCheckResult, manual: bool) -> None:
        self._update_check_in_progress = False
        self.last_update_result = result
        if self._closed:
            return

        if result.status == "available" and result.release is not None:
            self.last_notice_message = f"发现新版本 v{result.release.version}"
            self._show_update_available_dialog(result.release)
            return

        if result.status in ("up_to_date", "ignored"):
            if manual:
                msg = f"当前已是最新版本（v{result.current_version}），无需更新。"
                self.last_notice_message = msg
                if not _is_headless_qt():
                    box = QMessageBox()
                    box.setIcon(QMessageBox.Icon.Information)
                    box.setWindowIcon(self.icon)
                    box.setWindowTitle(f"{APP_NAME} · 检查更新")
                    box.setText(msg)
                    box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
                    box.exec()
            return

        if manual:
            detail = result.error or "请检查网络连接后重试。"
            msg = f"检查更新失败（当前版本 v{result.current_version}）。\n{detail}"
            self.last_notice_message = msg
            if not _is_headless_qt():
                box = QMessageBox()
                box.setIcon(QMessageBox.Icon.Warning)
                box.setWindowIcon(self.icon)
                box.setWindowTitle(f"{APP_NAME} · 检查更新失败")
                box.setText(msg)
                btn_page = box.addButton("打开发布页", QMessageBox.ButtonRole.ActionRole)
                box.addButton("关闭", QMessageBox.ButtonRole.AcceptRole)
                box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
                box.exec()
                if box.clickedButton() == btn_page:
                    self._open_external_url(RELEASE_PAGE_URL)

    def show_context_menu(self, global_pos: QPoint) -> None:
        self._sync_tool_actions()
        self._sync_multi_pet_menu()
        self._sync_per_pet_size_menu()
        self._sync_active_pet_actions()
        self._sync_low_disturbance_action(bool(self._target_window().config.low_disturbance_mode))
        self._sync_auto_update_action()
        target = self._target_window()
        if sys.platform == "darwin":
            target.raise_()
            target.activateWindow()
        self.menu.popup(global_pos)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if sys.platform == "darwin":
            return
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            if self._open_manager_callback is not None:
                self._open_manager_callback()
                return
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.pet_manager is not None:
                visible_ids = [
                    pid
                    for pid in self.pet_manager.windows
                    if self.pet_manager.is_effectively_visible(pid)
                ]
                if visible_ids:
                    for pid in visible_ids:
                        win = self.pet_manager.get_window(pid)
                        if win is not None:
                            win.show()
                            win.raise_()
                elif self._open_manager_callback is not None:
                    self._open_manager_callback()
            else:
                if self.pet_window.scale_pct > 0:
                    self.pet_window.show()
                    self.pet_window.raise_()

    def _on_reminder(self, title: str, message: str) -> None:
        target = self._target_window()
        target.show_bubble(message, duration_ms=5000)
        if self.tray_icon is not None and self.tray_icon.isVisible():
            self.tray_icon.showMessage(
                f"{target.manifest.pet_name} · {title}",
                message,
                self.icon,
                3500,
            )

    def _request_quit(self) -> None:
        self.cleanup()
        self.quit_requested.emit()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def cleanup(self) -> None:
        self._closed = True
        if self._update_cancel_event is not None:
            self._update_cancel_event.set()
            self._update_cancel_event = None
        self._close_update_progress_dialog()
        if self._startup_update_timer is not None:
            self._startup_update_timer.stop()
        self.tools.stop_all()
        if self._size_dialog is not None:
            self._size_dialog.close()
            self._size_dialog = None
        if self.tray_icon is not None:
            self.tray_icon.hide()
