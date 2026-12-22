"""Slower tooltips for the LSFT panels.

Qt shows a tooltip after the mouse has rested about 0.7 s. The panels have
long explanatory tooltips on almost every control, which then pop up while
one is just moving across the panel. This adds an extra wait for the
widgets inside one panel only; the rest of napari is left alone.
"""

from qtpy.QtCore import QEvent, QObject, QPoint, QTimer
from qtpy.QtGui import QCursor
from qtpy.QtWidgets import QApplication, QToolTip, QWidget

#: Extra wait on top of Qt's own (about 0.7 s), in milliseconds.
EXTRA_DELAY_MS = 900

# Anything of these cancels a pending tooltip.
_CANCEL = {QEvent.Leave, QEvent.MouseButtonPress, QEvent.MouseButtonDblClick,
           QEvent.Wheel, QEvent.KeyPress, QEvent.Hide, QEvent.FocusOut}


class _DelayedToolTips(QObject):
    def __init__(self, panel: QWidget, delay_ms: int):
        super().__init__(panel)
        self.panel = panel
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(int(delay_ms))
        self.timer.timeout.connect(self._show)
        self.target = None
        self.pos = QPoint()

    def _inside(self, obj):
        return isinstance(obj, QWidget) and (obj is self.panel or self.panel.isAncestorOf(obj))

    def eventFilter(self, obj, event):  # noqa: N802 - Qt name
        et = event.type()
        if et == QEvent.ToolTip and self._inside(obj):
            # The control the tooltip belongs to: the widget or its parent
            # (a spin box's text field has none of its own).
            w = obj
            while w is not None and not w.toolTip() and w is not self.panel:
                w = w.parentWidget()
            if w is None or not w.toolTip():
                return False
            if self.target is not w or not self.timer.isActive():
                self.target, self.pos = w, event.globalPos()
                self.timer.start()
            return True  # shown later by _show
        if et in _CANCEL and self.target is not None and self._inside(obj):
            self.timer.stop()
            self.target = None
        return False

    def _show(self):
        w = self.target
        self.target = None
        if w is None or not w.isVisible() or not w.underMouse():
            return
        # Where the mouse is now, not where it was when Qt asked.
        QToolTip.showText(QCursor.pos(), w.toolTip(), w)


def slow_tooltips(panel: QWidget, delay_ms: int = EXTRA_DELAY_MS):
    """Make tooltips inside ``panel`` appear only after a longer rest."""
    app = QApplication.instance()
    if app is None:
        return None
    f = _DelayedToolTips(panel, delay_ms)
    app.installEventFilter(f)
    # The filter is a child of the panel and goes with it; take it off the
    # application first so no event reaches a half-deleted object.
    panel.destroyed.connect(lambda *_: app.removeEventFilter(f))
    return f
