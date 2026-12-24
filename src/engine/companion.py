"""Additive PySide6 companion layer over the unchanged existing WorkBuddy engine."""
from __future__ import annotations

import math
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QPoint, QRectF, QUrl
from PySide6.QtGui import QPainter, QColor, QPixmap, QImage, QFont, QFontDatabase, QDesktopServices, QPen
from PySide6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QTextBrowser, QListWidget, QTabWidget, QWidget, QCheckBox,
    QDoubleSpinBox, QFormLayout, QMessageBox,
)

from . import legacy_runtime as legacy
from .core import LocalStore, Pocket, Mood, Motion, safe_url
from .content import ITEMS
from .integration import set_autostart, restore_autostart

STYLE = """
QDialog { background: #f4f7f9; color: #182c3a; }
QWidget { font-family: 'Microsoft YaHei UI'; font-size: 12px; color: #233a49; }
QLabel#eyebrow { color: #168980; font-size: 10px; font-weight: 700; }
QLabel#heading { font-size: 21px; font-weight: 700; color: #173845; }
QLabel#muted { color: #657888; font-size: 11px; }
QPushButton { background: #e6eeef; border: 0; border-radius: 9px; padding: 9px 12px; }
QPushButton:hover { background: #d6e8e6; }
QPushButton#primary { background: #157f78; color: white; font-weight: 700; }
QPushButton#primary:hover { background: #116c66; }
QPushButton#close { background: transparent; padding: 4px; color: #6c7e8c; }
QTextBrowser { background: white; border: 1px solid #e2e8eb; border-radius: 12px; padding: 12px; font-size: 14px; }
QComboBox,QDoubleSpinBox { background: white; border: 1px solid #d8e1e5; border-radius: 7px; padding: 7px; }
QListWidget { background: white; border: 1px solid #e2e8eb; border-radius: 10px; padding: 4px; }
QListWidget::item { padding: 9px; border-bottom: 1px solid #eff3f4; }
QListWidget::item:selected { background: #dceeea; color: #173845; }
QTabWidget::pane { border: 0; }
QTabBar::tab { padding: 7px 10px; color: #687d88; background: #edf2f4; border: 0; }
QTabBar::tab:selected { color: #137f77; background: #f4f7f9; border-bottom: 2px solid #137f77; }
QCheckBox { spacing: 8px; padding: 3px; }
"""


def configure_fonts():
    # Qt's offscreen platform has no Windows font discovery; explicitly register UI fonts.
    import os
    font_dir = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    if QApplication.platformName() == "offscreen":
        for filename in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "seguisym.ttf"):
            path = font_dir / filename
            if path.exists():
                QFontDatabase.addApplicationFont(str(path))
    QApplication.setFont(QFont("Microsoft YaHei", 9))

# Atlas references are real poses, not aliases to nonexistent artwork.
# (atlas key, [(row,col),...], seconds). Single pose clips use breathing/motion.
CLIPS = {
    "happy": ("companion", [(1, i) for i in range(4)], 2.0),
    "wave": ("companion", [(1, i) for i in range(4)], 2.0),
    "drowsy": ("companion", [(2, 0)], 3.0),
    "yawn": ("companion", [(2, 0), (2, 1), (2, 1), (2, 0)], 3.0),
    "stretch": ("companion", [(2, 0), (2, 2), (2, 2), (2, 0)], 3.0),
    "sleep": ("companion", [(2, 3)], 9.0),
    "book": ("companion", [(3, 0)], 6.0),
    "coffee": ("companion", [(3, 1)], 5.0),
    "umbrella": ("companion", [(3, 2)], 6.0),
    "phone": ("companion", [(3, 3)], 6.0),
    "jump": ("motion", [(0, i) for i in range(4)], 1.4),
    "dance": ("motion", [(1, i) for i in [0, 1, 2, 3, 1, 0, 2, 3]], 3.8),
    "angry": ("motion", [(2, 0)], 3.5),
    "shy": ("motion", [(2, 1)], 3.0),
    "surprised": ("motion", [(2, 2)], 2.5),
    "sad": ("motion", [(2, 3)], 3.5),
    "sunglasses": ("motion", [(3, 0)], 5.0),
    "cat": ("motion", [(3, 1)], 6.0),
    "sit": ("motion", [(3, 2)], 7.0),
    "curious": ("motion", [(3, 3)], 4.0),
}
ACTION_NAMES = {
    "wave": "挥手", "jump": "跳跃", "dance": "跳舞", "happy": "开心", "angry": "生气",
    "shy": "害羞", "surprised": "惊讶", "sad": "委屈", "curious": "张望 / 发呆",
    "stretch": "伸懒腰", "yawn": "打哈欠", "drowsy": "犯困", "sleep": "睡觉", "sit": "坐下",
    "book": "看书", "coffee": "喝咖啡", "umbrella": "撑伞", "phone": "手机", "cat": "小猫", "sunglasses": "墨镜",
}


class Atlas:
    def __init__(self, path):
        self.image = QImage(str(path))
        self.path = Path(path)
        if self.image.isNull() or not self.image.hasAlphaChannel():
            raise ValueError(f"增强素材缺失或不是透明图：{path}")
        self.frames = {}
        self.metrics = {}
        rgba = self.image.convertToFormat(QImage.Format_RGBA8888)
        pixels = bytes(rgba.constBits())
        stride = rgba.bytesPerLine()
        row_coverage = [sum(alpha > 128 for alpha in pixels[y * stride + 3:y * stride + rgba.width() * 4:4])
                        for y in range(rgba.height())]
        # Generated atlases have real transparent gutters, but they need not be perfectly equal.
        # Locate the gutter near each expected division instead of cutting through neighboring feet.
        cuts = [0]
        for division in range(1, 4):
            center = round(division * rgba.height() / 4)
            margin = round(rgba.height() / 24)
            lo, hi = center - margin, center + margin
            minimum = min(row_coverage[lo:hi + 1])
            if minimum != 0:
                raise ValueError(f"动作表第 {division} 行之间没有透明间隔：{path}")
            runs = []
            start = None
            for y in range(lo, hi + 2):
                if y <= hi and row_coverage[y] == 0:
                    if start is None:
                        start = y
                elif start is not None:
                    runs.append((start, y - 1))
                    start = None
            start, end = max(runs, key=lambda run: run[1] - run[0])
            cuts.append(round((start + end) / 2))
        cuts.append(rgba.height())
        self.row_cuts = cuts
        for row in range(4):
            for col in range(4):
                x0, x1 = round(col * self.image.width() / 4), round((col + 1) * self.image.width() / 4)
                y0, y1 = cuts[row], cuts[row + 1]
                frame = self.image.copy(x0, y0, x1 - x0, y1 - y0)
                pix = QPixmap.fromImage(frame)
                self.frames[row, col] = pix
                body_rows = [y for y in range(y0, y1) if
                             any(pixels[y * stride + x * 4 + 3] > 128 for x in range(x0, x1))]
                if not body_rows:
                    raise ValueError(f"空动作格：{row},{col} · {path}")
                base_y = max(body_rows) - y0 + 1
                self.metrics[pix.cacheKey()] = (frame.width() / 2, base_y, rgba.width() / 4)
        self.image = QImage()  # Cached cells make the full decoded atlas redundant.

    def frame(self, row, col):
        return self.frames[row, col]


def panel_position(panel, pet):
    area = (pet.screen() or QApplication.primaryScreen()).availableGeometry()
    x = pet.x() - panel.width() - 14
    if x < area.left():
        x = pet.x() + pet.width() + 14
    panel.move(max(area.left(), min(x, area.right() - panel.width() + 1)),
               max(area.top(), min(pet.y() - 80, area.bottom() - panel.height() + 1)))


class PocketPanel(QDialog):
    def __init__(self, pet):
        super().__init__(pet, Qt.Tool | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.pet, self.item = pet, None
        self.setStyleSheet(STYLE)
        self.setWindowTitle("Jett · 神秘口袋")
        self.setFixedSize(420, 550)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        top = QHBoxLayout()
        eyebrow = QLabel("JETT  /  POCKET OF POSSIBILITIES")
        eyebrow.setObjectName("eyebrow")
        top.addWidget(eyebrow)
        close = QPushButton("×")
        close.setObjectName("close")
        close.clicked.connect(self.hide)
        top.addWidget(close)
        layout.addLayout(top)
        heading = QLabel("今天，拆一份小惊喜")
        heading.setObjectName("heading")
        layout.addWidget(heading)
        self.status = QLabel(f"{len(ITEMS)} 张本地卡片 · 一轮内不重复")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        chooser = QHBoxLayout()
        self.category = QComboBox()
        self.category.addItems(["全部"] + pet.pocket.categories)
        chooser.addWidget(self.category)
        generate = QPushButton("再开一袋")
        generate.setObjectName("primary")
        generate.clicked.connect(self.generate)
        chooser.addWidget(generate)
        layout.addLayout(chooser)
        self.tabs = QTabWidget()
        self.body = QTextBrowser()
        self.body.setOpenLinks(False)
        self.body.anchorClicked.connect(self.open_link)
        self.tabs.addTab(self.body, "惊喜卡片")
        self.history = QListWidget()
        self.favorites = QListWidget()
        self.history.itemClicked.connect(lambda entry: self.select_saved(entry, False))
        self.favorites.itemClicked.connect(lambda entry: self.select_saved(entry, True))
        self.tabs.addTab(self.history, "历史")
        self.tabs.addTab(self.favorites, "收藏")
        layout.addWidget(self.tabs, 1)
        row = QHBoxLayout()
        self.favorite = QPushButton("☆ 收藏")
        self.favorite.clicked.connect(self.toggle_favorite)
        copy = QPushButton("复制")
        copy.clicked.connect(self.copy_item)
        self.answer = QPushButton("看提示 / 答案")
        self.answer.clicked.connect(self.reveal)
        for button in (self.favorite, copy, self.answer):
            row.addWidget(button)
        layout.addLayout(row)
        footer = QLabel("资料卡显示来源与核验日；原创练习、故事和娱乐签均明确标记。")
        footer.setObjectName("muted")
        footer.setWordWrap(True)
        layout.addWidget(footer)

    def open_link(self, url):
        if safe_url(url.toString()):
            QDesktopServices.openUrl(url)

    def generate(self):
        try:
            item = self.pet.pocket.draw(self.category.currentText())
        except (OSError, ValueError) as exc:
            self.status.setText(f"未能保存这张卡片：{exc}")
            return
        self.show_item(item)
        self.refresh_lists()
        self.tabs.setCurrentIndex(0)
        self.pet.play(item["action"])
        self.pet.mood.interact("pocket", time.monotonic())
        self.pet.feedback_sound()

    def show_item(self, item):
        import html
        self.item = item
        esc = html.escape
        source = item.get("source", "")
        foot = (f'<p style="color:#6c7d88;font-size:11px">来源：<a href="{esc(source)}">打开原始资料</a>'
                f'<br>核验：{esc(item.get("verified_at", ""))} · 离线资料，非实时信息</p>') if safe_url(source) else ""
        self.body.setHtml(f'<p style="color:#168980;font-size:11px">{esc(item["category"])} · {esc(item.get("kind", ""))}</p>'
                          f'<h2 style="color:#173845">{esc(item["title"])}</h2><p>{esc(item["text"]).replace(chr(10), "<br>")}</p>{foot}')
        self.answer.setVisible(bool(item.get("answer")))
        self.favorite.setText("★ 已收藏" if item["id"] in self.pet.store.data["favorites"] else "☆ 收藏")
        self.status.setText(f'{item["category"]} · {item.get("drawn_at", "")[:16].replace("T", " ")}')

    def refresh_lists(self):
        self.history.clear()
        self.favorites.clear()
        for item in reversed(self.pet.store.data["history"]):
            self.history.addItem(f'[{item["category"]}] {item["title"]}')
        for item in self.pet.store.data["favorites"].values():
            self.favorites.addItem(f'[{item["category"]}] {item["title"]}')
        self.tabs.setTabText(1, f'历史 {len(self.pet.store.data["history"])}')
        self.tabs.setTabText(2, f'收藏 {len(self.pet.store.data["favorites"])}')

    def select_saved(self, entry, favorite):
        items = list(self.pet.store.data["favorites"].values()) if favorite else list(reversed(self.pet.store.data["history"]))
        widget = self.favorites if favorite else self.history
        self.show_item(items[widget.row(entry)])
        self.tabs.setCurrentIndex(0)

    def toggle_favorite(self):
        if not self.item:
            return
        try:
            self.pet.store.toggle_favorite(self.item)
        except OSError as exc:
            self.status.setText(f"收藏保存失败：{exc}")
            return
        self.show_item(self.item)
        self.refresh_lists()

    def copy_item(self):
        if self.item:
            item = self.item
            QApplication.clipboard().setText(f'{item["title"]}\n{item["text"]}\n{item.get("source", "")}')
            self.status.setText("已复制到剪贴板")

    def reveal(self):
        if self.item and self.item.get("answer"):
            import html
            self.body.append("<hr><b>提示 / 答案</b><p>" + html.escape(self.item["answer"]) + "</p>")
            self.answer.setVisible(False)


class SettingsPanel(QDialog):
    def __init__(self, pet):
        super().__init__(pet, Qt.Tool | Qt.WindowStaysOnTopHint)
        self.pet = pet
        self.setWindowTitle("Jett · 偏好设置")
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(400)
        layout = QVBoxLayout(self)
        title = QLabel("让 Jett 配合你的节奏")
        title.setObjectName("heading")
        layout.addWidget(title)
        form = QFormLayout()
        self.controls = {}
        prefs = pet.store.prefs
        for key, label, minimum, maximum in [("scale", "大小", .55, 1.8), ("opacity", "透明度", .25, 1.0)]:
            box = QDoubleSpinBox()
            box.setRange(minimum, maximum)
            box.setSingleStep(.05)
            box.setValue(prefs[key])
            self.controls[key] = box
            form.addRow(label, box)
        for key, label, options in [("skin", "皮肤", [("精致伴侣", "companion"), ("原像素角色", "original")]),
                                    ("frequency", "待机动作频率", [(s, s) for s in ["关闭", "低", "中", "高"]]),
                                    ("double_click", "双击动作", [("跳舞", "dance"), ("跳跃", "jump"), ("神秘口袋", "pocket")])]:
            if key=="double_click" and hasattr(pet,"open_chat"):
                form.addRow(label,QLabel("与捷风聊天（自动聚焦输入框）"));continue
            box = QComboBox()
            for text, value in options:
                box.addItem(text, value)
            box.setCurrentIndex(box.findData(prefs[key]))
            self.controls[key] = box
            form.addRow(label, box)
        layout.addLayout(form)
        if hasattr(pet,"open_ai_settings"):
            ai_button=QPushButton("AI 模型配置");ai_button.clicked.connect(pet.open_ai_settings);layout.addWidget(ai_button)
        for key, label in [("sound", "互动音效（默认静音）"), ("physics", "松手惯性与弹跳"),
                           ("edge_walk", "允许在任务栏上方短距离散步"),
                           ("window_attach", "允许吸附窗口顶边（只读取窗口边界）"),
                           ("study", "学习模式：安静看书，减少动作"), ("dnd", "勿扰：关闭主动气泡和音效"),
                           ("active_surprises", "允许偶尔主动展示惊喜（至少间隔 30 分钟）"),
                           ("autostart", "开机自启（仅当前用户，可关闭）"),
                           ("agent_links", "保留原工具状态联动（读取原有本地状态）")]:
            box = QCheckBox(label)
            box.setChecked(prefs[key])
            self.controls[key] = box
            layout.addWidget(box)
        note = QLabel("位置自动记忆。AI 需自行配置模型；仅在发送或测试时调用所选服务，不读取屏幕。" if hasattr(pet,"open_chat") else "位置自动记忆。第一阶段不访问网络、不调用模型，也不读取屏幕内容。天气与机会雷达将在下一阶段接入。")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        save = QPushButton("保存并应用")
        save.setObjectName("primary")
        save.clicked.connect(self.apply)
        layout.addWidget(save)

    def apply(self):
        changes = {}
        for key, widget in self.controls.items():
            changes[key] = (widget.isChecked() if isinstance(widget, QCheckBox) else
                            widget.currentData() if isinstance(widget, QComboBox) else widget.value())
        registry_changed = False
        previous_registry = None
        try:
            if changes["autostart"] != self.pet.store.prefs["autostart"]:
                previous_registry = set_autostart(changes["autostart"], self.pet.asset_dir.parents[1], self.pet.cfg.pet_dir)
                registry_changed = True
            self.pet.store.set_preferences(changes)
        except OSError as exc:
            if registry_changed:
                try:
                    restore_autostart(previous_registry)
                except OSError as restore_error:
                    self.status.setText(f"设置保存失败：{exc}；自启回滚失败：{restore_error}")
                    return
            self.status.setText(f"设置未保存：{exc}")
            return
        self.pet.apply_preferences()
        self.hide()


class Companion(legacy.PetWidget):
    def __init__(self, cfg, sheets, asset_dir, store):
        self.asset_dir = Path(asset_dir)
        self.store = store
        self.pocket = Pocket(store, ITEMS)
        self.mood = Mood()
        self.mood.last_interaction = time.monotonic()
        self._action = None
        self._action_start = 0.0
        self._action_end = 0.0
        self._motion = None
        self._walk_until = 0.0
        self._walk_direction = 1
        self._previous_pix = None
        self._fade_start = 0.0
        self._last_visual_key = None
        self._last_action_token = None
        self._panel = None
        self._settings = None
        self._ready = False
        self._last_idle_choice = None
        self._blink_start = 0.0
        self._next_blink = time.monotonic() + legacy.random.uniform(3, 7)
        self._click_pending = None
        self._double_click = False
        self._release_velocity = (0.0, 0.0)
        self._last_pointer = None
        self._last_head_move = 0.0
        self._last_active_surprise = time.monotonic()
        self._atlases = {}
        self.asset_warning = None
        try:
            self._atlases = {"companion": Atlas(asset_dir / "companion-atlas.png"),
                             "motion": Atlas(asset_dir / "motion-atlas-v2.png")}
        except ValueError as exc:
            self.asset_warning = str(exc)
            store.prefs["skin"] = "original"
        super().__init__(cfg, sheets)
        self._atlas_metrics = {key: value for atlas in self._atlases.values() for key, value in atlas.metrics.items()}
        self.setWindowFlag(Qt.Tool, True)
        self._ready = True
        # Use our idle scheduler; original engine remains available for agent status animations.
        self.idle_cycle_timer.stop()
        self._idle_nudge_timer.stop()
        self._visual_timer = QTimer(self)
        self._visual_timer.setTimerType(Qt.PreciseTimer)
        self._visual_timer.timeout.connect(self._visual_tick)
        self._visual_timer.start(66)
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self._idle_action)
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.timeout.connect(self._single_click)
        self._position_timer = QTimer(self)
        self._position_timer.setSingleShot(True)
        self._position_timer.timeout.connect(self.save_position)
        self._last_tick = time.monotonic()
        self.apply_preferences()
        self.set_state("idle", force=True)
        if store.prefs["position"]:
            self._clamp_to_screen(*store.prefs["position"])
        if self._tray:
            self._tray.contextMenu().insertAction(self._tray.contextMenu().actions()[0],
                                                  self._tray.contextMenu().addAction("神秘口袋", self.open_pocket))
        if store.warning or self.asset_warning:
            QTimer.singleShot(1000, lambda: self.show_message("Jett", store.warning or self.asset_warning))

    def apply_preferences(self):
        prefs = self.store.prefs
        self.cfg.display_scale = prefs["scale"]
        self.resize(round(self.cfg.frame_w * prefs["scale"]), round(self.cfg.frame_h * prefs["scale"]))
        self.setWindowOpacity(prefs["opacity"])
        self._clamp_to_screen()
        self._clear_attach()
        self._motion = None
        self._walk_until = 0
        self._action = None
        self.cfg.sit_enabled = prefs["window_attach"]
        timers = [self.poll_timer, self._recompute_timer, self._work_tracker_timer]
        timers.extend(getattr(self, name) for name in ("_ext_timer", "_hermes_timer", "_trae_timer") if hasattr(self, name))
        for timer in timers:
            if prefs["agent_links"]:
                timer.start()
            else:
                timer.stop()
        if not prefs["agent_links"]:
            self._wb_snap = self._ext_snap = self._hermes_snap = self._trae_snap = None
            self._agent_busy = False
            self.set_state("idle", force=True)
        self._schedule_companion_idle()
        self.update()

    def _clamp_to_screen(self, x=None, y=None):
        screens = QGuiScreens()
        target = QPoint(x if x is not None else self.x(), y if y is not None else self.y())
        screen = QApplication.screenAt(target + QPoint(self.width() // 2, self.height() // 2))
        area = (screen or self.screen() or screens[0]).availableGeometry()
        self.move(max(area.left(), min(target.x(), area.right() - self.width() + 1)),
                  max(area.top(), min(target.y(), area.bottom() - self.height() + 1)))

    def _schedule_idle_switch(self):
        if hasattr(self, "idle_cycle_timer"):
            self.idle_cycle_timer.stop()

    def _tick_idle_cycle(self):
        pass

    def _recompute_state(self):
        if not self._ready:
            return
        if self._dragging or self._motion or self._attached_hwnd or self._action or self._walk_until:
            return
        super()._recompute_state()

    def _next_frame(self):
        if self.current_state in self.cfg.idle_cycle:
            # Sequential idle frames replace random static jumps. Blinks have their own timing.
            self.frame_idx = 0
            return
        super()._next_frame()

    def play(self, action, duration=None):
        if action not in CLIPS:
            return
        self._walk_until = 0
        self._action = action
        self._action_start = time.monotonic()
        self._action_end = self._action_start + (duration or CLIPS[action][2])
        self._mark_interaction()
        self.update()

    def set_state(self, state, fallback="idle", force=False, repeat=1):
        # The original sit guard also blocked recovery after detachment.
        if getattr(self, "current_state", None) == "sit" and not getattr(self, "_attached_hwnd", None):
            self.current_state = "idle"
        super().set_state(state, fallback, force, repeat)

    def _schedule_companion_idle(self):
        frequency = self.store.prefs["frequency"]
        limits = {"低": (25, 55), "中": (12, 30), "高": (6, 15)}
        if frequency not in limits:
            self._idle_timer.stop()
            return
        lo, hi = limits[frequency]
        factor = 3 if self.store.prefs["study"] or self.store.prefs["dnd"] else 1
        self._idle_timer.start(round(legacy.random.uniform(lo, hi) * factor * 1000))

    def _idle_action(self):
        now = time.monotonic()
        if not self.isVisible() or self._dragging or self._motion or self._attached_hwnd or self._action or self._agent_busy:
            self._schedule_companion_idle()
            return
        prefs = self.store.prefs
        hour = datetime.now().hour
        choices = (["book"] if prefs["study"] else ["drowsy", "yawn", "sleep", "stretch"] if hour >= 22 or hour < 7 else
                   ["curious", "sit", "stretch", "coffee", "cat", "sunglasses", "wave"])
        choices = [s for s in choices if s != self._last_idle_choice] or choices
        action = legacy.random.choice(choices)
        self._last_idle_choice = action
        area = self.screen().availableGeometry()
        on_floor = abs(self.y() - (area.bottom() - self.height() + 1)) < 4
        if prefs["edge_walk"] and not prefs["study"] and not prefs["dnd"] and on_floor and legacy.random.random() < .2:
            self._walk_until = now + legacy.random.uniform(2, 5)
            self._walk_direction = legacy.random.choice([-1, 1])
            self.set_state("running-right" if self._walk_direction == 1 else "running-left", force=True)
        else:
            self.play(action)
        if (prefs["active_surprises"] and not prefs["dnd"] and not prefs["study"] and
                now - self._last_active_surprise >= 1800):
            self._last_active_surprise = now
            self.show_message("Jett", "口袋里攒了一点小惊喜。想看的时候，点我的 ✦ 就好。")
        self._schedule_companion_idle()

    def _current_pix(self, now):
        companion = self.store.prefs["skin"] == "companion" and bool(self._atlases)
        action = self._action
        if self._attached_hwnd and not action:
            action = "sit"
        if companion and action:
            atlas, frames, duration = CLIPS[action]
            fraction = max(0.0, min(.999, (now - self._action_start) / max(.1, self._action_end - self._action_start)))
            index = min(len(frames) - 1, int(fraction * len(frames)))
            if action == "sleep":
                index = 0
            return self._atlases[atlas].frame(*frames[index]), (atlas, frames[index])
        if not companion and action:
            # Original-skin interactions use existing original artwork; props require companion skin.
            mapped = {"happy": "waving", "wave": "waving", "jump": "jumping", "dance": "running",
                      "sad": "failed", "angry": "failed"}.get(action, "waiting")
            row, count, _ = self.cfg.layout[mapped]
            index = min(count - 1, int((now - self._action_start) * 6) % count)
            return self.sheets["default"].frame(row, index), ("original", mapped, row, index)
        if companion and self.current_state in ("idle", "review", "waving", "waiting", "thinking", "failed", "jumping", "running"):
            mapping = {"waving": ("companion", 1, self.frame_idx % 4), "failed": ("motion", 2, 3),
                       "thinking": ("motion", 3, 3), "waiting": ("motion", 3, 3),
                       "jumping": ("motion", 0, min(3, self.frame_idx)), "running": ("motion", 1, self.frame_idx % 4)}
            if self.current_state in mapping:
                key, row, col = mapping[self.current_state]
            else:
                key, row, col = "companion", 0, self._blink_frame(now)
                if self.store.prefs["study"]:
                    row, col = 3, 0
                elif self.mood.name == "困倦":
                    row, col = 2, 0
            return self._atlases[key].frame(row, col), (key, row, col)
        # Original sheet remains the source of walking and all original fallback states.
        row, count, _ = self.cfg.layout[self.current_state]
        col = min(self.frame_idx, count - 1)
        if self.current_state in self.cfg.idle_cycle:
            col = 2 if self._blink_frame(now) == 2 else 0
        # Extra fall art is absent for current Jett: never read phantom recovery frames.
        sheet = self.sheets.get(self.current_state, self.sheets["default"])
        return sheet.frame(row, col), ("original", self.current_state, row, col)

    def _blink_frame(self, now):
        if now >= self._next_blink:
            self._blink_start = now
            self._next_blink = now + legacy.random.uniform(3.5, 7.5)
        elapsed = now - self._blink_start
        return 1 if elapsed < .07 else 2 if elapsed < .16 else 3 if elapsed < .23 else 0

    def paintEvent(self, event):
        if not self._ready:
            return super().paintEvent(event)
        now = time.monotonic()
        pix, key = self._current_pix(now)
        token = (self.store.prefs["skin"], self._action or ("sit" if self._attached_hwnd else self.current_state))
        if key != self._last_visual_key or token != self._last_action_token:
            if self._last_visual_key and (self._last_visual_key[0] != key[0] or token != self._last_action_token):
                self._fade_start = now
                self._previous_pix = getattr(self, "_last_pix", None)
            self._last_visual_key = key
            self._last_action_token = token
            self._last_pix = pix
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.Antialiasing)
        breath = math.sin(now * 1.65) * .004
        angle = math.sin(now * 8) * 3 if self._dragging and self._drag_moved else 0
        if self._action == "dance":
            angle += math.sin((now - self._action_start) * 8) * 3
        jump = 0.0
        if self._action == "jump":
            fraction = (now - self._action_start) / CLIPS["jump"][2]
            jump = math.sin(min(1, max(0, fraction)) * math.pi) * self.height() * .07
        painter.save()
        painter.translate(self.width() / 2, self.height() * .94 - jump)
        painter.rotate(angle)
        painter.scale(1 - breath / 2, 1 + breath)
        painter.translate(-self.width() / 2, -self.height() * .94)
        target = QRectF(4, 4, self.width() - 8, self.height() - 8)
        fade = min(1, (now - self._fade_start) / .14)
        if self._previous_pix is not None and fade < 1:
            painter.setOpacity(1 - fade)
            self._draw_pix(painter, target, self._previous_pix)
        painter.setOpacity(fade if self._previous_pix is not None and fade < 1 else 1)
        self._draw_pix(painter, target, pix)
        painter.restore()
        # A tiny interface affordance on the pet opens the real surprise panel.
        painter.setPen(QPen(QColor("#d7ffef"), 1))
        painter.setBrush(QColor("#126d69"))
        painter.drawEllipse(self.pocket_rect())
        painter.setPen(QColor("#ffffff"))
        painter.setFont(QFont("Segoe UI Symbol", max(9, round(13 * self.store.prefs["scale"]))))
        painter.drawText(self.pocket_rect(), Qt.AlignCenter, "✦")

    def _draw_pix(self, painter, target, pix):
        metrics = self._atlas_metrics.get(pix.cacheKey())
        if metrics:
            center_x, base_y, nominal = metrics
            sx, sy = target.width() / nominal, target.height() / nominal
            # Keep uniform scale between cells and lock the body base at the original window anchor.
            rect = QRectF(target.center().x() - center_x * sx,
                          target.bottom() - base_y * sy,
                          pix.width() * sx, pix.height() * sy)
        else:
            rect = target
        painter.drawPixmap(rect, pix, QRectF(pix.rect()))

    def pocket_rect(self):
        size = max(20, round(25 * self.store.prefs["scale"]))
        return QRectF(self.width() - size - 4, self.height() - size - 6, size, size)

    def _visual_tick(self):
        now = time.monotonic()
        dt = min(.1, now - self._last_tick)
        self._last_tick = now
        if not self.isVisible():
            return
        target_interval = 33 if self._dragging or self._motion or self._walk_until or self._action else 66
        if self._visual_timer.interval() != target_interval:
            self._visual_timer.setInterval(target_interval)
        self.mood.tick(now, datetime.now().hour, self.store.prefs["study"])
        if self._action and now >= self._action_end:
            self._action = None
        if self._motion:
            area = self.screen().availableGeometry()
            bounds = (area.left(), area.top(), area.right() - self.width() + 1, area.bottom() - self.height() + 1)
            if self._motion.step(dt, bounds):
                self.play("jump", .45)
            self.move(round(self._motion.x), round(self._motion.y))
            if not self._motion.active:
                self._motion = None
                self.set_state("idle", force=True)
                self._position_timer.start(400)
        if self._walk_until:
            if now >= self._walk_until:
                self._walk_until = 0
                self.set_state("idle", force=True)
                self._position_timer.start(400)
            else:
                area = self.screen().availableGeometry()
                new_x = self.x() + self._walk_direction * max(1, round(30 * dt))
                if new_x < area.left() or new_x + self.width() > area.right():
                    self._walk_direction *= -1
                    self.set_state("running-right" if self._walk_direction == 1 else "running-left", force=True)
                self._clamp_to_screen(new_x, self.y())
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._click_timer.stop()
            self._double_click = False
            self._press_local = event.position()
            self._pocket_press = self.pocket_rect().contains(event.position())
            self._motion = None
            self._walk_until = 0
            self._action = None
            self._release_velocity = (0.0, 0.0)
            self._last_pointer = (event.globalPosition(), time.monotonic())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        now = time.monotonic()
        if self._dragging and event.buttons() & Qt.LeftButton:
            if self._last_pointer:
                point, timestamp = self._last_pointer
                dt = max(.008, now - timestamp)
                delta = event.globalPosition() - point
                vx, vy = self._release_velocity
                self._release_velocity = (.5 * vx + .5 * max(-800, min(800, delta.x() / dt)),
                                          .5 * vy + .5 * max(-650, min(650, delta.y() / dt)))
            self._last_pointer = (event.globalPosition(), now)
            super().mouseMoveEvent(event)
            if self._drag_moved:
                self.mood.interact("drag", now)
                if self._action != "surprised":
                    self.play("surprised", 60)
        elif event.position().y() < self.height() * .43 and now - self._last_head_move > 2:
            self._last_head_move = now
            self.mood.interact("head", now)
            self.play("happy")
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        moved = self._drag_moved
        self._dragging = False
        self._drag_origin = self._drag_start_pos = self._last_drag_x = None
        self._drag_moved = False
        if not self._double_click:
            self._action = None
        if moved:
            found = None
            if self.store.prefs["window_attach"]:
                try:
                    own = int(self.winId())
                    rect = legacy._win_rect(own)
                    found = legacy._find_top_edge_window((rect[0] + rect[2]) // 2, rect[3], own, 35)
                except (OSError, ValueError):
                    found = None
            if found:
                self._attach_to_window(*found)
                self.play("sit", 7)
            elif self.store.prefs["physics"]:
                vx, vy = self._release_velocity
                if self._last_pointer and time.monotonic() - self._last_pointer[1] > .12:
                    vx, vy = 0, 0
                self._motion = Motion(float(self.x()), float(self.y()), vx, max(-220, vy))
                self.play("surprised", 1.0)
            else:
                self.play("jump")
            self._position_timer.start(700)
        elif not self._double_click:
            self._click_pending = "pocket" if self._pocket_press else "head" if self._press_local.y() < self.height() * .43 else "poke"
            self._click_timer.start(QApplication.doubleClickInterval())
        self._release_velocity = (0.0, 0.0)
        event.accept()

    def _single_click(self):
        kind = self._click_pending
        if kind == "pocket":
            self.open_pocket()
            return
        mood = self.mood.interact(kind, time.monotonic())
        self.play("angry" if mood == "生气" else "happy" if kind == "head" else "curious")
        self.feedback_sound()

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        self._click_timer.stop()
        self._double_click = True
        self.mood.interact("dance", time.monotonic())
        action = self.store.prefs["double_click"]
        if action == "pocket":
            self.open_pocket()
        else:
            self.play(action)
        event.accept()

    def enterEvent(self, event):
        event.accept()

    def leaveEvent(self, event):
        event.accept()

    def _start_fall(self):
        if self.store.prefs["physics"]:
            self._motion = Motion(float(self.x()), float(self.y()))

    def _reposition_on_window(self):
        hwnd = self._attached_hwnd
        if not hwnd:
            return
        if not legacy._USER32.IsWindow(hwnd) or not legacy._USER32.IsWindowVisible(hwnd) or legacy._USER32.IsZoomed(hwnd):
            self._fall_from_sit()
            return
        left, top, right, bottom = legacy._win_rect(hwnd)
        if right - left < 10 or bottom - top < 10 or top < -30000:
            self._fall_from_sit()
            return
        dpr = self.devicePixelRatioF() or 1.0
        screen = self.screen()
        area = screen.availableGeometry()
        nx = left / dpr + self._attach_offset_x
        contact = self.height() - 4 if self.store.prefs["skin"] == "companion" else self.height()
        ny = top / dpr - contact
        if ny < area.top():
            self._fall_from_sit()
            return
        self._clamp_to_screen(round(nx), round(ny))

    def _attach_to_window(self, hwnd, top):
        # Original Jett lacks sit.webp. Keep attachment mechanics, draw our real seated pose.
        if "sit" not in self.cfg.layout:
            self.cfg.layout["sit"] = (0, 1, "loop")
        if not self.store.prefs["window_attach"]:
            self._start_fall()
            return
        left, _, _, _ = legacy._win_rect(hwnd)
        self._attached_hwnd = hwnd
        self._attach_offset_x = self.x() - left / (self.devicePixelRatioF() or 1.0)
        self._sit_hover = False
        self.set_state("sit", force=True)
        self._reposition_on_window()
        if self._attached_hwnd:
            self._attach_timer.start(33)

    def _clear_attach(self):
        self._attached_hwnd = None
        if hasattr(self, "_attach_timer"):
            self._attach_timer.stop()

    def _fall_from_sit(self):
        if self._attached_hwnd:
            self._clear_attach()
            self.set_state("idle", force=True)
            self._start_fall()

    def show_message(self, sender, text, contact=None):
        if self._ready and self.store.prefs["dnd"]:
            return
        super().show_message(sender, text, contact)

    def feedback_sound(self):
        if self.store.prefs["sound"] and not self.store.prefs["dnd"]:
            QApplication.beep()

    def open_pocket(self):
        if self._panel is None:
            self._panel = PocketPanel(self)
        self._panel.refresh_lists()
        panel_position(self._panel, self)
        self._panel.show()
        self._panel.raise_()
        if self._panel.item is None:
            self._panel.generate()

    def open_settings(self):
        if self._settings is not None:
            self._settings.close()
            self._settings.deleteLater()
        self._settings = SettingsPanel(self)
        self._settings.adjustSize()
        panel_position(self._settings, self)
        self._settings.show()

    def _show_menu(self, pos):
        menu = legacy.PetMenu(self)
        menu.setStyleSheet("QMenu{background:#f7fafb;color:#223c49;border:1px solid #dce5e8;padding:6px;}QMenu::item{padding:8px 18px;}QMenu::item:selected{background:#dceee9;}")
        title = menu.addAction("Jett · " + self.mood.name)
        title.setEnabled(False)
        menu.addAction("✦ 神秘口袋 / 收藏 / 历史", self.open_pocket)
        actions = menu.addMenu("动作与道具")
        for key, label in ACTION_NAMES.items():
            action = actions.addAction(label, lambda checked=False, selected=key: self.play(selected))
            if self.store.prefs["skin"] == "original" and key not in ("wave", "happy", "jump", "sad", "angry", "dance"):
                action.setEnabled(False)
                action.setToolTip("切换到精致伴侣皮肤后可用")
        menu.addAction("偏好设置", self.open_settings)
        for key, label in [("dnd", "勿扰"), ("study", "学习模式")]:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(self.store.prefs[key])
            action.triggered.connect(lambda checked, selected=key: self.quick_setting(selected, checked))
        menu.addSeparator()
        menu.addAction("原有功能菜单（工具状态 / 切换宠物）", lambda: super(Companion, self)._show_menu(pos))
        menu.addAction("隐藏 30 秒", self._hide_temp)
        if self._tray:
            menu.addAction("隐藏到托盘", self._hide_to_tray)
        menu.addAction("退出", QApplication.instance().quit)
        menu.exec(pos)

    def quick_setting(self, key, value):
        try:
            self.store.set_preferences({key: value})
            self.apply_preferences()
        except OSError as exc:
            QMessageBox.warning(self, "无法保存设置", str(exc))

    def save_position(self):
        if self._motion or self._dragging or self._walk_until:
            self._position_timer.start(1000)
            return
        try:
            self.store.set_preferences({"position": [self.x(), self.y()]})
        except OSError as exc:
            print("位置保存失败：", exc, flush=True)

    def _hide_temp(self):
        self._hide_panels()
        super()._hide_temp()

    def _hide_to_tray(self):
        self._hide_panels()
        super()._hide_to_tray()

    def _hide_panels(self):
        for panel in (self._panel, self._settings):
            if panel:
                panel.hide()

    def hideEvent(self, event):
        if hasattr(self, "_visual_timer"):
            self._visual_timer.stop()
            self.anim_timer.stop()
            self._attach_timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        if hasattr(self, "_visual_timer"):
            self._last_tick = time.monotonic()
            self._visual_timer.start(66)
            self.anim_timer.start()
            if self._attached_hwnd:
                self._attach_timer.start(33)
        super().showEvent(event)

    def closeEvent(self, event):
        self.save_position()
        self._hide_panels()
        super().closeEvent(event)


def QGuiScreens():
    return QApplication.screens()
