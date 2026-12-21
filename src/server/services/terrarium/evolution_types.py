"""
진화 엔진 · AST 검증 · 격리 샌드박스 관련 Type 정의
"""

import re
from datetime import UTC, datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, Field

from server.core._access_types import Permission

# 도구 이름 형식 강제
TOOL_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]{2,48}$")

# 샌드박스 및 승격 도구에서 허용할 안전한 표준 라이브러리 화이트리스트
ALLOWED_IMPORTS: Final[frozenset[str]] = frozenset(
    {
        "base64",
        "collections",
        "datetime",
        "decimal",
        "functools",
        "hashlib",
        "itertools",
        "json",
        "math",
        "re",
        "statistics",
        "typing",
        "urllib.parse",
        "uuid",
        "server.services",
    }
)

# 동적 코드 실행, 파일 I/O, 리플렉션 탈출에 악용될 수 있는 내장 함수 차단 목록
FORBIDDEN_CALLS: Final[frozenset[str]] = frozenset(
    {
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "getattr",
        "globals",
        "input",
        "locals",
        "memoryview",
        "open",
        "setattr",
        "vars",
    }
)

# 하위 프로세스에서 실행될 격리 샌드박스 러너 스크립트
SANDBOX_RUNNER_CODE: Final[str] = """
import asyncio
import inspect
import json
import sys

def _main() -> None:
    raw = sys.stdin.read()
    payload = json.loads(raw)
    code = payload["code"]
    func_name = payload["func_name"]
    test_cases = payload["test_cases"]

    namespace: dict[str, object] = {}
    exec(compile(code, "<terrarium_sandbox>", "exec"), namespace)

    target = namespace.get(func_name)
    if not callable(target):
        print(json.dumps({"fatal_error": f"함수 '{func_name}'을(를) 찾을 수 없습니다."}))
        return

    results = []
    for idx, case in enumerate(test_cases):
        args = case.get("args") or {}
        has_expected = "expected" in case and case["expected"] is not None
        expected = case.get("expected")
        expect_error = bool(case.get("expect_error", False))

        try:
            if inspect.iscoroutinefunction(target):
                output = asyncio.run(target(**args))
            else:
                output = target(**args)

            # MCP JSON-RPC 직렬화 가능 여부 검증
            serialized = json.loads(json.dumps(output, default=str))

            if expect_error:
                results.append({
                    "case_index": idx,
                    "passed": False,
                    "output": serialized,
                    "error": "예외 발생을 기대했으나 정상 반환되었습니다.",
                })
            elif has_expected and serialized != expected:
                results.append({
                    "case_index": idx,
                    "passed": False,
                    "output": serialized,
                    "error": f"기댓값 불일치: expected={expected!r}, actual={serialized!r}",
                })
            else:
                results.append({
                    "case_index": idx,
                    "passed": True,
                    "output": serialized,
                    "error": None,
                })
        except Exception as exc:
            results.append({
                "case_index": idx,
                "passed": expect_error,
                "output": None,
                "error": f"{type(exc).__name__}: {exc}",
            })


    print(json.dumps({"fatal_error": None, "results": results}))

if __name__ == "__main__":
    _main()
"""


class ToolSecurityError(ValueError):
    """AST 보안 분석, 권한 상승 또는 상태 무결성 위반 예외 (tool_boundary에서 정책 오류로 처리)"""


class TestCaseInput(BaseModel):
    """test-case 규격 정의"""

    args: dict[str, Any] = Field(
        default_factory=dict, description="도구 호출 인자 딕셔너리"
    )
    expected: Any = Field(
        default=None, description="기대 반환값 (생략 시 직렬화 성공 여부만 검증)"
    )
    expect_error: bool = Field(
        default=False, description="예외 발생을 기대하는 케이스 여부"
    )


class SandboxCaseResult(BaseModel):
    """샌드박스 테스트 결과 규격"""

    case_index: int
    passed: bool
    output: Any = None
    error: str | None = None


class SandboxReport(BaseModel):
    """샌드박스 테스트 결과 리포트"""

    passed: bool
    duration_ms: float
    results: list[SandboxCaseResult] = Field(default_factory=list[SandboxCaseResult])
    stderr_snippet: str = ""
    verified_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class ToolDraft(BaseModel):
    """생성된 도구 메타 데이터 및 코드"""

    draft_id: str
    tool_name: str
    description: str
    code: str
    source_hash: str
    required_permissions: tuple[Permission, ...] = ()
    test_cases: list[TestCaseInput] = Field(default_factory=list[TestCaseInput])
    owner_scope: (
        str | None
    )  # None=_global, "<client_id>"=_shared, "<client_id>:<tenant_id>"=테넌트
    created_by: str
    status: Literal["staged", "verified", "failed", "promoted"] = "staged"
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    report: SandboxReport | None = None


class PromotedToolRecord(BaseModel):
    """승격되는 도구 결과 리포트"""

    tool_name: str
    description: str
    module_path: str
    file_path: str
    source_hash: str
    module_hash: str
    required_permissions: tuple[Permission, ...]
    owner_scope: str | None
    promoted_by: str
    prmoted_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
