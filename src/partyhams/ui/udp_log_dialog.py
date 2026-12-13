"""Settings dialog for the one-way UDP log broadcast (Logs → UDP Broadcast…).

Collects the three things the broadcast needs — on/off, where to send, and which
port — and validates the address before letting the dialog close, so a typo is
caught here rather than silently failing on every QSO. The address and port are
disabled while the feature is off. **Send all QSOs** re-announces the whole log
to the address and port shown (through a caller-supplied callback), e.g. to fill a
receiver that was started after the contest began.

Qt-only: it gathers values; the caller applies and persists them.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from partyhams.app.state import PORT_MAX, PORT_MIN, clamp_port, is_valid_host
from partyhams.ui import style
from partyhams.wsjtx.broadcast import DEFAULT_HOST, DEFAULT_PORT

_HELP = (
    "Announces every QSO you log as a WSJT-X-format ADIF datagram, so other "
    "software on your network (GridTracker, Log4OM, N3FJP, …) can pick it up. "
    "One-way and separate from multi-station log sync.\n\n"
    "Use 127.0.0.1 for a program on this computer, a machine's IP address to "
    "target it directly, or a broadcast address such as 192.168.1.255 to reach "
    "everything on the subnet."
)


class UdpLogDialog(QDialog):
    def __init__(
        self,
        enabled: bool,
        host: str,
        port: int,
        parent: QWidget | None = None,
        *,
        on_send_all: Callable[[str, int], str] | None = None,
    ) -> None:
        """``on_send_all(host, port)`` sends every logged QSO there and returns a
        one-line summary to show; without it the Send all QSOs button is hidden."""
        super().__init__(parent)
        self._on_send_all = on_send_all
        self.setWindowTitle("UDP Log Broadcast")
        self.setMinimumWidth(420)

        outer = QVBoxLayout(self)
        form = QFormLayout()

        self._enabled = QCheckBox("Broadcast each logged QSO over UDP")
        self._enabled.setChecked(enabled)
        form.addRow(self._enabled)

        self._host = QLineEdit(host or DEFAULT_HOST)
        self._host.setPlaceholderText(DEFAULT_HOST)
        form.addRow("Address:", self._host)

        self._port = QSpinBox()
        self._port.setRange(PORT_MIN, PORT_MAX)
        self._port.setValue(clamp_port(port, DEFAULT_PORT))
        form.addRow("Port:", self._port)
        outer.addLayout(form)

        help_label = QLabel(_HELP)
        help_label.setWordWrap(True)
        help_label.setStyleSheet(f"color: {style.TEXT_DIM};")
        outer.addWidget(help_label)

        self._error = QLabel()
        self._error.setStyleSheet(f"color: {style.DUPE}; font-weight: bold;")
        self._error.setWordWrap(True)
        self._error.hide()
        outer.addWidget(self._error)

        # Summary of the last Send all QSOs click.
        self._send_status = QLabel()
        self._send_status.setWordWrap(True)
        self._send_status.setStyleSheet(f"color: {style.TEXT_DIM};")
        self._send_status.hide()
        outer.addWidget(self._send_status)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._send_all = QPushButton("Send all QSOs")
        self._send_all.setToolTip("Broadcast every QSO in the log to the address and port above")
        self._send_all.setAutoDefault(False)  # Enter still means OK
        buttons.addButton(self._send_all, QDialogButtonBox.ButtonRole.ActionRole)
        self._send_all.setVisible(on_send_all is not None)
        self._send_all.clicked.connect(self._send_all_clicked)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self._enabled.toggled.connect(self._sync_enabled)
        self._sync_enabled(self._enabled.isChecked())

    def _sync_enabled(self, on: bool) -> None:
        self._host.setEnabled(on)
        self._port.setEnabled(on)
        self._send_all.setEnabled(on)

    def _send_all_clicked(self) -> None:
        """Send the whole log to the target shown — only while broadcast is on."""
        if self._on_send_all is None or not self._enabled.isChecked():
            return
        if not self._host_ok():
            return
        _, host, port = self.settings()
        self._send_status.setText(self._on_send_all(host, port))
        self._send_status.show()

    def _host_ok(self) -> bool:
        """True if the address is valid; otherwise show why and focus it."""
        if is_valid_host(self._host.text()):
            self._error.hide()
            return True
        self._error.setText(
            "Enter an address to send to — an IP like 192.168.1.50, a "
            "broadcast address like 192.168.1.255, or a hostname."
        )
        self._error.show()
        self._host.setFocus()
        return False

    def accept(self) -> None:
        """Validate the address before closing; an invalid one keeps us open.

        Only checked when the feature is on — someone turning it off shouldn't be
        blocked by an address they no longer care about.
        """
        if self._enabled.isChecked() and not self._host_ok():
            return
        super().accept()

    def settings(self) -> tuple[bool, str, int]:
        """The chosen ``(enabled, host, port)``."""
        return (
            self._enabled.isChecked(),
            self._host.text().strip() or DEFAULT_HOST,
            self._port.value(),
        )
