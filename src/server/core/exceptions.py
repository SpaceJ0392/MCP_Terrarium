"""
[예외] 비즈니스 예외 및 LLM 복구 유도 래퍼
"""

import logging
from collections.abc import Awaitable, Callable
from functools import wraps

from fastmcp.exceptions import ToolError

logger = logging.getLogger("mcp_terrarium.exceptions")


class DomainPolicyError(Exception):
    """LLM에게 수정 힌트를 전달해 재시도를 유도하는 비즈니스/입력 오류 처리"""


def tool_boundary[**P, R](
    func: Callable[P, Awaitable[R]],
) -> Callable[P, Awaitable[R | str]]:
    """모든 MCP Tool의 실행 시간 계측 및 예외 경계를 통일하는 데코레이터"""

    @wraps(func)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R | str:
        try:
            return await func(*args, **kwargs)
        except (ValueError, KeyError, PermissionError, DomainPolicyError) as exc:
            raise ToolError(f"[입력/정책 오류] {exc}") from exc
        except Exception as exc:
            logger.exception("tool=%s status=unhandled_error", func.__name__)
            raise ToolError(
                "[시스템 오류] 도구 실행 중 내부 오류가 발생했습니다. 잠시후 다시 시도해주세요."
            ) from exc

    return wrapper
