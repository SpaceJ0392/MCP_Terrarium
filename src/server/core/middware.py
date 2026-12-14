"""
[미드웨어] - MCP 미들웨어
"""

from collections.abc import Sequence

from fastmcp.prompts.base import Prompt
from fastmcp.resources.base import Resource
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool
from mcp import ListPromptsRequest, ListResourcesRequest
from mcp_types import ListToolsRequest

from server.core.decorator import PrimitiveSpec
from server.core.lifespans import get_access_context


class AccessControlMiddleware(Middleware):
    """소유 테넌트, 활성 툴셋, 기능 권한을 기준으로 모든 list_* 응답을 필터링합니다."""

    def __init__(self, spec_map: dict[str, PrimitiveSpec]) -> None:
        self._spec_map = spec_map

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
