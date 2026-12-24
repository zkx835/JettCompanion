"""Small opt-in AI layer; existing Jett animation/physics stays intact."""
import time
from PySide6.QtCore import QTimer,Qt
from PySide6.QtWidgets import QApplication,QMessageBox
from .jett_companion import JettCompanion
from .ai_config import WindowsSecrets
from .ai_store import ChatStore
from .ai_controller import ConversationManager
from .ai_ui import ProfileDialog
from .ai_minimal_ui import MinimalChat

class AICompanion(JettCompanion):
    def __init__(self,*args,**kwargs):
        self.ai=None;self._chat_panel=None;self._ai_settings=None;self._ai_focus_guard=False
        super().__init__(*args,**kwargs)
        QApplication.instance().focusChanged.connect(self._ai_focus_changed)
        if self._tray:
            self._tray.contextMenu().addAction('与捷风聊天',self.open_chat)
            self._tray.contextMenu().addAction('AI 模型配置',self.open_ai_settings)
    def mouseDoubleClickEvent(self,event):
        if event.button()!=Qt.LeftButton:return super().mouseDoubleClickEvent(event)
        if self._dragging or self._drag_moved:
            event.accept();return
        self._click_timer.stop();self._click_pending=None;self._pointer_down=False
        self._double_click=self._ignore_release=True
        self.director.interact(time.monotonic())
        self.toggle_chat();event.accept()
    def _ensure_ai(self):
        if self.ai:return True
        try:
            store=ChatStore(self.cfg.pet_dir/'.companion/ai/chat.sqlite3')
            self.ai=ConversationManager(store,WindowsSecrets(),self)
            return True
        except Exception:
            # Do not log raw exceptions, database rows, credentials or provider bodies.
            QMessageBox.warning(self,'AI 对话不可用','无法打开AI本地记录。请检查 .companion/ai 目录权限或数据库；未覆盖原文件，桌宠其他功能不受影响。')
            return False
    def open_chat(self):
        if not self._ensure_ai():return
        if self._chat_panel is None:self._chat_panel=MinimalChat(self,self.ai)
        self._chat_panel.show();self._chat_panel.raise_();self._chat_panel.activateWindow();self._chat_panel.input.setFocus()
        QTimer.singleShot(0,self,self._focus_chat_input)
    def toggle_chat(self):
        if self._chat_panel and self._chat_panel.isVisible():
            self._chat_panel.hide_for_toggle()
        else:
            self.open_chat()
    def _focus_chat_input(self):
        if self._chat_panel and self._chat_panel.isVisible():
            self._chat_panel.activateWindow();self._chat_panel.input.setFocus(Qt.OtherFocusReason)
    def mouseReleaseEvent(self,event):
        super().mouseReleaseEvent(event)
        if event.button()==Qt.LeftButton and self._double_click:
            QTimer.singleShot(0,self,self._focus_chat_input)
    def open_ai_settings(self):
        if not self._ensure_ai():return
        if self._ai_settings is None:self._ai_settings=ProfileDialog(self,self.ai)
        self._ai_settings.show();self._ai_settings.raise_();self._ai_settings.activateWindow()
    def _in_ai_window(self,widget):
        while widget:
            if widget is self._chat_panel or widget is self._ai_settings:return True
            widget=widget.parentWidget()
        return False
    def _ai_focus_changed(self,old,current):
        focus=self._in_ai_window(current)
        if focus:
            self._hotkeys.unregister();self._pressed_keys.clear();self._direction_order.clear();self._control_mode=False
        elif self._ai_focus_guard and self.isVisible():self._hotkeys.configure(self.skill_prefs.value)
        self._ai_focus_guard=focus
    def apply_skill_preferences(self):
        error=super().apply_skill_preferences()
        if self._in_ai_window(QApplication.focusWidget()):self._hotkeys.unregister()
        return error
    def _hide_panels(self):
        super()._hide_panels()
        for panel in (self._chat_panel,self._ai_settings):
            if panel:panel.hide()
    def shutdown_ai(self):
        if self.ai and not self.ai.closing:self.ai.close()
    def closeEvent(self,event):
        self.shutdown_ai();super().closeEvent(event)
