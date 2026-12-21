"""Log statistics: group, split, measure and compare QSOs (Qt-free).

``data`` turns a log into columns, ``compute`` answers one panel's question about
them, and ``views`` describes the panels and dashboards the user builds. The
window that draws them is ``ui/stats_window.py``.
"""

from partyhams.stats.compute import Column, Result, Row, compute, previous_totals
from partyhams.stats.data import Dataset
from partyhams.stats.views import Dashboard, PanelSpec, StatsSettings

__all__ = [
    "Column",
    "Dashboard",
    "Dataset",
    "PanelSpec",
    "Result",
    "Row",
    "StatsSettings",
    "compute",
    "previous_totals",
]
