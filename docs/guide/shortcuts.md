# Keyboard shortcuts

![Keyboard Shortcuts dialog](../screenshots/shortcuts.png)

Open the in-app reference from **Help → Keyboard Shortcuts…** (`Ctrl+/`). The
same key specs are assigned to the menu actions, so what you see here always
matches the menus. On macOS, `Ctrl` is shown and used as `⌘`.

## Commands

| Shortcut | Action |
| --- | --- |
| `Ctrl+N` | New log |
| `Ctrl+Shift+O` | Open log… |
| `Ctrl+O` | Set operator (who's at the key) |
| `Ctrl+E` | Export ADIF… |
| `Ctrl+Shift+E` | Export Cabrillo… |
| `Ctrl+Shift+R` | Select radio… |
| `Ctrl+M` | Edit macros… |
| `Ctrl+Shift+M` | Toggle ESM (Enter sends messages) |
| `Ctrl+Shift+S` | Sections Worked window |
| `Ctrl+Shift+T` | [Statistics](statistics.md) window |
| `Ctrl+Shift+N` | Toggle network panel |
| `Ctrl+↓` / `Ctrl+↑` | Next unworked [cluster spot](dx-cluster.md), higher / lower in frequency |
| `Ctrl+Alt+↓` / `Ctrl+Alt+↑` | Next new multiplier, higher / lower in frequency |
| `Ctrl+/` | Keyboard shortcuts (this window) |

## Operating keys

| Key | Action |
| --- | --- |
| `F1`–`F12` | Send the F-key macro for the current Run / S&P bank |
| `Enter` | Log the QSO / advance to the next field (ESM: send the next message) |
| `Alt+Enter` (`⌥↩`) | Log the QSO without sending anything |
| `Ctrl+Alt+Enter` (`⌘⌥↩`) | Log even if the exchange is missing or invalid |
| `Ins` or `;` | Send his call + exchange (F5 + F2) and move to the exchange |
| `'` | Send TU (F3) and log |
| `↑` / `↓` in the entry fields | Step RIT, tune the radio, or change the CW speed — your choice for Run and for S&P (see below) |
| `Ctrl+R` | Reset RIT to zero (on macOS both `⌘R` and `⌃R` work) |
| `Esc` | Emergency stop transmitting |
| `Alt+U` (`⌥U`) | Toggle Run / Search & Pounce |
| `Space` / `Tab` | Move between the call and exchange fields. `Space` in an empty call field takes the call hint from the [DX cluster](dx-cluster.md) |

## Limitations

- Shortcuts are fixed (not user-remappable in-app).
- F-key behavior depends on the active macro bank — see [Macros & ESM](macros.md).

## Up/Down arrow keys

**Macros → Up/Down Arrow Keys…** chooses what `↑` / `↓` do in the call and
exchange fields, separately for Run and for Search & Pounce:

| Choice | What a press does |
| --- | --- |
| Step RIT | Moves the receiver's RIT by the RIT step (default 10 Hz). Flex and Icom. |
| Tune the radio frequency | Moves the dial by the tuning step (default 50 Hz). Any radio the logger can tune. |
| Change CW speed (WPM) | Raises / lowers the macro keyer speed by 1 WPM. |
| Nothing | The arrow keys do nothing in the entry fields. |

The defaults are **Step RIT** in Run and **Tune the radio frequency** in S&P. Hold
the key to keep stepping. If the radio can't do the chosen action (for example RIT
on a manual or Hamlib radio), the arrows change the CW speed instead. The live CW
keyboard always uses `↑` / `↓` for its own speed. With **S&P — Wipe entry on QSY**
on, tuning with the arrow keys never wipes the entry: it's treated as zero-beating
the station you're working.

**(S&P) Reset RIT to zero when freq changes more than: [ 75 ] Hz** — when S&P's
arrows are set to **Step RIT**, tick this to zero the radio's RIT once the dial
moves on to another station: more than the number of hertz you enter (default 75)
from where the RIT was set. Small dial nudges within that keep the offset; the RIT
itself never counts as a frequency change. The checkbox and the threshold are saved
with your other preferences.
