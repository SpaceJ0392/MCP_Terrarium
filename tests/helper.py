from typing import Protocol

from fastmcp.server.auth import AccessToken

from server.core.config import Settings


class HttpEnvConfigurator(Protocol):
    """configure_http_env 픽스처가 반환하는 설정 주입 함수 계약"""

    def __call__(
        self, *, settings: Settings, headers: dict[str, str] | None = None
    ) -> None: ...


class MockJWTVerifier:
    """외부 JWKS HTTP 호출 없이 토큰 문자열에 따라 AccessToken을 반환하는 테스트용 검증기"""

    def __init__(self, tokens: dict[str, AccessToken]) -> None:
        self._tokens = tokens

    async def verify_token(self, token: str) -> AccessToken | None:
        return self._tokens.get(token)
