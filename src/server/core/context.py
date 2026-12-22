"""
[컨텍스트] - 접근 관리용 Contnext
"""

import hashlib
import ipaddress
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Self

from fastmcp.server.dependencies import (
    AccessToken,
    get_http_headers,
    get_http_request,
)

from server.core.config import Settings, get_settings
from server.core.constants import (
    BASE_ALLOWED_PERMISSIONS,
    DEV_DEFAULT_CLIENT_ID,
    DEV_DEFAULT_TENANT_ID,
    DEV_DEFAULT_USER_ID,
    DEV_STDIO_ENVS,
    HEADER_API_KEY,
    HEADER_PERMISSIONS,
    HEADER_TENANT_ID,
    HEADER_TOOLSETS,
    HEADER_USER_ID,
)

if TYPE_CHECKING:
    from server.core.decorator import PrimitiveSpec

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
type IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True, kw_only=True)
class AccessContext:
    """외부 클라이언트와 다중 자체 클라이언트를 동일 규칙으로 처리하는 실행 컨텍스트"""

    user_id: str
    client_id: str | None = (
        None  # 등록된 클라이언트 ID (Claude Code 등 범용 클라이언트는 None)
    )
    tenant_id: str | None = None  # 개인 사용자(B2C)나 미소속 요청은 None 허용
    permissions: frozenset[str] = field(default_factory=frozenset[str])
    active_toolsets: frozenset[str] | None = None  # None이면 모든 툴셋 허용

    def __post_init__(self) -> None:
        if not self.user_id or not self.user_id.strip():
            raise ValueError("user_id는 빈 값일 수 없습니다.")
        if self.tenant_id is not None and not self.client_id:
            raise ValueError("tenant_id는 client_id 없이 단독으로 존재할 수 없습니다.")

    @property
    def visible_scopes(self) -> frozenset[str | None]:
        """현재 요청자가 조회/호출할 수 있는 소유 스코프 집합 (글로벌 공용=None 항상 포함)"""
        scopes: set[str | None] = {None}
        if self.client_id and self.tenant_id:
            scopes.add(f"{self.client_id}:{self.tenant_id}")
        if self.client_id:
            scopes.add(self.client_id)
        return frozenset(scopes)

    @property
    def default_write_scope(self) -> str | None:
        """자기 진화 도구를 새로 생성, 승격 할 때 기본 귀속된 스코프 (범용 클라이언트는 None=글로벌)"""
        if self.client_id and self.tenant_id:
            return f"{self.client_id}:{self.tenant_id}"
        if self.client_id:
            return self.client_id
        return None

    def require_tenant_id(self) -> str:
        """테넌트 격리가 필수인 서비스 로직 진입 시, non-null tenant_id 보장"""
        if not self.tenant_id:
            raise PermissionError(
                "이 작업 수행 시, 소설 테넌트(tenant_id)가 필요합니다."
            )
        return self.tenant_id

    def has_permissions(self, required: Sequence[str]) -> bool:
        """필요한 권한 목록을 모두 보유했는지 검사 ('*' 보유 시, 전체 허용)"""
        if not required or "*" in self.permissions:
            return True
        return set(required).issubset(self.permissions)

    def check_access(self, spec: "PrimitiveSpec") -> None:
        """소유 스코프 -> 활성 툴셋 -> 기능 권한 순서로 검증"""
        # 소유 스코프 검증 (None=글로벌 공용, client_id=클라이언트 공용, client_id:tenant_id=테넌트 전용)
        if spec.owner_scope not in self.visible_scopes:
            raise PermissionError(
                f"'{spec.name}'은(는) 다른 소유 영역({spec.owner_scope}) 전용 항목 입니다."
            )

        # 활성 툴셋 검증 ('default' 툴셋은 active_toolsets 지정 여부와 무관하게 항상 노출)
        if (
            spec.kind == "tool"
            and spec.toolset != "default"
            and self.active_toolsets is not None
            and spec.toolset not in self.active_toolsets
        ):
            raise PermissionError(
                f"'{spec.name}'은(는) 현재 비활성화된 툴셋('{spec.toolset}')에 속해 있습니다."
            )

        # 권한 검증
        if not self.has_permissions(spec.permissions):
            raise PermissionError(
                f"'{spec.name}' 실행/조회 권한이 없습니다. (필요 권한: {', '.join(spec.permissions)})"
            )

    def can_access(self, spec: "PrimitiveSpec") -> bool:
        """목록 필터링용 boolean 판정"""
        try:
            self.check_access(spec)
            return True
        except PermissionError:
            return False

    @classmethod
    def dev_default(cls) -> Self:
        """로컬 stdio 개발 및 Inspector 검증용 기본 컨텍스트"""
        return cls(
            client_id=DEV_DEFAULT_CLIENT_ID,
            tenant_id=DEV_DEFAULT_TENANT_ID,
            user_id=DEV_DEFAULT_USER_ID,
            permissions=BASE_ALLOWED_PERMISSIONS,
        )


_current_accesss_context: ContextVar[AccessContext | None] = ContextVar(
    "_current_access_context", default=None
)


@contextmanager
def bind_access_context(ctx: AccessContext) -> Generator[AccessContext]:
    """요청 수명주기 동안 정규화된 AccessContext를 ContextVar에 바인딩"""
    token = _current_accesss_context.set(ctx)
    try:
        yield ctx
    finally:
        _current_accesss_context.reset(token)


def get_access_context() -> AccessContext:
    """미들웨어가 바인딩한 컨텍스트를 반환 (stdio 및 단위 테스트 직접 호출 폴백 포함)"""
    if (cached := _current_accesss_context.get()) is not None:
        return cached

    settings = get_settings()
    if settings.mcp_transport == "stdio":
        if settings.app_env in DEV_STDIO_ENVS:
            raise PermissionError("stdio는 dev/test 환경에서만 사용 가능합니다.")
        return AccessContext.dev_default()

    return resolve_http_access_context(settings, verified_token=None)


def resolve_http_access_context(
    settings: Settings, *, verified_token: AccessToken | None
) -> AccessContext:
    """HTTP 요청 헤더와 검증된 토큰을 단일 AccessContext로 정규화"""

    raw_headers = get_http_headers() or {}
    headers = {k.lower(): v for k, v in raw_headers.items()}
    header_toolsets = _parse_csv_frozenset(headers.get(HEADER_TOOLSETS))

    # 선택적 OIDC / JWT 토큰 검증이 된 경우
    if verified_token is not None:
        claims: dict[str, Any] = verified_token.claims or {}

        user_id = _clean_str(claims.get("sub"))
        if not user_id:
            raise PermissionError(
                "토큰에 유효한 'sub' 클레임이 없어 요청이 차단되었습니다."
            )

        client_id = (
            _clean_str(claims.get("client_id"))
            or _clean_str(claims.get("azp"))
            or _clean_str(verified_token.client_id)
            or "oidc_client"
        )
        tenant_id = _clean_str(claims.get("tenant_id"))
        claim_toolsets = _extract_frozenset(claims.get("toolsets"))

        return AccessContext(
            user_id=user_id,
            client_id=client_id,
            tenant_id=tenant_id,
            permissions=frozenset(verified_token.scopes),
            active_toolsets=(
                claim_toolsets if claim_toolsets is not None else header_toolsets
            ),
        )

    # MCP 서버 자체 발급 API Key(X-API-Key)로 인증된 멀티테넌트 클라이언트 앱인 경우
    api_key = _clean_str(headers.get(HEADER_API_KEY))
    if api_key is not None:
        bound_client_id = settings.client_api_keys.get(api_key)
        if bound_client_id is None:
            raise PermissionError("유효하지 않은 API Key 입니다.")

        # 자체 앱이 X-User-ID를 넘기면 사용, 서버 간(M2M) 백그라운드 호출이면 client 기반 식별자 부여
        delegated_user = (
            _clean_str(headers.get(HEADER_USER_ID)) or f"service:{bound_client_id}"
        )

        # 서버에 등록된 클라이언트 최대 허용 권한을 기준으로 헤더 위임 권한을 교집합 제한
        max_allowed_perms = frozenset(
            settings.client_api_permissions.get(bound_client_id, [])
        )
        delegated_perms = _parse_csv_frozenset(headers.get(HEADER_PERMISSIONS))
        effective_perms = (
            max_allowed_perms & delegated_perms
            if delegated_perms is not None
            else max_allowed_perms
        )

        return AccessContext(
            client_id=bound_client_id,
            tenant_id=_clean_str(headers.get(HEADER_TENANT_ID)),
            user_id=delegated_user,
            permissions=effective_perms,
            active_toolsets=header_toolsets,
        )

    # 키 없이 접속한 외부/공개 클라이언트: tenant_id를 None으로 잠그고 글로벌 공용 도구만 허용
    if settings.allow_anonymous_clients:
        client_ip = _extract_client_ip(
            headers,
            trust_proxy=settings.trust_proxy_headers,
            trusted_proxy_cidrs=settings.trust_proxy_cidrs,
        )

        if client_ip == "unknown":
            raise PermissionError(
                "클라이언트 IP를 확인할 수 없어 익명 요청을 차단했습니다."
            )

        return AccessContext(
            client_id=_anonymize_ip_client_id(client_ip),
            user_id="anonymous",  # 키가 없으므로 익명으로 강제
            tenant_id=None,
            permissions=frozenset(settings.anonymous_permissions),
            active_toolsets=header_toolsets,
        )

    raise PermissionError(
        "유효한 클라이언트 인증 키(X-API-Key) 또는 액세스 토큰이 없습니다."
    )


"""타입 체킹 helper"""


def _clean_str(value: Any) -> str | None:
    return None if not isinstance(value, str) else value.strip() or None


def _extract_frozenset(value: Any) -> frozenset[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return frozenset(
            part.strip() for part in value.replace(",", " ").split() if part.strip()
        )
    if not isinstance(value, (list, tuple, set, frozenset)):
        return frozenset(str(item).strip() for item in value if str(item).strip())

    return None


def _parse_csv_frozenset(raw: str | None) -> frozenset[str] | None:
    if raw is None or not raw.strip():
        return None
    return frozenset(item.strip() for item in raw.split(",") if item.strip()) or None


"""IP 변환 Helper"""


def _parse_ip(raw: str | None) -> IPAddress | None:
    if not raw:
        return None

    try:
        addr = ipaddress.ip_address(raw.strip())
    except ValueError:
        return None

    return (
        addr.ipv4_mapped
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None
        else addr
    )


def _is_trusted_proxy(ip: IPAddress, trusted_nets: tuple[IPNetwork, ...]) -> bool:
    return any(ip.version == net.version and ip in net for net in trusted_nets)


def _get_socket_ip() -> str | None:
    try:
        request = get_http_request()
        if request and request.client and request.client.host:
            return request.client.host.strip()
    except RuntimeError:
        pass
    return None


def _anonymize_ip_client_id(ip: str) -> str:
    """IPv4/IPv6 주소를 Windows 경로 및 Python 모듈 식별자로 안전한 client_id로 변환"""
    digest = hashlib.sha256(ip.encode("utf-8")).hexdigest()[:12]
    return f"anon_{digest}"


def _extract_client_ip(
    headers: dict[str, str],
    *,
    trust_proxy: bool,
    trusted_proxy_cidrs: tuple[str, ...] = (),
) -> str:
    """직결 소켓 IP 기준 추출. 신뢰 프록시 경유 시에만 프록시 헤더를 역순 해석"""
    socket_raw = _get_socket_ip()
    if not socket_raw:
        return "unknown"

    socket_ip = _parse_ip(socket_raw)
    normalized_socket = socket_ip.compressed if socket_ip is not None else socket_raw

    if not trust_proxy:
        return normalized_socket

    trusted_nets = tuple(
        ipaddress.ip_network(cidir, strict=False) for cidir in trusted_proxy_cidrs
    )

    if socket_ip is None or not _is_trusted_proxy(socket_ip, trusted_nets):
        return normalized_socket

    # 오른쪽에서 왼쪽으로 신뢰 프록시 건너 뛴 첫 유효 IP사용
    if (forwarded_for := _clean_str(headers.get("x-forwarded-for"))) is not None:
        for candidate in reversed(forwarded_for.split(",")):
            if (parsed := _parse_ip(candidate)) is not None and not _is_trusted_proxy(
                parsed, trusted_nets
            ):
                return parsed.compressed

    # 앞단 프록시가 X-REAL_IP를 직접 덮어쓰는 경우에만 신뢰
    real_ip = _parse_ip(_clean_str(headers.get("x-real-ip")))
    if real_ip is not None and not _is_trusted_proxy(real_ip, trusted_nets):
        return real_ip.compressed

    return socket_ip.compressed
