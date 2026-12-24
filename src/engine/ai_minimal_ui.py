"""One plain text surface for both input and streaming output.

Conversation ownership, networking and secrets stay in the existing AI modules.
No transcript widgets, rich text, context menus, placeholders or hidden controls.
"""
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeySequence, QTextCursor, QTextDocument, QRegion
from PySide6.QtWidgets import QPlainTextEdit
from .chat_bubble import BubbleSkin, bubble_outline, TAIL


class MinimalChat(QPlainTextEdit):
    INITIAL_WIDTH = 200
    MAX_WIDTH = 360
    MAX_HEIGHT = 220

    def __init__(self, pet, manager):
        super().__init__(pet)
        self.pet = pet
        self.manager = manager
        sessions = manager.store.conversations()
        self.cid = sessions[0]['id'] if sessions else manager.store.create()
        self.mode = 'input'
        self.composing = False
        self._rendering = False
        self._closing = False
        self._pending_draft = ''
        self._active_mid = None
        self._resume_on_show = False
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint |
                            Qt.WindowStaysOnTopHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle('')
        self.setPlaceholderText('')
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.setAcceptDrops(False)
        self.setTabChangesFocus(False)
        self.setUndoRedoEnabled(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet('QPlainTextEdit { background: transparent; color: #29485b; '
                           'border: 0px; padding: 0px; '
                           'font: 13px "Microsoft YaHei UI"; selection-background-color: #c5eaf4; }')
        self.viewport().setAutoFillBackground(False)
        self.setViewportMargins(20, 10, 20, TAIL + 10)
        self._skin = BubbleSkin(self)
        self._skin.show()
        self._skin.lower()
        self.document().setDocumentMargin(0)
        self.textChanged.connect(self._fit)
        manager.changed.connect(self._changed)
        pet.installEventFilter(self)
        self._fit()

    @property
    def input(self):
        # The pet's existing focus/skill-shortcut guard targets this very editor.
        return self

    def _screen_rect(self):
        return self.pet.screen().availableGeometry()

    def _fit(self):
        area = self._screen_rect()
        max_width = min(self.MAX_WIDTH, max(80, area.width() - 16))
        min_width = min(self.INITIAL_WIDTH, max_width)
        text = self.toPlainText()
        # Measurement is bounded even for a maximum-size model answer.
        sample = text[:8000]
        longest = max((self.fontMetrics().horizontalAdvance(line[:512])
                       for line in sample.split('\n')), default=0)
        width = min(max_width, max(min_width, longest + 48))
        measure = QTextDocument()
        measure.setDefaultFont(self.font())
        measure.setDocumentMargin(0)
        measure.setPlainText(sample or ' ')
        text_side = max(20, round(width * .15))
        measure.setTextWidth(max(30, width - text_side * 2 - 14))
        minimum = max(self.fontMetrics().lineSpacing() + 48, int(width * .42) + TAIL)
        height = min(self.MAX_HEIGHT, max(minimum, int(measure.size().height()) + 48))
        height = min(height, max(30, area.height() - 16))
        self.resize(width, height)
        body_height = height - TAIL
        curved_edge = max(12, round(body_height * .16))
        content_height = min(max(20, body_height - curved_edge * 2),
                             max(self.fontMetrics().lineSpacing() + 4, int(measure.size().height()) + 4))
        text_top = max(10, (body_height - content_height) // 2)
        self.setViewportMargins(text_side, text_top, text_side, height - text_top - content_height)
        if self.isVisible():
            self._anchor()

    def _anchor(self):
        area = self._screen_rect()
        # Keep the bubble above/right of the head. Clamping keeps it nearby
        # at the right screen edge instead of jumping to the pet's far left.
        x = self.pet.x() + round(self.pet.width() * .68)
        y = self.pet.y() - self.height() + round(self.pet.height() * .14)
        self.move(min(max(x, area.left() + 4), area.right() - self.width() - 3),
                  min(max(y, area.top() + 4), area.bottom() - self.height() - 3))
        self._shape()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._shape()

    def _shape(self):
        if not hasattr(self, '_skin'):
            return
        head_x = self.pet.x() + self.pet.width() * .52
        self._tail_target_x = head_x - self.x()
        self._bubble_path = bubble_outline(self.width(), self.height(), self._tail_target_x)
        self.setMask(QRegion(self._bubble_path.toFillPolygon().toPolygon()))
        self._skin.setGeometry(self.rect())
        self._skin.lower()
        self._skin.update()

    def eventFilter(self, watched, event):
        if watched is self.pet and self.isVisible() and event.type() in (QEvent.Move, QEvent.Resize):
            self._anchor()
        return super().eventFilter(watched, event)

    def hide_for_toggle(self):
        # A visibility toggle preserves both a completed answer and in-flight text.
        self._resume_on_show = True
        self.hide()

    def showEvent(self, event):
        # Reopening starts with an empty input surface; an unsent draft survives.
        if not self._resume_on_show and self.mode != 'input' and self.cid not in self.manager.active:
            self._begin_input(self._pending_draft)
        self._resume_on_show = False
        self._fit()
        self._anchor()
        super().showEvent(event)

    def _replace(self, text):
        if self.toPlainText() == text:
            return
        self._rendering = True
        # A generated answer can never be restored into the next input by Undo.
        self.setPlainText(text)
        self.moveCursor(QTextCursor.End)
        self._rendering = False

    def _begin_input(self, draft=''):
        self.mode = 'input'
        self.composing = False
        self._pending_draft = ''
        self.setReadOnly(False)
        self._replace(draft)
        self.document().clearUndoRedoStacks()

    def submit(self):
        if self.mode != 'input' or self.cid in self.manager.active:
            return
        text = self.toPlainText()
        if not text.strip():
            return
        if not self.manager.store.exists(self.cid):
            self.cid = self.manager.store.create()
        self._pending_draft = text
        try:
            self.manager.send(self.cid, text)
        except (ValueError, OSError) as error:
            self.mode = 'reply'
            # Actual errors use the same surface, never a modal or a new panel.
            message = ('无法读取本机安全凭据，请检查「AI 模型配置」。'
                       if isinstance(error, OSError) else str(error))
            if not self.manager.selected_profile():
                message = '请在桌宠右键菜单的「AI 模型配置」中配置模型。'
            self._replace(message)
            self.setReadOnly(False)

    def _changed(self, cid):
        if cid != self.cid or self._closing:
            return
        generation = self.manager.active.get(cid)
        if generation:
            self._active_mid = generation.mid
            self._pending_draft = ''
            self.mode = 'generating'
            self.setReadOnly(True)
            self._replace(generation.text)
            return
        if self.mode != 'generating':
            return
        rows = self.manager.store.messages(cid)
        row = next((r for r in reversed(rows) if r['id'] == self._active_mid), None)
        self.mode = 'reply'
        self.setReadOnly(False)
        if row:
            text = row['content']
            if row['error']:
                text += ('\n\n' if text else '') + row['error']
            self._replace(text)

    def _dismiss(self):
        self._closing = True
        self._resume_on_show = False
        try:
            # Esc does not leave an invisible paid generation running.
            self.manager.stop(self.cid)
            if self.mode == 'generating':
                self.mode = 'reply'
                self.setReadOnly(False)
            self.hide()
        finally:
            self._closing = False

    def closeEvent(self, event):
        self._dismiss()
        # QWidget.close() hides without deletion. Accepting also lets the
        # application's normal Quit close this tool instead of vetoing exit.
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._dismiss()
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not event.modifiers() & Qt.ShiftModifier:
                if not self.composing and not event.isAutoRepeat():
                    self.submit()
                event.accept()
                return
        if self.mode == 'reply':
            editing = (event.matches(QKeySequence.Paste) or
                       event.key() in (Qt.Key_Backspace, Qt.Key_Delete) or
                       (bool(event.text()) and not event.modifiers() &
                        (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)))
            if editing:
                self._begin_input()
            elif event.matches(QKeySequence.Undo) or event.matches(QKeySequence.Redo):
                event.accept()
                return
        super().keyPressEvent(event)
        # This is a tool window parented to the pet: never bubble ignored keys
        # (including user-defined function-key shortcuts) into pet controls.
        event.accept()

    def keyReleaseEvent(self, event):
        super().keyReleaseEvent(event)
        event.accept()

    def inputMethodEvent(self, event):
        if self.mode == 'reply' and (event.preeditString() or event.commitString()):
            self._begin_input()
        self.composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def insertFromMimeData(self, source):
        if self.isReadOnly():
            return
        if self.mode == 'reply':
            self._begin_input()
        if source.hasText():
            self.insertPlainText(source.text())
