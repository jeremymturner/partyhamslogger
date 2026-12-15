"""Settings dialog for the skimmer worked-before API (Logs → Skimmer API…).

On/off, the TCP port, and whether other computers may connect. Qt-only: it
gathers values; the caller applies and persists them (see ``app/skimmer_api.py``).
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from partyhams.app.skimmer_api import DEFAULT_PORT
from partyhams.app.state import PORT_MAX, PORT_MIN, clamp_port
from partyhams.ui import style

_HELP = (
    "Lets a CW skimmer such as IQ Skimmer ask whether each callsign it decodes has "
    "already been worked on that band and mode, so it can show new stations in "
    "green. Turn on \"Party Hams connection\" in IQ Skimmer's Preferences and give "
    "it this computer's address and port.\n\n"
    "Read-only: a skimmer can look up calls but can't change the log."
)


class SkimmerApiDialog(QDialog):
    def __init__(
        self,
        enabled: bool,
        port: int,
        lan: bool,
        status: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Skimmer API")
        self.setMinimumWidth(420)

        outer = QVBoxLayout(self)
        form = QFormLayout()

        self._enabled = QCheckBox("Answer worked-before lookups from skimmers")
        self._enabled.setChecked(enabled)
        form.addRow(self._enabled)

        self._port = QSpinBox()
        self._port.setRange(PORT_MIN, PORT_MAX)
        self._port.setValue(clamp_port(port, DEFAULT_PORT))
        form.addRow("TCP port:", self._port)

        self._lan = QCheckBox("Allow connections from other computers")
        self._lan.setChecked(lan)
        self._lan.setToolTip(
            "Off: only programs on this computer can connect (127.0.0.1).\n"
            "On: any computer on your network can connect."
        )
        form.addRow(self._lan)
        outer.addLayout(form)

        help_label = QLabel(_HELP)
        help_label.setWordWrap(True)
        help_label.setStyleSheet(f"color: {style.TEXT_DIM};")
        outer.addWidget(help_label)

        if status:
            status_label = QLabel(status)
            status_label.setWordWrap(True)
            outer.addWidget(status_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self._enabled.toggled.connect(self._sync_enabled)
        self._sync_enabled(self._enabled.isChecked())

    def _sync_enabled(self, on: bool) -> None:
        self._port.setEnabled(on)
        self._lan.setEnabled(on)

    def settings(self) -> tuple[bool, int, bool]:
        """The chosen ``(enabled, port, lan)``."""
        return self._enabled.isChecked(), self._port.value(), self._lan.isChecked()
