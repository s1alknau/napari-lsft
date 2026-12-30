"""How the colours of a scan are laid on each other."""

from qtpy.QtWidgets import QCheckBox, QDoubleSpinBox, QGridLayout, QLabel

from .._reconstruction import ColourShift
from .recon_data import DataCard
from .style import Collapsible, FormWidget, label

#: Columns of the table: title, unit, decimals, step, factor to ``ColourShift``.
COLUMNS = (("along", " px", 2, 0.1, 1.0), ("across", " px", 2, 0.1, 1.0),
           ("size", " %", 3, 0.01, 100.0))


class ColourCard(Collapsible):
    """The shift of every colour against the first: measured or by hand. Only
    shown for a scan in several colours."""

    def __init__(self, data: DataCard):
        inside = FormWidget()
        super().__init__("Colour alignment", inside)
        self.data = data
        self._scan = None
        self.rows = {}  # laser: its spin boxes
        self.chk_auto = QCheckBox("Align the colours automatically")
        self.chk_auto.setChecked(True)
        self.chk_auto.setToolTip(
            "The objective can show one colour shifted or larger than another. "
            "Across the capillary this is measured at the rotation axis, along it "
            "at structure that both colours show, or that each shares with a third "
            "colour. What was found stands below "
            "after the reconstruction. Off: the values below are used.")
        self.table = QGridLayout()
        self.lbl_note = label("", "hint")
        inside.form.addRow(self.chk_auto)
        inside.form.addRow(self.table)
        inside.form.addRow(self.lbl_note)
        self.chk_auto.toggled.connect(self._update_enabled)
        data.stack_changed.connect(self.refresh)
        data.chk_colours.toggled.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        """One row for every colour of the chosen scan."""
        layers = self.data.chosen() if self.data.layer is not None else []
        lasers = [str(la.metadata.get("laser")) for la in layers]
        self.setVisible(len(lasers) > 1)
        scan = (layers[0].metadata.get("scan"), lasers) if layers else None
        if len(lasers) < 2 or scan == self._scan:
            return
        self._scan, self.rows = scan, {}
        while self.table.count():
            self.table.takeAt(0).widget().deleteLater()
        for column, (name, *_rest) in enumerate(COLUMNS, 1):
            self.table.addWidget(QLabel(name.capitalize()), 0, column)
        for row, laser in enumerate(lasers[1:], 1):
            self.table.addWidget(QLabel(laser), row, 0)
            self.rows[laser] = []
            for column, (name, unit, decimals, step, factor) in enumerate(COLUMNS, 1):
                spin = QDoubleSpinBox()
                spin.setRange(-50, 50)
                spin.setDecimals(decimals)
                spin.setSingleStep(step)
                spin.setSuffix(unit)
                self.table.addWidget(spin, row, column)
                self.rows[laser].append(spin)
        self.lbl_note.setText(f"Against {lasers[0]}, in pixels of the raw images. "
                              "Along and across the capillary.")
        self._update_enabled()

    def _update_enabled(self, *_):
        for spins in self.rows.values():
            for spin in spins:
                spin.setEnabled(not self.chk_auto.isChecked())

    def shifts(self):
        """For ``reconstruct_colours``."""
        if self.chk_auto.isChecked():
            return "auto"
        return [ColourShift()] + [
            ColourShift(**{name: spin.value() / factor for spin, (name, *_, factor)
                           in zip(spins, COLUMNS)}) for spins in self.rows.values()]

    def show_found(self, lasers, infos):
        """What the reconstruction found, unless it was entered by hand."""
        if not self.chk_auto.isChecked():
            return
        missing, over = [], []
        for laser, info in zip(lasers[1:], infos[1:]):
            shift = info.get("colour_shift")
            if shift is None or str(laser) not in self.rows:
                continue
            if shift.via is not None:
                over.append(f" {laser} over {lasers[shift.via]}.")
            for spin, (name, *_, factor) in zip(self.rows[str(laser)], COLUMNS):
                value = getattr(shift, name)
                spin.setValue((value or 0.0) * factor)
                if value is None:
                    missing.append(f"{laser} {name}")
        if missing:
            self.lbl_note.setText(
                f"Against {lasers[0]}. Not measurable, left at 0: {', '.join(missing)}. The "
                "colours show too little of the same there. Untick to enter a value."
                + "".join(over))
        else:
            self.lbl_note.setText(f"Measured against {lasers[0]}, in pixels of the raw images."
                                  + "".join(over))
