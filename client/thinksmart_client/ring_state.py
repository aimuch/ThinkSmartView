"""Single-loop ownership of one audible group, from first due item through volume restore."""
import asyncio
from dataclasses import dataclass, field
from enum import Enum


class Phase(Enum):
    STARTING = 'starting'
    PLAYING = 'playing'
    STOPPING = 'stopping'
    RELEASING = 'releasing'
    FINISHED = 'finished'


@dataclass
class Ring:
    items: list
    notes: list
    started: float
    volume: int
    phase: Phase = field(default=Phase.STARTING, init=False)
    stop: asyncio.Event = field(default_factory=asyncio.Event, init=False)
    fired: dict = field(default_factory=dict, init=False)
    task: asyncio.Task = field(default=None, init=False)
    snooze_minutes: int = field(default=None, init=False)
    snoozed: list = field(default_factory=list, init=False)
    last_alarm: float = field(default=0., init=False)
    last_reminder: float = field(default=0., init=False)

    @property
    def accepting(self):
        return self.phase in (Phase.STARTING, Phase.PLAYING)

    def play(self):
        if self.phase is not Phase.STARTING:
            return False
        self.phase = Phase.PLAYING
        return True

    def join(self, items, notes, fired_at, monotonic):
        if not self.accepting:
            return False
        self.items.extend(items)
        self.notes.extend(notes)
        self.fired.update((i['id'], fired_at) for i in items)
        if any(i['kind'] == 'reminder' for i in items):
            self.last_reminder = monotonic
        if any(i['kind'] != 'reminder' for i in items):
            self.last_alarm = monotonic
        return True

    def request_stop(self, snooze_minutes=None):
        # Seal before waking the playback task. A tick in between must not silently consume a new alarm.
        if not self.accepting:
            return False
        self.snooze_minutes = snooze_minutes
        self.phase = Phase.STOPPING
        self.stop.set()
        return True

    def release(self):
        if self.phase in (Phase.RELEASING, Phase.FINISHED):
            raise RuntimeError('ring already released')
        self.phase = Phase.RELEASING

    def finish(self):
        if self.phase is not Phase.RELEASING:
            raise RuntimeError('ring still owns speaker')
        self.phase = Phase.FINISHED
