# AGENTS.md — MCP Server Engineering & Self-Evolution Constitution

이 문서는 본 멀티테넌트 자기 진화형 MCP(Model Context Protocol) 서버에서 새로운 기능(`@tool`, `@resource`, `@prompt`)을 탐색·생성·검증·승격할 때 AI 에이전트와 개발자가 반드시 준수해야 하는 최상위 설계 규약입니다.

---

## 1. 프로젝트 구조 및 계층 경계

```text
src/
└── server/
    ├── main.py   # FastMCP 서버 실행 루트 (메인 루트 결합된 FastMCP 서버 실행)                     
    ├── server.py # FastMCP 서버 조립 루트 (JWT 인증, 프리미티브 등록, 미들웨어 결합)
    ├── core/
    │   ├── constants.py                # 전역 상수 선언 및 중앙 관리
    │   ├── domain.py                   # 권한 정규식 패턴, 허용 액션, PermissionDomain 정의
    │   ├── context.py                  # TenantContext 및 단일 접근 판정(check_access), AccessToken -> TenantContext 변환 및 TenantDep DI
    │   ├── lifespans.py                # FastMCP 서버의 lifespan 관할 
    │   ├── decorator.py                # PrimitiveSpec 검증, @tool/@resource/@prompt, 모듈 등록기
    │   ├── exceptions.py               # Error 타입에 따른 에러 처리 수행 (Wrapping)
    │   └── middleware.py               # AccessControlMiddleware (list_* 일괄 필터링)
    ├── services/                       # 외부 DB·API 연동 및 실제 비즈니스 로직 계층
    └── primitives/
        ├── tools/
        │   ├── <tool_domain>.py        # 개발자 직접 개발 도구 (search_tools, stage_tool_draft 등)
        │   └── generated/
        │       └── <tenant_id>/        # 자율 생성 및 검증을 통과해 승격된 테넌트 전용 도구
        ├── resources/
        └── prompts/
test/                                   # 개발자용 Test 영역
sandbox/
└── <tenant_id>/                        # 검증 전 도구 초안 및 pytest 격리 스테이징 영역
```

* **관심사 분리:** 프리미티브 핸들러(`primitives/`)는 입력 검증, 컨텍스트 추출(`TenantDep`), 서비스 호출, 응답 포맷팅만 담당합니다. 복잡한 외부 I/O나 비즈니스 로직은 `services/` 계층으로 분리합니다.
* **운영 경로 직접 수정 금지:** 에이전트는 `src/server/primitives/tools/generated/` 디렉터리에 파일을 직접 생성하거나 수정할 수 없습니다. 반드시 아래 4단계 진화 파이프라인을 거쳐야 합니다.

---

## 2. 자기 진화 파이프라인 (4-Step Evolution Loop)

새로운 기능 요청을 처리할 때는 반드시 다음 순서를 따릅니다.

1. **기존 도구 탐색 (`search_tools`):**
   * 새 도구를 작성하기 전에 먼저 SQLite FTS5 레지스트리를 검색해 동일한 기능의 도구가 이미 존재하는지 확인합니다. 기존 도구가 있으면 새로 만들지 않고 재사용합니다.
2. **초안 격리 저장 (`stage_tool_draft`):**
   * 적합한 도구가 없을 때만 `sandbox/<tenant_id>/` 경로에 **도구 구현 파일(`<tool_name>.py`)**과 **단위 테스트 파일(`test_<tool_name>.py`)**을 함께 작성합니다.
3. **정적 보안 감사 및 동적 테스트 (`verify_tool_sandbox`):**
   * AST(추상 구문 트리) 파싱으로 금지된 시스템 호출, 외부 탈출, 권한 상승 여부를 검사한 뒤, 격리된 프로세스에서 `pytest`를 실행해 모든 테스트 통과를 검증합니다.
4. **운영 승격 및 핫 리로드 (`promote_tool`):**
   * 검증을 통과한 모듈만 `src/server/primitives/tools/generated/<tenant_id>/`로 이동시키고, `_register_module()` 및 FTS5 인덱스에 즉시 등록합니다.

---

## 3. 프리미티브 데코레이터 규약 (`src/server/core/primitives.py`)

모든 MCP 프리미티브는 FastMCP 기본 데코레이터 대신 반드시 `server.core.primitives`의 래퍼 데코레이터를 사용해야 합니다.

### 3.1 `@tool` — 모델 제어형 실행 함수
```python
@tool(
    name: str | None = None,          # 생략 시 함수명(__name__) 사용
    description: str | None = None,   # 생략 시 함수 Docstring 사용
    permissions: tuple[str, ...] = (),# 실행에 필요한 권한 스코프 튜플
    toolset: str = "default",         # 기능군 분류 ("default"는 active_toolsets 필터와 무관하게 항상 노출)
)
```
* **인자 없는 호출 허용:** 별도 권한 제약이 없는 기본 유틸리티 도구는 `@tool()` 형태로 선언할 수 있습니다.
* **`toolset` 지정 원칙:** 특정 업무 군(예: `"finance"`, `"order"`, `"utility"`)에 속하는 도구는 반드시 명시적인 `toolset` 이름을 지정해 LLM 컨텍스트 스키마 비대화를 방지합니다.
* **소유 테넌트 자동 추론:** `generated/<tenant_id>/` 경로 아래에 배치된 모듈은 서버 등록 시 `tenant_id`(소유 테넌트)가 자동으로 바인딩되어 타 테넌트에게 목록 노출과 실행이 모두 차단됩니다.

### 3.2 `@resource` — 읽기 전용 데이터 조회
```python
@resource(
    uri: str,                         # 필수: "scheme://authority/path" 또는 RFC 6570 URI 템플릿
    *,
    name: str | None = None,
    description: str | None = None,
    mime_type: str | None = None,
    permissions: tuple[str, ...] = (),
)
```
* 부수 효과(DB 쓰기, 상태 변경)가 없는 순수 조회에만 사용하며, `toolset`은 사용하지 않습니다.

### 3.3 `@prompt` — 사용자 제어형 프롬프트 템플릿
```python
@prompt(
    *,
    name: str | None = None,
    description: str | None = None,
    permissions: tuple[str, ...] = (),
)
```
* 재사용 가능한 워크플로우 템플릿에 사용하며, `toolset`은 사용하지 않습니다.

---

## 4. 권한 및 멀티테넌트 보안 규칙

### 4.1 권한 문자열 형식 강제 (`<domain>:<action>`)
`permissions` 튜플의 모든 원소는 `PrimitiveSpec` 초기화 시점에 아래 규칙으로 검증되며, 위반 시 즉시 `ValueError`가 발생합니다.

* **정규식 패턴:** `^[a-z][a-z0-9_]*:(read|write|delete|execute)$`
* **허용 도메인 (`PermissionDomain`):** `domain.py`에 공식 등록된 도메인만 허용합니다.
  * `terrarium` (자기 진화 메타 도구 전용)
  * `general` (범용 기능)
  * ... (차후 확장 가능)
* **허용 액션 (`ALLOWED_PERMISSION_ACTIONS`):** `read`, `write`, `delete`, `execute` 4종만 허용합니다. (`get`, `view`, `fetch`, `run` 등 비표준 동사 사용 금지)

### 4.2 권한 상승(Privilege Escalation) 금지
* 에이전트가 도구를 생성할 때 `permissions`에는 **생성 요청자(`TenantContext.permissions`)가 이미 보유한 권한만** 선언할 수 있습니다.
* 요청자가 보유하지 않은 상위 권한을 선언하거나, 테넌트 민감 데이터를 다루면서 `permissions=()`로 비워두는 초안은 `verify_tool_sandbox`에서 거부됩니다.

### 4.3 선택적 `TenantDep` 주입 및 데이터 격리
* `TenantContext.tenant_id`는 `str | None` 타입입니다(조직 미소속 개인 사용자 및 공용 요청은 `None`).
* **공용 유틸리티 도구:** 테넌트 소속과 무관한 순수 계산·조회 도구는 `TenantDep` 파라미터를 선언하지 않습니다.
* **테넌트 데이터 접근 도구·리소스:** DB 스키마, 사내 문서, 테넌트별 API 키에 접근하는 핸들러는 반드시 파라미터에 `tenant: TenantDep`를 주입받고, 로직 첫 줄에서 **`tenant.require_tenant_id()`**를 호출해 `non-null` 테넌트 ID를 확보한 뒤 쿼리 조건에 바인딩해야 합니다.

---

## 5. 샌드박스 AST 보안 금지 목록

`verify_tool_sandbox` 단계에서 아래 항목이 AST에서 감지되면 즉시 검증 실패로 처리합니다.

* **임의 코드·셸 실행:** `os.system`, `os.popen`, `os.exec*`, `os.spawn*`, `subprocess` 모듈 전체, `eval()`, `exec()`, `compile()`, `__import__()`
* **파일 시스템 탈출:** `pathlib.Path` 또는 `open()`을 사용해 허용된 작업 디렉터리 바깥(`../`, `/etc`, `/proc`, 프로젝트 코어 소스 `src/server/core/`)을 읽거나 쓰는 행위
* **인증·환경 변수 탈취:** `os.environ`, `os.getenv`를 통한 시크릿 직접 조회(설정 접근은 `server.core.config.get_settings()`만 허용)
* **동적 속성 조작:** `setattr`, `delattr`, `globals()`, `locals()`를 통한 런타임 몽키패칭

---

## 6. 코딩, 정적 타입 및 테스트 규약

* **Python 3.12+ & Strict Typing (Pyright 기준):**
  * 모든 함수 시그니처(파라미터 및 반환값)에 명확한 타입 어노테이션을 작성합니다.
  * `Union[A, None]`, `List`, `Dict` 대신 내장 제네릭(`A | None`, `list[str]`, `dict[str, Any]`)과 `collections.abc`를 사용합니다.
  * `Unknown` 타입이 발생하지 않도록 `dict` 및 `list`의 원소 타입을 명확히 좁혀 작성합니다.
* **비동기 표준 (`async def`):** 모든 `@tool`, `@resource`, `@prompt` 함수는 반드시 `async def` 코루틴으로 작성하며, 블로킹 I/O(`time.sleep`, 동기 HTTP 요청) 대신 비동기 라이브러리(`asyncio.sleep`, `httpx.AsyncClient`)를 사용합니다.
* **LLM 친화적 Docstring:** FastMCP가 함수 시그니처와 Docstring에서 `inputSchema`를 자동 생성하므로, 도구의 목적, 각 인자의 의미·형식 예시, 예외 반환 조건을 Google 스타일 Docstring으로 명확히 기술합니다.
* **동반 테스트 의무 (`pytest`):** 생성하는 모든 도구 모듈(`foo.py`)에는 반드시 대응하는 테스트 파일(`test_foo.py`)을 함께 작성해야 하며, 최소한 **① 정상 입력 동작 검증**, **② 잘못된 입력 처리 검증**, **③ `TenantDep`를 사용하는 경우 `tenant_id=None` 차단 검증**을 포함해야 합니다.

---

## 7. 표준 구현 템플릿

### 7.1 공용 유틸리티 도구 (테넌트 무관)
```python
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from server.core.primitives import tool


@tool(permissions=("general:read",), toolset="utility")
async def get_current_time(timezone: str = "Asia/Seoul") -> str:
    """지정한 IANA 타임존의 현재 시각을 ISO-8601 형식으로 반환합니다.

    Args:
        timezone: IANA 타임존 식별자 (예: "Asia/Seoul", "UTC").
    """
    try:
        now = datetime.now(ZoneInfo(timezone))
    except ZoneInfoNotFoundError:
        return f"오류: '{timezone}'은(는) 유효하지 않은 타임존입니다."
    return now.isoformat(timespec="seconds")
```

### 7.2 테넌트 데이터 격리 도구 (`TenantDep` 필수)
```python
from server.core.lifespans import TenantDep
from server.core.primitives import tool
from server.services import ledger_service


@tool(permissions=("ledger:read",), toolset="finance")
async def get_monthly_ledger_summary(year_month: str, tenant: TenantDep) -> str:
    """소속 테넌트의 특정 연월 원장 요약 내역을 조회합니다.

    Args:
        year_month: 조회할 연월 (형식: "YYYY-MM", 예: "2026-12").
    """
    tenant_id = tenant.require_tenant_id()
    return await ledger_service.fetch_monthly_summary(
        tenant_id=tenant_id,
        year_month=year_month,
    )
```