# Contest catalog

PartyHams ships ~90 contests as **data**, not code. Each contest is one entry
in [`src/partyhams/contest/data/catalog.json`](../src/partyhams/contest/data/catalog.json),
and one engine — `CatalogContest` in
[`src/partyhams/contest/catalog.py`](../src/partyhams/contest/catalog.py) —
interprets every entry. Catalog contests appear under **Activity → Contesting**
in the New Log dialog.

## Where the data came from

The entries were ported from the contest plugins of
[not1mm](https://github.com/mbridak/not1mm) by Michael Bridak K6GTE (GPL-3.0,
like PartyHams). Each plugin's exchange, dupe rule, points, multipliers and
score formula were translated into the vocabulary below; each entry's
`source` names the plugin it came from. not1mm's hand-written UI, database and
Cabrillo code was not copied.

Where a plugin rule can't be expressed in the vocabulary (power multipliers,
bonus stations, time-of-day doubling, per-period scoring, …) the entry is the
closest approximation and carries `"approximate": true` with an `approx_note`.
The New Log dialog shows that note, so operators know to check the score
against the sponsor's rules.

Country-dependent rules use the AD1C country file bundled at
`src/partyhams/core/data/cty.dat` (`partyhams.core.cty`). Regenerate it with
`scripts/cty_json_to_dat.py`, or drop in a fresh `cty.dat` from
[country-files.com](https://www.country-files.com/).

## Entry format

```jsonc
{
  "id": "cq-ww-cw",              // stable id (stored in the log file — never rename)
  "name": "CQ WW CW",
  "cabrillo": "CQ-WW-CW",        // Cabrillo CONTEST: name
  "source": "cq_ww_cw.py",       // the not1mm plugin it was ported from
  "modes": ["CW"],               // mode groups: CW / PHONE / DIGITAL
  "bands": ["160m", "80m", "40m", "20m", "15m", "10m"],
  "dupe": "band",                // once | band | band_mode | none
  "dupe_period_hours": 2,        // optional: may re-work after this many hours
  "rst": true,                   // RST is part of the exchange
  "serial": false,               // this station sends an auto serial number
  "exchange": [                  // received fields, in typing order (RST excluded)
    {"name": "zone", "label": "CQ Zone", "sent": true, "required": true,
     "pattern": "^[0-9]{1,2}$"}  // sent: we send a fixed value, asked at log setup
  ],
  "hint": "CQ Zone No.",
  "points": POINTS,
  "mults": [MULT, ...],
  "score": "points_x_mults",     // | points | qso_count | points_x_one_plus_mults
  "rules_url": "https://www.cqww.com/rules/",
  "cq": "TEST",                  // optional word for the CQ macro (CQ SS, CQ NA, …)
  "macros": {                    // optional per-key overrides of the default F-keys
    "CW.RUN": {"2": ["Exch", "{SN} {PREC} {MYCALL} {CHECK} {SECTION}"]}
  },
  "summary": "…",
  "approximate": false,
  "approx_note": "…"
}
```

### Conditions (`COND`): an object, every key must hold

| key | value | true when |
| --- | --- | --- |
| `same_country` / `same_continent` | bool | the worked station is (not) in my DXCC entity / continent |
| `my_continent` / `their_continent` | str or list | continent code(s) NA SA EU AF AS OC AN |
| `my_country` / `their_country` | list | DXCC primary prefixes as in cty.dat (`K`, `VE`, `DL`, `JA`, …) |
| `my_portable` / `their_portable` | bool | the call ends `/P`, `/M`, `/MM` or `/AM` |
| `mode` / `band` | str or list | the QSO's mode group / band |
| `field_present` | field name | the received field is non-empty |
| `field_numeric` | field name | the received field is all digits ("Prov or #" → DX) |
| `field_in` | `{"field", "values"}` | the received field is one of the values |
| `my_field_in` | `{"field", "values"}` | **our** sent-exchange field is one of the values |
| `not` | COND | negation |
| `any` | [COND, …] | at least one holds |

### Points (`POINTS`)

- `{"fixed": 1}`
- `{"by_mode": {"CW": 2, "PHONE": 1, "DIGITAL": 2}}`
- `{"by_band": {"160m": 4, "default": 1}}`
- `{"cases": [{"when": COND, "points": POINTS}, …], "default": POINTS}`: first match wins
- `{"distance": {"divisor_km": 500, "base": 1, "my_grid_field": "grid"}}`: base + km ÷ divisor (or `"per_km"`)
- `{"field_value": {"field": "power", "default": 1}}`: the received field's number

### Multipliers (`MULT`)

```jsonc
{"kind": "field", "field": "zone", "transform": null, "per": "band",
 "label": "Zones", "when": COND}
```

`kind`: `field` (a received field), `dxcc`, `wpx_prefix`, `continent`,
`cq_zone`, `itu_zone` (from the call via cty), `call` (each callsign),
`call_last` (last character of the call), `slot` (a constant, so `per` counts
bands / modes / band-modes used).
`transform`: `grid4`, `numeric`, `first1`, `first2`.
`per`: `contest`, `band`, `mode`, `band_mode`.

### Default F-key macros

Every catalog contest gets default macros built from its entry, so nothing has
to be downloaded or imported:

| key | CW Run | CW S&P |
| --- | --- | --- |
| F1 | `CQ <cq> {MYCALL} {MYCALL} <cq>` | same |
| F2 | `5NN {EXCH}` (no `5NN` when `rst` is false; ESM sends F5 his call first) | `TU 5NN {EXCH}` |
| F3 | `TU {MYCALL} {LOG}` | `TU {LOG}` |
| F4 / F5 | `{MYCALL}` / `{CALL}` | same |
| F6 | `QSO B4` (N1MM standard: tells a dupe you already worked them) | same |
| F8–F10 | `AGN?`, `NR?` (serial contests) or `EXCH?`, `CL?` | same |
| F12 | `{WIPE}` | same |

`{EXCH}` is our fixed sent fields in exchange order, with the serial number
where the contest sends one. `{SN}` is the serial alone, and any sent field is
available by name (`{PREC}`, `{CHECK}`, …). Phone keys start with labels only,
since they hold recorded `.wav` files. Operators edit any of this per contest in
the macro editor. Their edits are saved separately and always win over the
defaults; a contest with an unusual exchange order overrides keys with `macros`.

## Adding or fixing a contest

Edit `catalog.json`, then run `make test`. `tests/test_catalog.py` loads and
scores every entry, so a typo in the vocabulary fails the build.
