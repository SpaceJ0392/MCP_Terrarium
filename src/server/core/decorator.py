"""
[데코레이터] - Primitives를 등록하기 위한 데코레이터 구성
"""

import importlib
import inspect
import pkgutil
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from functools import wraps
from types import ModuleType
from typing import Any, Literal

from fastmcp import FastMCP

from server.core.constants import SPEC_ATTR
from server.core.domain import PERMISSION_GUIDE, PERMISSION_PATTERN, PermissionDomain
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
    toolset: str = "default"
    tenant_id: str | None = None

    def __post_init__(self) -> None:
        allowed_domains = {d.value for d in PermissionDomain}

        for perm in self.permissions:
            if not PERMISSION_PATTERN.match(perm):
                raise ValueError(
                    f"잘못된 권한 형식입니다: {perm}. "
                    f"'{PERMISSION_GUIDE}' 형식을 따라야 합니다."
                )
            domain = perm.split(":", 1)[0]
            if domain not in allowed_domains:
                raise ValueError(
                    f"등록되지 않은 권한 도메인입니다: '{domain}'. "
                    f"(허용 도메인 : {', '.join(sorted(allowed_domains))})"
                )

        if self.kind == "tool" and (not self.toolset or not self.toolset.strip()):
            raise ValueError("Tool의 toolset은 비어있을 수 없습니다.")

        if self.kind == "resource" and (not self.uri or not self.uri.strip()):
            raise ValueError("Resource는 반드시 유효한 uri를 지정해야 합니다.")


def _guard_access(func: AsyncFunc) -> AsyncFunc:
    """권한 지정 시, TenantContext 권한, 테넌트, 툴셋 자동 검증 래퍼"""

    @wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        spec: PrimitiveSpec | None = getattr(wrapper, SPEC_ATTR, None)
        if spec is not None:
            get_tenant_context().check_access(spec)
        return await func(*args, **kwargs)

    return wrapper


"""Tool decorator"""


def tool(
    *,
    name: str | None = None,
    description: str | None = None,
    permissions: tuple[str, ...] = (),
    toolset: str = "default",
) -> Callable[[AsyncFunc], AsyncFunc]:
    def decorator(func: AsyncFunc) -> AsyncFunc:
        inner = _guard_access(func)
        setattr(
            inner,
            SPEC_ATTR,
            PrimitiveSpec(
                kind="tool",
                name=name or func.__name__,
                description=description,
                permissions=permissions,
                toolset=toolset,
            ),
        )
        return tool_boundary(inner)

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
        guarded = _guard_access(func)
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
        guarded = _guard_access(func)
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


def _attach_spec(func: AsyncFunc, spec: PrimitiveSpec) -> None:
    """래페 체인(__wrapped__)을 따라가며 최신 PrimitiveSpec를 동기화"""
    current: Any = func
    while current is not None:
        setattr(current, SPEC_ATTR, spec)
        current = getattr(current, "__wrapped__", None)


def _infer_tenant_id(module_name: str) -> str | None:
    """모듈 경로가 '...generated.<tenant_id>.<module>'이면 소유 테넌트 ID를 추출"""
    parts = module_name.split(".")
    if "generated" in parts:
        gen_idx = parts.index("generated")
        if gen_idx + 1 < len(parts) - 1:
            return parts[gen_idx + 1]
    return None


def register_primitives(
    mcp: FastMCP, packages: Sequence[ModuleType]
) -> dict[str, PrimitiveSpec]:
    """지정 package 하위 모든 모듈을 스캔 @tool/@resource/@prompt 함수를 FastMcp에 등록"""
    spec_map: dict[str, PrimitiveSpec] = {}

    for package in packages:
        pkg = importlib.import_module(package.__name__)
        if not hasattr(pkg, "__path__"):
            continue

        for module_info in pkgutil.walk_packages(
            pkg.__path__, prefix=f"{pkg.__name__}."
        ):
            if module_info.ispkg:
                continue

            module = importlib.import_module(module_info.name)
            inferred_tenant = _infer_tenant_id(module.__name__)

            for _, obj in inspect.getmembers(module):
                spec: PrimitiveSpec | None = getattr(obj, SPEC_ATTR, None)
                if spec is None or getattr(obj, "__module__", None) != module.__name__:
                    continue

                if inferred_tenant is not None and spec.tenant_id is None:
                    spec = replace(spec, tenant_id=inferred_tenant)
                    _attach_spec(obj, spec)

                if spec.kind == "tool" and spec.name:
                    mcp.tool(name=spec.name, description=spec.description)(obj)
                    spec_map[f"tool:{spec.name}"] = spec
                elif spec.kind == "resource" and spec.uri:
                    mcp.resource(
                        spec.uri,
                        name=spec.name,
                        description=spec.description,
                        mime_type=spec.mime_type,
                    )(obj)
                    spec_map[f"resource:{spec.uri}"] = spec
                elif spec.kind == "prompt" and spec.name:
                    mcp.prompt(name=spec.name, description=spec.description)(obj)
                    spec_map[f"prompt:{spec.name}"] = spec

    return spec_map
