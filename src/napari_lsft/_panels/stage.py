"""Controls for the motorised XY stage and Z focus (see :mod:`._devices.stage`)."""

from __future__ import annotations

from typing import Optional

from napari.utils.notifications import show_info
from qtpy.QtCore import QSettings, Qt, QThread, Signal
from qtpy.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QWidget,
)

from .._devices.stage import (AXES, MicroManagerStage, SimulatedStage, Stage,
                     StageStopped, UC2Stage, autofocus)
from .style import button, label, set_role, status_text


class StageWorker(QThread):
    """Runs one stage action, so napari stays usable and Stop works."""

    moved = Signal(object)
    done = Signal(object)
    error = Signal(str)

    def __init__(self, job):
        super().__init__()
        self.job = job

    def run(self):
        try:
            self.done.emit(self.job(self))
        except StageStopped:
            self.error.emit("")
        except Exception as e:  # noqa: BLE001
            self.error.emit(str(e))


def _spin(lo, hi, value, decimals, suffix, tip=""):
    s = QDoubleSpinBox()
    s.setDecimals(decimals)
    s.setRange(lo, hi)
    s.setValue(value)
    s.setSuffix(suffix)
    s.setToolTip(tip)
    if not suffix:  # two share a row: digits need the room of the arrows
        s.setButtonSymbols(QDoubleSpinBox.NoButtons)
        s.setStyleSheet("QDoubleSpinBox { padding: 1px 4px; }")
    return s


class StagePanel(QWidget):
    """``panel`` is the control widget: it owns the board, camera and scan."""

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.stage: Optional[Stage] = None
        self._worker: Optional[StageWorker] = None
        self._locked = False
        self._resume_live = False
        #: The autofocus is taking images; live view has to wait.
        self.busy_with_camera = False
        self._saved = {}
        self._landmarks = {}  # those of them that belong to the test scene
        set_role(self, "plain")
        self._build()
        self._load()
        self._show_fields()
        self._refresh()

    # ---- UI ----
    def _build(self):
        form = QFormLayout(self)
        form.setContentsMargins(6, 2, 6, 6)
        self._form = form

        self.combo_drive = QComboBox()
        for text, kind in (("Zeiss (Micro-Manager)", "mm"),
                           ("UC2 motors", "uc2"), ("Simulated", "sim")):
            self.combo_drive.addItem(text, kind)
        form.addRow("Drive:", self.combo_drive)

        # Zeiss
        self.edit_cfg = QLineEdit()
        self.edit_cfg.setPlaceholderText("Configuration (.cfg)")
        cfg_tip = ("Made with the Hardware Configuration Wizard in "
                   "Micro-Manager. For an Axio Observer: adapter ZeissCAN29.")
        self.row_cfg = self._path_row(self.edit_cfg, self._browse_cfg, cfg_tip)
        self.lbl_cfg = QLabel("Config:")
        form.addRow(self.lbl_cfg, self.row_cfg)
        self.edit_mm = QLineEdit(r"C:\Program Files\Micro-Manager-2.0")
        self.row_mm = self._path_row(self.edit_mm, self._browse_mm,
                                     "Folder where Micro-Manager is installed.")
        self.lbl_mm = QLabel("Folder:")
        form.addRow(self.lbl_mm, self.row_mm)

        # UC2
        self.combo_board = QComboBox()
        self.combo_board.addItem("LSFT board", "lsft")
        self.combo_board.addItem("Separate UC2 board", "own")
        self.edit_uc2_port = QLineEdit()
        self.edit_uc2_port.setPlaceholderText("COM port")
        self.edit_uc2_port.setMaximumWidth(80)
        self.row_board = set_role(QWidget(), "plain")
        row = QHBoxLayout(self.row_board)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.combo_board, 1)
        row.addWidget(self.edit_uc2_port)
        self.lbl_board = QLabel("Motors on:")
        form.addRow(self.lbl_board, self.row_board)
        tip = ("Travel per motor step: spindle pitch / (steps per turn x "
               "microsteps). 1 mm pitch, 200 steps and 16 microsteps give "
               "0.3125 µm. Negative reverses the direction. The travel limits "
               "use it too, so check it with a ruler or dial gauge.")
        self.spin_step_xy = _spin(-100, 100, 0, 4, " µm/step", tip)
        self.spin_step_z = _spin(-100, 100, 0, 4, " µm/step", tip)
        self.lbl_step_xy, self.lbl_step_z = QLabel("XY motor:"), QLabel("Z motor:")
        form.addRow(self.lbl_step_xy, self.spin_step_xy)
        form.addRow(self.lbl_step_z, self.spin_step_z)

        row = QHBoxLayout()
        self.btn_connect = button("Connect", self._connect)
        self.btn_disconnect = button("Disconnect", self.disconnect_stage)
        row.addWidget(self.btn_connect)
        row.addWidget(self.btn_disconnect)
        form.addRow(row)
        self.lbl_state = QLabel()
        self.lbl_state.setWordWrap(True)
        form.addRow(self.lbl_state)

        # Everything below needs a connected stage.
        self.lbl_pos = QLabel()
        self.lbl_pos.setAlignment(Qt.AlignCenter)
        form.addRow(self.lbl_pos)
        pad = QGridLayout()
        self._move_buttons = []
        for text, tip, axis, sign, r, c in (
                ("\u25b2", "Y +", "Y", 1, 0, 1), ("\u25c0", "X \u2212", "X", -1, 1, 0),
                ("\u25b6", "X +", "X", 1, 1, 2), ("\u25bc", "Y \u2212", "Y", -1, 2, 1),
                ("Z +", "Z +", "Z", 1, 0, 3), ("Z \u2212", "Z \u2212", "Z", -1, 2, 3)):
            b = button(text, lambda *_, a=axis, s=sign: self._jog(a, s))
            b.setToolTip(tip)
            b.setProperty("axis", axis)
            self._move_buttons.append(b)
            pad.addWidget(b, r, c)
        self.btn_stop = button("Stop", self.stop, "danger")
        pad.addWidget(self.btn_stop, 1, 3)
        form.addRow(pad)
        self.spin_jog_xy = _spin(0.1, 5000, 100, 1, "")
        self.spin_jog_z = _spin(0.1, 500, 5, 1, "")
        row = QHBoxLayout()
        for text, w in (("XY", self.spin_jog_xy), ("Z", self.spin_jog_z)):
            row.addWidget(QLabel(text))
            row.addWidget(w, 1)
        form.addRow("Step (µm):", row)

        self.spin_range_xy = _spin(10, 50000, 2000, 0, "")
        self.spin_range_z = _spin(1, 5000, 100, 0, "")
        row = QHBoxLayout()
        for text, w in (("XY \u00b1", self.spin_range_xy), ("Z \u00b1", self.spin_range_z)):
            w.setToolTip("Allowed travel around the start point. Moves beyond "
                         "it are refused. Keep Z below the free distance "
                         "between objective and chamber.")
            w.setKeyboardTracking(False)
            w.valueChanged.connect(self._limits_changed)
            row.addWidget(QLabel(text))
            row.addWidget(w, 1)
        form.addRow("Limits (µm):", row)
        self.btn_start = button("Start point here", self._set_start)
        self.btn_start.setToolTip("Makes the current position the centre of the "
                                  "allowed travel. It is set when connecting.")
        form.addRow(self.btn_start)

        form.addRow(label("Positions", "heading"))
        self.combo_saved = QComboBox()
        self.combo_saved.setEditable(True)
        self.combo_saved.setInsertPolicy(QComboBox.NoInsert)
        self.combo_saved.lineEdit().setPlaceholderText("Name")
        form.addRow(self.combo_saved)
        row = QHBoxLayout()
        self.btn_save = button("Save", self._save_position)
        self.btn_go = button("Go to", self._go_saved)
        self.btn_delete = button("Delete", self._delete_position)
        for b in (self.btn_save, self.btn_go, self.btn_delete):
            row.addWidget(b)
        form.addRow(row)

        form.addRow(label("Autofocus", "heading"))
        self.spin_af_range = _spin(1, 1000, 50, 0, "")
        self.spin_af_step = _spin(0.1, 100, 5, 1, "")
        row = QHBoxLayout()
        for text, w in (("Z \u00b1", self.spin_af_range), ("step", self.spin_af_step)):
            row.addWidget(QLabel(text))
            row.addWidget(w, 1)
        form.addRow("Range (µm):", row)
        self.btn_af = button("Find focus", self._autofocus)
        self.btn_af.setToolTip("Takes an image at every step and goes to the "
                               "sharpest one. Needs camera and light.")
        form.addRow(self.btn_af)

        self.combo_drive.currentIndexChanged.connect(self._show_fields)
        self.combo_board.currentIndexChanged.connect(self._show_fields)

    def _path_row(self, edit, slot, tip):
        w = set_role(QWidget(), "plain")
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(edit, 1)
        browse = button("...", slot)
        browse.setMaximumWidth(36)
        row.addWidget(browse)
        edit.setToolTip(tip)
        return w

    def _browse_cfg(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Micro-Manager configuration", self.edit_cfg.text(), "*.cfg")
        if path:
            self.edit_cfg.setText(path)

    def _browse_mm(self):
        path = QFileDialog.getExistingDirectory(self, "Micro-Manager folder",
                                                self.edit_mm.text())
        if path:
            self.edit_mm.setText(path)

    def _show_fields(self, *_):
        kind = self.combo_drive.currentData()
        for w in (self.lbl_cfg, self.row_cfg, self.lbl_mm, self.row_mm):
            w.setVisible(kind == "mm")
        for w in (self.lbl_board, self.row_board, self.lbl_step_xy,
                  self.spin_step_xy, self.lbl_step_z, self.spin_step_z):
            w.setVisible(kind == "uc2")
        self.edit_uc2_port.setVisible(self.combo_board.currentData() == "own")

    # ---- remembered between sessions: the rig's wiring, never the limits ----
    def _fields(self):
        return {"cfg": self.edit_cfg, "mm_dir": self.edit_mm,
                "uc2_port": self.edit_uc2_port, "um_per_step_xy": self.spin_step_xy,
                "um_per_step_z": self.spin_step_z}

    def _load(self):
        s = QSettings("napari-lsft", "stage")
        for name, w in self._fields().items():
            value = s.value(name)
            if value is None:
                continue
            if isinstance(w, QLineEdit):
                w.setText(str(value))
            else:
                try:
                    w.setValue(float(value))
                except ValueError:
                    pass
        for name, combo in (("drive", self.combo_drive), ("board", self.combo_board)):
            i = combo.findData(s.value(name))
            if i >= 0:
                combo.setCurrentIndex(i)

    def _store(self):
        s = QSettings("napari-lsft", "stage")
        for name, w in self._fields().items():
            s.setValue(name, w.text() if isinstance(w, QLineEdit) else w.value())
        s.setValue("drive", self.combo_drive.currentData())
        s.setValue("board", self.combo_board.currentData())

    # ---- state ----
    @property
    def busy(self) -> bool:
        return self._worker is not None

    def set_locked(self, locked: bool):
        """No stage motion during a scan: the reconstruction needs it still."""
        self._locked = locked
        self._refresh()

    def _refresh(self, pos=None):
        on = self.stage is not None
        free = on and not self.busy and not self._locked
        axes = self.stage.axes if on else ()
        for w in (self.combo_drive, self.row_cfg, self.row_mm, self.row_board,
                  self.spin_step_xy, self.spin_step_z, self.btn_connect):
            w.setEnabled(not on)
        self.btn_disconnect.setEnabled(free)
        for b in self._move_buttons:
            b.setEnabled(free and b.property("axis") in axes)
        for w in (self.btn_start, self.btn_save, self.btn_go, self.btn_delete):
            w.setEnabled(free)
        for w in (self.spin_range_xy, self.spin_range_z):  # best set beforehand
            w.setEnabled(free or not on)
        self.btn_af.setEnabled(free and "Z" in axes)
        self.btn_stop.setEnabled(on)
        if not on:
            self.lbl_state.setText(status_text("off", "Not connected"))
            self.lbl_pos.setText("X \u2013   Y \u2013   Z \u2013")
        elif pos is not None:
            self._show_position(pos)

    def _show_position(self, pos):
        self.lbl_pos.setText(" &nbsp; ".join(
            f"{a} <b>{pos[a]:.1f}</b>" if a in pos else f"{a} \u2013" for a in AXES)
            + " µm")

    # ---- connection ----
    def _make(self) -> Stage:
        kind = self.combo_drive.currentData()
        limits = dict(range_xy_um=self.spin_range_xy.value(),
                      range_z_um=self.spin_range_z.value())
        if kind == "mm":
            return MicroManagerStage(self.edit_cfg.text().strip(),
                                     self.edit_mm.text().strip(), **limits)
        if kind == "sim":
            return SimulatedStage(**limits)
        scale = {"X": self.spin_step_xy.value(), "Y": self.spin_step_xy.value(),
                 "Z": self.spin_step_z.value()}
        if self.combo_board.currentData() == "own":
            port = self.edit_uc2_port.text().strip()
            if not port:
                raise ValueError("Enter the COM port of the UC2 board.")
            return UC2Stage(scale, port=port, **limits)
        board = self.panel.controller
        if not hasattr(board, "client"):  # none, or the simulated rig
            raise ValueError("Connect the LSFT board first (Controller boards).")
        return UC2Stage(scale, controller=board, **limits)

    def _connect(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            stage = self._make().connect()
            pos = stage.position()
        except Exception as e:  # noqa: BLE001
            self.stage = None
            self._refresh()
            show_info(f"Stage: {e}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.stage = stage
        self._store()
        self.lbl_state.setText(status_text("ok", "Connected", stage.describe()))
        self.couple_simulation()
        self._refresh(pos)

    def couple_simulation(self):
        """Let a simulated stage act on the images of a simulated camera."""
        source = self.panel.source
        simulated = isinstance(self.stage, SimulatedStage)
        if hasattr(source, "wobble_at"):  # a SimulatedRig
            source.stage = self.stage if simulated else None
        # The objects of the test scene are offered as positions.
        for name, pos in self._landmarks.items():
            if self._saved.get(name) is pos:
                del self._saved[name]
                self.combo_saved.removeItem(self.combo_saved.findText(name))
        self._landmarks = getattr(source, "landmarks", {}) if simulated else {}
        for name, pos in self._landmarks.items():
            if name not in self._saved:
                self._saved[name] = pos
                self.combo_saved.addItem(name)
        if simulated:
            self.lbl_state.setText(status_text(
                "warn", "Simulated", "objects of the test scene are listed under "
                "Positions" if self._landmarks else self.stage.describe()))

    def uses_board(self, controller) -> bool:
        return (isinstance(self.stage, UC2Stage) and not self.stage._own
                and self.stage._controller is controller)

    def disconnect_stage(self, *_):
        """Stop, wait for the running action and let go of the stage."""
        stage, worker = self.stage, self._worker
        if stage is None:
            return
        if worker is not None:
            self.stop()
            worker.wait(10000)
            self._worker = None
            self.busy_with_camera = self._resume_live = False
        self.stage = None
        try:
            stage.close()
        except Exception as e:  # noqa: BLE001 - releasing must not raise
            show_info(f"Stage: {e}")
        self.couple_simulation()
        # Another drive, or this one after a restart, counts differently.
        self._saved.clear()
        self.combo_saved.clear()
        self._refresh()

    # ---- actions ----
    def _run(self, job, finished=None):
        if self.stage is None or self.busy or self._locked:
            return
        self.stage.arm()
        worker = self._worker = StageWorker(job)
        worker.moved.connect(self._show_position)

        def end(result, message=None):
            if self._worker is not worker:  # disconnected meanwhile
                return
            worker.wait()
            self._worker = None
            self.busy_with_camera = False
            pos = None
            try:
                pos = self.stage.position()
            except Exception as e:  # noqa: BLE001
                message = message or str(e)
            self._refresh(pos)
            if message:
                show_info(f"Stage: {message}")
            elif message is None and finished is not None:
                finished(result)
            if self._resume_live:
                self._resume_live = False
                self.panel.camera.btn_live.setChecked(True)
        worker.done.connect(end)
        worker.error.connect(lambda m: end(None, m))
        self._refresh()
        worker.start()

    def stop(self, *_):
        if self.stage is None:
            return
        try:
            self.stage.stop()
        except Exception as e:  # noqa: BLE001
            show_info(f"Stage: stopping failed, switch the drive off! {e}")

    def _jog(self, axis, sign):
        step = (self.spin_jog_z if axis == "Z" else self.spin_jog_xy).value() * sign
        stage = self.stage
        self._run(lambda w: stage.move_by(w.moved.emit, **{axis: step}))

    def _limits_changed(self, *_):
        if self.stage is not None:
            xy = self.spin_range_xy.value()
            self.stage.range_um = {"X": xy, "Y": xy, "Z": self.spin_range_z.value()}

    def _set_start(self):
        try:
            self.stage.set_start()
        except Exception as e:  # noqa: BLE001
            show_info(f"Stage: {e}")
            return
        self._refresh(self.stage.start)

    def _save_position(self):
        name = self.combo_saved.currentText().strip()
        if not name:
            n = 1
            while f"Position {n}" in self._saved:
                n += 1
            name = f"Position {n}"
        try:
            self._saved[name] = self.stage.position()
        except Exception as e:  # noqa: BLE001
            show_info(f"Stage: {e}")
            return
        if self.combo_saved.findText(name) < 0:
            self.combo_saved.addItem(name)
        self.combo_saved.setCurrentIndex(self.combo_saved.findText(name))

    def _go_saved(self):
        target = self._saved.get(self.combo_saved.currentText().strip())
        if target is None:
            show_info("Stage: save a position first.")
            return
        stage = self.stage
        self._run(lambda w: stage.move_to(w.moved.emit, **target))

    def _delete_position(self):
        name = self.combo_saved.currentText().strip()
        self._saved.pop(name, None)
        i = self.combo_saved.findText(name)
        if i >= 0:
            self.combo_saved.removeItem(i)
        self.combo_saved.clearEditText()

    def _autofocus(self):
        panel, stage = self.panel, self.stage
        if panel.source is None:
            show_info("Stage: connect the camera first.")
            return
        half, step = self.spin_af_range.value(), self.spin_af_step.value()
        self._resume_live = panel.camera.btn_live.isChecked()
        panel.camera.stop_live()  # the autofocus needs the camera to itself
        source = panel.source
        self.busy_with_camera = True
        self._run(
            lambda w: autofocus(stage, source.get_frame, half, step,
                                on_position=w.moved.emit),
            lambda r: show_info(f"Focus found at Z = {r[0]:.1f} µm"))

    def shutdown(self):
        """napari closes: nothing may keep moving."""
        if self.stage is not None:
            if self._worker is not None:
                self.stop()
                self._worker.wait(10000)
            try:
                self.stage.close()
            except Exception:  # noqa: BLE001
                pass
