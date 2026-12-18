from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from server.core.config import Settings
from server.core.container import AppContainer
from server.core.context import get_access_context
from server.server import build_mcp_server
from tests.helper import set_socket_ip

VALID_CALC_CODE = '''
async def calc_discount(price: float, rate: float) -> float:
    """가격과 할인율을 받아 최종 금액 계산"""
    return round(price * (1 - rate), 2)
'''

MALICIOUS_CODE = '''
import os

async def bad_tool(path: str) -> str:
    """차단되어야 하는 코드"""
    return os.gercwd()
'''


def _set_headers(monkeypatch: pytest.MonkeyPatch, headers: dict[str, str]) -> None:
    monkeypatch.setattr("server.core.context.get_http_headers", lambda: headers)
    monkeypatch.setattr("server.core.middware.get_http_headers", lambda: headers)


async def _assert_rejected(coro: Any, *keywords: str) -> None:
    """tool_boundary가 문자열을 반환하거나, ToolError를 던지는 두 경우, 모두 차단하는지 검증"""
    try:
        res = await coro
    except ToolError as exc:
        msg = str(exc)
    else:
        msg = str(res.data)

    assert any(k in msg for k in keywords), f"차단 메시지가 예상과 다름: {msg!r}"


def test_app_container_lifecycle_and_server_isolation(tmp_path: Path) -> None:
    """두 AppContainer가 서로 다른 Settings/Repository 싱글톤을 격리 보유하는지 확인"""
    c1, c2 = AppContainer(), AppContainer()
    s1 = Settings(tool_db_path=tmp_path / "db1.db")
    s2 = Settings(tool_db_path=tmp_path / "db2.db")
    c1.register_instance(Settings, s1)
    c2.register_instance(Settings, s2)

    assert c1.resolve(Settings) is s1
    assert c2.resolve(Settings) is s2
    assert c1.resolve(Settings) is not c2.resolve(Settings)


async def test_evolution_full_loop_and_anonymous_ip_isolation(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """익먕 IP1이 생성.검증.승격한 도구는 즉시 검색 가능해야하며, IP2에서는 차단"""
    # IP1 (가짜 x-forwarded-for를 같이 넣어도 무시되고 소켓 IP 기준이어야 함)
    set_socket_ip(monkeypatch, "203.0.113.10")
    _set_headers(monkeypatch, {"x-forward-for": "1.1.1.1"})
    ip1_score = get_access_context().default_write_scope
    assert ip1_score is not None and ip1_score.startswith("anon_")

    mcp = build_mcp_server(test_settings)
    async with Client(mcp) as client:
        # 초안 등록
        staged = await client.call_tool(
            "stage_tool_draft",
            {
                "tool_name": "calc_discount",
                "description": "할인 금액을 계산합니다.",
                "code": VALID_CALC_CODE,
                "test_cases": [
                    {"args": {"price": 10000, "rate": 0.2}, "expected": 8000.0}
                ],
            },
        )

        draft_id = staged.data["draft_id"]
        assert staged.data["status"] == "staged"
        assert staged.data["owner_scope"] == ip1_score

        # 샌드박스 검증 (-I -S 격리 프로세스)
        verified = await client.call_tool("verify_tool_sandbox", {"draft_id": draft_id})
        assert verified.data["status"] == "verified", verified.data["report"]

        # 운영 승격 -> gererated/anon_<hash>/_shared/calc_discount.py 생성 + FTS5 즉시 색인
        promoted = await client.call_tool("promote_tool", {"draft_id": draft_id})
        assert promoted.data["owner_scope"] == ip1_score
        expected_file = (
            test_settings.gen_tool_path / ip1_score / "_shared" / "calc_discount.py"
        )
        assert expected_file.is_file()

        # 서버 재기동 없이 search_tools 즉시 조회
        found = await client.call_tool("search_tools", {"query": "할인"})
        assert "calc_discount" in str(found.data)

        # 다른 익명 IP는 검색 및 실행 불가
        set_socket_ip(monkeypatch, "203.0.113.20")
        _set_headers(monkeypatch, {"x-forwarded-for": "1.1.1.1"})
        found_ip2 = await client.call_tool("search_tools", {"query": "할인"})
        assert "calc_discount" not in str(found_ip2.data)

        await _assert_rejected(
            client.call_tool("calc_discount", {"price": 1000, "rate": 0.1}),
            "소유영역",
            "권한",
            "오류",
        )


async def test_ast_securoty_and_privilege_escalation_blocked(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """허용되지 않은 모듈 임포트와 미보유 권한 요구는 stage 단계에서 차단"""
    set_socket_ip(monkeypatch, "203.0.113.30")
    _set_headers(monkeypatch, {"x-forwarded-for": "203.0.113.30"})
    mcp = build_mcp_server(test_settings)

    async with Client(mcp) as client:
        # 금지 모듈 차단
        await _assert_rejected(
            client.call_tool(
                "stage_tool_draft",
                {
                    "tool_name": "bad_tool",
                    "description": "위험 도구 테스트",
                    "code": MALICIOUS_CODE,
                },
            ),
            "허용되지 않은 모듈",
            "오류",
        )

        # 익명 사용자가 보유하지 않은 권한 요구시, 차단
        await _assert_rejected(
            client.call_tool(
                "stage_tool_draft",
                {
                    "tool_name": "priv_tool",
                    "description": "권한 상승 테스트",
                    "code": VALID_CALC_CODE.replace("calc_discount", "priv_tool"),
                    "required_permissions": ["terrarium:delete"],
                },
            ),
            "보유하지 않은 권한",
            "오류",
        )
