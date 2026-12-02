"""System tray icon, shared Chinese context menu, and lightweight companion timers."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from app.behaviors import BehaviorScheduler
from app.config import APP_NAME, SUPPORTED_SCALES
from app.pet_window import PetWindow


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


class TrayAndMenuController(QObject):
    """Manages system tray icon, multi-cat show/hide menus, and per-cat context menus."""

    quit_requested = pyqtSignal()

    def __init__(
        self,
        pet_window: PetWindow,
        tools: CompanionTools | None = None,
        parent: QObject | None = None,
        *,
        pet_manager: Any | None = None,
        open_manager_callback: Any | None = None,
        open_pipeline_callback: Any | None = None,
    ) -> None:
        super().__init__(parent)
        self.pet_window = pet_window
        self.pet_manager = pet_manager
        self._active_window: PetWindow = pet_window
        self._open_manager_callback = open_manager_callback
        self._open_pipeline_callback = open_pipeline_callback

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
        self._scale_actions: dict[float, QAction] = {}
        self._pose_actions: dict[str, QAction] = {}
        self._always_on_top_action: QAction
        self._edge_hide_action: QAction
        self._micro_look_action: QAction
        self._social_interactions_action: QAction
        self._pomodoro_action: QAction
        self._water_action: QAction
        self._hide_active_action: QAction | None = None
        self._recall_action: QAction
        self._pets_toggle_menu: QMenu | None = None
        self._active_header_action: QAction | None = None
        self._build_menu()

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
            self.pet_manager.pet_state_changed.connect(
                lambda _pid, _st: self._sync_active_pet_actions()
            )
        else:
            self.pet_window.context_menu_requested.connect(self.show_context_menu)
            self.pet_window.pet_stats_changed.connect(self.update_tooltip)
            self.pet_window.state_changed.connect(lambda _st: self._sync_active_pet_actions())

        self.tools.status_changed.connect(self._sync_tool_actions)
        self.tools.reminder_triggered.connect(self._on_reminder)

        self.update_tooltip()
        self._sync_tool_actions()
        self._sync_multi_pet_menu()

    def _target_window(self) -> PetWindow:
        if self.pet_manager is not None and self._active_window.pet_id in self.pet_manager.windows:
            return self.pet_manager.windows[self._active_window.pet_id]
        return self.pet_window

    def _build_menu(self) -> None:
        if self.pet_manager is not None:
            self._active_header_action = self.menu.addAction(f"当前猫咪：{self.pet_window.manifest.pet_name}")
            self._active_header_action.setEnabled(False)
            self.menu.addSeparator()

        # 1. 喂食
        feed_menu = self.menu.addMenu("喂食")
        feed_fish = feed_menu.addAction("喂小鱼干")
        feed_fish.triggered.connect(lambda: self._target_window().feed("fish"))
        feed_treat = feed_menu.addAction("喂猫条")
        feed_treat.triggered.connect(lambda: self._target_window().feed("treat"))

        # 2. 切换姿势
        pose_menu = self.menu.addMenu("切换姿势")
        poses: tuple[tuple[str, str], ...] = (
            ("发呆", "stand"),
            ("散步", "walk_right"),
            ("睡觉", "sleep"),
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

        # 3. 猫咪管理与生成流水线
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

        # 4. 陪伴小工具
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

        # 5. 显示与窗口
        display_menu = self.menu.addMenu("显示与窗口")
        scale_menu = display_menu.addMenu("缩放比例")
        scale_group = QActionGroup(self)
        scale_group.setExclusive(True)
        for factor in SUPPORTED_SCALES:
            label = f"{factor:g}x"
            action = scale_menu.addAction(label)
            action.setCheckable(True)
            if abs(self.pet_window.scale - factor) < 0.02:
                action.setChecked(True)
            action.triggered.connect(
                lambda _checked=False, f=factor: self._set_scale(f)
            )
            scale_group.addAction(action)
            self._scale_actions[factor] = action

        self._always_on_top_action = display_menu.addAction("始终置顶")
        self._always_on_top_action.setCheckable(True)
        self._always_on_top_action.setChecked(self.pet_window.config.always_on_top)
        self._always_on_top_action.toggled.connect(self._set_always_on_top)

        self._edge_hide_action = display_menu.addAction("贴边躲藏（工作免打扰）")
        self._edge_hide_action.setCheckable(True)
        self._edge_hide_action.setChecked(self.pet_window.is_edge_hidden)
        self._edge_hide_action.toggled.connect(self._toggle_edge_hide)

        self._micro_look_action = display_menu.addAction("视线跟随微动")
        self._micro_look_action.setCheckable(True)
        self._micro_look_action.setChecked(self.pet_window.config.micro_look_enabled)
        self._micro_look_action.toggled.connect(self._set_micro_look_enabled)

        self._social_interactions_action = display_menu.addAction("多猫社交互动")
        self._social_interactions_action.setCheckable(True)
        self._social_interactions_action.setChecked(
            self.pet_window.config.social_interactions_enabled
        )
        self._social_interactions_action.toggled.connect(self._set_social_interactions_enabled)

        if self.pet_manager is not None:
            self._hide_active_action = display_menu.addAction("隐藏当前猫咪")
            self._hide_active_action.triggered.connect(self._hide_active_pet)

        self._recall_action = display_menu.addAction("把小咪召回主屏右下角")
        self._recall_action.triggered.connect(self._recall_target)

        self.menu.addSeparator()
        quit_label = "退出全部桌宠" if self.pet_manager is not None and len(self.pet_manager.windows) > 1 else "退出小咪"
        quit_action = self.menu.addAction(quit_label)
        quit_action.triggered.connect(self._request_quit)

    def _on_pets_changed(self) -> None:
        if self.pet_manager is not None:
            for win in self.pet_manager.windows.values():
                win.setWindowIcon(build_pet_icon(win.manifest.icon))
        self._sync_multi_pet_menu()
        self.update_tooltip()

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

    def _sync_active_pet_actions(self) -> None:
        target = self._target_window()
        if self._active_header_action is not None:
            self._active_header_action.setText(f"当前猫咪：{target.manifest.pet_name}")
        if self._hide_active_action is not None:
            self._hide_active_action.setText(f"隐藏 {target.manifest.pet_name}")
        self._recall_action.setText(f"把{target.manifest.pet_name}召回主屏右下角")

        for state_key, action in self._pose_actions.items():
            if state_key in target.manifest.states and state_key.startswith("easter_"):
                action.setText(target.manifest.states[state_key].label)

        for value, action in self._scale_actions.items():
            action.blockSignals(True)
            action.setChecked(abs(value - target.scale) < 0.02)
            action.blockSignals(False)

        self._always_on_top_action.blockSignals(True)
        self._always_on_top_action.setChecked(target.config.always_on_top)
        self._always_on_top_action.blockSignals(False)

        self._edge_hide_action.blockSignals(True)
        self._edge_hide_action.setChecked(target.is_edge_hidden)
        self._edge_hide_action.blockSignals(False)

        self._micro_look_action.blockSignals(True)
        self._micro_look_action.setChecked(target.config.micro_look_enabled)
        self._micro_look_action.blockSignals(False)

        self._social_interactions_action.blockSignals(True)
        self._social_interactions_action.setChecked(target.config.social_interactions_enabled)
        self._social_interactions_action.blockSignals(False)

    def _trigger_pose(self, state_key: str) -> None:
        target = self._target_window()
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

    def _set_scale(self, factor: float) -> None:
        target = self._target_window()
        target.set_scale(factor)
        for value, action in self._scale_actions.items():
            action.setChecked(abs(value - factor) < 0.02)

    def _set_always_on_top(self, enabled: bool) -> None:
        if self.pet_manager is not None:
            self.pet_manager.set_always_on_top(enabled)
        else:
            self.pet_window.set_always_on_top(enabled)

    def _toggle_edge_hide(self, enabled: bool) -> None:
        target = self._target_window()
        if enabled:
            if not target.is_edge_hidden:
                target.enter_edge_hide()
        else:
            if target.is_edge_hidden:
                target.exit_edge_hide(spawn_hearts=True)
        self._sync_active_pet_actions()

    def _set_micro_look_enabled(self, enabled: bool) -> None:
        if self.pet_manager is not None:
            self.pet_manager.config.micro_look_enabled = bool(enabled)
            for win in self.pet_manager.windows.values():
                win.set_micro_look_enabled(enabled, persist=False)
            self.pet_manager.save_config()
        else:
            self.pet_window.set_micro_look_enabled(enabled, persist=True)
        self._sync_active_pet_actions()

    def _set_social_interactions_enabled(self, enabled: bool) -> None:
        if self.pet_manager is not None:
            self.pet_manager.set_social_interactions_enabled(enabled)
        else:
            self.pet_window.config.social_interactions_enabled = bool(enabled)
            self.pet_window.save_config()
        self._sync_active_pet_actions()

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
            visible_n = len(self.pet_manager.visible_pet_ids())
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

    def show_context_menu(self, global_pos: QPoint) -> None:
        self._sync_tool_actions()
        self._sync_multi_pet_menu()
        self._sync_active_pet_actions()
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
                visible_ids = self.pet_manager.visible_pet_ids()
                if visible_ids:
                    for pid in visible_ids:
                        win = self.pet_manager.get_window(pid)
                        if win is not None:
                            win.show()
                            win.raise_()
                elif self._open_manager_callback is not None:
                    self._open_manager_callback()
            else:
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
        self.tools.stop_all()
        if self.tray_icon is not None:
            self.tray_icon.hide()
