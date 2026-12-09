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

from server.core.lifespans import get_tenant_context


class PermissionFilterMiddleware(Middleware):
    """현재 TenantContext의 권한에 맞는 Tool, Resource, Prompt만 목록에 노출하는 미드웨어"""

    def __init__(self, permission_map: dict[str, tuple[str, ...]]) -> None:
        self._permission_map = permission_map

    async def on_list_tools(
        self,
        context: MiddlewareContext[ListToolsRequest],
        call_next: CallNext[ListToolsRequest, Sequence[Tool]],
    ) -> Sequence[Tool]:
        tools = await call_next(context)
        tenant = get_tenant_context()
        return [
            tool
            for tool in tools
            if tenant.has_permissions(self._permission_map.get(f"tool:{tool.name}", ()))
        ]

    async def on_list_resources(
        self,
        context: MiddlewareContext[ListResourcesRequest],
        call_next: CallNext[ListResourcesRequest, Sequence[Resource]],
    ) -> Sequence[Resource]:
        resources = await call_next(context)
        tenant = get_tenant_context()
        return [
            res
            for res in resources
            if tenant.has_permissions(
                self._permission_map.get(f"resource:{res.uri}", ())
            )
        ]

    async def on_list_prompts(
        self,
        context: MiddlewareContext[ListPromptsRequest],
        call_next: CallNext[ListPromptsRequest, Sequence[Prompt]],
    ) -> Sequence[Prompt]:
        prompts = await call_next(context)
        tenant = get_tenant_context()
        return [
            prompt
            for prompt in prompts
            if tenant.has_permissions(
                self._permission_map.get(f"prompt:{prompt.name}", ())
            )
        ]
