"""Progress of a long calculation."""

import re
import time

from qtpy.QtCore import QObject, QTimer
from qtpy.QtWidgets import QLabel, QProgressBar


def format_time(sec: float) -> str:
    sec = int(round(sec))
    if sec >= 3600:
        return f"{sec // 3600} h {sec % 3600 // 60:02d} min"
    if sec >= 60:
        return f"{sec // 60} min {sec % 60:02d} s"
    return f"{sec} s"


class ProgressDisplay(QObject):
    """Bar and text line: which step runs, time so far, time left.

    ``bar`` and ``text`` are placed by the panel.
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.bar.setFormat("%p %")
        self.text = QLabel("")
        self.text.setWordWrap(True)
        self.text.setVisible(False)
        # Ticks once a second so the elapsed time moves even during a long
        # pass that reports nothing.
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._update_text)

    def start(self):
        self._t_start = time.monotonic()
        self._stage = "Starting"
        self._stage_name = ""
        self._stage_t0 = self._t_start
        self._remaining = None
        self.bar.setMaximum(1000)
        self.bar.setValue(0)
        self.bar.setVisible(True)
        self.text.setVisible(True)
        self._update_text()
        self._timer.start()

    def stop(self):
        self._timer.stop()
        self.bar.setVisible(False)
        self.text.setVisible(False)

    def elapsed(self) -> str:
        return format_time(time.monotonic() - self._t_start)

    def update(self, current, total, stage=""):
        """From ``reconstruct_volume``'s ``progress_callback``."""
        if total <= 0:
            return
        self.bar.setMaximum(1000)
        self.bar.setValue(int(round(1000 * current / total)))
        now = time.monotonic()
        if stage:
            self._stage = stage
        name = self._stage.split(":")[0]
        if name != self._stage_name:
            # New step: time it from here.
            self._stage_name, self._stage_t0 = name, now
            self._remaining = None
        m = re.search(r"(\d+)/(\d+)$", stage)
        if m:
            cur, tot = int(m.group(1)), int(m.group(2))
            dt = now - self._stage_t0
            if cur > 0 and dt > 2:
                self._remaining = dt * (tot - cur) / cur
                self._remaining_at = now
        self._update_text()

    def _update_text(self):
        now = time.monotonic()
        text = f"{self._stage} \u2014 {self.elapsed()} elapsed"
        if self._remaining is not None:
            left = max(self._remaining - (now - self._remaining_at), 0)
            last = self._stage_name.startswith(("Multi-view fusion", "Direct reconstruction,"))
            text += (f", about {format_time(left)} left" if last
                     else f", this step about {format_time(left)} more")
        self.text.setText(text)
