"""Settings dialog for the Up/Down arrow keys (Macros → Up/Down Arrow Keys…).

Picks what ↑/↓ do in the entry fields while running and while searching and
pouncing, and the RIT and tuning step sizes. Qt-only: it gathers values; the
caller applies and persists them (see ``app/arrow_keys.py``).
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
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

    def settings(self) -> ArrowKeySettings:
        """The chosen settings."""
        return ArrowKeySettings(
            run=self._run.currentData(),
            sp=self._sp.currentData(),
            rit_step_hz=self._rit_step.currentData(),
            tune_step_hz=self._tune_step.currentData(),
        )
