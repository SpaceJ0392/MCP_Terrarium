"""
[데이터 타입] 데코레이터 메타데이터 타입 정의
"""

from dataclasses import dataclass

"""도구별 메타데이터"""


@dataclass(frozen=True)
class ToolMetaData:

    name: str | None = None
    description: str | None = None
    # 이 도구를 실행하기 위해 사용자가 모두(또는 하나 이상) 보유해야 하는 권한 코드
    permissions: tuple[str, ...] = ()


"""Resource 메타데이터"""


@dataclass(frozen=True)
class ResourceMetaData:
    uri: str
    name: str | None = None
    description: str | None = None
    mime_types: str | None = None
    permissions: tuple[str, ...] = ()  # 권한 코드


"""프롬프트 메타데이터"""


@dataclass(frozen=True)
class PromptMetaData:
    name: str | None = None
    description: str | None = None
    permissions: tuple[str, ...] = ()  # 권한 코드
