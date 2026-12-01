"""Bounded, pre-dispatch selection among explicitly configured provider endpoints."""
from collections import deque
from dataclasses import dataclass
from threading import Lock
from time import monotonic

from harness.function_model import Capabilities


@dataclass(frozen=True)
class Route:
    name: str
    capabilities: Capabilities
    send: object
    requests_per_minute: int


class ProviderRoutes:
    def __init__(self, routes, *, failures=3, cooldown=30, clock=monotonic):
        self.routes = tuple(routes)
        if (not 1 <= len(self.routes) <= 8 or len({route.name for route in self.routes}) != len(self.routes)
                or any(not 1 <= route.requests_per_minute <= 10000 for route in self.routes)
                or failures < 1 or not 0 < cooldown <= 600):
            raise ValueError('Invalid provider route controls')
        self.clock, self.failures, self.cooldown = clock, failures, cooldown
        self.lock = Lock()
        self.windows = {route.name: deque() for route in self.routes}
        self.breaker = {route.name: [0, 0.0, False] for route in self.routes}

    def send(self, payload, timeout):
        if timeout <= 0:
            raise TimeoutError('Provider request deadline expired')
        now = self.clock()
        with self.lock:
            for route in self.routes:
                cap = route.capabilities
                if (not cap.native_tools or (payload.get('stream') and not cap.streaming)
                        or (payload.get('parallel_tool_calls') and not cap.multiple_tools)):
                    continue
                count, until, probe = self.breaker[route.name]
                requests = self.windows[route.name]
                while requests and requests[0] <= now-60:
                    requests.popleft()
                if probe or now < until or len(requests) >= route.requests_per_minute:
                    continue
                requests.append(now)
                if count >= self.failures:
                    self.breaker[route.name][2] = True
                break
            else:
                raise TimeoutError('No admitted provider route')
        # No fallback once a send begins. A failed or interrupted stream may have billed.
        try:
            response = route.send(payload, timeout)
            if payload.get('stream'):
                return self._stream(route.name, response)
        except BaseException:
            self._outcome(route.name, False)
            raise
        self._outcome(route.name, True)
        return response

    def _stream(self, name, response):
        complete = False
        try:
            yield from response
            complete = True
        finally:
            try:
                close = getattr(response, 'close', None)
                if close:
                    close()
            finally:
                self._outcome(name, complete)

    def _outcome(self, name, success):
        with self.lock:
            count = 0 if success else self.breaker[name][0]+1
            self.breaker[name] = [count, self.clock()+self.cooldown if count >= self.failures else 0.0, False]
