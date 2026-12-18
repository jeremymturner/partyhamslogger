"""What the Up/Down arrow keys do in the entry fields (Macros → Up/Down Arrow Keys…).

Operators disagree here: a runner usually wants ↑/↓ to nudge RIT onto a caller
who is slightly off frequency, someone searching and pouncing may want them to
tune the dial, and others want the CW keyer speed. So the action is chosen
separately for Run and for S&P, with the step sizes for RIT and tuning.

Qt-free: just the settings and their validation. The main window applies them.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Step the receiver's RIT offset (needs a RIT-capable radio).
RIT = "rit"
#: Tune the radio's dial (VFO) frequency (needs a radio that can set frequency).
TUNE = "tune"
#: Raise / lower the CW keyer speed (macro WPM).
WPM = "wpm"
#: Leave the arrow keys alone.
NONE = "none"

#: Every action, in the order the settings dialog lists them, with its label.
ACTIONS: dict[str, str] = {
    RIT: "Step RIT",
    TUNE: "Tune the radio frequency",
    WPM: "Change CW speed (WPM)",
    NONE: "Nothing",
}

#: Step sizes offered for RIT and for tuning, in Hz.
RIT_STEPS = (1, 5, 10, 20, 50, 100)
TUNE_STEPS = (10, 20, 50, 100, 250, 500, 1000)

DEFAULT_RUN = RIT
DEFAULT_SP = TUNE
DEFAULT_RIT_STEP_HZ = 10
DEFAULT_TUNE_STEP_HZ = 50

#: S&P with ↑/↓ on RIT: zero the RIT once the dial moves more than this many Hz
#: (the RIT was for the last station; the next one starts clean).
DEFAULT_SP_RIT_RESET_HZ = 75
SP_RIT_RESET_MIN_HZ = 10
SP_RIT_RESET_MAX_HZ = 10_000


@dataclass(frozen=True)
class ArrowKeySettings:
    """The Up/Down action in Run and in S&P, and the step sizes."""

    run: str = DEFAULT_RUN
    sp: str = DEFAULT_SP
    rit_step_hz: int = DEFAULT_RIT_STEP_HZ
    tune_step_hz: int = DEFAULT_TUNE_STEP_HZ
    #: S&P + RIT arrows: reset the RIT to zero when the dial moves more than
    #: ``sp_rit_reset_hz``. Off by default.
    sp_rit_reset: bool = False
    sp_rit_reset_hz: int = DEFAULT_SP_RIT_RESET_HZ

    def action(self, run_mode: bool) -> str:
        """The action for the current operating mode."""
        return self.run if run_mode else self.sp

    @classmethod
    def from_values(
        cls,
        run: object,
        sp: object,
        rit_step_hz: object,
        tune_step_hz: object,
        sp_rit_reset: object = False,
        sp_rit_reset_hz: object = DEFAULT_SP_RIT_RESET_HZ,
    ) -> ArrowKeySettings:
        """Build settings from persisted (possibly hand-edited) values, replacing
        anything unknown with the default."""
        return cls(
            run=_action(run, DEFAULT_RUN),
            sp=_action(sp, DEFAULT_SP),
            rit_step_hz=_step(rit_step_hz, RIT_STEPS, DEFAULT_RIT_STEP_HZ),
            tune_step_hz=_step(tune_step_hz, TUNE_STEPS, DEFAULT_TUNE_STEP_HZ),
            sp_rit_reset=sp_rit_reset is True,
            sp_rit_reset_hz=_threshold(sp_rit_reset_hz),
        )


def _action(value: object, default: str) -> str:
    return value if isinstance(value, str) and value in ACTIONS else default


def _step(value: object, allowed: tuple[int, ...], default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value if value in allowed else default


def _threshold(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return DEFAULT_SP_RIT_RESET_HZ
    if SP_RIT_RESET_MIN_HZ <= value <= SP_RIT_RESET_MAX_HZ:
        return value
    return DEFAULT_SP_RIT_RESET_HZ
