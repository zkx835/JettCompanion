"""Focused Qt keys and explicit opt-in RegisterHotKey; never a keyboard hook."""
from __future__ import annotations

import copy
import ctypes
import sys
from ctypes import wintypes
from PySide6.QtCore import Qt, QAbstractNativeEventFilter
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QApplication, QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                              QFormLayout, QKeySequenceEdit, QPushButton, QCheckBox,
                              QComboBox, QMessageBox)
from .animation_state import SKILLS, SKILL_NAMES, DEFAULT_SETTINGS
from .companion import STYLE, panel_position


def key_parts(text):
    sequence = QKeySequence(text, QKeySequence.PortableText)
    if sequence.count() != 1:
        raise ValueError('每个技能需要一个快捷键组合')
    combo = sequence[0]
    key, mods = int(combo.key()), combo.keyboardModifiers()
    if 65 <= key <= 90 or 48 <= key <= 57:
        vk = key
    elif int(Qt.Key_F1) <= key <= int(Qt.Key_F12):
        vk = 0x70 + key - int(Qt.Key_F1)
    else:
        raise ValueError('使用字母、数字或 F1–F12，可组合 Ctrl / Alt / Shift')
    supported = Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier
    if mods & ~supported:
        raise ValueError('只支持 Ctrl / Alt / Shift 组合')
    win_mods = (2 if mods & Qt.ControlModifier else 0) | (1 if mods & Qt.AltModifier else 0) | (4 if mods & Qt.ShiftModifier else 0)
    return combo.toCombined(), vk, win_mods, sequence.toString(QKeySequence.PortableText)


def validate_keys(mapping):
    if set(mapping) != set(SKILLS):
        raise ValueError('必须保留 C/Q/E/X 四个技能映射')
    cleaned = {k: key_parts(mapping[k])[3] for k in SKILLS}
    if len(set(cleaned.values())) != 4:
        raise ValueError('四个技能的快捷键不能重复')
    return cleaned


class GlobalHotkeys(QAbstractNativeEventFilter):
    def __init__(self, pet):
        super().__init__()
        self.pet = pet
        self.registered = {}
        QApplication.instance().installNativeEventFilter(self)

    def unregister(self):
        if sys.platform == 'win32':
            for identifier in self.registered:
                ctypes.windll.user32.UnregisterHotKey(None, identifier)
        self.registered.clear()

    def configure(self, settings):
        self.unregister()
        if not settings['enabled'] or not settings['global_keys'] or not self.pet.isVisible():
            return ''
        if sys.platform != 'win32':
            return '全局快捷键仅支持 Windows'
        try:
            keys = validate_keys(settings['keys'])
            for i, skill in enumerate(SKILLS):
                identifier = 0x6A40 + i
                _, vk, mods, label = key_parts(keys[skill])
                if not ctypes.windll.user32.RegisterHotKey(None, identifier, mods | 0x4000, vk):
                    raise OSError('快捷键已被其他程序占用：' + label)
                self.registered[identifier] = skill
        except (ValueError, OSError) as exc:
            self.unregister()
            return str(exc)
        return ''

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) in (b'windows_generic_MSG', b'windows_dispatcher_MSG'):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam in self.registered:
                self.pet.request_skill(self.registered[msg.wParam], source='manual')
                return True, 0
        return False, 0

    def close(self):
        self.unregister()
        QApplication.instance().removeNativeEventFilter(self)


class SkillPanel(QDialog):
    def __init__(self, pet):
        super().__init__(pet, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.pet = pet
        self.setWindowTitle('Jett · 技能与快捷键')
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        title = QLabel('捷风 · 技能控制')
        title.setObjectName('heading')
        bar.addWidget(title)
        close = QPushButton('×')
        close.clicked.connect(self.close)
        bar.addWidget(close)
        layout.addLayout(bar)
        text = QLabel('默认仅桌宠获得焦点时响应，Esc 退出。A+E 向左、D+E 向右；同时按 A/D 时先按者优先，A/D 不控制日常走路。Q/E 可即时叠加、连续多段跳和拖动挣脱。烟雾与飞刀释放后独立存在。自定义技能若占用 A/D，该键优先释放技能。普通单击仍是随机动作。')
        text.setWordWrap(True)
        layout.addWidget(text)
        self.enabled = QCheckBox('启用技能快捷键')
        self.enabled.setChecked(pet.skill_prefs.value['enabled'])
        layout.addWidget(self.enabled)
        form = QFormLayout()
        self.keys = {}
        for skill in SKILLS:
            edit = QKeySequenceEdit(QKeySequence(pet.skill_prefs.value['keys'][skill]))
            if hasattr(edit, 'setMaximumSequenceLength'):
                edit.setMaximumSequenceLength(1)
            self.keys[skill] = edit
            form.addRow(SKILL_NAMES[skill], edit)
        layout.addLayout(form)
        reset = QPushButton('恢复默认按键 C / Q / E / X')
        reset.clicked.connect(lambda: [self.keys[k].setKeySequence(QKeySequence(k)) for k in SKILLS])
        layout.addWidget(reset)
        self.global_keys = QCheckBox('全局快捷键（默认关闭，会占用其他程序的同名按键）')
        self.global_keys.setChecked(pet.skill_prefs.value['global_keys'])
        layout.addWidget(self.global_keys)
        self.auto = QComboBox()
        self.auto.addItems(('关闭', '安静', '正常', '活跃'))
        self.auto.setCurrentText(pet.skill_prefs.value['auto'])
        form2 = QFormLayout()
        form2.addRow('自主技能频率', self.auto)
        layout.addLayout(form2)
        self.options = {}
        for key, label in (('drift', '高处松手允许飘移'), ('combos', '允许低概率技能组合'), ('effects', '显示蓝白风效与飞刀')):
            box = QCheckBox(label)
            box.setChecked(pet.skill_prefs.value[key])
            self.options[key] = box
            layout.addWidget(box)
        note = QLabel('专注、学习和勿扰期间停用自主技能。全局技能至少间隔 90 秒，四个技能各有随机等待时间；拖动、飘移及落地不可被普通动作抢占。')
        note.setWordWrap(True)
        note.setObjectName('muted')
        layout.addWidget(note)
        self.status = QLabel(getattr(pet, '_hotkey_error', '') or pet.skill_art_warning or pet.skill_prefs.warning)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        save = QPushButton('保存并应用')
        save.setObjectName('primary')
        save.clicked.connect(self.apply)
        layout.addWidget(save)
        panel_position(self, pet)
        self._drag_offset = None

    def apply(self):
        try:
            value = copy.deepcopy(self.pet.skill_prefs.value)
            value.update(enabled=self.enabled.isChecked(), global_keys=self.global_keys.isChecked(),
                         auto=self.auto.currentText(), keys=validate_keys({k: self.keys[k].keySequence().toString(QKeySequence.PortableText) for k in SKILLS}))
            value.update({k: v.isChecked() for k, v in self.options.items()})
            if value['global_keys'] and not self.pet.skill_prefs.value['global_keys']:
                answer = QMessageBox.question(self, '开启全局按键？',
                    '全局注册会占用配置按键，可能影响聊天打字和游戏操作。建议先改成 Ctrl+Alt 等组合。隐藏桌宠后会临时注销。确定主动开启？',
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if answer != QMessageBox.Yes:
                    return
            self.pet.skill_prefs.save(value)
            error = self.pet.apply_skill_preferences()
            self.status.setText(error or '已保存。全局按键' + ('已开启' if value['global_keys'] else '关闭'))
        except (ValueError, OSError) as exc:
            self.status.setText('未应用：' + str(exc))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() < 48:
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)
