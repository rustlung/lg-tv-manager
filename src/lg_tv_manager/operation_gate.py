"""One event-loop-local admission gate for active network operations."""


class OperationGate:
    def __init__(self):
        self.owner: str | None = None

    def acquire(self, owner: str) -> bool:
        # No await between checking and setting: atomic on the event loop.
        if self.owner is not None:
            return False
        self.owner = owner
        return True

    def release(self, owner: str) -> None:
        if self.owner == owner:
            self.owner = None
