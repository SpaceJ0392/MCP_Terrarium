from dataclasses import dataclass

from server.core.decorator import service
from server.services.utility.time_service import TimeService


@dataclass(frozen=True)
@service
class UtilityServices:
    time: TimeService
