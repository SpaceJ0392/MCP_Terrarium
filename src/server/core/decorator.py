"""
[데코레이터] - Primitives를 등록하기 위한 데코레이터 구성
"""

import importlib
import inspect
import pkgutil
import re
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from functools import wraps
from types import ModuleType
from typing import Any, Literal

from fastmcp import FastMCP

from server.core._access_types import Permission, ToolsetDomain
from server.core.constants import (
    ALLOWED_PERMISSIONS,
    ALLOWED_TOOLSETS,
    GENERATED_PKG_SEGMENT,
    SCOPE_CLIENT_SHARED_DIR,
    SCOPE_GLOBAL_DIR,
    SPEC_ATTR,
)
from server.core.context import get_access_context
from server.core.exceptions import tool_boundary

type AsyncFunc = Callable[..., Awaitable[Any]]

# 경로 탐색 및 '.' 분리를 통한 모듈 경로 오염 방지 (':' 제외)
_SCOPE_SEGMENT_RE = re.compile(r"^[a-zA-Z0-9_-]+$")
_RESERVED_SCOPE_DIRS = frozenset(
    {SCOPE_GLOBAL_DIR, SCOPE_CLIENT_SHARED_DIR, "__init__"}
)


@dataclass(frozen=True)
class PrimitiveSpec:
    kind: Literal["tool", "resource", "prompt"]
    name: str
    description: str | None = None
    toolset: ToolsetDomain = "default"
    permissions: tuple[Permission, ...] = ()
    owner_scope: str | None = (
        None  # None = Global, 'client' : 클라이언트 공용, "client:tenant"=테넌트 전용
    )
    uri: str | None = None
    mime_type: str | None = None
    module_path: str = ""

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("Primitive의 name은 비어 있을 수 없습니다.")

        # 권한 검증
        for perm in self.permissions:
            if perm not in ALLOWED_PERMISSIONS:
                raise ValueError(
                    f"잘못된 권한입니다: {perm}. "
                    f"(허용 목록 : {', '.join(sorted(ALLOWED_PERMISSIONS))})"
                )

        if self.kind == "tool" and self.toolset not in ALLOWED_TOOLSETS:
            raise ValueError(f"등록되지 않은 Toolset입니다: '{self.toolset}'")

        if self.owner_scope is not None and not self.owner_scope.strip():
            raise ValueError(
                "owner_scope는 빈 문자열일 수 있습니다. 공용은 None을 사용하세요."
            )

        if self.kind == "resource" and (not self.uri or not self.uri.strip()):
            raise ValueError("Resource는 반드시 유효한 uri를 지정해야 합니다.")


def _attach_spec(func: AsyncFunc, spec: PrimitiveSpec) -> None:
    """래페 체인(__wrapped__)을 따라가며 최신 PrimitiveSpec를 동기화"""
    current: Any = func
    while current is not None:
        setattr(current, SPEC_ATTR, spec)
        current = getattr(current, "__wrapped__", None)


def _guard_access(func: AsyncFunc) -> AsyncFunc:
    """실행·조회 직전에 소유 스코프, 활성 툴셋, 기능 권한을 일괄 검증하는 래퍼"""

    @wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        spec: PrimitiveSpec | None = getattr(wrapper, SPEC_ATTR, None)
        if spec is not None:
            get_access_context().check_access(spec)
        return await func(*args, **kwargs)

    return wrapper


"""Tool decorator"""


def tool(
    *,
    name: str | None = None,
    description: str | None = None,
    permissions: tuple[Permission, ...] = (),
    toolset: ToolsetDomain = "default",
) -> Callable[[AsyncFunc], AsyncFunc]:
    def decorator(func: AsyncFunc) -> AsyncFunc:
        resolved_description = (
            description if description is not None else inspect.getdoc(func)
        )
        inner = _guard_access(func)
        setattr(
            inner,
            SPEC_ATTR,
            PrimitiveSpec(
                kind="tool",
                name=name or func.__name__,
                description=resolved_description,
                permissions=permissions,
                toolset=toolset,
                module_path=func.__module__,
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
    permissions: tuple[Permission, ...] = (),
) -> Callable[[AsyncFunc], AsyncFunc]:
    def decorator(func: AsyncFunc) -> AsyncFunc:
        resolved_description = (
            description if description is not None else inspect.getdoc(func)
        )
        guarded = _guard_access(func)
        setattr(
            guarded,
            SPEC_ATTR,
            PrimitiveSpec(
                kind="resource",
                uri=uri,
                name=name or func.__name__,
                description=resolved_description,
                mime_type=mime_type,
                permissions=permissions,
                module_path=func.__module__,
            ),
        )
        return guarded

    return decorator


"""Prompt decorator"""


def prompt(
    *,
    name: str | None = None,
    description: str | None = None,
    permissions: tuple[Permission, ...] = (),
) -> Callable[[AsyncFunc], AsyncFunc]:
    def decorator(func: AsyncFunc) -> AsyncFunc:
        resolved_description = (
            description if description is not None else inspect.getdoc(func)
        )
        guarded = _guard_access(func)
        setattr(
            guarded,
            SPEC_ATTR,
            PrimitiveSpec(
                kind="prompt",
                name=name or func.__name__,
                description=resolved_description,
                permissions=permissions,
                module_path=func.__module__,
            ),
        )
        return guarded

    return decorator


def _validate_scope_segment(segment: str, label: str) -> str:
    cleaned = segment.strip()
    if (
        not cleaned
        or not _SCOPE_SEGMENT_RE.match(cleaned)
        or cleaned in _RESERVED_SCOPE_DIRS
    ):
        raise ValueError(f"유효하지 않은 {label} 스코프 식별자입니다: '{segment}'")
    return cleaned


def scope_to_rel_path(owner_scope: str | None) -> tuple[str, ...]:
    """
    owner_scope를 generated/ · sandbox/ 하위 디렉터리 상대 경로로 변환합니다.
    - None                     -> ("_global",)
    - "<client_id>"            -> ("<client_id>", "_shared")
    - "<client_id>:<tenant_id>" -> ("<client_id>", "<tenant_id>")
    """
    if owner_scope is None:
        return (SCOPE_GLOBAL_DIR,)

    client_raw, sep, tenant_raw = owner_scope.partition(":")
    client_id = _validate_scope_segment(client_raw, "client_id")
    if not sep:
        return (client_id, SCOPE_CLIENT_SHARED_DIR)

    tenant_id = _validate_scope_segment(tenant_raw, "tenant_id")
    return (client_id, tenant_id)


def _infer_owner_scope(module_name: str) -> str | None:
    """
    generated 하위 모듈 경로에서 owner_scope를 추론합니다.
    - ...generated._global.<mod>                 -> None (글로벌 공용)
    - ...generated.<client_id>._shared.<mod>     -> "<client_id>"
    - ...generated.<client_id>.<tenant_id>.<mod> -> "<client_id>:<tenant_id>"
    """
    parts = module_name.split(".")
    if GENERATED_PKG_SEGMENT not in parts:
        return None

    gen_idx = parts.index(GENERATED_PKG_SEGMENT)
    sub_parts = parts[gen_idx + 1 : -1]

    if not sub_parts or sub_parts[0] == SCOPE_GLOBAL_DIR:
        return None

    client_id = sub_parts[0]
    if len(sub_parts) == 1 or sub_parts[1] == SCOPE_CLIENT_SHARED_DIR:
        return client_id

    tenant_id = sub_parts[1]
    return f"{client_id}:{tenant_id}"


def _iter_leaf_modules(packages: Sequence[ModuleType]) -> Iterator[ModuleType]:
    """패키지 하위 모든 파이썬 모듈 순차 반환"""
    for package in packages:
        if not hasattr(package, "__path__"):
            yield package
            continue

        for module_info in pkgutil.walk_packages(
            package.__path__, prefix=f"{package.__name__}."
        ):
            if not module_info.ispkg:
                yield importlib.import_module(module_info.name)


def _register_modules(
    mcp: FastMCP, module: ModuleType, spec_map: dict[str, PrimitiveSpec]
) -> None:
    """단일 모듈 내, 선언된 프리미트브를 스캔해 FastMCP 및 spec_map에 등록"""
    inferred_scope = _infer_owner_scope(module.__name__)

    for mod in list(vars(module).values()):
        spec: PrimitiveSpec | None = getattr(mod, SPEC_ATTR, None)

        if spec is None or getattr(mod, "__module__", None) != module.__name__:
            continue

        if inferred_scope is not None and spec.owner_scope is None:
            spec = replace(spec, owner_scope=inferred_scope)
            _attach_spec(mod, spec)

        if spec.kind == "tool" and spec.name:
            mcp.tool(name=spec.name, description=spec.description)(mod)
            spec_map[f"tool:{spec.name}"] = spec
        elif spec.kind == "resource" and spec.uri:
            mcp.resource(
                spec.uri,
                name=spec.name,
                description=spec.description,
                mime_type=spec.mime_type,
            )(mod)
            spec_map[f"resource:{spec.uri}"] = spec
        elif spec.kind == "prompt" and spec.name:
            mcp.prompt(name=spec.name, description=spec.description)(mod)
            spec_map[f"prompt:{spec.name}"] = spec


def register_primitives(
    mcp: FastMCP, packages: Sequence[ModuleType]
) -> dict[str, PrimitiveSpec]:
    """지정 package 하위 모든 모듈을 스캔 @tool/@resource/@prompt 함수를 FastMcp에 등록"""
    spec_map: dict[str, PrimitiveSpec] = {}

    for module in _iter_leaf_modules(packages):
        _register_modules(mcp, module, spec_map)

    return spec_map
