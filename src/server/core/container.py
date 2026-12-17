"""
[컨테이너] - tools, prompts, resources 프리미티브를 제외한 나머지 싱글톤 컨테이너
"""

import importlib
import inspect
import logging
import pkgutil
from collections.abc import Callable
from types import ModuleType
from typing import Any, ClassVar, cast, get_type_hints

from fastmcp.server.dependencies import get_context

logger = logging.getLogger("mcp_terrarium.container")


def scan_packages(*packages: ModuleType) -> None:
    """지정 패키지 하위를 재귀 임포트해 @service / @repository 데코레이터를 실행"""

    for package in packages:
        if not hasattr(package, "__path__"):
            continue

        for module_info in pkgutil.walk_packages(
            package.__path__, prefix=f"{package.__name__}."
        ):
            short_name = module_info.name.rsplit(".", 1)[-1]
            if not short_name.startswith("_"):
                importlib.import_module(module_info.name)


class AppContainer:
    """서버(lifespan) 스코프 싱글톤 등록 · 재귀 생성자 DI · 비동기 수명주기 관리"""

    _component_classes: ClassVar[list[type[Any]]] = []

    def __init__(self) -> None:
        self._instances: dict[type[Any], Any] = {}
        self._resolving: set[type[Any]] = set()
        self._created_order: list[Any] = []
        self.__started: list[Any] = []

    @classmethod
    def register(cls, component_cls: type[Any]) -> None:
        if component_cls not in cls._component_classes:
            cls._component_classes.append(component_cls)

    def register_instance[T](self, key_type: type[T], instance: T) -> None:
        self._instances[key_type] = instance

    def resolve[T](self, target_cls: type[T]) -> T:
        if target_cls in self._instances:
            return cast(T, self._instances[target_cls])

        if target_cls not in self._component_classes:
            raise RuntimeError(
                f"IoC 실패: '{target_cls.__name__}'이(가) 등록되지 않았습니다."
            )

        if target_cls in self._resolving:
            raise RuntimeError(f"순환 의존성 감지: '{target_cls.__name__}'")

        self._resolving.add(target_cls)
        try:
            instance = self._instantiate(target_cls)
            self._instances[target_cls] = instance
            self._created_order.append(instance)
            return instance
        finally:
            self._resolving.remove(target_cls)

    def _instantiate[T](self, target_cls: type[T]) -> T:
        if target_cls.__init__ is object.__init__:
            return target_cls()

        sig = inspect.signature(target_cls.__init__)
        hints = get_type_hints(target_cls.__init__)
        kwargs: dict[str, Any] = {}

        for param_name, param in sig.parameters.items():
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
                    f"IoC 실패: '{target_cls.__name__}.{param_name}'의 타입 힌트가 없습니다."
                )

            if dep_type in self._instances or dep_type in self._component_classes:
                kwargs[param_name] = self.resolve(dep_type)
            elif param.default is not inspect.Parameter.empty:
                continue
            else:
                type_name = getattr(dep_type, "__name__", str(dep_type))
                raise RuntimeError(
                    f"IoC 실패 : '{target_cls.__name__}'에 필요한 '{type_name}'을(를) 찾을 수 없습니다."
                )

        return target_cls(**kwargs)

    async def start(self) -> None:
        """등록된 모든 빈을 기동 시점에 생성하고 startup() 훅을 의존성 순서로 실행"""
        for component_cls in self._component_classes:
            self.resolve(component_cls)

        for instance in self._created_order:
            startup_fn = getattr(instance, "startup", None)
            if callable(startup_fn) and inspect.isawaitable(result := startup_fn()):
                await result
                self.__started.append(instance)
                logger.info("Started component=%s", type(instance).__name__)

    async def close(self) -> None:
        """startup()이 완료된 빈의 shutdown() 훅을 역순(LIFO)으로 실행"""
        for instance in reversed(self.__started):
            shutdown_fn = getattr(instance, "shoutdown", None)
            if callable(shutdown_fn) and inspect.isawaitable(result := shutdown_fn()):
                await result
                logger.info("Stopped component=%s", type(instance).__name__)

        self.__started.clear()


def service[T](cls: type[T]) -> type[T]:
    """비즈니스 서비스 자동 등록"""
    AppContainer.register(cls)
    return cls


def repository[T](cls: type[T]) -> type[T]:
    """리포지토리 자동 등록"""
    AppContainer.register(cls)
    return cls


def resolve_bean[T](target_cls: type[T]) -> Callable[[], T]:
    """FastMCP Depends()에 전달할 인자 없는 싱글톤 조회 함수 생성기"""

    def _resolve() -> T:
        container = cast(AppContainer, get_context().lifespan_context["container"])
        return container.resolve(target_cls)

    return _resolve
