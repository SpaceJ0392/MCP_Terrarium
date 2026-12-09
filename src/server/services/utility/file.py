from functools import lru_cache
from pathlib import Path

from server.core.constants import ROOT_TARGET_FILE


@lru_cache(maxsize=1)
def _detect_project_root() -> Path:
    """pyproject.toml이 위치한 프로젝트 루트 디렉터리 탐색 및 캐싱"""
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / ROOT_TARGET_FILE).is_file():
            return parent

    raise RuntimeError(f"프로젝트 루트({ROOT_TARGET_FILE})를 찾을 수 없습니다.")


def get_project_root(root: Path | None = None) -> Path:
    """
    프로젝트 루트 경로 반환 (쓰기 등 경로 제한 필요시, root 인자 사용 - 격리 경로 주입 가능)
    Args:
        root (Path | None - default : None) : 쓰기 시, 루트 디렉터리부터 수정되지 않아야 할 파일 접근 차단을 위한 시작 루트 지정
    """
    return root.resolve() if root else _detect_project_root()


def resolve_project_path(
    relative_path: str | Path,
    *,
    root: Path | None = None,
) -> Path:
    """
    프로젝트 루트 기준 상대 경로 -> 절대 경로 변환
    루트 바깥으로 벗어나는 경로 탈출 시도 차단.
    Args:
        relative_path (str | Path) : 상대 경로
        root (Path | None - default : None) : 쓰기 시, 루트 디렉터리부터 수정되지 않아야 할 파일 접근 차단을 위한 시작 루트 지정
    """
    base_dir = get_project_root(
        root
    )  # @fixme - 차후, 쓰기의 경우 프로젝트 루트를 대상으로 하면 잘못된 쓰기가 발생할 수 있으므로, root값을 줘서 scope 제한
    rel = Path(relative_path)

    if rel.is_absolute():
        raise ValueError(f"절대 경로는 허용되지 않습니다: {relative_path}")

    target = (base_dir / rel).resolve()
    if not target.is_relative_to(base_dir):
        raise PermissionError(
            f"프로젝트 외부 경로에는 접근할 수 없습니다: {relative_path}"
        )

    return target


def read_project_text(relative_path: str | Path, *, root: Path | None = None) -> str:
    """
    프로젝트 내부 텍스트 파일을 UTF-8로 읽어 반환.
    Args:
            relative_path (str | Path) : 상대 경로
            root (Path | None - default : None) : 쓰기 시, 루트 디렉터리부터 수정되지 않아야 할 파일 접근 차단을 위한 시작 루트 지정
    """
    target = resolve_project_path(relative_path, root=root)
    if not target.is_file():
        raise FileNotFoundError(f"파일을 찾을 수 없습니다: {relative_path}")

    return target.read_text(encoding="utf-8")
