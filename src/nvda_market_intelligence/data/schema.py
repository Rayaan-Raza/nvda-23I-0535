"""Data contract constants shared by ingestion, validation and (later) replay."""

from __future__ import annotations

from typing import Final

# The six contractual bar columns, in the exact order required by the assignment README.
CONTRACT_COLUMNS: Final[tuple[str, ...]] = ("date", "open", "high", "low", "close", "volume")
PRICE_COLUMNS: Final[tuple[str, ...]] = ("open", "high", "low", "close")

# The supplied development CSV (all_stocks_5yr.csv) adds a ticker column.
TICKER_COLUMN: Final = "Name"
SOURCE_COLUMNS: Final[tuple[str, ...]] = (*CONTRACT_COLUMNS, TICKER_COLUMN)

TARGET_TICKER: Final = "NVDA"

# Version of the normalized dataset layout. Bump it if columns or encoding change.
DATASET_SCHEMA_VERSION: Final = "nvda-bars/1.0"
