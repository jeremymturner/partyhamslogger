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
| `Ctrl+Shift+N` | Toggle network panel |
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
| `↑` / `↓` in the call field | RIT up / down 10 Hz (Flex, Icom — hold to keep stepping) |
| `Ctrl+R` | Reset RIT to zero (on macOS both `⌘R` and `⌃R` work) |
| `↑` / `↓` in other entry fields | Raise / lower the CW keyer speed (WPM) |
| `Esc` | Emergency stop transmitting |
| `Alt+U` (`⌥U`) | Toggle Run / Search & Pounce |
| `Space` / `Tab` | Move between the call and exchange fields |

## Limitations

- Shortcuts are fixed (not user-remappable in-app).
- F-key behavior depends on the active macro bank — see [Macros & ESM](macros.md).
