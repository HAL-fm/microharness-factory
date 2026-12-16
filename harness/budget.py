"""Spend control. The budget is what a lease renews against."""

import time

DEFAULTS = {"steps": 8, "tool_calls": 12, "tokens": 20000, "wall_seconds": 150}


class Budget(object):
    def __init__(self, **limits):
        self.limits = dict(DEFAULTS, **{k: v for k, v in limits.items() if v})
        self.steps = 0
        self.tool_calls = 0
        self.tokens = 0
        self.started = time.time()
        self.exhausted = None

    def elapsed(self):
        return round(time.time() - self.started, 1)

    def _stop(self, reason):
        if not self.exhausted:
            self.exhausted = reason
        return False

    def take_step(self):
        if self.exhausted:
            return False
        if self.steps >= self.limits["steps"]:
            return self._stop("steps")
        if self.elapsed() >= self.limits["wall_seconds"]:
            return self._stop("wall_seconds")
        self.steps += 1
        return True

    def take_tool_call(self):
        if self.exhausted:
            return False
        if self.tool_calls >= self.limits["tool_calls"]:
            return self._stop("tool_calls")
        self.tool_calls += 1
        return True

    def add_tokens(self, count):
        self.tokens += max(0, int(count or 0))
        if self.tokens >= self.limits["tokens"]:
            return self._stop("tokens")
        return True

    def usage(self):
        return {"steps": self.steps, "tool_calls": self.tool_calls, "tokens": self.tokens,
                "elapsed_s": self.elapsed(), "budget": dict(self.limits),
                "exhausted": self.exhausted}
