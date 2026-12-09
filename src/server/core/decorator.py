"""
[데코레이터] - Primitives를 등록하기 위한 데코레이터 구성
"""

import importlib
import pkgutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import wraps
from types import ModuleType
from typing import Any, Literal

from fastmcp import FastMCP

from server.core.constants import SPEC_ATTR
from server.core.exceptions import tool_boundary
from server.core.lifespans import get_tenant_context

type AsyncFunc = Callable[..., Awaitable[Any]]


@dataclass(frozen=True)
class PrimitiveSpec:
    kind: Literal["tool", "resource", "prompt"]
    permissions: tuple[str, ...] = ()
    name: str | None = None
    description: str | None = None
    uri: str | None = None
    mime_type: str | None = None


def _guard_permissions(func: AsyncFunc, permissions: tuple[str, ...]) -> AsyncFunc:
    """권한 지정 시, TenantContext 권한 자동 검증 래퍼"""
    if not permissions:
        return func

    @wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        tenant = get_tenant_context()
        if not tenant.has_permissions(permissions):
            raise PermissionError(
                f"'{func.__name__}' 실행 권한이 존재하지 않습니다. (필요 권한 : {', '.join(permissions)})"
            )
        return await func(*args, **kwargs)

    return wrapper


"""Tool decorator"""


def tool(
    *,
    name: str | None = None,
    description: str | None = None,
    permissions: tuple[str, ...] = (),
) -> Callable[[AsyncFunc], AsyncFunc]:
    def decorator(func: AsyncFunc) -> AsyncFunc:
        guarded = tool_boundary(_guard_permissions(func, permissions))
        setattr(
            guarded,
            SPEC_ATTR,
            PrimitiveSpec(
                kind="tool",
                name=name or func.__name__,
                description=description,
                permissions=permissions,
            ),
        )
        return guarded

    return decorator


"""Resource decorator"""


def resource(
    uri: str,
    *,
    name: str | None = None,
    description: str | None = None,
    mime_type: str | None = None,
    permissions: tuple[str, ...] = (),
) -> Callable[[AsyncFunc], AsyncFunc]:
    def decorator(func: AsyncFunc) -> AsyncFunc:
        guarded = _guard_permissions(func, permissions)
        setattr(
            guarded,
            SPEC_ATTR,
            PrimitiveSpec(
                kind="resource",
                uri=uri,
                name=name or func.__name__,
                description=description,
                mime_type=mime_type,
                permissions=permissions,
            ),
        )
        return guarded

    return decorator


"""Prompt decorator"""


def prompt(
    *,
    name: str | None = None,
    description: str | None = None,
    permissions: tuple[str, ...] = (),
) -> Callable[[AsyncFunc], AsyncFunc]:
    def decorator(func: AsyncFunc) -> AsyncFunc:
        guarded = _guard_permissions(func, permissions)
        setattr(
            guarded,
            SPEC_ATTR,
            PrimitiveSpec(
                kind="prompt",
                name=name or func.__name__,
                description=description,
                permissions=permissions,
            ),
        )
        return guarded

    return decorator


def register_primitives(
    mcp: FastMCP, root_package: ModuleType
) -> dict[str, tuple[str, ...]]:
    """root_package 하위 모든 모듈을 스캔 @tool/@resource/@prompt 함수를 FastMcp에 등록"""
    permission_map: dict[str, tuple[str, ...]] = {}

    for module_info in pkgutil.walk_packages(
        root_package.__path__, prefix=f"{root_package.__name__}."
    ):
        if module_info.ispkg:
            continue

        module = importlib.import_module(module_info.name)
        for attr in vars(module).values():
            spec: PrimitiveSpec | None = getattr(attr, SPEC_ATTR, None)
            if spec is None:
                continue

            if spec.kind == "tool" and spec.name:
                mcp.tool(name=spec.name, description=spec.description)(attr)
                permission_map[f"tool:{spec.name}"] = spec.permissions
            elif spec.kind == "resource" and spec.uri:
                mcp.resource(
                    spec.uri,
                    name=spec.name,
                    description=spec.description,
                    mime_type=spec.mime_type,
                )(attr)
                permission_map[f"resource:{spec.uri}"] = spec.permissions
            elif spec.kind == "prompt" and spec.name:
                mcp.prompt(name=spec.name, description=spec.description)(attr)
                permission_map[f"prompt:{spec.name}"] = spec.permissions

    return permission_map
