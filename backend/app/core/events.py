import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable


@dataclass(frozen=True)
class DomainEvent:
    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    # The publisher's session, already committed, so subscribers write to the same database (tests swap it).
    db: Any = field(default=None, compare=False, repr=False)


logger = logging.getLogger(__name__)

EventHandler = Callable[[DomainEvent], None]


class InProcessEventBus:
    """
    Lightweight synchronous domain event bus for Modular Monolith decoupling.
    Modules publish facts (e.g. 'identity.user_deactivated', 'identity.pm_elevation_granted')
    without importing downstream modules directly.
    """

    def __init__(self) -> None:
        self._handlers: dict[str, list[EventHandler]] = defaultdict(list)

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        self._handlers[event_name].append(handler)

    def unsubscribe(self, event_name: str, handler: EventHandler) -> None:
        self._handlers[event_name].remove(handler)

    def publish(self, event: DomainEvent) -> None:
        # The publisher has already committed: a failing subscriber is logged, never turned into the caller's error.
        for handler in list(self._handlers.get(event.name, [])):
            try:
                handler(event)
            except Exception:
                logger.exception("event handler failed", extra={"event_name": event.name})
                if event.db is not None:
                    event.db.rollback()  # leave the shared session usable for later handlers and the response

    def clear(self) -> None:
        self._handlers.clear()


event_bus = InProcessEventBus()
