"""
[패턴] Tool 및 Service 데코레이터 패턴 제공으로 기능 추상화
"""

import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from server.core.constants import PROMPT_META_ATTR, RESOURCE_META_ATTR, TOOL_META_ATTR
from server.core.container import InjectionContainer
from server.core.types import PromptMetaData, ResourceMetaData, ToolMetaData

logger = logging.getLogger("mcp_terrarium.decorator")


"""tool 메서드를 MCP Tool로 마킹하는 데코레이터 (@mcp_tool 또는 @mcp_tool(...) 모두 지원)"""


def mcp_tool[**P, R](
    func: Callable[P, Awaitable[R]] | None = None,
    *,
    name: str | None = None,
    description: str | None = None,
    permissions: Sequence[str] = (),
) -> Any:

    def decorator(fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        setattr(
            fn,
            TOOL_META_ATTR,
            ToolMetaData(
                name=name, description=description, permissions=tuple(permissions)
            ),
        )
        return fn

    return decorator(func) if func is not None else decorator


"""메서드를 읽기 전용 MCP Resource(정적 URI 또는 URI 템플릿)로 마킹"""


def mcp_resource(
    uri: str,
    *,
    name: str | None = None,
    description: str | None = None,
    mime_type: str | None = "text/plain",
) -> Any:
    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        setattr(
            fn, RESOURCE_META_ATTR, ResourceMetaData(uri, name, description, mime_type)
        )
        return fn

    return decorator


"""메서드를 MCP Prompt 템플릿으로 마킹"""


def mcp_prompt[**P, R](
    func: Callable[P, R] | None = None,
    *,
    name: str | None = None,
    description: str | None = None,
) -> Any:
    def decorator(fn: Callable[P, R]) -> Callable[P, R]:
        setattr(fn, PROMPT_META_ATTR, PromptMetaData(name, description))
        return fn

    return decorator(func) if func is not None else decorator


"""일반 서비스 및 서비스 번들(*Services)를 DI 컨테이너에 자동 등록"""


def service[T](cls: type[T]) -> type[T]:
    InjectionContainer.register_services(cls)
    return cls


"""Tool / Resource / Prompt 컨트롤러 클래스를 DI 컨테이너에 자동 등록 (기존 mcp_tools 통합)"""


def mcp_primitive[T](cls: type[T]) -> type[T]:
    InjectionContainer.register_primitives(cls)
    return cls


# 기존 코드 호환용 별칭
mcp_tools = mcp_primitive
mcp_resources = mcp_primitive
mcp_prompts = mcp_primitive
