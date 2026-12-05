"""Repository hygiene checks (Gate 1).

These tests guard the submission contract and secret handling at the file
level: required env keys, `submission.json` keys, prompt-log schema, ignored
secrets and LF normalization.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

# Variable names fixed by the instructor's env.example.txt.
README_ENV_KEYS = {
    "ROLL_NO",
    "DATA_MODE",
    "DATASET_PATH",
    "MARKET_API_URL",
    "MARKET_API_TOKEN",
    "SESSION_ID",
    "POLL_SECONDS",
    "BARS_LIMIT",
    "EVIDENCE_PATH",
    "SLACK_WEBHOOK_URL",
}
SECRET_ENV_KEYS = {"MARKET_API_TOKEN", "SLACK_WEBHOOK_URL"}

SUBMISSION_KEYS = {
    "challenge_path",
    "roll_no",
    "repo_url",
    "plan_path",
    "compose_path",
    "test_command",
    "train_command",
    "evidence_path",
    "prompt_log_path",
    "model_manifest_path",
    "ci_workflow_path",
}
PROMPT_LOG_KEYS = {
    "id",
    "timestamp_utc",
    "tool",
    "task",
    "prompt",
    "response",
    "parent_id",
    "decision",
    "verification",
    "evidence_ref",
}

# Credential shapes that must never appear in committed text files.
SECRET_PATTERNS = [
    re.compile(r"hooks\.slack\.com/services/T[0-9A-Z]+/B[0-9A-Z]+/[0-9A-Za-z]+"),
    re.compile(r"\bxox[abprs]-[0-9A-Za-z-]{10,}"),
    re.compile(r"\bgh[pousr]_[0-9A-Za-z]{30,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, sep, value = stripped.partition("=")
        assert sep, f"malformed line in {path.name}: {line!r}"
        values[key.strip()] = value.strip()
    return values


def git(*args: str) -> subprocess.CompletedProcess[str]:
    git_exe = shutil.which("git")
    assert git_exe is not None, "git is required for repository hygiene tests"
    return subprocess.run([git_exe, *args], cwd=ROOT, capture_output=True, text=True, check=False)


def tracked_files() -> list[str]:
    result = git("ls-files")
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def test_env_example_contains_every_contract_variable() -> None:
    env = parse_env_file(ROOT / ".env.example")
    missing = README_ENV_KEYS - env.keys()
    assert not missing, f".env.example is missing {sorted(missing)}"


def test_env_example_has_no_secret_values() -> None:
    env = parse_env_file(ROOT / ".env.example")
    for key in SECRET_ENV_KEYS:
        assert env[key] == "", f"{key} must be empty in .env.example"


def test_env_example_defaults_to_offline_mode() -> None:
    assert parse_env_file(ROOT / ".env.example")["DATA_MODE"] == "offline"


def test_submission_json_has_exactly_the_required_keys() -> None:
    data = json.loads((ROOT / "submission.json").read_text(encoding="utf-8"))
    assert set(data) == SUBMISSION_KEYS
    assert all(isinstance(v, str) and v for v in data.values())
    assert isinstance(data["roll_no"], str)


def test_submission_repo_url_matches_roll_number() -> None:
    data = json.loads((ROOT / "submission.json").read_text(encoding="utf-8"))
    assert data["repo_url"].rstrip("/").endswith(f"/nvda-{data['roll_no']}")


def test_submission_json_does_not_embed_its_own_commit_sha() -> None:
    # The final SHA is submitted outside the file: a commit cannot contain its own hash.
    data = json.loads((ROOT / "submission.json").read_text(encoding="utf-8"))
    assert not any(re.fullmatch(r"[0-9a-f]{40}", v) for v in data.values())


def test_prompt_log_is_valid_jsonl_with_required_keys() -> None:
    lines = (ROOT / "prompts.jsonl").read_text(encoding="utf-8").splitlines()
    assert lines, "prompts.jsonl must not be empty"
    ids = set()
    for n, line in enumerate(lines, start=1):
        record = json.loads(line)
        assert set(record) == PROMPT_LOG_KEYS, f"line {n} keys: {sorted(record)}"
        assert record["id"] not in ids, f"duplicate id on line {n}"
        assert record["parent_id"] is None or record["parent_id"] in ids, (
            f"line {n}: parent_id must reference an earlier record"
        )
        ids.add(record["id"])


def test_dotenv_and_raw_data_are_git_ignored() -> None:
    for path in (".env", "data/raw/all_stocks_5yr.csv", "data/data_raw/all_stocks_5yr.csv"):
        assert git("check-ignore", "-q", path).returncode == 0, f"{path} is not ignored"


def test_source_and_test_files_are_never_git_ignored() -> None:
    """A broad ignore rule (for example `models/`) once matched the source package."""
    code = [p for d in ("src", "tests") for p in (ROOT / d).rglob("*.py")]
    rel = [p.relative_to(ROOT).as_posix() for p in code]
    ignored = [f for f in rel if git("check-ignore", "-q", "--no-index", f).returncode == 0]
    assert not ignored, f"code files matched by .gitignore: {ignored}"


def test_no_secret_or_data_files_are_tracked() -> None:
    forbidden = re.compile(r"(^|/)\.env$|\.pem$|\.key$|(^|/)id_(rsa|ed25519)|\.csv$")
    offenders = [f for f in tracked_files() if forbidden.search(f)]
    assert not offenders, f"forbidden files tracked: {offenders}"


def test_tracked_text_files_contain_no_credentials() -> None:
    offenders = []
    for rel in tracked_files():
        path = ROOT / rel
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        offenders += [f"{rel}: {p.pattern}" for p in SECRET_PATTERNS if p.search(text)]
    assert not offenders, offenders


def test_tracked_text_files_use_lf_line_endings() -> None:
    result = git("ls-files", "--eol")
    assert result.returncode == 0, result.stderr
    crlf = [line for line in result.stdout.splitlines() if line.startswith("i/crlf")]
    assert not crlf, f"CRLF in index: {crlf}"
