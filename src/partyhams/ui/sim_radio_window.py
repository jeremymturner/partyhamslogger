"""The Simulated Radio panel — a minimal front panel for :class:`SimRadio`.

Shows the VFO and whether the rig is transmitting (and what CW it's "sending"),
and gives just enough knobs to move around: band buttons, mode, keyer speed,
tuning by mouse wheel / arrow keys on the VFO, and a typed frequency. Nothing
here touches real hardware.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent, QWheelEvent
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from partyhams.core.models import BANDS, Mode
from partyhams.radio.sim import MAX_WPM, MIN_WPM, SimRadio
from partyhams.ui import style

_PANEL_BANDS = ("160m", "80m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m")
_MODES = (Mode.CW, Mode.USB, Mode.LSB, Mode.RTTY, Mode.FT8, Mode.AM, Mode.FM)
# Where a band button lands the first time (CW, phone); after that it remembers.
_PHONE_FREQ = {
    "160m": 1_850_000, "80m": 3_800_000, "40m": 7_200_000, "30m": 10_130_000,
    "20m": 14_250_000, "17m": 18_130_000, "15m": 21_300_000, "12m": 24_950_000,
    "10m": 28_400_000, "6m": 50_150_000,
}  # fmt: skip
_STEPS = ((10, "10 Hz"), (100, "100 Hz"), (1000, "1 kHz"), (5000, "5 kHz"))


def format_vfo(freq_hz: int) -> str:
    """14025500 -> '14.025.50' (MHz.kHz.tens-of-Hz), the usual rig display."""
    mhz, rest = divmod(int(freq_hz), 1_000_000)
    khz, hz = divmod(rest, 1000)
    return f"{mhz}.{khz:03d}.{hz // 10:02d}"


def band_for(freq_hz: int) -> str | None:
    for band in BANDS:
        if band.low_hz <= freq_hz <= band.high_hz:
            return band.label
    return None


def _band(label: str):
    return next(b for b in BANDS if b.label == label)


class _VfoDisplay(QLabel):
    """The big frequency readout; wheel or ↑/↓ tunes by the selected step."""

    def __init__(self, panel: SimRadioWindow) -> None:
        super().__init__()
        self._panel = panel
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.setToolTip("Scroll or use ↑/↓ to tune")

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt API
        clicks = event.angleDelta().y() // 120 or (1 if event.angleDelta().y() > 0 else -1)
        if event.angleDelta().y():
            self._panel.tune_by(clicks)
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
        if event.key() == Qt.Key.Key_Up:
            self._panel.tune_by(1)
        elif event.key() == Qt.Key.Key_Down:
            self._panel.tune_by(-1)
        else:
            super().keyPressEvent(event)


class SimRadioWindow(QWidget):
    def __init__(self, radio: SimRadio, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Tool)
        self.setWindowTitle("Simulated Radio")
        # Popping up must not steal focus from the logging entry row.
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._radio: SimRadio | None = None
        self._memory: dict[tuple[str, bool], int] = {}  # (band, is_cw) -> last freq

        self._tx = QLabel("RX")
        self._tx.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._tx.setFixedWidth(64)
        self._vfo = _VfoDisplay(self)
        self._band_label = QLabel()
        self._sending = QLabel()
        self._sending.setWordWrap(True)
        self._sending.setMinimumHeight(self._sending.sizeHint().height() + 6)

        top = QHBoxLayout()
        top.addWidget(self._tx)
        top.addWidget(self._vfo, 1)

        bands = QGridLayout()
        bands.setSpacing(4)
        self._band_buttons: dict[str, QPushButton] = {}
        for i, label in enumerate(_PANEL_BANDS):
            btn = QPushButton(label.removesuffix("m"))
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setToolTip(f"Go to {label}")
            btn.clicked.connect(lambda _c=False, b=label: self.go_band(b))
            bands.addWidget(btn, i // 5, i % 5)
            self._band_buttons[label] = btn

        self._mode = QComboBox()
        for mode in _MODES:
            self._mode.addItem(mode.value, mode)
        self._mode.currentIndexChanged.connect(self._on_mode_picked)
        self._wpm = QSpinBox()
        self._wpm.setRange(MIN_WPM, MAX_WPM)
        self._wpm.setSuffix(" wpm")
        self._wpm.valueChanged.connect(self._on_wpm_picked)
        self._step = QComboBox()
        for hz, text in _STEPS:
            self._step.addItem(text, hz)
        self._step.setCurrentIndex(1)
        self._step.setToolTip("Tuning step for the scroll wheel / arrow keys")
        self._ptt = QPushButton("PTT")
        self._ptt.setCheckable(True)
        self._ptt.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._ptt.setToolTip("Key the (pretend) transmitter, e.g. for phone")
        self._ptt.toggled.connect(self._on_ptt)

        knobs = QHBoxLayout()
        knobs.addWidget(QLabel("Mode"))
        knobs.addWidget(self._mode)
        knobs.addWidget(QLabel("Keyer"))
        knobs.addWidget(self._wpm)
        knobs.addWidget(QLabel("Step"))
        knobs.addWidget(self._step)
        knobs.addWidget(self._ptt)

        self._goto = QLineEdit()
        self._goto.setPlaceholderText("Type a frequency in kHz (e.g. 7025.5) and press Enter")
        self._goto.returnPressed.connect(self._on_goto)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self._band_label)
        layout.addWidget(self._sending)
        layout.addLayout(bands)
        layout.addLayout(knobs)
        layout.addWidget(self._goto)
        hint = QLabel("Practice radio — nothing is transmitted.")
        hint.setObjectName("simHint")
        layout.addWidget(hint)

        self.set_radio(radio)
        self.restyle()

    # ------------------------------------------------------------------ #
    def set_radio(self, radio: SimRadio) -> None:
        if self._radio is not None and self._refresh in self._radio.listeners:
            self._radio.listeners.remove(self._refresh)
        self._radio = radio
        radio.listeners.append(self._refresh)
        self._refresh()

    def detach(self) -> None:
        """Stop listening to the radio (the window is going away)."""
        if self._radio is not None and self._refresh in self._radio.listeners:
            self._radio.listeners.remove(self._refresh)

    @property
    def radio(self) -> SimRadio | None:
        return self._radio

    # ------------------------------------------------------------------ #
    def tune_by(self, clicks: int) -> None:
        if self._radio is not None:
            self._radio.tune(self._radio.freq_hz + clicks * int(self._step.currentData()))

    def go_band(self, label: str) -> None:
        radio = self._radio
        if radio is None:
            return
        is_cw = radio.mode is Mode.CW
        here = band_for(radio.freq_hz)
        if here is not None:
            self._memory[(here, is_cw)] = radio.freq_hz
        band = _band(label)
        default = band.low_hz + 25_000 if is_cw else _PHONE_FREQ.get(label, band.low_hz)
        radio.tune(self._memory.get((label, is_cw), default))
        if radio.mode in (Mode.USB, Mode.LSB):  # follow the usual sideband
            radio.set_mode_now(Mode.LSB if band.low_hz < 10_000_000 else Mode.USB)
        self._refresh()  # re-check the band button even if the freq didn't move

    def _on_goto(self) -> None:
        text = self._goto.text().strip().replace(",", "")
        try:
            khz = float(text)
        except ValueError:
            self._goto.selectAll()
            return
        if self._radio is not None and khz > 0:
            self._radio.tune(round(khz * 1000))
            self._goto.clear()

    def _on_mode_picked(self) -> None:
        mode = self._mode.currentData()
        if self._radio is not None and mode is not None:
            self._radio.set_mode_now(mode)

    def _on_wpm_picked(self, wpm: int) -> None:
        if self._radio is not None:
            self._radio.set_wpm_now(wpm)

    def _on_ptt(self, on: bool) -> None:
        if self._radio is not None:
            self._radio.set_ptt_now(on)

    # ------------------------------------------------------------------ #
    def _refresh(self) -> None:
        radio = self._radio
        if radio is None:
            return
        self._vfo.setText(format_vfo(radio.freq_hz))
        band = band_for(radio.freq_hz)
        self._band_label.setText(f"{band or 'Out of band'}  ·  {radio.mode.value}")
        for label, btn in self._band_buttons.items():
            btn.setChecked(label == band)
        for widget, value in (
            (self._mode, self._mode.findData(radio.mode)),
            (self._wpm, radio.wpm),
            (self._ptt, radio.ptt),
        ):
            widget.blockSignals(True)
            if widget is self._mode:
                widget.setCurrentIndex(value)
            elif widget is self._wpm:
                widget.setValue(value)
            else:
                widget.setChecked(value)
            widget.blockSignals(False)
        self._sending.setText(f"Sending: {radio.sending}" if radio.sending else "")
        self._style_tx()

    def _style_tx(self) -> None:
        on = self._radio is not None and self._radio.transmitting
        self._tx.setText("TX" if on else "RX")
        if on:
            self._tx.setStyleSheet(
                f"background: {style.DUPE}; color: white; font-weight: 800;"
                " font-size: 18px; border-radius: 6px; padding: 6px;"
            )
        else:
            self._tx.setStyleSheet(
                f"background: {style.BG_INPUT}; color: {style.TEXT_DIM}; font-weight: 700;"
                f" font-size: 18px; border: 1px solid {style.BORDER}; border-radius: 6px;"
                " padding: 6px;"
            )

    def restyle(self) -> None:
        """Re-apply palette-derived inline styles after a live theme change."""
        # Font size must live in the stylesheet: the app-wide QSS sets one.
        self._vfo.setStyleSheet(
            f"color: {style.ACCENT}; background: {style.BG_DARK}; font-size: 34px;"
            " font-weight: 700; font-family: Menlo, 'DejaVu Sans Mono', monospace;"
            f" border: 1px solid {style.BORDER}; border-radius: 6px; padding: 4px 12px;"
        )
        band_qss = (
            f"QPushButton {{ background: {style.BG_INPUT}; color: {style.TEXT};"
            f" border: 1px solid {style.BORDER}; padding: 4px 6px; }}"
            f"QPushButton:hover {{ border-color: {style.ACCENT}; }}"
            f"QPushButton:checked {{ background: {style.ACCENT}; color: {style.ON_ACCENT};"
            f" border-color: {style.ACCENT}; }}"
        )
        for btn in self._band_buttons.values():
            btn.setStyleSheet(band_qss)
        self._sending.setStyleSheet(f"color: {style.AMBER}; font-family: Menlo, monospace;")
        self.findChild(QLabel, "simHint").setStyleSheet(
            f"color: {style.TEXT_DIM}; font-size: 11px;"
        )
        self._style_tx()
