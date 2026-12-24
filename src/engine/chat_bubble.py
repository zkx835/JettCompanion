"""Soft organic speech bubble skin. No input, messages, timers or model state."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainterPath, QPainter, QPen, QColor, QLinearGradient
from PySide6.QtWidgets import QWidget

TAIL = 22


def bubble_outline(width, height, target_x):
    """A softly uneven oval with an integrated curved tail towards Jett."""
    left, top = 2.0, 2.0
    w, h = max(20., width - 4.), max(20., height - TAIL - 4.)
    base = min(w * .82, max(w * .18, target_x - left))
    tip = min(w - 3, max(3., target_x - left))
    path = QPainterPath()
    path.moveTo(left + w * .15, top + h * .12)
    def curve(a,b,c,d,e,f):
        path.cubicTo(left+w*a,top+h*b,left+w*c,top+h*d,left+w*e,top+h*f)
    curve(.25,-.015,.39,.015,.49,.07)
    curve(.66,-.025,.82,.005,.87,.15)
    curve(.99,.15,1.015,.43,.96,.62)
    curve(1.00,.84,.91,1.025,.81,.94)
    path.cubicTo(left+w*.77,top+h*.985,left+base+14,top+h*.96,left+base+12,top+h*.94)
    path.quadTo(left+base+7,top+h+9,left+tip,height-2)
    path.quadTo(left+base-8,top+h+5,left+base-12,top+h*.94)
    path.cubicTo(left+base-18,top+h*.97,left+w*.20,top+h*1.025,left+w*.11,top+h*.89)
    curve(.02,.90,-.015,.63,.045,.45)
    curve(.015,.28,.065,.13,.15,.12)
    path.closeSubpath()
    return path


class BubbleSkin(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, event):
        path = getattr(self.parentWidget(), '_bubble_path', None)
        if path is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        fill = QLinearGradient(0, 0, 0, self.height())
        fill.setColorAt(0, QColor('#fcfeff'))
        fill.setColorAt(1, QColor('#e4f5fd'))
        painter.setBrush(fill)
        painter.setPen(QPen(QColor('#91c6da'), 1.2))
        painter.drawPath(path)
