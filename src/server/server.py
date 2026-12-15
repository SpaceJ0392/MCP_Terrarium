"""
[조립 루트] FastMCP 생성, LifeSpan, DI
"""

import logging

from fastmcp import FastMCP
from fastmcp.server.auth import (
    AuthProvider,
    JWTVerifier,
    RemoteAuthProvider,
    TokenVerifier,
)
from pydantic import AnyHttpUrl

from server.core.config import Settings, get_settings
from server.core.decorator import PrimitiveSpec, register_primitives
from server.core.domain import BASE_ALLOWED_PERMISSIONS
from server.core.lifespans import build_app_lifespan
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
        base_url=AnyHttpUrl(config.mcp_public_url.rstrip("/").removesuffix("/mcp")),
        scopes_supported=list(BASE_ALLOWED_PERMISSIONS),
    )


def build_mcp_server(
    settings: Settings | None = None,
    *,
    auth_override: AuthProvider | TokenVerifier | None = None,
) -> FastMCP:
    config = settings or get_settings()
    spec_map: dict[str, PrimitiveSpec] = {}

    mcp = FastMCP(
        name=config.server_name,
        version=config.server_version,
        instructions="",  # @fixme - 차후, string 채울 것
        auth=auth_override or _build_auth_provider(config),
        lifespan=build_app_lifespan(spec_map),
        mask_error_details=True,
    )

    # 수집된 권한 맵 기반으로 list_tools / list_resources / list_prompts 시야 필터링
    spec_map.update(register_primitives(mcp, [tools, resources, prompts]))
    mcp.add_middleware(AccessControlMiddleware(spec_map))
    return mcp
