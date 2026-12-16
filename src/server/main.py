"""
[진입점] SSL/로깅 초기화 및 전송
"""

import logging

import truststore
from dotenv import load_dotenv

from server.core.config import get_settings
from server.core.logging import setup_logging
from server.server import build_http_middleware, build_mcp_server

logger = logging.getLogger("mcp_terrarium.main")


def main() -> None:
    truststore.inject_into_ssl()  # 사내망 인증서 문제 고려
    load_dotenv()

    settings = get_settings()
    setup_logging(settings.log_level)

    mcp = build_mcp_server(settings)

    if settings.mcp_transport == "http":
        logger.info(
            "Starting %s via Streamable HTTP (http://%s:%d/mcp) | env: %s",
            settings.server_name,
            settings.mcp_host,
            settings.mcp_port,
            settings.app_env,
        )
        mcp.run(
            transport=settings.mcp_transport,
            host=settings.mcp_host,
            port=settings.mcp_port,
            middleware=build_http_middleware(),
        )
    else:
        logger.info(
            "Starting %s via stdio | env: %s",
            settings.server_name,
            settings.app_env,
        )
        mcp.run(transport=settings.mcp_transport)


if __name__ == "__main__":
    main()
