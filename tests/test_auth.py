import json
import stat
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from google.auth.exceptions import RefreshError

from jobpilot import google_auth
from jobpilot.config import load_config
from jobpilot.errors import AuthExpiredError, AuthRequiredError, CredentialsMissingError


def write_token(cfg, *, expired=True, refresh_token="r"):
    expiry = datetime.now(UTC) + (timedelta(hours=-1) if expired else timedelta(hours=1))
    cfg.token_path.write_text(
        json.dumps(
            {
                "token": "access",
                "refresh_token": refresh_token,
                "client_id": "id.apps",
                "client_secret": "s",
                "token_uri": "https://oauth2.googleapis.com/token",
                "scopes": list(google_auth.SCOPES),
                "expiry": expiry.replace(tzinfo=None).isoformat() + "Z",
            }
        )
    )


def test_missing_credentials_says_exactly_where(jobpilot_home):
    cfg = load_config()
    with pytest.raises(CredentialsMissingError) as ei:
        google_auth.run_auth_flow(cfg)
    assert str(cfg.credentials_path) in str(ei.value)
    assert "Desktop app" in str(ei.value)


def test_no_token_requires_auth():
    with pytest.raises(AuthRequiredError, match="jobpilot auth"):
        google_auth.load_credentials(load_config())


def test_corrupt_token_requires_auth():
    cfg = load_config()
    cfg.token_path.write_text("{not json")
    with pytest.raises(AuthRequiredError, match="jobpilot auth"):
        google_auth.load_credentials(cfg)


def test_valid_token_is_returned_without_refresh():
    cfg = load_config()
    write_token(cfg, expired=False)
    with patch("google.oauth2.credentials.Credentials.refresh") as refresh:
        creds = google_auth.load_credentials(cfg)
    assert creds.token == "access" and not refresh.called


def test_expired_token_is_refreshed_and_saved_600():
    cfg = load_config()
    write_token(cfg)

    def fake_refresh(self, request):
        self.token = "new-access"
        self.expiry = (datetime.now(UTC) + timedelta(hours=1)).replace(tzinfo=None)

    with patch("google.oauth2.credentials.Credentials.refresh", fake_refresh):
        creds = google_auth.load_credentials(cfg)
    assert creds.token == "new-access"
    assert json.loads(cfg.token_path.read_text())["token"] == "new-access"
    assert stat.S_IMODE(cfg.token_path.stat().st_mode) == 0o600


def test_revoked_refresh_token_tells_user_to_rerun_auth():
    cfg = load_config()
    write_token(cfg)
    with patch(
        "google.oauth2.credentials.Credentials.refresh",
        side_effect=RefreshError("invalid_grant: Token has been expired or revoked."),
    ):
        with pytest.raises(AuthExpiredError) as ei:
            google_auth.load_credentials(cfg)
    assert "jobpilot auth" in str(ei.value) and "7 days" in str(ei.value)
    assert not ei.value.retryable


def test_missing_scopes_helper():
    assert google_auth.missing_scopes(" ".join(google_auth.SCOPES)) == set()
    assert google_auth.missing_scopes(list(google_auth.SCOPES[:2])) == set(google_auth.SCOPES[2:])
    assert google_auth.missing_scopes(None) == set(google_auth.SCOPES)


def test_auth_flow_refuses_partial_consent(jobpilot_home):
    cfg = load_config()
    cfg.credentials_path.write_text(json.dumps({"installed": {"client_id": "x"}}))

    class FakeCreds:
        granted_scopes = [google_auth.SCOPES[0]]
        scopes = list(google_auth.SCOPES)

    with patch("google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file") as f:
        f.return_value.run_local_server.return_value = FakeCreds()
        with pytest.raises(AuthRequiredError, match="tick every checkbox"):
            google_auth.run_auth_flow(cfg)
        kwargs = f.return_value.run_local_server.call_args.kwargs
    assert kwargs["access_type"] == "offline" and kwargs["prompt"] == "consent"
    assert f.call_args.args[1] == google_auth.SCOPES
    assert not cfg.token_path.exists()
    assert stat.S_IMODE(cfg.credentials_path.stat().st_mode) == 0o600
