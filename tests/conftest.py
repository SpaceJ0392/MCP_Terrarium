"""
[MockTransport] 환경 설정
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from server.core.config import get_settings


@dataclass
class MockHttpRecorder:
    """MockTransport가 가로챈 요청 목록과 응답 핸들러를 보관하는 헬퍼"""

    external_requests: list[httpx.Request] = field(default_factory=list[httpx.Request])
    backend_requests: list[httpx.Request] = field(default_factory=list[httpx.Request])
    external_handler: Callable[[httpx.Request], httpx.Response] = field(
        default=lambda req: httpx.Response(200, json={"ok": True})
    )
    backend_handler: Callable[[httpx.Request], httpx.Response] = field(
        default=lambda req: httpx.Response(200, json={"ok": True})
    )


@pytest.fixture
def mock_http(monkeypatch: pytest.MonkeyPatch) -> Iterator[MockHttpRecorder]:
    # @lru_cache로 캐싱된 Settings가 테스트용 BACKEND_BASE_URL을 읽도록 초기화
    monkeypatch.setenv("BACKEND_BASE_URL", "http://backend.test")
    get_settings.cache_clear()

    recorder = MockHttpRecorder()

    def _handle_external(request: httpx.Request) -> httpx.Response:
        recorder.external_requests.append(request)
        return recorder.external_handler(request)

    def _handle_backend(request: httpx.Request) -> httpx.Response:
        recorder.backend_requests.append(request)
        return recorder.backend_handler(request)

    external_transport = httpx.MockTransport(_handle_external)
    backend_transport = httpx.MockTransport(_handle_backend)
    real_async_client = httpx.AsyncClient

    def _patched_async_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        # base_url 유무로 BackendHttpDep과 ExternalHttpDep을 구분, transport만 교체
        if kwargs.get("base_url"):
            kwargs["transport"] = backend_transport
        else:
            kwargs["transport"] = external_transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _patched_async_client)

    try:
        yield recorder
    finally:
        get_settings.cache_clear()
