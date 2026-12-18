"""Settings dialog for the Up/Down arrow keys (Macros → Up/Down Arrow Keys…).

Picks what ↑/↓ do in the entry fields while running and while searching and
pouncing, and the RIT and tuning step sizes. Qt-only: it gathers values; the
caller applies and persists them (see ``app/arrow_keys.py``).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from partyhams.app import arrow_keys
from partyhams.app.arrow_keys import ArrowKeySettings
from partyhams.ui import style

_HELP = (
    "Applies to the call and exchange fields. Hold the key to keep stepping. "
    "If the radio can't do the chosen action (for example RIT on a manual or "
    "Hamlib radio), ↑/↓ change the CW speed instead. The live CW keyboard always "
    "uses ↑/↓ for its own speed. Ctrl+R resets RIT to zero."
)


def _action_combo(current: str) -> QComboBox:
    combo = QComboBox()
    for key, label in arrow_keys.ACTIONS.items():
        combo.addItem(label, key)
    combo.setCurrentIndex(max(0, combo.findData(current)))
    return combo


def _step_combo(steps: tuple[int, ...], current: int) -> QComboBox:
    combo = QComboBox()
    for hz in steps:
        combo.addItem(f"{hz} Hz", hz)
    combo.setCurrentIndex(max(0, combo.findData(current)))
    return combo


class ArrowKeysDialog(QDialog):
    def __init__(self, settings: ArrowKeySettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Up/Down Arrow Keys")
        self.setMinimumWidth(420)

        outer = QVBoxLayout(self)
        form = QFormLayout()
        self._run = _action_combo(settings.run)
        form.addRow("In Run, ↑/↓:", self._run)
        self._sp = _action_combo(settings.sp)
        form.addRow("In S&&P, ↑/↓:", self._sp)
        self._rit_step = _step_combo(arrow_keys.RIT_STEPS, settings.rit_step_hz)
        form.addRow("RIT step:", self._rit_step)
        self._tune_step = _step_combo(arrow_keys.TUNE_STEPS, settings.tune_step_hz)
        form.addRow("Tuning step:", self._tune_step)
        outer.addLayout(form)

        # S&P + RIT: zero the RIT when the dial moves on to the next station.
        # One row: [x] (S&P) Reset RIT to zero when freq changes more than: [ 75 ] Hz
        self._sp_rit_reset = QCheckBox("(S&&P) Reset RIT to zero when freq changes more than: ")
        self._sp_rit_reset.setChecked(settings.sp_rit_reset)
        self._sp_rit_reset.setToolTip(
            "Takes effect when \"In S&P\" is set to Step RIT: zero the radio's RIT "
            "once the dial frequency moves more than this many hertz."
        )
        self._sp_rit_reset_hz = QSpinBox()
        self._sp_rit_reset_hz.setRange(
            arrow_keys.SP_RIT_RESET_MIN_HZ, arrow_keys.SP_RIT_RESET_MAX_HZ
        )
        self._sp_rit_reset_hz.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self._sp_rit_reset_hz.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._sp_rit_reset_hz.setFixedWidth(60)
        self._sp_rit_reset_hz.setValue(settings.sp_rit_reset_hz)
        self._sp_rit_reset_hz.setToolTip(
            f"Threshold in hertz ({arrow_keys.SP_RIT_RESET_MIN_HZ}–"
            f"{arrow_keys.SP_RIT_RESET_MAX_HZ}; default {arrow_keys.DEFAULT_SP_RIT_RESET_HZ})"
        )
        reset_row = QHBoxLayout()
        reset_row.setSpacing(4)
        reset_row.addWidget(self._sp_rit_reset)
        reset_row.addWidget(self._sp_rit_reset_hz)
        reset_row.addWidget(QLabel("Hz"))
        reset_row.addStretch(1)
        outer.addLayout(reset_row)
        self._sp_rit_reset_note = QLabel()
        self._sp_rit_reset_note.setWordWrap(True)
        self._sp_rit_reset_note.setStyleSheet(f"color: {style.TEXT_DIM};")
        outer.addWidget(self._sp_rit_reset_note)
        self._sp.currentIndexChanged.connect(self._sync_enabled)
        self._sp_rit_reset.toggled.connect(self._sync_enabled)
        self._sync_enabled()

        help_label = QLabel(_HELP)
        help_label.setWordWrap(True)
        help_label.setStyleSheet(f"color: {style.TEXT_DIM};")
        outer.addWidget(help_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def _sync_enabled(self) -> None:
        """The threshold follows the checkbox. The checkbox stays clickable, but the
        reset only acts when S&P's arrows step RIT, so say so when they don't."""
        on = self._sp_rit_reset.isChecked()
        self._sp_rit_reset_hz.setEnabled(on)
        idle = on and self._sp.currentData() != arrow_keys.RIT
        self._sp_rit_reset_note.setText(
            "Set \"In S&P\" to Step RIT for the RIT reset to take effect." if idle else ""
        )
        self._sp_rit_reset_note.setVisible(idle)

    def settings(self) -> ArrowKeySettings:
        """The chosen settings."""
        return ArrowKeySettings(
            run=self._run.currentData(),
            sp=self._sp.currentData(),
            rit_step_hz=self._rit_step.currentData(),
            tune_step_hz=self._tune_step.currentData(),
            sp_rit_reset=self._sp_rit_reset.isChecked(),
            sp_rit_reset_hz=self._sp_rit_reset_hz.value(),
        )
