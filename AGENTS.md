# AGENTS.md — mcp-terrarium 아키텍처 및 도구 개발 규약

이 문서는 `mcp-terrarium` 서버의 모든 인간 개발자와 자율 도구 생성 에이전트가 반드시 준수해야 하는 설계 규칙입니다.

---

## 1. 디렉터리 구조 및 계층 경계 (Strict Layer Boundaries)

프로젝트는 `src`-layout을 따르며, 각 계층의 의존 방향을 엄격히 분리합니다.

```text
server/
├── AGENTS.md                        # 전역 아키텍처 규칙 (본 문서)
├── pyproject.toml
├── src/server/
│   ├── main.py                      # 실행 진입점 (stdio / http 전환)
│   ├── server.py                    # FastMCP 인스턴스 조립 및 바인딩
│   ├── core/                        # 설정, 인증 컨텍스트, lifespan, 데코레이터 코어
│   ├── adapters/                    # 외부 HTTP/DB/API 클라이언트 어댑터
│   ├── services/                    # 순수 비즈니스 로직 (FastMCP 의존성 0%)
│   └── primitives/                  # MCP 프로토콜 어댑터 (자동 스캔 대상)
│       ├── tools/                   # @tool 함수 모듈
│       ├── resources/               # @resource 함수 모듈
│       └── prompts/                 # @prompt 함수 모듈
└── tests/                           # 루트 레벨 pytest 테스트 스위트
```

- `src/server/services/` (순수 비즈니스 계층):
    - 순수 `def` 함수로만 작성합니다.
    - `fastmcp`, `Context`, `Depends`, `ToolError`를 절대 임포트하지 않습니다.

- `src/server/primitives/` (MCP 어댑터 계층):
    - 입력 검증, 권한 선언(`permissions`), `services/` 함수 호출만 수행하는 진입점입니다.
    - `bind_primitives()`가 패키지를 자동 스캔하므로 `server.py`에 수동 등록 함수를 추가하지 않습니다.

## 2. Pythonic 함수형 작성 원칙

해당 MCP는 `Python` 기반 서버로, `Python` 다움을 지향합니다.

- 클래스 래핑 금지: 상태를 가지지 않는 `Tool`, `Resource`, `Prompt`, `Service`를 클래스로 감싸지 마세요. 모듈(`.py`)과 최상위 `(async) def` 함수를 사용합니다.
- 클래스 허용 예외: 불변 DTO(`@dataclass(frozen=True)`), Pydantic `BaseSettings`, 수명주기(`Lifespan`)가 관리하는 I/O 커넥션 객체에만 클래스를 사용합니다.
- 의존성 주입(DI) 규약:
    - HTTP 클라이언트와 테넌트 컨텍스트는 `server.core.lifespans`의 `HttpClientDep`, `TenantDep` 타입 별칭으로 주입받습니다.
    - 함수 기본 인자에 `= Depends(...)` 또는 `= CurrentContext()`를 직접 호출하지 마세요 (Ruff B008 위반 방지).
    - 도구 내부에서 `httpx.AsyncClient()`를 직접 생성하지 마세요.

## 3. MCP 프리미티브 및 예외 처리 규칙

- 데코레이터 사용:
    - 모든 도구는 `server.core.primitives`의 `@tool(permissions=(...))`를 사용합니다.
    - 권한 검사는 `@tool` 내부 래퍼가 자동 수행하므로, 도구 본문에 중복 `if not tenant.has_permissions(...)` 코드를 작성하지 마세요.
- Docstring 및 타입 힌트 필수:
    - FastMCP는 함수 시그니처와 Docstring에서 `inputSchema`를 자동 생성합니다. 모든 파라미터에 명확한 타입 힌트를 적고, LLM이 인자 형식을 오해하지 않도록, Docstring(`Args`: 포함)을 작성하세요.
- 예외 처리 (`tool_boundary` 연동):
    - 입력값 오류나 비즈니스 정책 위반 시 `ValueError` 또는 `DomainPolicyError`(`server.core.exceptions`)를 발생시키세요.
    - 에러 메시지에는 LLM이 스스로 인자를 고쳐 재시도할 수 있는 **구체적인 수정 힌트를 포함**해야 합니다. (`예: "유효하지 않은 날짜 형식입니다. 'YYYY-MM' 형식을 사용하세요."`)
- `stdout` 출력 절대 금지:
    - `print()` 호출을 금지합니다 (`stdio` 전송 모드에서 JSON-RPC 프레이밍을 손상시킴). 모든 로그는 표준 `logging.getLogger(__name__)`을 통해 `stderr`로 기록하세요.

## 4. 보안 샌드박스 금지 목록 (AST 검증 기준)

자율 생성된 코드는 배포 전 AST 정적 분석을 거치며, 아래 항목이 포함되면 즉시 거부됩니다.

- 금지 모듈/함수: `os.system`, `os.popen`, `subprocess`, `eval`, `exec`, `compile`, `__import__`, `importlib`, `ctypes`, `pickle`, `socket`
- 금지 파일 조작: 임의 경로에 대한 내장 `open()`, `Path.write_text()`, `Path.unlink()`, `shutil` 호출
- 테넌트 격리: 백엔드 API 호출 시 반드시 `TenantDep`에서 추출한 `tenant.tenant_id`를 `X-Tenant-ID` 헤더로 전달해야 합니다.

## 5. 표준 구현 템플릿

1. 비즈니스 서비스 (`src/server/services/example.py`)

```python
import httpx
from server.core.context import TenantContext
from server.core.exceptions import DomainPolicyError


async def fetch_domain_item(
    http: httpx.AsyncClient,
    tenant: TenantContext,
    item_id: str,
) -> str:
    if not item_id.strip():
        raise ValueError("item_id는 비어 있을 수 없습니다.")

    res = await http.get(
        f"/api/v1/items/{item_id}",
        headers={"X-Tenant-ID": tenant.tenant_id},
    )
    if res.status_code == 404:
        raise DomainPolicyError(f"항목 '{item_id}'을(를) 찾을 수 없습니다. ID를 다시 확인하세요.")
    res.raise_for_status()
    return str(res.json())
```

2. MCP 도구 (`src/server/primitives/tools/example.py`)

```python
from server.core.lifespans import HttpClientDep, TenantDep
from server.core.primitives import tool
from server.services.example import fetch_domain_item


@tool(permissions=("item:read",))
async def get_domain_item(
    item_id: str,
    http: HttpClientDep,
    tenant: TenantDep,
) -> str:
    """
    지정된 ID의 비즈니스 항목 상세 정보를 조회합니다.

    Args:
        item_id: 조회할 항목의 고유 식별자 (예: 'ITEM-1001')
    """
    return await fetch_domain_item(http, tenant, item_id)
```