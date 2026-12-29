"""Shared look and building blocks of the LSFT panels.

Neutral colours are translucent greys, so the panels fit napari's dark and
light themes alike.
"""

from qtpy.QtCore import QCoreApplication, QEvent, QObject, Qt
from qtpy.QtGui import QKeyEvent
from qtpy.QtWidgets import (
    QAbstractSpinBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

#: Status colours: nothing there / working / needs attention.
STATUS_COLOURS = {"off": "#7d8594", "ok": "#22a55b", "warn": "#d08000"}

PANEL_QSS = """
QGroupBox {
    background-color: rgba(128, 128, 128, 22);
    border: 1px solid rgba(128, 128, 128, 55);
    border-radius: 8px;
    margin-top: 0px;
    padding: 30px 6px 6px 6px;
    font-weight: bold;
}
QGroupBox::title {
    subcontrol-origin: border;
    subcontrol-position: top left;
    padding: 9px 12px 0px 3px;
    background: transparent;
}
QGroupBox QWidget { font-weight: normal; }
QWidget[role="plain"] { background: transparent; }
QPushButton { border-radius: 4px; padding: 6px 8px; }
QPushButton[role="primary"] {
    background-color: #3a6fd8; color: white;
    font-weight: bold; padding: 9px;
}
QPushButton[role="primary"]:hover { background-color: #4c80e6; }
QPushButton[role="primary"]:pressed { background-color: #2f5cb6; }
QPushButton[role="danger"] {
    background-color: #a93440; color: white; font-weight: bold;
}
QPushButton[role="danger"]:hover { background-color: #c03f4c; }
QPushButton[role="danger"]:pressed { background-color: #8c2a35; }
QPushButton[role="primary"]:disabled, QPushButton[role="danger"]:disabled {
    background-color: rgba(128, 128, 128, 45); color: rgba(150, 150, 150, 170);
}
QPushButton[role="section"] {
    background: transparent; border: none; border-radius: 4px;
    padding: 6px 5px; font-weight: bold; text-align: left; font-size: 12px;
}
QPushButton[role="section"]:hover { background-color: rgba(128, 128, 128, 40); }
QLabel[role="title"] { font-size: 15px; font-weight: bold; }
QLabel[role="hint"] { color: rgba(145, 150, 160, 255); font-size: 11px; }
QLabel[role="heading"] { font-weight: bold; padding-top: 6px; }
QFrame[role="card"] {
    background-color: rgba(128, 128, 128, 22);
    border: 1px solid rgba(128, 128, 128, 55);
    border-radius: 8px;
}
QTabWidget::pane { border: none; }
QTabBar { background: transparent; qproperty-drawBase: 0; }
QTabBar::tab {
    background: transparent; border: none; margin: 0px;
    border-bottom: 3px solid rgba(128, 128, 128, 60);
    padding: 7px 16px; font-weight: bold;
}
QTabBar::tab:hover { background-color: rgba(128, 128, 128, 40); }
QTabBar::tab:selected {
    background-color: rgba(58, 111, 216, 45); border-bottom: 3px solid #3a6fd8;
}
QFrame[role="footer"] {
    border: none; border-top: 1px solid rgba(128, 128, 128, 80);
}
"""


def set_role(widget: QWidget, role: str) -> QWidget:
    """Mark ``widget`` for one of the styles in :data:`PANEL_QSS`."""
    widget.setProperty("role", role)
    return widget


def label(text: str, role: str) -> QLabel:
    lbl = set_role(QLabel(text), role)
    lbl.setWordWrap(True)
    return lbl


def button(text: str, slot=None, role: str = "") -> QPushButton:
    btn = QPushButton(text)
    if role:
        set_role(btn, role)
    if slot is not None:
        btn.clicked.connect(slot)
    return btn


def status_text(state: str, text: str, detail: str = "") -> str:
    """Rich text for a status line: coloured dot, text, small detail."""
    out = f"<span style='color:{STATUS_COLOURS[state]}'>&#9679;</span> {text}"
    if detail:
        out += f"<br><small>{detail}</small>"
    return out


class Collapsible(QFrame):
    """A card whose content is folded away until its title is clicked."""

    def __init__(self, title: str, content: QWidget, expanded: bool = False):
        super().__init__()
        set_role(self, "card")
        self.toggle = set_role(QPushButton(), "section")
        self.title = title
        self.toggle.setCheckable(True)
        self.toggle.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.content = content
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(2)
        lay.addWidget(self.toggle)
        lay.addWidget(content)
        self.toggle.toggled.connect(self._show)
        self.toggle.setChecked(expanded)
        self._show(expanded)

    def _show(self, on: bool):
        self.toggle.setText(("\u25be  " if on else "\u25b8  ") + self.title)
        self.content.setVisible(on)


class FormWidget(QWidget):
    """A container with a form layout, ``form``: the inside of a Collapsible."""

    def __init__(self):
        super().__init__()
        set_role(self, "plain")
        self.form = QFormLayout(self)
        self.form.setContentsMargins(6, 2, 6, 6)


def _scrolling():
    """``(scroll area, content, body layout)``. It lets a floating panel be made
    smaller than its content."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    content = QWidget()
    body = QVBoxLayout(content)
    body.setContentsMargins(8, 8, 8, 8)
    body.setSpacing(8)
    scroll.setWidget(content)
    return scroll, content, body


def _outer_layout(panel: QWidget) -> QVBoxLayout:
    panel.setStyleSheet(PANEL_QSS)
    outer = QVBoxLayout(panel)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    return outer


def build_panel(panel: QWidget):
    """Scrolling body and fixed footer: ``(content, body, footer)`` layouts."""
    outer = _outer_layout(panel)
    scroll, content, body = _scrolling()
    outer.addWidget(scroll, 1)
    return content, body, _add_footer(outer)


def build_tabbed_panel(panel: QWidget, names):
    """Like :func:`build_panel`, with a scrolling body for each tab:
    ``(head, tabs, [(content, body), ...], footer)``."""
    outer = _outer_layout(panel)
    head = QVBoxLayout()
    head.setContentsMargins(8, 8, 8, 8)
    outer.addLayout(head)
    tabs = QTabWidget()
    tabs.setDocumentMode(True)
    tabs.tabBar().setExpanding(True)  # the whole width, so that they are seen
    pages = []
    for name in names:
        scroll, content, body = _scrolling()
        tabs.addTab(scroll, name)
        pages.append((content, body))
    outer.addWidget(tabs, 1)
    return head, tabs, pages, _add_footer(outer)


def _add_footer(outer: QVBoxLayout) -> QVBoxLayout:
    """It keeps the main action in reach wherever one has scrolled."""
    foot = set_role(QFrame(), "footer")
    footer = QVBoxLayout(foot)
    footer.setContentsMargins(8, 8, 8, 8)
    footer.setSpacing(6)
    outer.addWidget(foot)
    return footer


class _AlignLabels(QObject):
    """Give every form the same label width, so the fields line up.

    Done when the panel is shown: only then does it have napari's font.
    """

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if event.type() == QEvent.Show:
            labels = []
            for form in obj.findChildren(QFormLayout):
                for i in range(form.rowCount()):
                    item = form.itemAt(i, QFormLayout.LabelRole)
                    if item is not None and item.widget() is not None:
                        item.widget().ensurePolished()
                        labels.append(item.widget())
            width = max((w.sizeHint().width() for w in labels), default=0)
            for w in labels:
                w.setMinimumWidth(width)
        return False


def finish_panel(content: QWidget) -> None:
    """Common touches once all controls exist."""
    for grp in content.findChildren(QGroupBox):
        grp.layout().setContentsMargins(6, 2, 6, 6)
    content._aligner = _AlignLabels(content)
    content.installEventFilter(content._aligner)
    # Long entries (a GPU's name) must not dictate the panel's width.
    for combo in content.findChildren(QComboBox):
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(10)
    guard_wheel(content)
    content._dot = _DotIsDecimal(content)
    for spin in content.findChildren(QDoubleSpinBox):
        spin.installEventFilter(content._dot)


class _WheelGuard(QObject):
    """Let the mouse wheel scroll the panel instead of changing a field.

    The panel lives in a scroll area full of spin boxes and drop-downs. Qt
    hands the wheel to whatever field is under the cursor, so scrolling past
    one quietly changes it -- an angle start of -1, a sheet length, a laser
    power. A field now takes the wheel only once it has been clicked into
    (has focus); otherwise the event goes on to the scroll area.
    """

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if event.type() == QEvent.Wheel and not obj.hasFocus():
            event.ignore()
            return True
        return False


class _DotIsDecimal(QObject):
    """Take a typed "." as the decimal sign where the system uses a comma.

    Qt drops it there: a typed 0.5 quietly became another number.
    """

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if event.type() == QEvent.KeyPress and event.text() == ".":
            sign = obj.locale().decimalPoint()
            sign = sign if isinstance(sign, str) else chr(sign.unicode())  # Qt 5: QChar
            if sign != ".":
                QCoreApplication.sendEvent(obj, QKeyEvent(
                    QEvent.KeyPress, Qt.Key_Comma, event.modifiers(), sign))
                return True
        return False


def guard_wheel(root: QWidget) -> None:
    """Apply :class:`_WheelGuard` to every spin box and drop-down under root."""
    guard = _WheelGuard(root)
    root._wheel_guard = guard  # keep it alive with the panel
    for w in root.findChildren(QAbstractSpinBox) + root.findChildren(QComboBox):
        w.setFocusPolicy(Qt.StrongFocus)
        w.installEventFilter(guard)
