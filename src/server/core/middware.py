"""
[미드웨어] - MCP 미들웨어
"""

from collections.abc import Sequence
from typing import Any

from fastmcp.prompts.base import Prompt
from fastmcp.resources.base import Resource
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.dependencies import get_access_token, get_http_headers
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool
from mcp import ListPromptsRequest, ListResourcesRequest
from mcp_types import ListToolsRequest

from server.core.config import get_settings
from server.core.context import (
    AccessContext,
    bind_access_context,
    resolve_http_access_context,
)
from server.core.decorator import PrimitiveSpec
from server.core.lifespans import get_access_context


class AccessControlMiddleware(Middleware):
    """요청 입구 인증 정규화 + 프리미티브 시야(tools/resources/prompts) 필터링 통합 미들웨어"""

    def __init__(
        self,
        spec_map: dict[str, PrimitiveSpec],
        verifier: JWTVerifier | None = None,
    ) -> None:
        self._spec_map = spec_map
        self._verifier = verifier

    async def on_message(
        self, context: MiddlewareContext[Any], call_next: CallNext[Any, Any]
    ) -> Any:
        settings = get_settings()

        if settings.mcp_transport == "stdio":
            with bind_access_context(AccessContext.dev_default()):
                return await call_next(context)

        # 테스트용 auth_override 토큰이 이미 주입된 경우 우선 사용
        verified_token = get_access_token()

        # 주입된 토큰이 없을 때만 Authorization 헤더에서 Bearer 토큰을 직접 검증
        if verified_token is None:
            raw_headers = get_http_headers() or {}
            headers = {k.lower(): v for k, v in raw_headers.items()}
            auth_header = headers.get("authorization", "")

            if auth_header:
                scheme, _, raw_token = auth_header.partition(" ")
                token_str = raw_token.strip()

                if (
                    scheme.lower() != "bearer"
                    or not token_str
                    or self._verifier is None
                ):
                    raise PermissionError("유효하지 않은 Authorization 헤더입니다.")

                if (
                    verified_token := await self._verifier.verify_token(token_str)
                ) is None:
                    raise PermissionError("유효하지 않거나, 만료된 액세스 토큰입니다.")

        # JWT(기존/신규 검증), X-API-Key, 익명 경로 모두 이곳으로 합류
        access_ctx = resolve_http_access_context(
            settings, verified_token=verified_token
        )
        with bind_access_context(access_ctx):
            return await call_next(context)

    async def on_list_tools(
        self,
        context: MiddlewareContext[ListToolsRequest],
        call_next: CallNext[ListToolsRequest, Sequence[Tool]],
    ) -> Sequence[Tool]:
        tools = await call_next(context)
        access_ctx = get_access_context()
        return [
            tool
            for tool in tools
            if (spec := self._spec_map.get(f"tool:{tool.name}")) is None
            or access_ctx.can_access(spec)
        ]

    async def on_list_resources(
        self,
        context: MiddlewareContext[ListResourcesRequest],
        call_next: CallNext[ListResourcesRequest, Sequence[Resource]],
    ) -> Sequence[Resource]:
        resources = await call_next(context)
        access_ctx = get_access_context()
        return [
            res
            for res in resources
            if (spec := self._spec_map.get(f"resource:{res.uri}")) is None
            or access_ctx.can_access(spec)
        ]

    async def on_list_prompts(
        self,
        context: MiddlewareContext[ListPromptsRequest],
        call_next: CallNext[ListPromptsRequest, Sequence[Prompt]],
    ) -> Sequence[Prompt]:
        prompts = await call_next(context)
        access_ctx = get_access_context()
        return [
            prompt
            for prompt in prompts
            if (spec := self._spec_map.get(f"prompt:{prompt.name}")) is None
            or access_ctx.can_access(spec)
        ]
