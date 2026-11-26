import stat
from datetime import time
from pathlib import Path

import pytest

from jobpilot.config import ensure_private_dir, load_config, write_private_file
from jobpilot.errors import ConfigError


def test_first_run_creates_private_dir_and_default_config(jobpilot_home):
    cfg = load_config()
    assert cfg.home == jobpilot_home
    assert stat.S_IMODE(jobpilot_home.stat().st_mode) == 0o700
    assert stat.S_IMODE(cfg.config_path.stat().st_mode) == 0o600
    assert cfg.timezone == "America/Los_Angeles"
    assert cfg.follow_up_after_days == 7
    assert cfg.interview_hours.start == time(9) and cfg.interview_hours.end == time(17)
    assert cfg.interview_hours.days == frozenset(range(5))
    assert cfg.db_path == jobpilot_home / "jobpilot.db"
    assert cfg.token_path == jobpilot_home / "token.json"
    assert cfg.credentials_path == jobpilot_home / "credentials.json"


def test_custom_values_and_data_dir(jobpilot_home, tmp_path):
    jobpilot_home.mkdir(mode=0o700)
    (jobpilot_home / "config.toml").write_text(f"""
user_name = "Sam"
user_email = "Sam@Example.com"
timezone = "America/New_York"
follow_up_after_days = 5
data_dir = "{tmp_path / "data"}"
[interview_hours]
start = "10:30"
end = "16:00"
days = ["Mon", "wed"]
""")
    cfg = load_config()
    assert cfg.user_email == "sam@example.com"
    assert cfg.tz.key == "America/New_York"
    assert cfg.interview_hours.days == frozenset({0, 2})
    assert cfg.interview_hours.start == time(10, 30)
    assert cfg.db_path == tmp_path / "data" / "jobpilot.db"
    assert stat.S_IMODE((tmp_path / "data").stat().st_mode) == 0o700


@pytest.mark.parametrize(
    "body,match",
    [
        ('timezone = "Mars/Olympus"', "timezone"),
        ("follow_up_after_days = 0", "follow_up_after_days"),
        ("tyop = 1", "Unknown keys"),
        ("not toml ===", "Cannot read"),
        ('[interview_hours]\nstart = "18:00"\nend = "09:00"', "before"),
        ('[interview_hours]\ndays = ["funday"]', "unknown day"),
    ],
)
def test_invalid_config_is_rejected(jobpilot_home, body, match):
    jobpilot_home.mkdir(mode=0o700)
    (jobpilot_home / "config.toml").write_text(body)
    with pytest.raises(ConfigError, match=match):
        load_config()


def test_existing_user_data_dir_is_not_chmodded(jobpilot_home, tmp_path):
    shared = tmp_path / "Documents"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    jobpilot_home.mkdir(mode=0o755)
    jobpilot_home.chmod(0o755)
    (jobpilot_home / "config.toml").write_text(f'data_dir = "{shared}"')
    cfg = load_config()
    assert stat.S_IMODE(shared.stat().st_mode) == 0o755  # not ours: left alone
    assert stat.S_IMODE(jobpilot_home.stat().st_mode) == 0o700  # dedicated: tightened
    assert cfg.db_path == shared / "jobpilot.db"


def test_refuses_home_or_root(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    fake_home.mkdir(mode=0o755)
    monkeypatch.setenv("HOME", str(fake_home))
    for bad in (fake_home, Path("/")):
        with pytest.raises(ConfigError, match="Refusing"):
            ensure_private_dir(bad, dedicated=True)
    monkeypatch.setenv("JOBPILOT_HOME", str(fake_home))
    with pytest.raises(ConfigError):
        load_config()
    assert stat.S_IMODE(fake_home.stat().st_mode) == 0o755


def test_path_that_is_a_file_is_refused(tmp_path):
    f = tmp_path / "file"
    f.write_text("x")
    with pytest.raises(ConfigError, match="not a directory"):
        ensure_private_dir(f, dedicated=True)


def test_aliases_and_quota_settings(jobpilot_home):
    jobpilot_home.mkdir(mode=0o700)
    (jobpilot_home / "config.toml").write_text(
        'user_email = "me@example.com"\nuser_aliases = ["Me@Alias.example"]\n'
        "gmail_quota_units_per_minute = 1200\n"
    )
    cfg = load_config()
    assert cfg.self_addresses == ("me@example.com", "me@alias.example")
    assert cfg.gmail_quota_units_per_minute == 1200


@pytest.mark.parametrize(
    "body",
    [
        "gmail_quota_units_per_minute = 0",
        "gmail_quota_units_per_minute = 999999",
        'user_aliases = "me@x.com"',
        "user_aliases = [1]",
    ],
)
def test_bad_aliases_or_quota(jobpilot_home, body):
    jobpilot_home.mkdir(mode=0o700)
    (jobpilot_home / "config.toml").write_text(body)
    with pytest.raises(ConfigError):
        load_config()


def test_default_config_has_quota_and_aliases():
    cfg = load_config()
    assert cfg.gmail_quota_units_per_minute == 3000 and cfg.user_aliases == ()


def test_write_private_file_is_600_and_atomic(tmp_path):
    p = tmp_path / "token.json"
    write_private_file(p, "{}")
    assert p.read_text() == "{}"
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".*tmp"))


def test_cache_and_full_sync_settings(jobpilot_home):
    jobpilot_home.mkdir(mode=0o700)
    (jobpilot_home / "config.toml").write_text(
        "max_cache_age_days = 30\nfull_sync_max_messages = 5000\n"
    )
    cfg = load_config()
    assert (cfg.max_cache_age_days, cfg.full_sync_max_messages) == (30, 5000)


@pytest.mark.parametrize("body", ["max_cache_age_days = 0", "full_sync_max_messages = 1"])
def test_bad_cache_or_full_sync_settings(jobpilot_home, body):
    jobpilot_home.mkdir(mode=0o700)
    (jobpilot_home / "config.toml").write_text(body)
    with pytest.raises(ConfigError):
        load_config()
