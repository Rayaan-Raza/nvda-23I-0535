"""CLI: build the normalized NVDA dataset and its manifest.

Example (this is what the DVC `prepare` stage runs):

    python -m nvda_market_intelligence.data.build \
        --source data/raw/all_stocks_5yr.csv \
        --output data/processed/nvda.csv \
        --manifest data/manifests/nvda_dataset_manifest.json \
        --params params.yaml

Exit codes: 0 = success, 2 = validation failure (report written), 1 = other error.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date
from pathlib import Path
from typing import Any

from nvda_market_intelligence.data.ingest import (
    DataPipelineError,
    DataValidationError,
    build_nvda_dataset,
)

log = logging.getLogger("nvda.data.build")


def _read_snapshot_params(path: Path) -> tuple[date | None, str | None]:
    """Read `snapshot.through` and `snapshot.label` from a small, flat params.yaml.

    Only a minimal `key: value` subset is parsed, so no YAML dependency is needed.
    """
    section: str | None = None
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if not line.startswith(" ") and line.endswith(":"):
            section = line[:-1].strip()
            continue
        if section == "snapshot" and ":" in line:
            key, value = line.strip().split(":", 1)
            values[key.strip()] = value.strip().strip("'\"")
    through_raw = values.get("through", "null")
    through = None if through_raw in {"", "null", "~", "None"} else date.fromisoformat(through_raw)
    label = values.get("label") or None
    return through, label


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # newline="\n": the bytes must match on every OS. The manifest's hash is
    # recorded in dvc.lock and Git stores LF.
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--params", type=Path, help="params.yaml with snapshot.through/label")
    parser.add_argument("--through", type=date.fromisoformat, help="inclusive cutoff date")
    parser.add_argument("--label", help="snapshot label, e.g. v1")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    through, label = args.through, args.label
    if args.params is not None:
        p_through, p_label = _read_snapshot_params(args.params)
        through = through or p_through
        label = label or p_label

    try:
        result = build_nvda_dataset(
            args.source, args.output, through=through, snapshot_label=label, path_root=Path.cwd()
        )
    except DataValidationError as exc:
        report_path = args.manifest.with_name("validation_failure_report.json")
        _write_json(report_path, exc.report.to_dict())
        log.error(
            "NVDA validation failed: %s (report: %s)", exc.report.counts_by_rule(), report_path
        )
        return 2
    except (DataPipelineError, OSError, ValueError) as exc:
        log.error("data build failed: %s", exc)
        return 1

    _write_json(args.manifest, result.manifest)
    out = result.manifest["output"]
    log.info(
        "wrote %s rows=%d %s..%s sha256=%s",
        out["path"],
        out["rows"],
        out["first_date"],
        out["last_date"],
        out["sha256"],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
