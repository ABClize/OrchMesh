"""The running application's services. Never serialized as part of a DBOS step."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .tasks import Tasks


_service: "Tasks | None" = None


def bind(service: "Tasks|None") -> None:
    global _service
    if _service and service:
        raise RuntimeError("A worker already owns this process")
    _service = service


def current() -> "Tasks":
    if not _service:
        raise RuntimeError("Worker unavailable")
    return _service
