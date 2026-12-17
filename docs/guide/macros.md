# Macros & ESM

![Macros editor](../screenshots/macros.png)

Open the editor from **Macros → Edit Macros…**. Macros are the twelve F-key
messages shown on the bar at the bottom of the main window. They are saved
per contest and split into banks.

## Banks

There is a bank per mode group and Run/S&P state:

- **CW · Run**, **CW · S&P**
- **Phone · Run**, **Phone · S&P**

The active bank follows your current mode and whether you're in **Run** or
**S&P** — the two buttons at the left of the F-key bar (the lit one is the mode
you're in), or **Alt+U** to flip — so F2 sends the right thing in each context.

### F1 in S&P: QRL?

As in N1MM, F1 in **CW · S&P** sends `QRL? DE {MYCALL}` to ask whether the
frequency is in use, then switches to **Run**. If nobody answers, press F1 again
to call CQ. If the S&P F1 message is blank, F1 sends your Run CQ straight away.

## Macro content

- **CW / digital** — plain text with substitutions: `{MYCALL}`, `{CALL}`,
  `{EXCH}`, `{RST}`, `{GMAE}`, plus the actions `{LOG}` (log the QSO) and
  `{WIPE}` (clear the entry row). A **CW speed (WPM)** setting controls sending
  speed.
- **Phone** — a path to a `.wav` file that is played as your voice message.

### `{GMAE}` — greeting the time of day

`{GMAE}` expands to `GM`, `GA`, or `GE` according to your **local** clock — the
one exception to the logger's usual all-UTC rule, since a greeting has to match
the time where you are, not the time in the log:

| Local time | Sends |
| --- | --- |
| 12:00 AM – 11:59 AM | `GM` |
| 12:00 PM – 6:00 PM | `GA` |
| 6:01 PM – 11:59 PM | `GE` |

So `{GMAE} {CALL} {EXCH}` keys as `GA W1AW 5NN` on a mid-afternoon activation
and `GE W1AW 5NN` after supper. It works in every contest, not just POTA.

### `{HUNTERNAME}` — greeting a POTA regular by name

In a POTA log, `{HUNTERNAME}` expands to the first name of the station in the
call field, looked up in the [hunter roster](pota.md) as you type. A station who
isn't on the roster — or any non-POTA log — expands it to nothing, and the
leftover space is collapsed, so one macro covers both cases:

| Macro content | Worked before (Tim) | First contact |
| --- | --- | --- |
| `TU {HUNTERNAME} 5NN {LOG}` | `TU TIM 5NN` | `TU 5NN` |
| `{CALL} GM {HUNTERNAME} {EXCH}` | `W1AW GM TIM 5NN` | `W1AW GM 5NN` |

The name comes from the QRZ lookup done the first time you work someone, and is
stored per callsign — see **Tools → Edit POTA Hunters…** to correct one.

## CW WPM presets

In CW mode the speed bar shows quick **WPM preset** buttons (seeded with 24 and
20) between the CW speed box and the live keyboard sender. Click one to jump the
macro speed to that value. **Right-click** a preset to change or delete it, and
use the **+** button to add another. Manage the full list — or turn the whole
feature off — from **Radio → CW WPM Presets…**; with presets disabled the
buttons and the **+** are hidden entirely.

## S&P: wipe entry on QSY

Toggle **Macros → S&P — Wipe entry on QSY (>20 Hz)** (just under **Toggle Run /
S&P**). When it's on and you're in Search & Pounce with a radio connected, moving
the radio's dial (transmit) frequency more than 20 Hz from where you started an
entry clears the call, exchange, and comment fields — the station you were
working is behind you. RIT/clarifier tuning doesn't count, and Run mode is never
affected. The setting is remembered across launches; it's off by default.

## ESM (Enter Sends Messages)

Toggle **Macros → ESM**. With ESM on, Enter sends the next message in the
QSO, the same way N1MM Logger+ does, and the F-key(s) Enter will send next are
outlined on the F-key bar.

**Run**

| State | Enter sends | Then |
| --- | --- | --- |
| Call field empty | F1 (CQ) | |
| Call typed, exchange not sent yet | F5 (his call) + F2 (exchange) | cursor moves to the exchange |
| Exchange sent, but missing or invalid | F8 (Agn?) | cursor to the missing field |
| Exchange sent and complete | F3 (TU) | QSO is logged |

**Space instead of Enter.** After typing the call, Space moves to the exchange
without sending anything, and counts as you handling the exchange yourself —
for example by voice. Copy their exchange and Enter sends F3 and logs. (Pressing
F2 yourself counts the same way.)

If you correct the call after the exchange went out, the corrected call is sent
ahead of the TU (e.g. `DL6ABC TU …`) so the other station knows you fixed it.
A `?` in the call (e.g. `N0?W`) sends the partial call back and holds.

Dupes are never blocked, in Run or S&P: they're worked and logged like any other
call, and the entry window flags them with a red **DUPE** badge instead.

**Search & Pounce**

| State | Enter sends | Then |
| --- | --- | --- |
| Exchange not complete, cursor in the call field | F4 (my call) | cursor stays put; press again to repeat |
| Exchange not complete, cursor in the exchange (after Space) | F8 (Agn?) | |
| Exchange only pre-filled from [call history](reference-data.md), cursor in the call field | F4 (my call) | cursor stays put; Space to confirm the exchange |
| Exchange complete | F2 (exchange) | QSO is logged |
| Exchange complete and F2 already sent | nothing more | QSO is logged |

So a Run QSO is: type the call, Enter, Enter. An S&P QSO is: type the call,
Enter (your call), Space, copy their exchange, Enter.

### Without ESM: Ins / ; and '

These work with ESM on or off, as in N1MM's "Semi-CT" and "Early N1MM" styles:

- **Ins** or **;** — send his call + your exchange (F5 + F2) and move to the exchange.
- **'** — send your TU (F3) and log the QSO.
- **Alt+Enter** (⌥↩) — log without sending anything (they've moved on, or you
  worked it by voice). **Ctrl+Alt+Enter** (⌘⌥↩) logs even if the exchange is
  missing or invalid — e.g. a DX station that sent only a report.
- **F6** is **QSO B4**, the standard N1MM reply to a station you've already worked.

## Auto-CQ

**Macros → Auto-CQ** repeats F1 (your CQ) on a timer while you're in Run mode
and haven't started typing a callsign. The **↻** button beside the F-keys turns it
on and off too, and is lit while it's on. Turning it on calls CQ right away (and
switches to Run).

It stays on until you turn it off. Typing a call, pressing **Esc**, or switching to
S&P only pauses it: work the station, then call CQ again (F1, or Enter with ESM) and
it goes back to repeating.

Set the time under **Macros → Auto-CQ Interval** (2–30 s). It's the time spent
*listening*: it starts when the CQ ends, however long the CQ is. For CW the end is
worked out from the message and the CW speed; for phone it's the end of the
recording. Sending any other message restarts the wait.

## Limitations

- Phone macros need a readable `.wav` file and Qt Multimedia (bundled in
  packaged builds).
- Auto-CQ only repeats in Run mode and pauses the moment you start entering a
  call, so it never CQs over a contact in progress.
- Substitution tokens are fixed to the set above.
