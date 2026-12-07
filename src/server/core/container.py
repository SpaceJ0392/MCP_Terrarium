"""
[레지스트리] 중앙통제형 레지스트리로 Tool 및 Service 등에 대한 레지스트리
"""

import importlib
import inspect
import logging
import pkgutil
from types import ModuleType
from typing import Any, ClassVar, get_type_hints

from fastmcp import FastMCP

from server.core.constants import PROMPT_META_ATTR, RESOURCE_META_ATTR, TOOL_META_ATTR
from server.core.exceptions import tool_boundary

logger = logging.getLogger("mcp_terrarium.registry")


"""지정된 패키지 하위의 모든 서브모듈을 재귀적으로 임포트해 데코레이터 실행"""


def scan_packages(*packages: ModuleType) -> None:
    for package in packages:
        if not hasattr(package, "__path__"):
            continue

        for module_info in pkgutil.walk_packages(
            package.__path__, prefix=f"{package.__name__}."
        ):
            short_name = module_info.name.rsplit(".", 1)[-1]
            if not short_name.startswith("_"):
                importlib.import_module(module_info.name)


"""생성자 타입 힌트로, 의존성 그래프를 재귀적으로 해결하는 싱글톤 컨테이너"""


class InjectionContainer:
    _services: ClassVar[list[type[Any]]] = []
    _primitives: ClassVar[list[type[Any]]] = []

    def __init__(self) -> None:
        self._instance: dict[type[Any], Any] = {}
        self._resolving: set[type[Any]] = set()
        self._tool_permissions: dict[str, tuple[str, ...]] = {}
        self._resource_permissions: dict[str, tuple[str, ...]] = {}
        self._prompt_permissions: dict[str, tuple[str, ...]] = {}

    @classmethod
    def register_services(cls, services: type[Any]) -> None:
        if services not in cls._services:
            cls._services.append(services)

    @classmethod
    def register_primitives(cls, primitives: type[Any]) -> None:
        if primitives not in cls._primitives:
            cls._primitives.append(primitives)

    def get_tool_permissions(self, name: str) -> tuple[str, ...]:
        return self._tool_permissions.get(name, ())

    def get_resource_permissions(self, name: str) -> tuple[str, ...]:
        return self._resource_permissions.get(name, ())

    def get_prompt_permissions(self, name: str) -> tuple[str, ...]:
        return self._prompt_permissions.get(name, ())

    def register_instance(self, key_type: type[Any], instance: Any) -> None:
        """Settings, httpx.AsyncClient 처럼 외부 생성된 인프라 객체들 수동 등록"""
        self._instance[key_type] = instance

    def resolve[T](self, target_cls: type[Any]) -> None:
        """대상 클래스의 __init__ 파라미터를 재귀적으로 생성 및 주입하고 싱글톤으로 캐싱"""
        if target_cls in self._instance:
            return self._instance[target_cls]

        if target_cls not in self._services and target_cls not in self._primitives:
            raise RuntimeError(
                f" Injection 실패: '{target_cls.__name__}'는 등록되지 않았습니다."
            )

        if target_cls in self._resolving:
            raise RuntimeError(f"순환 의존성 감지: '{target_cls.__name__}'")

        self._resolving.add(target_cls)
        try:
            # __init__을 별도로 정의하지 않은 순수 서비스 클래스는 바로 생성
            if target_cls.__init__ is object.__init__:
                instance = target_cls()
                self._instance[target_cls] = instance
                return instance

            sig = inspect.signature(target_cls.__init__)
            hints = get_type_hints(target_cls.__init__)
            kwargs: dict[str, Any] = {}

            for param_name, param in sig.parameters.items():
                # self 및 가변 인자(*args, **kwargs)는 Injection 대상에서 제외
                if param_name == "self" or param.kind in (
                    inspect.Parameter.VAR_POSITIONAL,
                    inspect.Parameter.VAR_KEYWORD,
                ):
                    continue

                dep_type = hints.get(param_name)
                if dep_type is None:
                    if param.default is not inspect.Parameter.empty:
                        continue
                    raise RuntimeError(
                        f"Injection Failed - '{target_cls.__name__}.{param_name}'에 타입 힌트가 없습니다."
                    )

                # 컨테이너에 등록된 빈/클래스는 재귀, 없으면 기본값 사용
                is_registered = (
                    dep_type in self._instance
                    or dep_type in self._primitives
                    or dep_type in self._services
                )

                if is_registered:
                    kwargs[param_name] = self.resolve(dep_type)
                elif param.default is not inspect.Parameter.empty:
                    continue
                else:
                    type_name = getattr(dep_type, "__name__", str(dep_type))
                    raise RuntimeError(
                        f"Injection Failed - '{target_cls.__name__}'에 필요한 '{type_name}' 빈을 찾을 수 없습니다."
                    )

            instance = target_cls(**kwargs)
            self._instance[target_cls] = instance
            return instance
        finally:
            self._resolving.remove(target_cls)

    def bind_primitives(self, mcp: FastMCP) -> None:
        """등록된 모든 Primitive의 Tool, Resource, Prompt를 FastMCP에 바인딩"""
        for primitives in self._primitives:
            instance = self.resolve(primitives)
            counts = {"tools": 0, "resources": 0, "prompts": 0}

            for attr_name, raw_func in inspect.getmembers(
                primitives, predicate=inspect.isfunction
            ):
                # 인스턴스에 바인딩된 메서드를 꺼내야 FastMCP 스키마에서 self가 자동 제외됨.
                bound_method = getattr(instance, attr_name)

                if (tool_meta := getattr(raw_func, TOOL_META_ATTR, None)) is not None:
                    wrapped = tool_boundary(bound_method)
                    setattr(wrapped, TOOL_META_ATTR, tool_meta)
                    mcp.tool(name=tool_meta.name, description=tool_meta.description)(
                        wrapped
                    )
                    counts["tools"] += 1

                if (
                    resource_meta := getattr(raw_func, RESOURCE_META_ATTR, None)
                ) is not None:
                    mcp.resource(
                        resource_meta.url,
                        name=resource_meta.name,
                        description=resource_meta.description,
                        mime_type=resource_meta.mine_type,
                    )(bound_method)
                    counts["resources"] += 1

                    if (
                        prompt_meta := getattr(raw_func, PROMPT_META_ATTR, None)
                    ) is not None:
                        mcp.prompt(
                            name=prompt_meta.name, description=prompt_meta.description
                        )(bound_method)
                        counts["prompts"] += 1

            logger.info(
                "Registered primitives=%s tools=%d resources=%d prompts=%d",
                primitives.__name__,
                counts["tools"],
                counts["resources"],
                counts["prompts"],
            )
