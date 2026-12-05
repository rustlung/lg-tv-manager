import logging
from collections import deque
from datetime import UTC, datetime
from threading import Lock

from pydantic import BaseModel

logger = logging.getLogger(__name__)


class Event(BaseModel):
    timestamp: datetime
    kind: str
    result: str
    app_id: str | None = None
    detail: str | None = None


class EventsResponse(BaseModel):
    events: list[Event]


class EventLog:
    def __init__(self, max_records: int):
        self._events: deque[Event] = deque(maxlen=max_records)
        self._lock = Lock()

    def add(
        self, kind: str, result: str, app_id: str | None = None, detail: str | None = None
    ) -> None:
        # Callers pass only fixed operation names and safe error descriptions.
        event = Event(
            timestamp=datetime.now(UTC), kind=kind, result=result, app_id=app_id, detail=detail
        )
        with self._lock:
            self._events.append(event)
        logger.log(
            logging.WARNING if result == "error" else logging.INFO,
            "tv_event kind=%s result=%s app_id=%s detail=%s",
            kind,
            result,
            app_id,
            detail,
        )

    def recent(self, limit: int = 20) -> EventsResponse:
        with self._lock:
            return EventsResponse(
                events=[
                    event.model_copy(deep=True) for event in reversed(list(self._events)[-limit:])
                ]
            )
