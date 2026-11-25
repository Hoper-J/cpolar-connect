"""
Tests for auth.py - CSRF extraction and login verification.
"""

from unittest.mock import Mock

import pytest
from bs4 import BeautifulSoup

from cpolar_connect.auth import CpolarAuth
from cpolar_connect.exceptions import AuthenticationError, NetworkError


class TestCsrfExtraction:
    """Test CSRF token extraction from login page."""

    def test_extract_csrf_from_hidden_input(self, sample_login_form_html):
        """Should extract CSRF token from hidden input field."""
        soup = BeautifulSoup(sample_login_form_html, "html.parser")
        csrf_input = soup.find("input", {"name": "csrf_token"})
        assert csrf_input is not None
        token = csrf_input.get("value")
        assert token == "1538662349.68##b5aa35f374452a6198004dab20d88b13583c7c2c"

    def test_extract_csrf_from_meta_tag(self):
        """Should extract CSRF token from meta tag as fallback."""
        html = '<html><head><meta name="csrf-token" content="meta_token_123"></head></html>'
        soup = BeautifulSoup(html, "html.parser")
        meta = soup.find("meta", {"name": "csrf-token"})
        assert meta is not None
        assert meta.get("content") == "meta_token_123"

    def test_csrf_token_format(self, sample_login_form_html):
        """CSRF token should have expected format (timestamp##hash)."""
        soup = BeautifulSoup(sample_login_form_html, "html.parser")
        csrf_input = soup.find("input", {"name": "csrf_token"})
        token = csrf_input.get("value")
        # Token format: timestamp##hash
        assert "##" in token
        parts = token.split("##")
        assert len(parts) == 2


class TestLoginVerification:
    """Test login success/failure verification logic."""

    def test_verify_success_redirect_away_from_login(self):
        """Should detect success when redirected away from /login."""
        mock_response = Mock()
        mock_response.url = "https://dashboard.cpolar.com/get-started"

        auth = CpolarAuth.__new__(CpolarAuth)
        result = auth._verify_authentication(mock_response)
        assert result is True

    def test_verify_success_redirect_to_status(self):
        """Should detect success when redirected to status page."""
        mock_response = Mock()
        mock_response.url = "https://dashboard.cpolar.com/status"

        auth = CpolarAuth.__new__(CpolarAuth)
        result = auth._verify_authentication(mock_response)
        assert result is True

    def test_verify_success_redirect_to_dashboard(self):
        """Should detect success when redirected to dashboard page."""
        mock_response = Mock()
        mock_response.url = "https://dashboard.cpolar.com/dashboard"

        auth = CpolarAuth.__new__(CpolarAuth)
        result = auth._verify_authentication(mock_response)
        assert result is True

    def test_verify_failure_still_on_login_page(self):
        """Should detect failure when still on login page."""
        mock_response = Mock()
        mock_response.url = "https://dashboard.cpolar.com/login"

        auth = CpolarAuth.__new__(CpolarAuth)
        result = auth._verify_authentication(mock_response)
        assert result is False


class TestAuthConstruction:
    """CpolarAuth must be usable without a saved config (e.g. during init)."""

    def test_default_base_url_without_config_manager(self):
        auth = CpolarAuth()
        assert auth.base_url == "https://dashboard.cpolar.com"
        assert auth.login_url == "https://dashboard.cpolar.com/login"

    def test_custom_base_url_without_config_manager(self):
        auth = CpolarAuth(base_url="https://example.com")
        assert auth.login_url == "https://example.com/login"

    def test_login_without_credentials_and_config_raises_auth_error(self):
        auth = CpolarAuth()
        with pytest.raises(AuthenticationError):
            auth.login()


class TestLoginErrors:
    """Test error propagation during login."""

    def test_login_propagates_network_error(self, monkeypatch):
        """NetworkError from CSRF fetch must not be rewrapped as AuthenticationError."""
        auth = CpolarAuth.__new__(CpolarAuth)

        def raise_network_error():
            raise NetworkError("connection refused")

        monkeypatch.setattr(auth, "get_csrf_token", raise_network_error)

        with pytest.raises(NetworkError):
            auth.login(username="user@example.com", password="secret")


def _fault(*args, **kwargs):
    raise RuntimeError("boom")


class _LoginPage:
    """What the dashboard answers a request for its login page with."""

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class TestFaultsOfTheProgram:
    """A rejected login sends the user off to check their credentials. What
    the code did not expect says nothing about those: it is passed on as it
    is, to be reported as an internal error."""

    def test_fault_during_login_is_not_an_authentication_error(self, monkeypatch):
        auth = CpolarAuth()
        monkeypatch.setattr(auth, "get_csrf_token", _fault)

        with pytest.raises(RuntimeError):
            auth.login(username="user@example.com", password="secret")

    def test_fault_while_reading_the_login_page_is_not_one_either(self, monkeypatch):
        auth = CpolarAuth()
        monkeypatch.setattr(auth.session, "get", lambda *a, **k: _LoginPage(""))
        monkeypatch.setattr("cpolar_connect.auth.BeautifulSoup", _fault)

        with pytest.raises(RuntimeError):
            auth.get_csrf_token()

    def test_login_page_without_a_token_keeps_its_words(self, monkeypatch):
        """That one is expected, and reported as before."""
        auth = CpolarAuth()
        page = _LoginPage("<html><form></form></html>")
        monkeypatch.setattr(auth.session, "get", lambda *a, **k: page)

        with pytest.raises(AuthenticationError) as error:
            auth.get_csrf_token()

        assert str(error.value) == (
            "Authentication error: Unable to find CSRF token. "
            "The login page structure may have changed."
        )
