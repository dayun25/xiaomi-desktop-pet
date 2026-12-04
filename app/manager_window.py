"""Desktop Pet Center UI: Multi-Cat Management Page & Asset Generation Pipeline Page."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QProcess, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QDesktopServices, QFont, QIcon, QPixmap, QStandardItemModel
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.accessories import (
    ACCESSORY_CATALOG,
    INTERACTION_FX_CATALOG,
    is_accessory_unlocked,
    normalize_interaction_fx,
)
from app.config import APP_CENTER_TITLE, SCALE_PCT_MAX, SCALE_PCT_MIN, _is_frozen
from app.pet_manager import (
    IMAGE_EXTS,
    PIPELINE_POSE_KEYS,
    VIDEO_EXTS,
    VIDEO_STATE_KEYS,
    PetManager,
    WorkspaceDescriptor,
    create_pet_workspace,
    discover_workspaces,
    find_pose_image,
    find_video_file,
    list_media_files,
    load_pet_meta,
    sanitize_pet_id,
    save_pet_meta,
)
from app.pet_window import PetWindow, _default_ui_font_family
from app.tray_and_tools import build_pet_icon

CENTER_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #FAF6F0;
    color: #241C16;
}
QWidget#CentralRoot {
    background-color: #FAF6F0;
}
QTabWidget::pane {
    border: none;
    background: transparent;
}
QTabBar::tab {
    background: #F1E9DD;
    color: #67584C;
    border: 1px solid #E4D8C8;
    border-radius: 10px;
    padding: 8px 20px;
    margin-right: 8px;
    font-weight: 600;
    font-size: 13px;
}
QTabBar::tab:selected {
    background: #C7743A;
    color: #FFFDF9;
    border-color: #C7743A;
}
QTabBar::tab:hover:!selected {
    background: #EAE0D1;
    color: #241C16;
}
QFrame#Card {
    background-color: #FFFDF9;
    border: 1px solid #E8DFD3;
    border-radius: 14px;
}
QFrame#SubCard {
    background-color: #FAF6F0;
    border: 1px solid #E8DFD3;
    border-radius: 10px;
}
QFrame#PoseCellReady {
    background-color: #F6FBF8;
    border: 1px solid #BFE0CE;
    border-radius: 10px;
}
QFrame#PoseCellMissing {
    background-color: #FAF6F0;
    border: 1px dashed #D6C9B8;
    border-radius: 10px;
}
QLabel#PageTitle {
    font-size: 18px;
    font-weight: 700;
    color: #241C16;
}
QLabel#SectionTitle {
    font-size: 14px;
    font-weight: 700;
    color: #241C16;
}
QLabel#MutedText {
    color: #7D6D5F;
    font-size: 12px;
}
QLabel#BadgeVisible {
    background-color: #E8F4EE;
    color: #2F6F54;
    border-radius: 9px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#BadgeHidden {
    background-color: #EFE8DE;
    color: #7D6D5F;
    border-radius: 9px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#BadgeId {
    background-color: #F7EFE5;
    color: #8A6447;
    border-radius: 8px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton {
    background-color: #FFFDF9;
    color: #3A2E26;
    border: 1px solid #DDD0C0;
    border-radius: 9px;
    padding: 6px 14px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #F5EDE2;
    border-color: #CBBBA6;
}
QPushButton:disabled {
    background-color: #F3EEE7;
    color: #B2A598;
    border-color: #E8DFD3;
}
QPushButton#PrimaryBtn {
    background-color: #C7743A;
    color: #FFFDF9;
    border: 1px solid #C7743A;
}
QPushButton#PrimaryBtn:hover {
    background-color: #AE602A;
    border-color: #AE602A;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #DFB599;
    border-color: #DFB599;
}
QPushButton#SuccessBtn {
    background-color: #3F8466;
    color: #FFFDF9;
    border: 1px solid #3F8466;
}
QPushButton#SuccessBtn:hover {
    background-color: #316C52;
    border-color: #316C52;
}
QPushButton#DangerBtn {
    background-color: #FFF5F5;
    color: #B43C46;
    border: 1px solid #E9BFC3;
}
QPushButton#DangerBtn:hover {
    background-color: #FCECEF;
}
QPushButton#DuoBtn {
    background-color: #FFF2F5;
    color: #7A2E43;
    border: 1px solid #EFB8C6;
}
QPushButton#DuoBtn:hover {
    background-color: #FFE4EC;
}
QPushButton#ActiveGreenBtn {
    background-color: #E8F4EE;
    color: #256A49;
    border: 1px solid #A8D4BC;
}
QPushButton#ActiveGreenBtn:hover {
    background-color: #DAF0E4;
}
QPushButton#FxPill {
    background-color: #F7F1E8;
    color: #3A2E26;
    border: 1px solid #DFD3C3;
    border-radius: 14px;
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#FxPill:hover {
    background-color: #EFE6D9;
}
QPushButton#FxPillSelected {
    background-color: #C7743A;
    color: #FFFDF9;
    border: 1px solid #C7743A;
    border-radius: 14px;
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 600;
}
QLineEdit, QComboBox, QTextEdit, QPlainTextEdit {
    background-color: #FFFDF9;
    color: #241C16;
    border: 1px solid #DDD0C0;
    border-radius: 8px;
    padding: 5px 8px;
    font-size: 12px;
}
QLineEdit:focus, QComboBox:focus, QTextEdit:focus {
    border-color: #C7743A;
}
QPlainTextEdit#LogConsole {
    background-color: #1F1B18;
    color: #EFE8DE;
    border: 1px solid #3A322C;
    border-radius: 10px;
    font-family: Consolas, Menlo, monospace;
    font-size: 11px;
    padding: 8px;
}
QScrollArea {
    border: none;
    background: transparent;
}
QWidget#ScrollBody {
    background-color: #FAF6F0;
}
"""


def _open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))


def _load_rounded_pixmap(path: Path | None, size: int) -> QPixmap:
    if path is not None and path.is_file():
        pm = QPixmap(str(path))
        if not pm.isNull():
            return pm.scaled(
                size,
                size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
    return build_pet_icon(None).pixmap(size, size)


class ContactSheetDialog(QDialog):
    """Simple viewer dialog for a pet's sprites/contact_sheet.png."""

    def __init__(self, image_path: Path, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(920, 680)

        layout = QVBoxLayout(self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)

        img_label = QLabel(self)
        img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pm = QPixmap(str(image_path))
        if not pm.isNull():
            if pm.width() > 880:
                pm = pm.scaledToWidth(880, Qt.TransformationMode.SmoothTransformation)
            img_label.setPixmap(pm)
        else:
            img_label.setText(f"无法读取预览图：{image_path}")
        scroll.setWidget(img_label)
        layout.addWidget(scroll)

        btn_row = QHBoxLayout()
        btn_row.addWidget(QLabel(str(image_path)))
        btn_row.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)


class NewPetDialog(QDialog):
    """Dialog to initialize a new cat workspace under assets/pets/<pet_id>/."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("新建猫咪工作区")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        intro = QLabel("填写新猫咪的基本信息后，会自动创建参考图、底图、视频与序列帧目录。")
        intro.setObjectName("MutedText")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(10)

        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("例如：小灰、橘宝、团子")
        form.addRow("猫咪名称 *：", self.name_input)

        self.id_input = QLineEdit()
        self.id_input.setPlaceholderText("英文/拼音小写，例如：xiaohui、jubao")
        form.addRow("工作区 ID *：", self.id_input)

        self.breed_input = QLineEdit()
        self.breed_input.setPlaceholderText("例如：蓝双布偶猫 / 三花猫 / 橘白田园")
        form.addRow("品种/花色：", self.breed_input)

        self.appearance_input = QTextEdit()
        self.appearance_input.setFixedHeight(78)
        self.appearance_input.setPlaceholderText(
            "可选：英文或中文外观特征描述（用于视频生成锁脸，后续也可随时修改）"
        )
        form.addRow("外观特征：", self.appearance_input)

        self.notes_input = QLineEdit()
        self.notes_input.setPlaceholderText("可选：彩蛋姿势备注，如「枕棒球帽、翻肚皮」")
        form.addRow("备注：", self.notes_input)

        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("创建工作区")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        if not self.name_input.text().strip():
            QMessageBox.warning(self, "信息不完整", "请填写猫咪名称。")
            return
        pid = sanitize_pet_id(self.id_input.text())
        if not pid or pid == "xiaomi":
            QMessageBox.warning(
                self,
                "ID 格式无效",
                "请填写有效的小写英文/数字工作区 ID（例如 xiaohui），且不能与 xiaomi 重名。",
            )
            return
        self.id_input.setText(pid)
        self.accept()

    def values(self) -> dict[str, str]:
        return {
            "pet_id": sanitize_pet_id(self.id_input.text()),
            "pet_name": self.name_input.text().strip(),
            "breed": self.breed_input.text().strip(),
            "appearance_prompt": self.appearance_input.toPlainText().strip(),
            "notes": self.notes_input.text().strip(),
        }


def _is_headless_qt() -> bool:
    env = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    return env in ("offscreen", "minimal", "minimalegl")


class PetCardWidget(QFrame):
    """Single cat card inside the Pet Management page."""

    toggle_visibility_requested = pyqtSignal(str, bool)
    scale_pct_change_requested = pyqtSignal(str, int)
    accessory_change_requested = pyqtSignal(str, str)
    feed_requested = pyqtSignal(str)
    easter_requested = pyqtSignal(str)
    recall_requested = pyqtSignal(str)
    edge_hide_requested = pyqtSignal(str)
    mouse_chase_requested = pyqtSignal(str)
    open_pipeline_requested = pyqtSignal(str)

    def __init__(
        self,
        pet_id: str,
        window: PetWindow,
        *,
        visible: bool,
        affinity_level: int = 1,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.pet_id = pet_id
        self.pet_window = window
        self._visible = visible
        self._affinity_level = max(1, int(affinity_level))
        self.setObjectName("Card")

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(14)

        # Avatar
        avatar_label = QLabel()
        avatar_label.setFixedSize(64, 64)
        avatar_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_src = window.manifest.icon
        if icon_src is None and window.manifest.states:
            first_spec = window.manifest.resolve_state("stand")
            icon_src = first_spec.frames[0] if first_spec.frames else None
        avatar_label.setPixmap(_load_rounded_pixmap(icon_src, 62))
        root.addWidget(avatar_label)

        # Info column
        info_col = QVBoxLayout()
        info_col.setSpacing(6)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        name_lbl = QLabel(window.manifest.pet_name)
        name_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #241C16;")
        title_row.addWidget(name_lbl)

        self.status_badge = QLabel()
        title_row.addWidget(self.status_badge)
        title_row.addStretch(1)
        info_col.addLayout(title_row)

        total_frames = sum(len(spec.frames) for spec in window.manifest.states.values())
        self.stats_label = QLabel()
        self.stats_label.setObjectName("MutedText")
        self._total_states = len(window.manifest.states)
        self._total_frames = total_frames
        info_col.addWidget(self.stats_label)

        # Size adjustment row (0%..200%, step 1%)
        size_row = QHBoxLayout()
        size_row.setSpacing(8)

        size_lbl = QLabel("体型:")
        size_lbl.setObjectName("MutedText")
        size_row.addWidget(size_lbl)

        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(SCALE_PCT_MIN, SCALE_PCT_MAX)
        self.size_slider.setSingleStep(1)
        self.size_slider.setPageStep(10)
        self.size_slider.setFixedWidth(160)
        self.size_slider.setValue(window.scale_pct)
        self.size_slider.valueChanged.connect(self._on_size_slider_changed)
        size_row.addWidget(self.size_slider)

        self.size_spin = QSpinBox()
        self.size_spin.setRange(SCALE_PCT_MIN, SCALE_PCT_MAX)
        self.size_spin.setSingleStep(1)
        self.size_spin.setSuffix("%")
        self.size_spin.setFixedWidth(74)
        self.size_spin.setValue(window.scale_pct)
        self.size_spin.valueChanged.connect(self._on_size_spin_changed)
        size_row.addWidget(self.size_spin)

        # Kept hidden for legacy test/API compatibility; face stickers replaced by floating FX.
        self.accessory_combo = QComboBox()
        self.accessory_combo.setVisible(False)
        self.accessory_combo.currentIndexChanged.connect(self._on_accessory_combo_changed)

        size_row.addStretch(1)
        info_col.addLayout(size_row)

        # Quick controls row (clean consumer-facing buttons)
        action_row = QHBoxLayout()
        action_row.setSpacing(8)

        self.feed_btn = QPushButton("🐟 喂食")
        self.feed_btn.clicked.connect(lambda: self.feed_requested.emit(self.pet_id))
        action_row.addWidget(self.feed_btn)

        self.easter_btn = QPushButton("✨ 彩蛋")
        self.easter_btn.clicked.connect(lambda: self.easter_requested.emit(self.pet_id))
        action_row.addWidget(self.easter_btn)

        self.mouse_chase_btn = QPushButton("🐾 追鼠标")
        self.mouse_chase_btn.clicked.connect(lambda: self.mouse_chase_requested.emit(self.pet_id))
        action_row.addWidget(self.mouse_chase_btn)

        self.edge_hide_btn = QPushButton("🫣 贴边")
        self.edge_hide_btn.clicked.connect(lambda: self.edge_hide_requested.emit(self.pet_id))
        action_row.addWidget(self.edge_hide_btn)

        self.recall_btn = QPushButton("📍 召唤")
        self.recall_btn.clicked.connect(lambda: self.recall_requested.emit(self.pet_id))
        action_row.addWidget(self.recall_btn)

        self.pipeline_btn = QPushButton("🛠️")
        self.pipeline_btn.setToolTip("在素材流水线中查看")
        self.pipeline_btn.setFixedWidth(36)
        self.pipeline_btn.clicked.connect(lambda: self.open_pipeline_requested.emit(self.pet_id))
        action_row.addWidget(self.pipeline_btn)
        action_row.addStretch(1)
        info_col.addLayout(action_row)

        root.addLayout(info_col, 1)

        # Right-side visibility toggle button
        self.toggle_btn = QPushButton()
        self.toggle_btn.setFixedWidth(112)
        self.toggle_btn.setFixedHeight(38)
        self.toggle_btn.clicked.connect(self._on_toggle_clicked)
        root.addWidget(self.toggle_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.refresh(visible=visible)

    def _on_toggle_clicked(self) -> None:
        self.toggle_visibility_requested.emit(self.pet_id, not self._visible)

    def _on_size_slider_changed(self, value: int) -> None:
        self.size_spin.blockSignals(True)
        self.size_spin.setValue(int(value))
        self.size_spin.blockSignals(False)
        self.scale_pct_change_requested.emit(self.pet_id, int(value))

    def _on_size_spin_changed(self, value: int) -> None:
        self.size_slider.blockSignals(True)
        self.size_slider.setValue(int(value))
        self.size_slider.blockSignals(False)
        self.scale_pct_change_requested.emit(self.pet_id, int(value))

    def _on_accessory_combo_changed(self, index: int) -> None:
        acc_id = self.accessory_combo.itemData(index)
        if isinstance(acc_id, str) and is_accessory_unlocked(acc_id, self._affinity_level):
            self.accessory_change_requested.emit(self.pet_id, acc_id)

    def sync_accessory_options(self, current_accessory_id: str, affinity_level: int) -> None:
        self._affinity_level = max(1, int(affinity_level))
        self.accessory_combo.blockSignals(True)
        self.accessory_combo.clear()
        model = self.accessory_combo.model()
        selected_idx = 0
        for idx, spec in enumerate(ACCESSORY_CATALOG):
            prefix = f"{spec.emoji} " if spec.emoji else ""
            unlocked = is_accessory_unlocked(spec.id, self._affinity_level)
            label = (
                f"{prefix}{spec.label}"
                if unlocked
                else f"{prefix}{spec.label} (Lv.{spec.unlock_level}解锁)"
            )
            self.accessory_combo.addItem(label, spec.id)
            if isinstance(model, QStandardItemModel):
                item = model.item(idx)
                if item is not None:
                    item.setEnabled(unlocked)
            if spec.id == current_accessory_id:
                selected_idx = idx
        self.accessory_combo.setCurrentIndex(selected_idx)
        self.accessory_combo.blockSignals(False)

    def set_scale_pct_display(self, pct: int) -> None:
        clamped = max(SCALE_PCT_MIN, min(SCALE_PCT_MAX, int(pct)))
        self.size_slider.blockSignals(True)
        self.size_slider.setValue(clamped)
        self.size_slider.blockSignals(False)
        self.size_spin.blockSignals(True)
        self.size_spin.setValue(clamped)
        self.size_spin.blockSignals(False)

    def refresh(self, *, visible: bool, affinity_level: int | None = None) -> None:
        self._visible = visible
        pct = self.pet_window.scale_pct
        self.set_scale_pct_display(pct)
        lvl = self._affinity_level if affinity_level is None else max(1, int(affinity_level))
        self.sync_accessory_options(self.pet_window.accessory_id, lvl)

        if not visible:
            self.status_badge.setText("○ 已隐藏")
            self.status_badge.setObjectName("BadgeHidden")
            self.toggle_btn.setText("显示到桌面")
            self.toggle_btn.setObjectName("PrimaryBtn")
        elif pct == 0:
            self.status_badge.setText("○ 体型 0%（桌面不可见）")
            self.status_badge.setObjectName("BadgeHidden")
            self.toggle_btn.setText("隐藏猫咪")
            self.toggle_btn.setObjectName("")
        elif self.pet_window.hide_anchor is not None:
            self.status_badge.setText("● 贴边/角落休息中")
            self.status_badge.setObjectName("BadgeVisible")
            self.toggle_btn.setText("隐藏猫咪")
            self.toggle_btn.setObjectName("")
        else:
            self.status_badge.setText("● 桌面显示中")
            self.status_badge.setObjectName("BadgeVisible")
            self.toggle_btn.setText("隐藏猫咪")
            self.toggle_btn.setObjectName("")
        # Re-polish QSS after changing dynamic objectName
        for widget in (self.status_badge, self.toggle_btn):
            style = widget.style()
            if style is not None:
                style.unpolish(widget)
                style.polish(widget)

        st = self.pet_window.pet_state
        pose_label = self.pet_window.current_spec.label
        self.stats_label.setText(
            f"动作：{pose_label} · 心情 {st.mood} · 饱食 {st.hunger} · 亲密 {st.affection}"
        )


class PetManagementPage(QWidget):
    """Tab 1: Manage all existing cats — show/hide, scale, feed, recall, DND, refresh."""

    open_pipeline_for_pet = pyqtSignal(str)
    open_new_pet_in_pipeline = pyqtSignal()

    def __init__(self, pet_manager: PetManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.pet_manager = pet_manager
        self._cards: dict[str, PetCardWidget] = {}
        self.last_notice: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 10, 6, 6)
        layout.setSpacing(12)

        # Header card (clean two-tier hierarchy matching Android hero card)
        header = QFrame()
        header.setObjectName("Card")
        header_v = QVBoxLayout(header)
        header_v.setContentsMargins(16, 12, 16, 12)
        header_v.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("猫咪管理中心")
        title.setObjectName("PageTitle")
        title_col.addWidget(title)
        self.summary_label = QLabel("正在加载猫咪列表...")
        self.summary_label.setObjectName("MutedText")
        title_col.addWidget(self.summary_label)
        top_row.addLayout(title_col, 1)

        reload_btn = QPushButton("刷新")
        reload_btn.clicked.connect(self._on_reload_clicked)
        top_row.addWidget(reload_btn)

        add_btn = QPushButton("+ 生成新猫咪")
        add_btn.setObjectName("PrimaryBtn")
        add_btn.clicked.connect(self.open_new_pet_in_pipeline.emit)
        top_row.addWidget(add_btn)
        header_v.addLayout(top_row)

        # Unified control bar: Show/Hide toggle · Recall All · Touch Interactive · Duo Interaction menu
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        self.low_disturbance_cb = QCheckBox("🌙 低打扰模式")
        self.low_disturbance_cb.setChecked(bool(self.pet_manager.config.low_disturbance_mode))
        self.low_disturbance_cb.toggled.connect(self.pet_manager.set_low_disturbance_mode)
        self.low_disturbance_cb.setVisible(False)

        self.toggle_all_vis_btn = QPushButton("隐藏全部")
        self.toggle_all_vis_btn.setObjectName("PrimaryBtn")
        self.toggle_all_vis_btn.clicked.connect(self._on_toggle_all_visibility)
        ctrl_row.addWidget(self.toggle_all_vis_btn)

        recall_all_btn = QPushButton("📍 全部召唤")
        recall_all_btn.clicked.connect(lambda: self.pet_manager.recall_all_pets(announce=False))
        ctrl_row.addWidget(recall_all_btn)

        self.touch_interactive_cb = QCheckBox("🐾 允许互动")
        self.touch_interactive_cb.setChecked(bool(self.pet_manager.config.touch_interactive))
        self.touch_interactive_cb.toggled.connect(self.pet_manager.set_touch_interactive)
        self.touch_interactive_cb.setVisible(False)

        self.touch_interactive_btn = QPushButton("🐾 关闭互动")
        self.touch_interactive_btn.clicked.connect(self._on_toggle_touch_interactive)
        ctrl_row.addWidget(self.touch_interactive_btn)

        self.duo_btn = QPushButton("💕 双猫互动 ▾")
        self.duo_btn.setObjectName("DuoBtn")
        duo_menu = QMenu(self.duo_btn)
        duo_menu.addAction("🎲 随机双猫互动", lambda: self.pet_manager.trigger_duo_interaction(None))
        duo_menu.addSeparator()
        duo_menu.addAction("💕 互相舔毛", lambda: self.pet_manager.trigger_duo_interaction("duo_groom"))
        duo_menu.addAction("🐾 抱团打闹", lambda: self.pet_manager.trigger_duo_interaction("duo_wrestle"))
        duo_menu.addAction("🥣 并排干饭", lambda: self.pet_manager.trigger_duo_interaction("duo_meal"))
        self.duo_btn.setMenu(duo_menu)
        ctrl_row.addWidget(self.duo_btn)
        ctrl_row.addStretch(1)
        header_v.addLayout(ctrl_row)

        layout.addWidget(header)

        # Redesigned Companion Diary & Interaction FX Card (Lv.5 all unlocked, zero face stickers)
        self.companion_card = QFrame()
        self.companion_card.setObjectName("Card")
        comp_layout = QHBoxLayout(self.companion_card)
        comp_layout.setContentsMargins(16, 12, 16, 12)
        comp_layout.setSpacing(12)

        comp_col = QVBoxLayout()
        comp_col.setSpacing(3)
        title_line = QHBoxLayout()
        title_line.setSpacing(8)
        self.companion_title_label = QLabel()
        self.companion_title_label.setObjectName("SectionTitle")
        title_line.addWidget(self.companion_title_label)
        self.companion_badge = QLabel("灵魂猫搭子 · 全开放")
        self.companion_badge.setObjectName("BadgeVisible")
        title_line.addWidget(self.companion_badge)
        title_line.addStretch(1)
        comp_col.addLayout(title_line)

        self.companion_detail_label = QLabel()
        self.companion_detail_label.setObjectName("MutedText")
        comp_col.addWidget(self.companion_detail_label)
        comp_layout.addLayout(comp_col, 1)

        fx_row = QHBoxLayout()
        fx_row.setSpacing(6)
        self._fx_buttons: dict[str, QPushButton] = {}
        for spec in INTERACTION_FX_CATALOG:
            btn = QPushButton(f"{spec.emoji} {spec.label}")
            btn.setObjectName("FxPill")
            btn.clicked.connect(lambda _checked=False, fx_id=spec.id: self.pet_manager.set_interaction_fx(fx_id))
            fx_row.addWidget(btn)
            self._fx_buttons[spec.id] = btn
        comp_layout.addLayout(fx_row)
        layout.addWidget(self.companion_card)

        # Scrollable cards list
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cards_container = QWidget()
        self.cards_container.setObjectName("ScrollBody")
        self.cards_layout = QVBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(0, 0, 4, 0)
        self.cards_layout.setSpacing(10)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(self.cards_container)
        layout.addWidget(self.scroll, 1)

        self.pet_manager.pets_changed.connect(self.rebuild_cards)
        self.pet_manager.pet_visibility_changed.connect(self._on_visibility_changed)
        self.pet_manager.pet_scale_changed.connect(self._on_scale_changed)
        self.pet_manager.low_disturbance_changed.connect(self._on_low_disturbance_changed)
        self.pet_manager.pet_stats_changed.connect(self._on_pet_updated)
        self.pet_manager.pet_state_changed.connect(lambda pid, _st: self._on_pet_updated(pid))
        self.pet_manager.companion_stats_changed.connect(self._refresh_companion_stats)
        self.pet_manager.accessory_changed.connect(lambda pid, _acc: self._on_pet_updated(pid))
        self.pet_manager.interaction_fx_changed.connect(lambda _fx: self._refresh_fx_buttons())
        self.pet_manager.touch_interactive_changed.connect(lambda _en: self._update_summary())

        self._refresh_companion_stats()
        self._refresh_fx_buttons()
        self.rebuild_cards()

    def _on_reload_clicked(self) -> None:
        self.pet_manager.reload_pets(auto_show_new=True)
        self.rebuild_cards()

    def _on_visibility_changed(self, pet_id: str, visible: bool) -> None:
        card = self._cards.get(pet_id)
        if card is not None:
            card.refresh(visible=visible)
        self._update_summary()

    def _on_scale_changed(self, pet_id: str, _scale_pct: int) -> None:
        card = self._cards.get(pet_id)
        if card is not None:
            card.refresh(visible=self.pet_manager.is_pet_visible(pet_id))
        self._update_summary()

    def _on_low_disturbance_changed(self, enabled: bool) -> None:
        self.low_disturbance_cb.blockSignals(True)
        self.low_disturbance_cb.setChecked(bool(enabled))
        self.low_disturbance_cb.blockSignals(False)
        for pid, card in self._cards.items():
            card.refresh(visible=self.pet_manager.is_pet_visible(pid))
        self._update_summary()

    def _on_pet_updated(self, pet_id: str) -> None:
        card = self._cards.get(pet_id)
        if card is not None:
            level = self.pet_manager.companion_stats.affinity_tier().level
            card.refresh(visible=self.pet_manager.is_pet_visible(pet_id), affinity_level=level)

    def _on_toggle_all_visibility(self) -> None:
        any_visible = any(
            self.pet_manager.is_effectively_visible(pid) for pid in self.pet_manager.windows
        )
        if any_visible:
            self.pet_manager.hide_all_pets()
        else:
            self.pet_manager.show_all_pets()

    def _on_toggle_touch_interactive(self) -> None:
        next_val = not bool(self.pet_manager.config.touch_interactive)
        self.pet_manager.set_touch_interactive(next_val)

    def _refresh_fx_buttons(self) -> None:
        active_fx = normalize_interaction_fx(self.pet_manager.config.interaction_fx)
        for fx_id, btn in self._fx_buttons.items():
            btn.setObjectName("FxPillSelected" if fx_id == active_fx else "FxPill")
            st = btn.style()
            if st is not None:
                st.unpolish(btn)
                st.polish(btn)

    def _refresh_companion_stats(self) -> None:
        stats = self.pet_manager.companion_stats
        days = stats.companion_days()
        tier = stats.affinity_tier()
        self.companion_title_label.setText(f"陪伴日记 · 已陪伴 {days} 天")
        self.companion_detail_label.setText(
            f"今日互动：摸头 {stats.today_pats} · 喂食 {stats.today_feeds} · 扑抓 {stats.today_catches}  |  "
            f"累计：摸头 {stats.total_pats} · 喂食 {stats.total_feeds} · 扑抓 {stats.total_catches}"
        )
        self.companion_badge.setText("灵魂猫搭子 · 全开放")
        self._refresh_fx_buttons()
        for pid, card in self._cards.items():
            card.refresh(visible=self.pet_manager.is_pet_visible(pid), affinity_level=tier.level)

    def _update_summary(self) -> None:
        total = len(self.pet_manager.windows)
        visible_count = sum(
            1 for pid in self.pet_manager.windows if self.pet_manager.is_effectively_visible(pid)
        )
        interactive = bool(self.pet_manager.config.touch_interactive)
        inter_suffix = " · 已开启互动" if interactive else " · 仅画面陪伴"
        self.summary_label.setText(
            f"共 {total} 只猫咪 · 屏幕上活跃 {visible_count}/{total} 只{inter_suffix}"
        )
        self.toggle_all_vis_btn.setText("隐藏全部" if visible_count > 0 else "显示全部")
        self.toggle_all_vis_btn.setObjectName("PrimaryBtn" if visible_count > 0 else "")
        self.touch_interactive_cb.blockSignals(True)
        self.touch_interactive_cb.setChecked(interactive)
        self.touch_interactive_cb.blockSignals(False)
        self.touch_interactive_btn.setText("🐾 关闭互动" if interactive else "🐾 允许互动")
        self.touch_interactive_btn.setObjectName("" if interactive else "ActiveGreenBtn")
        self.duo_btn.setVisible(visible_count >= 2)
        for widget in (self.toggle_all_vis_btn, self.touch_interactive_btn):
            st = widget.style()
            if st is not None:
                st.unpolish(widget)
                st.polish(widget)

    def rebuild_cards(self) -> None:
        self._cards.clear()
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        affinity_level = self.pet_manager.companion_stats.affinity_tier().level
        for pid, win in self.pet_manager.windows.items():
            card = PetCardWidget(
                pet_id=pid,
                window=win,
                visible=self.pet_manager.is_pet_visible(pid),
                affinity_level=affinity_level,
                parent=self.cards_container,
            )
            card.toggle_visibility_requested.connect(self.pet_manager.set_pet_visible)
            card.scale_pct_change_requested.connect(self.pet_manager.set_pet_scale_pct)
            card.accessory_change_requested.connect(self.pet_manager.set_pet_accessory)
            card.feed_requested.connect(self._feed_pet)
            card.easter_requested.connect(self._trigger_easter_pet)
            card.recall_requested.connect(
                lambda p: self.pet_manager.recall_pet(p, announce=True)
            )
            card.edge_hide_requested.connect(lambda p: self.pet_manager.hide_pet_at_edge(p))
            card.mouse_chase_requested.connect(self._start_mouse_chase)
            card.open_pipeline_requested.connect(self.open_pipeline_for_pet.emit)
            self.cards_layout.addWidget(card)
            self._cards[pid] = card

        if not self._cards:
            empty = QLabel("还没有可用的猫咪素材，切换到「生成流水线」创建或构建一只新猫吧。")
            empty.setObjectName("MutedText")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(120)
            self.cards_layout.addWidget(empty)

        self.cards_layout.addStretch(1)
        self._on_low_disturbance_changed(bool(self.pet_manager.config.low_disturbance_mode))

    def _feed_pet(self, pet_id: str) -> None:
        win = self.pet_manager.get_window(pet_id)
        if win is not None:
            if not self.pet_manager.is_pet_visible(pet_id):
                self.pet_manager.set_pet_visible(pet_id, True)
            win.feed("fish")

    def _trigger_easter_pet(self, pet_id: str) -> None:
        win = self.pet_manager.get_window(pet_id)
        if win is not None:
            if not self.pet_manager.is_pet_visible(pet_id):
                self.pet_manager.set_pet_visible(pet_id, True)
            win.trigger_easter_egg()

    def _start_mouse_chase(self, pet_id: str) -> None:
        ok, err = self.pet_manager.start_mouse_chase(pet_id)
        if not ok and err:
            self.last_notice = err
            self.summary_label.setText(err)
            if not _is_headless_qt():
                box = QMessageBox(self)
                box.setIcon(QMessageBox.Icon.Information)
                box.setWindowTitle("追鼠标小游戏")
                box.setText(err)
                box.setModal(False)
                box.show()


class PipelineStudioPage(QWidget):
    """Tab 2: Visual generation pipeline studio for creating/building cats."""

    pet_ready_requested = pyqtSignal(str)

    def __init__(self, pet_manager: PetManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.pet_manager = pet_manager
        self._workspaces: dict[str, WorkspaceDescriptor] = {}
        self._current_ws: WorkspaceDescriptor | None = None
        self._process: QProcess | None = None
        self._running_kind: str = ""

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(6, 10, 6, 6)
        root_layout.setSpacing(10)

        # Workspace selector bar
        top_card = QFrame()
        top_card.setObjectName("Card")
        top_row = QHBoxLayout(top_card)
        top_row.setContentsMargins(14, 10, 14, 10)
        top_row.setSpacing(8)

        ws_lbl = QLabel("猫咪工作区：")
        ws_lbl.setStyleSheet("font-weight: 700;")
        top_row.addWidget(ws_lbl)

        self.ws_combo = QComboBox()
        self.ws_combo.setMinimumWidth(220)
        self.ws_combo.currentIndexChanged.connect(self._on_workspace_selected)
        top_row.addWidget(self.ws_combo)

        new_ws_btn = QPushButton("+ 新建猫咪工作区")
        new_ws_btn.setObjectName("PrimaryBtn")
        new_ws_btn.clicked.connect(self.open_new_workspace_dialog)
        top_row.addWidget(new_ws_btn)

        open_ws_btn = QPushButton("打开目录")
        open_ws_btn.clicked.connect(self._open_current_workspace_dir)
        top_row.addWidget(open_ws_btn)

        refresh_btn = QPushButton("刷新状态")
        refresh_btn.clicked.connect(self.refresh_workspaces)
        top_row.addWidget(refresh_btn)

        top_row.addStretch(1)

        self.apply_desktop_btn = QPushButton("✨ 加载/刷新到桌面")
        self.apply_desktop_btn.setObjectName("SuccessBtn")
        self.apply_desktop_btn.clicked.connect(self._reload_into_desktop)
        top_row.addWidget(self.apply_desktop_btn)

        root_layout.addWidget(top_card)

        # Scrollable 4-step workflow
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("ScrollBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 6, 0)
        body_layout.setSpacing(10)

        # --- Step 1: Reference Photos & Pet Profile ---
        step1 = QFrame()
        step1.setObjectName("Card")
        s1 = QVBoxLayout(step1)
        s1.setContentsMargins(16, 12, 16, 12)
        s1.setSpacing(8)

        s1_head = QHBoxLayout()
        s1_title = QLabel("Step 1 · 参考照片与特征档案")
        s1_title.setObjectName("SectionTitle")
        s1_head.addWidget(s1_title)
        self.raw_count_label = QLabel()
        self.raw_count_label.setObjectName("BadgeId")
        s1_head.addWidget(self.raw_count_label)
        s1_head.addStretch(1)

        import_raw_btn = QPushButton("导入参考文件...")
        import_raw_btn.clicked.connect(self._import_raw_photos)
        s1_head.addWidget(import_raw_btn)

        copy_prompt_btn = QPushButton("📋 复制 AI 生成清单")
        copy_prompt_btn.setObjectName("PrimaryBtn")
        copy_prompt_btn.clicked.connect(self._copy_ai_prompt_checklist)
        s1_head.addWidget(copy_prompt_btn)

        open_raw_btn = QPushButton("打开目录")
        open_raw_btn.clicked.connect(
            lambda: self._current_ws and _open_folder(self._current_ws.raw_dir)
        )
        s1_head.addWidget(open_raw_btn)
        s1.addLayout(s1_head)

        meta_grid = QGridLayout()
        meta_grid.setSpacing(8)
        meta_grid.addWidget(QLabel("显示名称:"), 0, 0)
        self.meta_name_edit = QLineEdit()
        meta_grid.addWidget(self.meta_name_edit, 0, 1)

        meta_grid.addWidget(QLabel("品种/花色:"), 0, 2)
        self.meta_breed_edit = QLineEdit()
        meta_grid.addWidget(self.meta_breed_edit, 0, 3)

        meta_grid.addWidget(QLabel("外观提示词:"), 1, 0)
        self.meta_appearance_edit = QLineEdit()
        self.meta_appearance_edit.setPlaceholderText(
            "视频生成与生图时的外观锁定描述（写入 pet_meta.json）"
        )
        meta_grid.addWidget(self.meta_appearance_edit, 1, 1, 1, 2)

        save_meta_btn = QPushButton("保存档案")
        save_meta_btn.clicked.connect(self._save_current_meta)
        meta_grid.addWidget(save_meta_btn, 1, 3)
        s1.addLayout(meta_grid)

        self.raw_thumbs_row = QHBoxLayout()
        self.raw_thumbs_row.setSpacing(6)
        s1.addLayout(self.raw_thumbs_row)
        body_layout.addWidget(step1)

        # --- Step 2: Realistic Base Pose Images ---
        step2 = QFrame()
        step2.setObjectName("Card")
        s2 = QVBoxLayout(step2)
        s2.setContentsMargins(16, 12, 16, 12)
        s2.setSpacing(8)

        s2_head = QHBoxLayout()
        s2_title = QLabel("Step 2 · 写实姿势底图（generated_raw/）")
        s2_title.setObjectName("SectionTitle")
        s2_head.addWidget(s2_title)
        self.pose_summary_label = QLabel()
        self.pose_summary_label.setObjectName("BadgeId")
        s2_head.addWidget(self.pose_summary_label)
        s2_head.addStretch(1)

        import_pose_btn = QPushButton("导入姿势底图...")
        import_pose_btn.clicked.connect(self._import_generated_poses)
        s2_head.addWidget(import_pose_btn)

        open_gen_btn = QPushButton("打开目录")
        open_gen_btn.clicked.connect(
            lambda: self._current_ws and _open_folder(self._current_ws.generated_dir)
        )
        s2_head.addWidget(open_gen_btn)
        s2.addLayout(s2_head)

        self.pose_grid = QGridLayout()
        self.pose_grid.setSpacing(8)
        s2.addLayout(self.pose_grid)
        body_layout.addWidget(step2)

        # --- Step 3: FLF2V Loop Video Generation ---
        step3 = QFrame()
        step3.setObjectName("Card")
        s3 = QVBoxLayout(step3)
        s3.setContentsMargins(16, 12, 16, 12)
        s3.setSpacing(8)

        s3_head = QHBoxLayout()
        s3_title = QLabel("Step 3 · 循环动作视频生成（FLF2V）")
        s3_title.setObjectName("SectionTitle")
        s3_head.addWidget(s3_title)
        self.env_status_label = QLabel()
        s3_head.addWidget(self.env_status_label)
        s3_head.addStretch(1)

        open_vid_btn = QPushButton("打开目录")
        open_vid_btn.clicked.connect(
            lambda: self._current_ws and _open_folder(self._current_ws.videos_dir)
        )
        s3_head.addWidget(open_vid_btn)
        s3.addLayout(s3_head)

        vid_checks_row = QHBoxLayout()
        vid_checks_row.setSpacing(12)
        self._video_checks: dict[str, QCheckBox] = {}
        for st in VIDEO_STATE_KEYS:
            cb = QCheckBox(st)
            cb.setChecked(True)
            self._video_checks[st] = cb
            vid_checks_row.addWidget(cb)
        vid_checks_row.addStretch(1)
        s3.addLayout(vid_checks_row)

        vid_opts_row = QHBoxLayout()
        vid_opts_row.setSpacing(10)
        vid_opts_row.addWidget(QLabel("模型:"))
        self.vid_model_edit = QLineEdit("wan3.0-prime")
        self.vid_model_edit.setFixedWidth(120)
        vid_opts_row.addWidget(self.vid_model_edit)

        vid_opts_row.addWidget(QLabel("分辨率:"))
        self.vid_res_combo = QComboBox()
        self.vid_res_combo.addItems(["720p", "480p", "1080p"])
        vid_opts_row.addWidget(self.vid_res_combo)

        self.vid_force_cb = QCheckBox("覆盖已有视频 (--force)")
        vid_opts_row.addWidget(self.vid_force_cb)
        vid_opts_row.addStretch(1)

        self.run_video_btn = QPushButton("▶ 生成动作视频")
        self.run_video_btn.setObjectName("PrimaryBtn")
        self.run_video_btn.clicked.connect(self._run_generate_videos)
        vid_opts_row.addWidget(self.run_video_btn)
        s3.addLayout(vid_opts_row)
        body_layout.addWidget(step3)

        # --- Step 4: Cutout, Align & Build Sprites ---
        step4 = QFrame()
        step4.setObjectName("Card")
        s4 = QVBoxLayout(step4)
        s4.setContentsMargins(16, 12, 16, 12)
        s4.setSpacing(8)

        s4_head = QHBoxLayout()
        s4_title = QLabel("Step 4 · 本地抠图、对齐与构建序列帧")
        s4_title.setObjectName("SectionTitle")
        s4_head.addWidget(s4_title)
        self.manifest_status_label = QLabel()
        s4_head.addWidget(self.manifest_status_label)
        s4_head.addStretch(1)

        self.preview_sheet_btn = QPushButton("🖼️ 查看验收拼图")
        self.preview_sheet_btn.clicked.connect(self._preview_contact_sheet)
        s4_head.addWidget(self.preview_sheet_btn)
        s4.addLayout(s4_head)

        build_opts_row = QHBoxLayout()
        build_opts_row.setSpacing(8)
        build_opts_row.addWidget(QLabel("walk 朝向:"))
        self.walk_facing_combo = QComboBox()
        self.walk_facing_combo.addItems(["right", "left"])
        build_opts_row.addWidget(self.walk_facing_combo)

        build_opts_row.addWidget(QLabel("精细边缘:"))
        self.matting_combo = QComboBox()
        self.matting_combo.addItem("关闭（更快）", "")
        self.matting_combo.addItem("全部开启 (--alpha-matting)", "all")
        build_opts_row.addWidget(self.matting_combo)

        self.skip_rembg_cb = QCheckBox("跳过抠图 (--skip-rembg)")
        build_opts_row.addWidget(self.skip_rembg_cb)
        build_opts_row.addStretch(1)
        s4.addLayout(build_opts_row)

        build_run_row = QHBoxLayout()
        build_run_row.setSpacing(8)
        build_run_row.addWidget(QLabel("仅重做状态（可选）:"))
        self.only_states_edit = QLineEdit()
        self.only_states_edit.setPlaceholderText("留空=全量构建，或填逗号分隔如 stand,walk")
        self.only_states_edit.setFixedWidth(260)
        build_run_row.addWidget(self.only_states_edit)
        build_run_row.addStretch(1)

        self.run_build_btn = QPushButton("▶ 构建透明序列帧")
        self.run_build_btn.setObjectName("PrimaryBtn")
        self.run_build_btn.clicked.connect(self._run_build_assets)
        build_run_row.addWidget(self.run_build_btn)
        s4.addLayout(build_run_row)
        body_layout.addWidget(step4)

        body_layout.addStretch(1)
        scroll.setWidget(body)
        root_layout.addWidget(scroll, 1)

        # Bottom runner log console
        log_card = QFrame()
        log_card.setObjectName("Card")
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(12, 8, 12, 8)
        log_layout.setSpacing(6)

        log_head = QHBoxLayout()
        self.runner_status_label = QLabel("流水线状态：空闲")
        self.runner_status_label.setStyleSheet("font-weight: 600; font-size: 12px;")
        log_head.addWidget(self.runner_status_label, 1)

        self.stop_btn = QPushButton("⏹ 停止任务")
        self.stop_btn.setObjectName("DangerBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop_process)
        log_head.addWidget(self.stop_btn)

        clear_log_btn = QPushButton("清空日志")
        clear_log_btn.clicked.connect(lambda: self.log_console.clear())
        log_head.addWidget(clear_log_btn)
        log_layout.addLayout(log_head)

        self.log_console = QPlainTextEdit()
        self.log_console.setObjectName("LogConsole")
        self.log_console.setReadOnly(True)
        self.log_console.setFixedHeight(128)
        self.log_console.setPlaceholderText("运行视频生成或抠图构帧时，实时输出将显示在这里...")
        log_layout.addWidget(self.log_console)

        root_layout.addWidget(log_card)

        self.refresh_workspaces()

    def _project_root(self) -> Path:
        return self.pet_manager.paths.project_root

    def _assets_dir(self) -> Path:
        return self.pet_manager.paths.assets_dir

    def select_workspace(self, pet_id: str) -> None:
        self.refresh_workspaces(prefer_pet_id=pet_id)

    def refresh_workspaces(self, *, prefer_pet_id: str | None = None) -> None:
        selected_before = prefer_pet_id or (self._current_ws.pet_id if self._current_ws else None)
        discovered = discover_workspaces(self._assets_dir())
        self._workspaces = {ws.pet_id: ws for ws in discovered}

        self.ws_combo.blockSignals(True)
        self.ws_combo.clear()
        target_index = 0
        for idx, ws in enumerate(discovered):
            tag = "已就绪" if ws.has_manifest else "草稿"
            self.ws_combo.addItem(f"{ws.pet_name} ({ws.pet_id}) · [{tag}]", ws.pet_id)
            if ws.pet_id == selected_before:
                target_index = idx
        self.ws_combo.setCurrentIndex(target_index if discovered else -1)
        self.ws_combo.blockSignals(False)

        if discovered:
            self._load_workspace(discovered[target_index])
        else:
            self._current_ws = None

        self._refresh_env_indicator()

    def _on_workspace_selected(self, idx: int) -> None:
        pid = self.ws_combo.itemData(idx)
        if isinstance(pid, str) and pid in self._workspaces:
            self._load_workspace(self._workspaces[pid])

    def _refresh_env_indicator(self) -> None:
        env_path = self._project_root() / ".env"
        has_gateway = False
        if env_path.is_file():
            try:
                content = env_path.read_text(encoding="utf-8", errors="ignore")
                has_gateway = (
                    "VIDEO_GATEWAY_BASE_URL=" in content
                    and "VIDEO_GATEWAY_API_KEY=" in content
                )
            except OSError:
                pass
        if has_gateway:
            self.env_status_label.setText("✅ 已检测到 .env 视频网关")
            self.env_status_label.setObjectName("BadgeVisible")
        else:
            self.env_status_label.setText("未配置 .env 视频网关（可仅用静态底图构建）")
            self.env_status_label.setObjectName("BadgeHidden")
        style = self.env_status_label.style()
        if style is not None:
            style.unpolish(self.env_status_label)
            style.polish(self.env_status_label)

    def _load_workspace(self, ws: WorkspaceDescriptor) -> None:
        self._current_ws = ws

        # Step 1: profile & raw photos
        self.meta_name_edit.setText(ws.pet_name)
        self.meta_breed_edit.setText(str(ws.meta.get("breed", "")))
        self.meta_appearance_edit.setText(str(ws.meta.get("appearance_prompt", "")))

        raw_images = list_media_files(ws.raw_dir, IMAGE_EXTS)
        raw_videos = list_media_files(ws.raw_dir, VIDEO_EXTS)
        self.raw_count_label.setText(
            f"参考图 {len(raw_images)} 张"
            + (f" · 视频 {len(raw_videos)} 段" if raw_videos else "")
        )
        self._clear_layout(self.raw_thumbs_row)
        for img_path in raw_images[:8]:
            thumb = QLabel()
            thumb.setFixedSize(56, 56)
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            thumb.setStyleSheet(
                "background: #FAF6F0; border: 1px solid #E2D5C5; border-radius: 8px;"
            )
            thumb.setToolTip(img_path.name)
            pm = QPixmap(str(img_path))
            if not pm.isNull():
                thumb.setPixmap(
                    pm.scaled(
                        52,
                        52,
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
            self.raw_thumbs_row.addWidget(thumb)
        if not raw_images:
            hint = QLabel("尚未放入参考图 — 可点击右上角「导入参考图」，或直接把照片发给 AI 助手生成。")
            hint.setObjectName("MutedText")
            self.raw_thumbs_row.addWidget(hint)
        elif len(raw_images) > 8:
            more = QLabel(f"+{len(raw_images) - 8} 张")
            more.setObjectName("MutedText")
            self.raw_thumbs_row.addWidget(more)
        self.raw_thumbs_row.addStretch(1)

        # Step 2: pose checklist grid
        self._clear_layout(self.pose_grid)
        ready_poses = 0
        for idx, (pose_key, pose_label, required) in enumerate(PIPELINE_POSE_KEYS):
            img_file = find_pose_image(ws.generated_dir, pose_key)
            if img_file is not None:
                ready_poses += 1
            cell = QFrame()
            cell.setObjectName("PoseCellReady" if img_file else "PoseCellMissing")
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(8, 6, 8, 6)
            cell_layout.setSpacing(8)

            thumb = QLabel()
            thumb.setFixedSize(38, 38)
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if img_file is not None:
                pm = QPixmap(str(img_file))
                if not pm.isNull():
                    thumb.setPixmap(
                        pm.scaled(
                            36,
                            36,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
            else:
                thumb.setText("○")
                thumb.setStyleSheet("color: #B4A596; font-size: 16px;")
            cell_layout.addWidget(thumb)

            text_col = QVBoxLayout()
            text_col.setSpacing(1)
            k_lbl = QLabel(f"{pose_key}")
            k_lbl.setStyleSheet("font-weight: 700; font-size: 12px;")
            text_col.addWidget(k_lbl)
            sub_tag = "已就绪" if img_file else ("必填" if required else "彩蛋/可选")
            d_lbl = QLabel(f"{pose_label} · {sub_tag}")
            d_lbl.setObjectName("MutedText")
            text_col.addWidget(d_lbl)
            cell_layout.addLayout(text_col, 1)

            self.pose_grid.addWidget(cell, idx // 3, idx % 3)

        self.pose_summary_label.setText(f"{ready_poses} / {len(PIPELINE_POSE_KEYS)} 姿势已就绪")

        # Step 3: video checkboxes status
        for st, cb in self._video_checks.items():
            vid = find_video_file(ws.videos_dir, st)
            cb.setText(f"{st} (已有)" if vid is not None else st)

        # Step 4: manifest & contact sheet status
        if ws.has_manifest:
            self.manifest_status_label.setText("✅ 已构建 manifest.json")
            self.manifest_status_label.setObjectName("BadgeVisible")
        else:
            self.manifest_status_label.setText("尚未构建")
            self.manifest_status_label.setObjectName("BadgeHidden")
        style = self.manifest_status_label.style()
        if style is not None:
            style.unpolish(self.manifest_status_label)
            style.polish(self.manifest_status_label)
        self.preview_sheet_btn.setEnabled(ws.contact_sheet_path.is_file())

    @staticmethod
    def _clear_layout(layout: QHBoxLayout | QGridLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def open_new_workspace_dialog(self) -> None:
        dlg = NewPetDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        vals = dlg.values()
        try:
            ws = create_pet_workspace(
                self._assets_dir(),
                pet_id=vals["pet_id"],
                pet_name=vals["pet_name"],
                breed=vals["breed"],
                appearance_prompt=vals["appearance_prompt"],
                notes=vals["notes"],
            )
        except ValueError as exc:
            QMessageBox.warning(self, "创建失败", str(exc))
            return
        self.refresh_workspaces(prefer_pet_id=ws.pet_id)
        self._append_log(f"[workspace] 已创建猫咪工作区：{ws.pet_name} ({ws.pet_id}) -> {ws.root_dir}")

    def _save_current_meta(self) -> None:
        if self._current_ws is None:
            return
        meta = load_pet_meta(self._current_ws.root_dir)
        meta["pet_id"] = self._current_ws.pet_id
        meta["pet_name"] = self.meta_name_edit.text().strip() or self._current_ws.pet_name
        meta["breed"] = self.meta_breed_edit.text().strip()
        meta["appearance_prompt"] = self.meta_appearance_edit.text().strip()
        save_pet_meta(self._current_ws.root_dir, meta)
        self._append_log(f"[meta] 已保存 {self._current_ws.meta_path}")
        self.refresh_workspaces(prefer_pet_id=self._current_ws.pet_id)

    def _open_current_workspace_dir(self) -> None:
        if self._current_ws is not None:
            _open_folder(self._current_ws.root_dir)

    def _import_raw_photos(self) -> None:
        if self._current_ws is None:
            return
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择猫咪参考照片或视频",
            str(self._project_root()),
            "媒体文件 (*.jpg *.jpeg *.png *.webp *.mp4 *.mov);;所有文件 (*.*)",
        )
        if not files:
            return
        self._current_ws.raw_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        for src_str in files:
            src = Path(src_str)
            if src.is_file():
                shutil.copy2(src, self._current_ws.raw_dir / src.name)
                copied += 1
        self._append_log(f"[import] 已导入 {copied} 个参考文件至 {self._current_ws.raw_dir}")
        self.refresh_workspaces(prefer_pet_id=self._current_ws.pet_id)

    def _import_generated_poses(self) -> None:
        if self._current_ws is None:
            return
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择写实姿势底图（请按 stand/walk/patpat/... 命名）",
            str(self._current_ws.generated_dir),
            "图片文件 (*.jpg *.jpeg *.png *.webp);;所有文件 (*.*)",
        )
        if not files:
            return
        self._current_ws.generated_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        for src_str in files:
            src = Path(src_str)
            if src.is_file():
                shutil.copy2(src, self._current_ws.generated_dir / src.name)
                copied += 1
        self._append_log(f"[import] 已导入 {copied} 张姿势底图至 {self._current_ws.generated_dir}")
        self.refresh_workspaces(prefer_pet_id=self._current_ws.pet_id)

    def _copy_ai_prompt_checklist(self) -> None:
        if self._current_ws is None:
            return
        ws = self._current_ws
        raw_files = list_media_files(ws.raw_dir, IMAGE_EXTS | VIDEO_EXTS)
        files_text = "\n".join(f"- {p}" for p in raw_files) if raw_files else "- （请在聊天中直接附上参考照片）"
        prompt = (
            f"请帮我为新桌面宠物「{ws.pet_name}」（工作区 ID: `{ws.pet_id}`）生成全套写实动作素材：\n"
            f"- 品种/花色：{self.meta_breed_edit.text().strip() or '见参考图'}\n"
            f"- 外观锁定：{self.meta_appearance_edit.text().strip() or '严格按参考图锁定五官、花纹与尾巴'}\n"
            f"- 输出底图目录：`{ws.generated_dir}`（统一平视视角 + #888888 纯灰无缝棚拍背景，生成 stand/walk/patpat/sleep/drag/fall/feed/sulk 及 easter_pillow/easter_belly/easter_sploot）\n"
            f"- 参考文件：\n{files_text}\n"
            f"- 底图完成后继续运行 `pipeline.generate_videos --pet-id {ws.pet_id}` 与 `pipeline.build_assets --pet-id {ws.pet_id}` 构建透明序列帧。"
        )
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(prompt)
        self._append_log("[prompt] 已复制 AI 生成清单到剪贴板，可直接粘贴发给 AI 助手。")
        self.runner_status_label.setText("✅ 已复制 AI 生成清单到剪贴板")

    def _build_python_command(self, module_args: list[str], *, extra_pipeline: bool = False) -> tuple[str, list[str]]:
        uv_exe = shutil.which("uv")
        if uv_exe:
            args = ["run"]
            if extra_pipeline:
                args.extend(["--extra", "pipeline"])
            args.extend(["python", "-m", *module_args])
            return uv_exe, args
        return sys.executable, ["-m", *module_args]

    def _start_pipeline_command(self, kind: str, program: str, args: list[str]) -> None:
        if _is_frozen():
            QMessageBox.information(
                self,
                "独立版提示",
                "当前为免安装独立运行版（未内置 rembg 抠图引擎）。\n"
                "你可以在源码开发态（uv run python -m app.main）中直接运行生成流水线，或把参考图发给 AI 助手生成。",
            )
            return
        if self._process is not None and self._process.state() != QProcess.ProcessState.NotRunning:
            QMessageBox.warning(self, "任务运行中", "请先等待当前流水线任务完成或点击停止。")
            return

        self._running_kind = kind
        proc = QProcess(self)
        proc.setWorkingDirectory(str(self._project_root()))
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(self._on_process_output)
        proc.finished.connect(self._on_process_finished)
        self._process = proc

        self._set_running_ui(True, f"正在运行：{kind}...")
        self._append_log(f"\n$ {program} {' '.join(args)}")
        proc.start(program, args)

    def _run_generate_videos(self) -> None:
        if self._current_ws is None:
            return
        self._save_current_meta()
        states = [st for st, cb in self._video_checks.items() if cb.isChecked()]
        if not states:
            QMessageBox.warning(self, "未选择动作", "请至少勾选一个需要生成视频的状态。")
            return
        cmd_args = [
            "pipeline.generate_videos",
            "--pet-id",
            self._current_ws.pet_id,
            "--states",
            ",".join(states),
            "--model",
            self.vid_model_edit.text().strip() or "wan3.0-prime",
            "--resolution",
            self.vid_res_combo.currentText(),
        ]
        if self.vid_force_cb.isChecked():
            cmd_args.append("--force")
        prog, args = self._build_python_command(cmd_args, extra_pipeline=False)
        self._start_pipeline_command(f"视频生成 ({self._current_ws.pet_name})", prog, args)

    def _run_build_assets(self) -> None:
        if self._current_ws is None:
            return
        self._save_current_meta()
        cmd_args = [
            "pipeline.build_assets",
            "--pet-id",
            self._current_ws.pet_id,
            "--walk-facing",
            self.walk_facing_combo.currentText(),
        ]
        matting = self.matting_combo.currentData()
        if isinstance(matting, str) and matting:
            cmd_args.extend(["--alpha-matting", matting])
        if self.skip_rembg_cb.isChecked():
            cmd_args.append("--skip-rembg")
        only_states = self.only_states_edit.text().strip()
        if only_states:
            cmd_args.extend(["--states", only_states])
        prog, args = self._build_python_command(
            cmd_args,
            extra_pipeline=not self.skip_rembg_cb.isChecked(),
        )
        self._start_pipeline_command(f"素材构建 ({self._current_ws.pet_name})", prog, args)

    def _stop_process(self) -> None:
        if self._process is not None and self._process.state() != QProcess.ProcessState.NotRunning:
            self._process.kill()
            self._append_log("[pipeline] 已手动停止当前任务。")

    def _on_process_output(self) -> None:
        if self._process is None:
            return
        raw = bytes(self._process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if raw:
            self._append_log(raw.rstrip("\r\n"))

    def _on_process_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        self._on_process_output()
        ok = exit_code == 0
        self._set_running_ui(
            False,
            f"✅ 完成：{self._running_kind}" if ok else f"❌ 失败 (退出码 {exit_code})：{self._running_kind}",
        )
        ws_id = self._current_ws.pet_id if self._current_ws else None
        self.refresh_workspaces(prefer_pet_id=ws_id)
        if ok and ws_id and self._running_kind.startswith("素材构建"):
            self.pet_manager.reload_pets(auto_show_new=True)
            self.pet_ready_requested.emit(ws_id)

    def _set_running_ui(self, running: bool, status_text: str) -> None:
        self.runner_status_label.setText(f"流水线状态：{status_text}")
        self.run_video_btn.setEnabled(not running)
        self.run_build_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)

    def _append_log(self, text: str) -> None:
        self.log_console.appendPlainText(text)
        bar = self.log_console.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())

    def _preview_contact_sheet(self) -> None:
        if self._current_ws is None or not self._current_ws.contact_sheet_path.is_file():
            return
        dlg = ContactSheetDialog(
            self._current_ws.contact_sheet_path,
            f"{self._current_ws.pet_name} · 验收拼图 (contact_sheet.png)",
            self,
        )
        dlg.exec()

    def _reload_into_desktop(self) -> None:
        added, updated = self.pet_manager.reload_pets(auto_show_new=True)
        if self._current_ws and self._current_ws.pet_id in self.pet_manager.windows:
            self.pet_manager.set_pet_visible(self._current_ws.pet_id, True)
        msg = f"已刷新桌宠列表（新增 {len(added)} 只，更新 {len(updated)} 只）"
        self._append_log(f"[desktop] {msg}")
        self.runner_status_label.setText(f"✅ {msg}")


class PetCenterWindow(QMainWindow):
    """Unified '猫咪中心' window containing Pet Management & Generation Pipeline tabs."""

    def __init__(
        self,
        pet_manager: PetManager,
        *,
        app_icon: QIcon | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.pet_manager = pet_manager
        self._force_closing: bool = False
        self.setWindowTitle(f"{APP_CENTER_TITLE} · 多猫管理与生成流水线")
        self.resize(980, 740)
        self.setMinimumSize(860, 600)
        if app_icon is not None:
            self.setWindowIcon(app_icon)

        font = QFont(_default_ui_font_family(), 10)
        self.setFont(font)
        self.setStyleSheet(CENTER_STYLESHEET)

        central = QWidget()
        central.setObjectName("CentralRoot")
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.tabs = QTabWidget()
        self.management_page = PetManagementPage(pet_manager, self)
        self.pipeline_page = PipelineStudioPage(pet_manager, self)

        self.tabs.addTab(self.management_page, "🐱 猫咪管理")
        self.tabs.addTab(self.pipeline_page, "🛠️ 生成流水线")
        root.addWidget(self.tabs, 1)

        self.management_page.open_pipeline_for_pet.connect(self.open_pipeline_tab)
        self.management_page.open_new_pet_in_pipeline.connect(self._open_pipeline_and_create)
        self.pipeline_page.pet_ready_requested.connect(lambda _pid: self.management_page.rebuild_cards())

        self.setCentralWidget(central)

    def _bring_to_front(self) -> None:
        if self.isMinimized():
            self.setWindowState(
                (self.windowState() & ~Qt.WindowState.WindowMinimized)
                | Qt.WindowState.WindowActive
            )
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32" and not _is_headless_qt():
            try:
                import ctypes
                from ctypes import wintypes

                hwnd = int(self.winId())
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.IsIconic.argtypes = [wintypes.HWND]
                user32.IsIconic.restype = wintypes.BOOL
                user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
                user32.ShowWindow.restype = wintypes.BOOL
                user32.SetWindowPos.argtypes = [
                    wintypes.HWND,
                    wintypes.HWND,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_int,
                    wintypes.UINT,
                ]
                user32.SetWindowPos.restype = wintypes.BOOL
                user32.BringWindowToTop.argtypes = [wintypes.HWND]
                user32.BringWindowToTop.restype = wintypes.BOOL
                user32.SetForegroundWindow.argtypes = [wintypes.HWND]
                user32.SetForegroundWindow.restype = wintypes.BOOL

                sw_restore = 9
                hwnd_topmost = ctypes.c_void_p(-1)
                hwnd_notopmost = ctypes.c_void_p(-2)
                swp_flags = 0x0002 | 0x0001 | 0x0040  # NOMOVE | NOSIZE | SHOWWINDOW
                if user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, sw_restore)
                # Pulse TOPMOST -> NOTOPMOST using 64-bit HWND argtypes so Windows reliably
                # surfaces the window above maximized apps when opened from the system tray.
                user32.SetWindowPos(hwnd, hwnd_topmost, 0, 0, 0, 0, swp_flags)
                user32.SetWindowPos(hwnd, hwnd_notopmost, 0, 0, 0, 0, swp_flags)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

    def open_management_tab(self) -> None:
        self.management_page.rebuild_cards()
        self.tabs.setCurrentIndex(0)
        self._bring_to_front()

    def open_pipeline_tab(self, pet_id: str | None = None) -> None:
        self.pipeline_page.refresh_workspaces(prefer_pet_id=pet_id)
        self.tabs.setCurrentIndex(1)
        self._bring_to_front()

    def _open_pipeline_and_create(self) -> None:
        self.open_pipeline_tab()
        self.pipeline_page.open_new_workspace_dialog()

    def force_close(self) -> None:
        """Close the window unconditionally during application shutdown (never veto app.quit)."""
        self._force_closing = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._force_closing:
            event.accept()
            return
        # Hide instead of quitting so desktop pets keep running in the background
        event.ignore()
        self.hide()
