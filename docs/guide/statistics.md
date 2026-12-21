# Statistics

![Statistics window](../screenshots/statistics.png)

Open from **View → Statistics…** (`Ctrl+Shift+T`). It is a window of its own, so you
can put it on another screen or full screen in the operating tent. It updates a
moment after every QSO, whether it was logged here or on another networked
station. If it's open when you quit, it comes back next time, and it stays open when
you switch logs.

## Dashboards

Each tab is a **dashboard**: a page of panels. You start with six (Overview,
Operators, Rate, Bands & modes, Map, Sections & countries). They're ordinary dashboards,
so change or delete them as you like.

The **Dashboards** menu makes a new one, duplicates, renames or deletes the current
one, and can add any of the starters again. Drag tabs to reorder them.

Dashboards belong to the app, not to a log: the same ones work for every contest.
**Section / area** follows the contest: sections in Field Day, states in POTA, zones
in CQ WW, and countries where the exchange has no location.

## Building a panel

![Panel editor](../screenshots/statistics-editor.png)

**Add Panel…**, or **⋯ → Edit…** on a panel (or double-click its title). The preview
shows your own log as you choose.

| Choice | What it does |
| --- | --- |
| Show | What to measure: QSOs, QSOs per hour, points, points per hour, points per QSO, new multipliers, different callsigns, dupes, hours on the air |
| Grouped by | One bar, line point or row for each: time, hour of day, day, operator, station, band, mode, section / area, country, continent, zone, prefix, callsign, or any field of the contest's exchange |
| Split by | Divides each of those again, to compare: operators split by mode, bands split by operator, hours split by day. **Several measures side by side** makes a scoreboard with the columns you tick |
| Drawn as | Bars, lines, heat map, table, big numbers or a [map](#map) |
| Values as | Plain values, % of the total, % within each row, or a running total |
| Time range | The dashboard's, or this panel's own, such as the last hour |
| Time step | How long each step of a timeline is |
| Order / At most | Sorting, and how many rows to keep |
| Only | Count only some operators, bands, sections… |

For example, QSOs per hour by person and mode is *Show* **QSOs per hour**, *Grouped
by* **Operator**, *Split by* **Mode**.

The **⋯** menu also changes the chart type, time range and size. Drag a panel by its
title to move it.

## Map

![Map of the United States](../screenshots/statistics-map.png)

The **Map** dashboard shows where your QSOs were. If you had Statistics open before
maps were added, get it from **Dashboards → Add a Starter Dashboard → Map**, or set
any panel's **Drawn as** to Map. The buttons above the map choose how much to show:

- **World** shades each country. Alaska, Hawaii, Corsica and other separate DXCC
  entities are shaded separately. Those too small to see are dots.
- **Continent** shows one continent, with the US and Canada divided into states and
  provinces.
- **Country** shows one country, with the US and Canada divided up.

Overseas parts that are too far away to fit, such as French Guiana or the Azores, have
maps of their own in the list.

On the World and Continent maps, **click a country** to open its Country map.

The **orange circles** on a Country map are ARRL sections. They appear only where a
state or province has more than one section, such as Eastern and Western Washington.
The number is the QSOs from that section, more QSOs make a bigger circle, and a state's
circles add up to the state's own number. Where a state is a single section, the
state's number is the section's. In contests that exchange grid squares, the circles
are grid squares.

The list beside the buttons picks the continent or country, busiest first. **Most
worked** follows the log.

Every place you've worked has its number on it. If there's no room inside, the number
sits beside the place with a line pointing to it. In a small panel some may still have
to be left out, so make the panel bigger or point at the place.

The numbers at the bottom are for stations on that map only. Point at a place for its
own numbers.

On a Country map, **click a state or a circle** for more detail. Its QSOs by mode and
by operator open along the bottom of the map and stay up to date as you log. Click it
again, or the ✕, to close them. **Filter Dashboard to This** narrows every panel to that
place.

The map can show any
measure, and **Split by** adds a breakdown, such as by operator, when you point.

A state is known only if the exchange gives it, as a section, state or province. US
and Canadian stations that didn't send one are counted at the bottom right, not
guessed from their callsign.

## Sorting, filtering and comparing

![Operators dashboard](../screenshots/statistics-operators.png)

- **Sort** a table by clicking a heading. Click again to reverse.
- **Click a bar, cell or row** to filter the window to it: click an operator to see
  only their bands, sections and rate. Click again, or the ✕ on the filter, to go back.
  ([Maps](#map) show details instead.)
- **Filter** picks several values at once, so you can compare just two operators.
- **Point** at anything for its exact numbers. On a line chart you get every line at
  that moment.
- A big number for a "last …" range also shows the change from the equally long
  time just before it.
- In a **finished log** (no QSO for 12 hours), "last hour" and the other "last …"
  ranges count back from the final QSO, so you see how the event ended. The top of the
  window says when that's so. Log another QSO and it goes back to the clock.
- **Pause** holds the numbers still while you look. Nothing is missed.

**⋯ → Copy as Table** pastes into a spreadsheet, **Copy as Picture** into a chat or
report, and **Save as CSV…** writes a file.

## How rates are worked out

- **Along a timeline**, a rate is the QSOs in each step scaled to an hour. A step
  that isn't complete is drawn fainter: the one in progress, or the one a finished log
  stopped in. "Last …" ranges start on a whole step, so they can reach back a little
  further than their name says.
- **Everywhere else**, it's QSOs per hour **on the air**. Breaks of more than 30
  minutes aren't counted, so nobody's rate suffers for the hours they slept. A QSO
  with no other within half an hour counts as half an hour.
- By operator, station, band or mode, that's the time on the air *there*.
  "CW: 40/h" means 40 an hour while someone was on CW.
- By section, country or callsign, it's shared time: the QSOs from that section for
  every hour the operator (or everyone) was on the air.

## Limitations

- All times are UTC.
- A timeline has at most 500 steps. If the step you choose would make more, the next
  longer one that fits is used.
- Panels count every QSO in the log, dupes included (a dupe earns no points). The
  line at the top of the window is the contest's own count, without dupes.
- Points don't include power multipliers or bonuses. The line at the top has the
  full score.
- A chart shows at most eight colors. With more, the smallest are combined as
  "Other"; a table or heat map shows them all.
- Bars that don't fit are left out, and the panel says how many. Make it taller, or
  show it as a table.
- Filters last until you clear them, switch logs or quit. Filters set inside a panel
  are saved with it.
- Run and Search & Pounce aren't recorded in the log, so they can't be compared.
