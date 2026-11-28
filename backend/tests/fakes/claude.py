"""Fake anthropic client: records calls, never touches the network."""

from types import SimpleNamespace as NS
from typing import Any

SUMMARY_MD = (
    "## Overview\nThe team agreed to ship offline recording in 2.4.\n\n"
    "## Action items\n| Action | Owner | Due |\n|---|---|---|\n"
    "| Draft the 2.4 release notes | Unassigned | Not stated |\n"
)


class FakeMessages:
    def __init__(self, text: str = SUMMARY_MD, error: Exception | None = None) -> None:
        self.text, self.error = text, error
        self.calls: list[dict[str, Any]] = []

    def create(self, **kw: Any) -> NS:
        self.calls.append(kw)
        if self.error:
            raise self.error
        return NS(content=[NS(type="text", text=self.text)], stop_reason="end_turn")


class FakeAnthropic:
    def __init__(self, *_a: Any, **_kw: Any) -> None:
        self.messages = FakeMessages()
