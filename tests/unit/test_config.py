"""Unit tests for runtime configuration (Gate 1)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from nvda_market_intelligence.config import ConfigError, DataMode, Secret, Settings

pytestmark = pytest.mark.unit

SENTINEL_TOKEN = "tok-SENTINEL-do-not-leak-1234567890"  # noqa: S105 - fake test value
SENTINEL_WEBHOOK = "https://example.invalid/services/SENTINEL/WEBHOOK"


def offline_env(**overrides: str) -> dict[str, str]:
    env = {"ROLL_NO": "23I-0535", "DATA_MODE": "offline"}
    env.update(overrides)
    return env


def replay_env(**overrides: str) -> dict[str, str]:
    env = {
        "ROLL_NO": "23I-0535",
        "DATA_MODE": "replay",
        "MARKET_API_URL": "https://market.example.invalid",
        "MARKET_API_TOKEN": SENTINEL_TOKEN,
        "SESSION_ID": "demo-01",
    }
    env.update(overrides)
    return env


def test_offline_starts_without_any_credentials() -> None:
    s = Settings.from_env(offline_env())
    assert s.data_mode is DataMode.OFFLINE
    assert not s.is_replay
    assert s.market_api_url is None
    assert s.market_api_token is None
    assert s.session_id is None


def test_defaults_match_assignment_env_example() -> None:
    s = Settings.from_env(offline_env())
    assert s.dataset_path == Path("/data/nvda.csv")
    assert s.poll_seconds == 5.0
    assert s.bars_limit == 750
    assert s.evidence_path == Path("/evidence")
    assert s.log_level == "INFO"


def test_data_mode_defaults_to_offline_when_unset() -> None:
    assert Settings.from_env({"ROLL_NO": "23I-0535"}).data_mode is DataMode.OFFLINE


@pytest.mark.parametrize("roll", ["0123", "007-X", "23I-0535"])
def test_roll_no_is_kept_as_exact_string(roll: str) -> None:
    s = Settings.from_env(offline_env(ROLL_NO=roll))
    assert s.roll_no == roll
    assert isinstance(s.roll_no, str)


@pytest.mark.parametrize("roll", ["", "   ", "CHANGE_ME"])
def test_missing_or_placeholder_roll_no_is_rejected(roll: str) -> None:
    with pytest.raises(ConfigError, match="ROLL_NO"):
        Settings.from_env(offline_env(ROLL_NO=roll))


def test_invalid_data_mode_is_rejected() -> None:
    with pytest.raises(ConfigError, match="DATA_MODE"):
        Settings.from_env(offline_env(DATA_MODE="live"))


def test_replay_with_all_credentials_is_valid() -> None:
    s = Settings.from_env(replay_env())
    assert s.is_replay
    assert s.market_api_token is not None
    assert s.market_api_token.get_secret_value() == SENTINEL_TOKEN


def test_replay_without_url_starts_not_configured() -> None:
    """Plan 8.5 item 6: the URL may come later through the URL window."""
    s = Settings.from_env(replay_env(MARKET_API_URL=""))
    assert s.is_replay and s.market_api_url is None


def test_config_admin_token_is_masked_and_runtime_url_flag_parses() -> None:
    s = Settings.from_env(
        replay_env(CONFIG_ADMIN_TOKEN="admin-sentinel", ALLOW_RUNTIME_API_URL="false")  # noqa: S106
    )
    assert s.config_admin_token is not None and "admin-sentinel" not in repr(s)
    assert s.allow_runtime_api_url is False
    assert Settings.from_env(replay_env()).allow_runtime_api_url is True


@pytest.mark.parametrize("missing", ["MARKET_API_TOKEN", "SESSION_ID"])
def test_replay_fails_fast_when_a_credential_is_missing(missing: str) -> None:
    with pytest.raises(ConfigError, match=missing):
        Settings.from_env(replay_env(**{missing: ""}))


def test_replay_error_message_never_contains_secret_values() -> None:
    with pytest.raises(ConfigError) as exc_info:
        Settings.from_env(replay_env(SESSION_ID=""))
    assert SENTINEL_TOKEN not in str(exc_info.value)


@pytest.mark.parametrize(
    ("url", "fragment"),
    [
        ("https://market.example.invalid/v1", "/v1"),
        ("https://market.example.invalid/v1/", "/v1"),
        ("ftp://market.example.invalid", "https://"),
    ],
)
def test_market_api_url_is_validated(url: str, fragment: str) -> None:
    with pytest.raises(ConfigError, match=fragment):
        Settings.from_env(replay_env(MARKET_API_URL=url))


def test_trailing_slash_is_stripped_from_market_api_url() -> None:
    s = Settings.from_env(replay_env(MARKET_API_URL="https://market.example.invalid/"))
    assert s.market_api_url == "https://market.example.invalid"


@pytest.mark.parametrize("limit", ["0", "1501", "-5"])
def test_bars_limit_outside_contract_range_is_rejected(limit: str) -> None:
    with pytest.raises(ConfigError, match="BARS_LIMIT"):
        Settings.from_env(offline_env(BARS_LIMIT=limit))


@pytest.mark.parametrize("limit", ["1", "1500"])
def test_bars_limit_boundaries_are_accepted(limit: str) -> None:
    assert Settings.from_env(offline_env(BARS_LIMIT=limit)).bars_limit == int(limit)


@pytest.mark.parametrize(("name", "value"), [("BARS_LIMIT", "abc"), ("POLL_SECONDS", "fast")])
def test_non_numeric_values_are_rejected(name: str, value: str) -> None:
    with pytest.raises(ConfigError, match=name):
        Settings.from_env(offline_env(**{name: value}))


@pytest.mark.parametrize("seconds", ["0", "-1"])
def test_non_positive_poll_seconds_is_rejected(seconds: str) -> None:
    with pytest.raises(ConfigError, match="POLL_SECONDS"):
        Settings.from_env(offline_env(POLL_SECONDS=seconds))


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ConfigError, match="LOG_LEVEL"):
        Settings.from_env(offline_env(LOG_LEVEL="chatty"))


def test_secrets_never_appear_in_repr_str_or_format() -> None:
    s = Settings.from_env(replay_env(SLACK_WEBHOOK_URL=SENTINEL_WEBHOOK))
    renderings = [repr(s), str(s), f"{s}", f"{s.market_api_token}", str(s.slack_webhook_url)]
    for text in renderings:
        assert SENTINEL_TOKEN not in text
        assert SENTINEL_WEBHOOK not in text


def test_secrets_never_appear_in_log_records(caplog: pytest.LogCaptureFixture) -> None:
    s = Settings.from_env(replay_env(SLACK_WEBHOOK_URL=SENTINEL_WEBHOOK))
    logger = logging.getLogger("nvda.test")
    with caplog.at_level(logging.DEBUG):
        logger.info("loaded settings %s", s)
        logger.info("token=%s webhook=%r", s.market_api_token, s.slack_webhook_url)
    assert SENTINEL_TOKEN not in caplog.text
    assert SENTINEL_WEBHOOK not in caplog.text


def test_secret_equality_does_not_expose_value() -> None:
    assert Secret("a") == Secret("a")
    assert Secret("a") != Secret("b")
    assert repr(Secret("a")) == "Secret('**********')"


def test_settings_are_immutable() -> None:
    s = Settings.from_env(offline_env())
    with pytest.raises(AttributeError):
        s.roll_no = "other"  # type: ignore[misc]
