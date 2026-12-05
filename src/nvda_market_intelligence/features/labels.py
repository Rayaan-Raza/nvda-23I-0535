"""Next-session direction labels (DECISIONS.md D-001).

    y[t] = 1  iff  close[t+1] >  close[t]   (UP)
    y[t] = 0  iff  close[t+1] <= close[t]   (DOWN; ties are DOWN)
    y[last] = <NA>                          (no next session is visible yet)

The input must already be a single-ticker series sorted by date. This module
never sees the mixed-ticker source.
"""

from __future__ import annotations

import pandas as pd


def make_labels(close: pd.Series) -> pd.Series:
    """Return nullable Int64 labels aligned to `close`. The final row is always <NA>."""
    next_close = close.shift(-1)
    known = next_close.notna() & close.notna()
    labels = pd.Series(pd.NA, index=close.index, dtype="Int64", name="y")
    labels.loc[known] = (next_close.loc[known] > close.loc[known]).astype("int64")
    return labels


def label_dates(dates: pd.Series) -> pd.Series:
    """Date on which each label becomes observable: the next session's date.

    Used to prove training labels have matured before a prediction is made.
    """
    return dates.shift(-1).rename("label_date")
