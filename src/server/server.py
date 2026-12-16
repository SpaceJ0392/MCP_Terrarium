"""
[조립 루트] FastMCP 생성, LifeSpan, DI
"""

import logging

from fastmcp import FastMCP
from fastmcp.server.auth import (
    AuthProvider,
    JWTVerifier,
    TokenVerifier,
)
from starlette.requests import Request
from starlette.responses import JSONResponse

from server.core.config import Settings, get_settings
from server.core.constants import OAUTH_ADVERISED_SCOPES
from server.core.decorator import PrimitiveSpec, register_primitives
from server.core.lifespans import build_app_lifespan
from server.core.middware import AccessControlMiddleware
from server.primitives import prompts, resources, tools

logger = logging.getLogger("mcp_terrarium.server")


def _build_auth_provider(config: Settings) -> JWTVerifier | None:
    """http 전송 모드일 때, FastMCP 내장 JWKS 검증기 + RFC 9728 메타데이터 자동 구성"""
    if (
        config.mcp_transport != "http"
        or not config.resolved_jwks_url
        or not config.oauth_issuer
    ):
        return None

    return JWTVerifier(
        jwks_uri=config.resolved_jwks_url,
        issuer=config.oauth_issuer,
        audience=config.resolved_audience,
    )


def _register_oauth_metadata_route(mcp: FastMCP, config: Settings) -> None:
    """RFC 9728 OAuth 2.1 Protected Resource Metadata 공개 엔드포인트"""
    if config.mcp_transport != "http" or not config.oauth_issuer:
        return

    resource_url = config.mcp_public_url.rstrip("/")
    issuer_url = config.oauth_issuer.rstrip("/")

    @mcp.custom_route("/.well-known/oauth-protected-resource", methods=["GET"])
    @mcp.custom_route("/.well-known/oauth-protected-resource/mcp", methods=["GET"])
    async def oauth_protected_resource(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "resource": resource_url,
                "authorization_servers": [issuer_url],
                "bearer_methods_supported": ["header"],
                "scopes_supported": list(OAUTH_ADVERISED_SCOPES),
            }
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
        auth=auth_override or None,
        lifespan=build_app_lifespan(spec_map),
        mask_error_details=True,
    )

    _register_oauth_metadata_route(mcp, config)
    # 수집된 권한 맵 기반으로 list_tools / list_resources / list_prompts 시야 필터링
    spec_map.update(register_primitives(mcp, [tools, resources, prompts]))
    mcp.add_middleware(
        AccessControlMiddleware(spec_map, verifier=_build_auth_provider(config))
    )
    return mcp
