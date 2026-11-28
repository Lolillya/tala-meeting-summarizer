"""Live events (contract section 5): a thread-safe publish and one bounded queue per subscriber.

Workers publish from any thread. `publish` never blocks and never touches the event loop
directly: it encodes the payload once, appends it to each subscriber's queue under a short lock
and wakes that subscriber's loop with `call_soon_threadsafe`. An event that can't be encoded (bad
name, NaN, a type JSON lacks) is logged by name and error type and dropped; it never raises into
the publisher and never reaches a stream.

Overflow policy (a subscriber that reads too slowly, `maxsize` events queued): the oldest
`audio.levels` event is dropped first, then the oldest `job.progress`, then the oldest other
event. `job.done` and `job.failed` are never dropped, so the queue may grow past `maxsize` only
if it holds nothing else (those events are rare). Events aren't replayed after a reconnect.
"""

import asyncio
import json
import logging
import re
import threading
from collections import deque
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

PING_INTERVAL_S = 15.0
QUEUE_MAXSIZE = 256
NEVER_DROPPED = frozenset({"job.done", "job.failed"})
_DROP_FIRST = ("audio.levels", "job.progress")
_NAME = re.compile(r"[a-z0-9._]+")


@dataclass(frozen=True)
class Event:
    name: str
    data: dict[str, Any]
    encoded: str = ""  # the JSON of `data`, made once by EventHub.publish

    def sse(self) -> str:
        body = self.encoded or json.dumps(self.data, allow_nan=False, ensure_ascii=False)
        return f"event: {self.name}\ndata: {body}\n\n"


class SubscriptionClosed(Exception):
    """The hub closed and this subscriber has read everything queued."""


class Subscription:
    def __init__(self, maxsize: int = QUEUE_MAXSIZE) -> None:
        self.maxsize = maxsize
        self.dropped = 0
        self._q: deque[Event] = deque()
        self._lock = threading.Lock()
        self._closed = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None

    def put(self, event: Event) -> None:
        """Called from any thread. Never blocks."""
        with self._lock:
            if self._closed:
                return
            self._q.append(event)
            if len(self._q) > self.maxsize:
                self._shed()
            loop, wake = self._loop, self._wake
        self._notify(loop, wake)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            loop, wake = self._loop, self._wake
        self._notify(loop, wake)

    @staticmethod
    def _notify(loop: asyncio.AbstractEventLoop | None, wake: asyncio.Event | None) -> None:
        if loop is None or wake is None:
            return  # the consumer hasn't started waiting; it checks the queue first
        try:
            loop.call_soon_threadsafe(wake.set)
        except RuntimeError:  # loop already closed
            pass

    def _shed(self) -> None:
        names = [e.name for e in self._q]
        for wanted in _DROP_FIRST:
            if wanted in names:
                del self._q[names.index(wanted)]
                self.dropped += 1
                return
        for i, name in enumerate(names):
            if name not in NEVER_DROPPED:
                del self._q[i]
                self.dropped += 1
                return

    async def get(self, timeout: float) -> Event | None:
        """Next event, or None after `timeout` seconds of quiet. Raises SubscriptionClosed."""
        with self._lock:
            self._loop = asyncio.get_running_loop()
            if self._wake is None:
                self._wake = asyncio.Event()
            wake = self._wake
        while True:
            with self._lock:
                if self._q:
                    return self._q.popleft()
                if self._closed:
                    raise SubscriptionClosed
                wake.clear()
            try:
                await asyncio.wait_for(wake.wait(), timeout)
            except TimeoutError:
                return None


class EventHub:
    def __init__(
        self, ping_interval: float = PING_INTERVAL_S, queue_maxsize: int = QUEUE_MAXSIZE
    ) -> None:
        self.ping_interval = ping_interval  # tests pass 0 for an immediate ping when idle
        self.queue_maxsize = queue_maxsize
        self._subs: set[Subscription] = set()
        self._lock = threading.Lock()
        self._closed = False

    def publish(self, name: str, data: dict[str, Any]) -> None:
        """Thread-safe. Encodes `data` once; an event that can't be encoded is dropped."""
        try:
            if not _NAME.fullmatch(name):
                raise ValueError("bad event name")
            event = Event(name, data, json.dumps(data, allow_nan=False, ensure_ascii=False))
        except (TypeError, ValueError, RecursionError) as e:
            log.error("dropped event %r: %s", name, type(e).__name__)
            return
        with self._lock:
            subs = list(self._subs)
        for sub in subs:
            sub.put(event)

    def subscribe(self) -> Subscription:
        sub = Subscription(self.queue_maxsize)
        with self._lock:
            if self._closed:
                sub.close()
            self._subs.add(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            self._subs.discard(sub)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subs)

    def close(self) -> None:
        """End every stream once it has read what is queued (backend shutdown)."""
        with self._lock:
            self._closed = True
            subs = list(self._subs)
        for sub in subs:
            sub.close()

    async def stream(self) -> AsyncGenerator[str]:
        """The SSE body. Subscribes when iteration starts and always unsubscribes."""
        sub = self.subscribe()
        try:
            yield ": connected\n\n"  # comment line: lets the client (and tests) know it is live
            while True:
                try:
                    event = await sub.get(self.ping_interval)
                except SubscriptionClosed:
                    return
                yield (event or Event("ping", {})).sse()
        finally:
            self.unsubscribe(sub)
