"""
[진입점] SSL/로깅 초기화 및 전송
"""

import logging

import truststore
from dotenv import load_dotenv

from server.core.config import get_settings
from server.core.logging import setup_logging
from server.server import run_mcp_server

logger = logging.getLogger("mcp_terrarium.main")


def main() -> None:
    truststore.inject_into_ssl()  # 사내망 인증서 문제 고려
    load_dotenv()

    settings = get_settings()
    setup_logging(settings.log_level)
    run_mcp_server(settings)


if __name__ == "__main__":
    main()
