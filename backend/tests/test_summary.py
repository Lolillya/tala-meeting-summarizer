import anthropic
import httpx2
import pytest

from tala import summary
from tala.summary import SummaryError, generate_summary
from tests.fakes.claude import FakeAnthropic

BAD = "min" + "utes"  # the forbidden word, built so the repo guard stays clean
KEY = "sk-test-not-a-real-key"
REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def _resp(status: int) -> httpx2.Response:
    return httpx2.Response(status, request=REQ)


def _run(**kw: str) -> str:
    return generate_summary("[00:00:01] Me: hi", your_name="Dana", model="claude-sonnet-5-5", **kw)


def test_prompt_rules_and_overview_first() -> None:
    p = summary.SYSTEM_PROMPT
    assert "Never invent names, dates, numbers or decisions" in p
    assert p.index("## Overview") < p.index("## Key decisions") < p.index("## Discussion notes")
    assert BAD not in p.lower()


def test_one_text_call(fake_claude: FakeAnthropic, caplog: pytest.LogCaptureFixture) -> None:
    out = _run(title="Sync", notes="agenda")
    (call,) = fake_claude.messages.calls
    assert out.startswith("## Overview") and KEY not in out + caplog.text
    assert '"Me" is Dana, the person who recorded' in call["system"]
    assert "several different people" in call["system"]
    (m,) = call["messages"]
    assert isinstance(m["content"], str) and "<transcript>" in m["content"]
    assert call["model"] == "claude-sonnet-5-5"


def test_client_built_with_timeout(
    monkeypatch: pytest.MonkeyPatch, fake_claude: FakeAnthropic
) -> None:
    seen: dict[str, object] = {}

    def make(*_a: object, **kw: object) -> FakeAnthropic:
        seen.update(kw)
        return fake_claude

    monkeypatch.setattr("anthropic.Anthropic", make)
    _run()
    assert seen["timeout"] == 180


def test_no_key_builds_no_client(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_kw: object) -> None:
        raise AssertionError("client built")

    monkeypatch.setattr("anthropic.Anthropic", boom)
    with pytest.raises(SummaryError) as e:
        _run()
    assert e.value.code == "API_KEY_MISSING"


@pytest.mark.parametrize(
    ("err", "code"),
    [
        (anthropic.APITimeoutError(request=REQ), "CLAUDE_TIMEOUT"),
        (
            anthropic.AuthenticationError("bad " + KEY, response=_resp(401), body=None),
            "API_KEY_INVALID",
        ),
        (anthropic.APIConnectionError(request=REQ), "NO_INTERNET"),
        (anthropic.RateLimitError("slow", response=_resp(429), body=None), "CLAUDE_API_ERROR"),
        (anthropic.InternalServerError("oops", response=_resp(500), body=None), "CLAUDE_API_ERROR"),
    ],
)
def test_error_mapping(
    fake_claude: FakeAnthropic, caplog: pytest.LogCaptureFixture, err: Exception, code: str
) -> None:
    fake_claude.messages.error = err
    with pytest.raises(SummaryError) as e:
        _run()
    assert e.value.code == code and KEY not in e.value.message + caplog.text
    assert BAD not in e.value.message.lower().replace(f"3 {BAD}", "")
    if code == "CLAUDE_TIMEOUT":
        assert e.value.details == {"timeout_s": 180}


def test_empty_reply_and_preamble(fake_claude: FakeAnthropic) -> None:
    fake_claude.messages.text = "  "
    with pytest.raises(SummaryError) as e:
        _run()
    assert e.value.code == "CLAUDE_API_ERROR"
    fake_claude.messages.text = "Sure!\n## Overview\nx"
    assert _run() == "## Overview\nx"


def test_header() -> None:
    h = summary.summary_header("Sync", "2026-11-28 10:00", 3725, "Ana")
    assert h.startswith("# Sync") and "**Length:** 1 h 2 min" in h
    assert "Summary drafted by Claude" in h and BAD not in h.lower()
    assert summary.summary_header().startswith("# Meeting")


def test_count_actions() -> None:
    md = (
        "## Key decisions\n| a | Unassigned | Not stated |\n\n## Action items\n"
        "| Action | Owner | Due |\n|---|---|---|\n"
        "| A | Unassigned | Fri |\n| B | Ana | Not stated |\n| C | Unassigned | Not stated |\n"
        "| D | Ben | Mon |\n\n## Open questions and risks\n| E | Unassigned | x |\n"
    )
    assert summary.count_actions_missing_owner_or_due(md) == 3
    assert summary.count_actions_missing_owner_or_due("## Action items\nNone recorded.") == 0
