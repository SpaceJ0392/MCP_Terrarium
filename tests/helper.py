from typing import NoReturn, Protocol

import pytest
from fastmcp.server.auth import AccessToken

from server.core.config import Settings


class FakeClient:
    def __init__(self, host: str) -> None:
        self.host = host


class FakeRequest:
    def __init__(self, host: str) -> None:
        self.client = FakeClient(host)


def raise_no_http_request() -> NoReturn:
    raise RuntimeError("No active HTTP Request")


class HttpEnvConfigurator(Protocol):
    """configure_http_env 픽스처가 반환하는 설정 주입 함수 계약"""

    def __call__(
        self,
        *,
        settings: Settings,
        headers: dict[str, str] | None = None,
        socket_ip: str | None = None,
    ) -> None: ...


class MockJWTVerifier:
    """외부 JWKS HTTP 호출 없이 토큰 문자열에 따라 AccessToken을 반환하는 테스트용 검증기"""

    def __init__(self, tokens: dict[str, AccessToken]) -> None:
        self._tokens = tokens

    async def verify_token(self, token: str) -> AccessToken | None:
        return self._tokens.get(token)


def set_socket_ip(monkeypatch: pytest.MonkeyPatch, ip: str) -> None:
    fake_req = FakeRequest(ip)

    def _get_request() -> FakeRequest:
        return fake_req

    monkeypatch.setattr("server.core.context.get_http_request", _get_request)
