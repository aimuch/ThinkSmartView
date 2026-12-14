"""Ownership of a microphone request across playback, transport and UI callbacks."""
from enum import Enum, auto


class Phase(Enum):
    CLOSED = auto()
    AFTER_REPLY = auto()
    DRAINING = auto()
    OPENING = auto()
    UPLOADING = auto()


class Listening:
    def __init__(self):
        self.generation = 0
        self.phase = Phase.CLOSED

    @property
    def pending(self):
        return self.phase in (Phase.AFTER_REPLY, Phase.DRAINING)

    def replace(self, phase=Phase.CLOSED):
        self.generation += 1
        self.phase = phase
        return self.generation

    def advance(self, ticket, expected, target):
        if self.generation != ticket or self.phase is not expected:
            return False
        self.phase = target
        return True
