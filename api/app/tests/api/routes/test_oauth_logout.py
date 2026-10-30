"""Tests for GET /oauth/logout.

The auth cookies are cleared on the response the route returns, including the
redirect to the provider's end-session URL.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.requests import Request

from app.api_v2.routes import oauth

AUTH_COOKIES = {"token", "refresh_token", "oauth_id_token", "oauth_session_id"}


async def test_provider_logout_redirect_clears_auth_cookies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider_logout_url = "https://idp.example.com/logout?id_token_hint=id-token"
    monkeypatch.setattr(
        oauth,
        "oauth_manager",
        MagicMock(get_logout_url=AsyncMock(return_value=provider_logout_url)),
    )
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v2/oauth/logout",
            "headers": [(b"cookie", b"oauth_id_token=id-token")],
        }
    )

    response = await oauth.oauth_logout(request)

    assert response.headers["location"] == provider_logout_url
    deleted = {
        header.split("=", 1)[0]
        for header in response.headers.getlist("set-cookie")
        if "Max-Age=0" in header
    }
    assert deleted == AUTH_COOKIES
