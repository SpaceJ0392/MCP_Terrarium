"""
[조립 루트] FastMCP 생성, LifeSpan, DI
"""

import logging

from fastmcp import FastMCP
from fastmcp.server.auth import JWTVerifier, RemoteAuthProvider
from pydantic import AnyHttpUrl

from server.core.config import Settings, get_settings
from server.core.decorator import register_primitives
from server.core.lifespans import app_lifespan
from server.core.middware import AccessControlMiddleware
from server.primitives import prompts, resources, tools

logger = logging.getLogger("mcp_terrarium.server")


def _build_auth_provider(config: Settings) -> RemoteAuthProvider | None:
    """http 전송 모드일 때, FastMCP 내장 JWKS 검증기 + RFC 9728 메타데이터 자동 구성"""
    if (
        config.mcp_transport != "http"
        or not config.resolved_jwks_url
        or not config.oauth_issuer
    ):
        return None

    verifier = JWTVerifier(
        jwks_uri=config.resolved_jwks_url,
        issuer=config.oauth_issuer,
        audience=config.resolved_audience,
    )

    return RemoteAuthProvider(
        token_verifier=verifier,
        authorization_servers=[AnyHttpUrl(config.oauth_issuer)],
        base_url=AnyHttpUrl(
            config.mcp_public_url.removesuffix("/mcp")
        ),  # @fixme - 차후 적절한 url 배정 필요
    )


def build_mcp_server(settings: Settings | None = None) -> FastMCP:
    config = settings or get_settings()
    mcp = FastMCP(
        name=config.server_name,
        version=config.server_version,
        instructions="",  # @fixme - 차후, string 채울 것
        auth=_build_auth_provider(config),
        lifespan=app_lifespan,
    )

    # 수집된 권한 맵 기반으로 list_tools / list_resources / list_prompts 시야 필터링
    mcp.add_middleware(
        AccessControlMiddleware(register_primitives(mcp, [tools, resources, prompts]))
    )
    return mcp
