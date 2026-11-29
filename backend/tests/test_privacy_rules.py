# ruff: noqa: F401, F811
"""Q1 rule tests that no earlier task covered. The other rules already have tests (see the
mapping in the Q1 report): consent in test_recording*, no Claude call before Generate in
test_transcribe_job*, test_recording* and test_summary_job*, the key in test_summary_job and
test_api_settings*, kept data in test_transcribe_job*, test_recovery* and test_summary_job*.

Here: (1) the Claude call carries text and nothing else, checked over the whole request;
(2) the key stays out of the real rotating log file `tala.log`, not only caplog;
(3) the banned word for the summary is absent from what the summary flow writes and sends and
from the dumped schema. The source scan is test_guards.py::test_no_forbidden_word_in_backend.
"""

import logging
import logging.config
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from tala import logsetup
from tests.fakes.claude import FakeAnthropic
from tests.test_events_jobs import RecordingHub
from tests.test_summary_job import (
    KEY,
    REQ,
    _env,
    api,
    get,
    hub,
    make_meeting,
    post,
    runner,
)
from tests.test_transcribe_job import wait_ended

BACKEND = Path(__file__).resolve().parents[1]
AUDIO_MARK = b"RIFF-AUDIO-BYTES-MUST-NOT-LEAVE-THE-PC"
URL = "/api/v1/meetings/{}/summary"


def walk(value: Any, path: str = "request") -> list[tuple[str, Any]]:
    """Every leaf of a nested request as (path, value)."""
    if isinstance(value, dict):
        return [leaf for k, v in value.items() for leaf in walk(v, f"{path}.{k}")]
    if isinstance(value, (list, tuple)):
        return [leaf for i, v in enumerate(value) for leaf in walk(v, f"{path}[{i}]")]
    return [(path, value)]


def test_the_claude_request_is_text_only(
    tmp_path: Path, api: TestClient, hub: RecordingHub, fake_claude: FakeAnthropic
) -> None:
    m = make_meeting(tmp_path)
    folder = tmp_path / "meeting"
    (folder / "mic.wav").write_bytes(AUDIO_MARK * 50)
    (folder / "computer.wav").write_bytes(AUDIO_MARK * 50)
    post(api, hub, m.id)
    (call,) = fake_claude.messages.calls
    leaves = walk(call)
    assert leaves, "the fake saw no request"
    for where, leaf in leaves:
        assert leaf is None or isinstance(leaf, (str, int, float, bool)), f"{where}: {type(leaf)}"
        assert "mic.wav" not in str(leaf) and "computer.wav" not in str(leaf), where
        assert AUDIO_MARK.decode() not in str(leaf), where
    assert set(call) <= {"model", "max_tokens", "system", "messages", "timeout", "temperature"}
    assert KEY not in repr(call)  # the key rides on the client, never in the request body


def test_a_failed_summary_leaves_no_key_in_the_real_log_file(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_claude: FakeAnthropic,
    restore_logging: None,
) -> None:
    logging.config.dictConfig(logsetup.log_config())  # the file handler Tala runs with
    m = make_meeting(tmp_path)
    fake_claude.messages.error = anthropic.AuthenticationError(
        "bad " + KEY, response=httpx2.Response(401, request=REQ), body=None
    )
    post(api, hub, m.id)
    assert get(m.id).status == "summary_failed"
    fake_claude.messages.error = None
    post(api, hub, m.id)  # a second request, so there are request lines to read
    for h in logging.getLogger().handlers:
        h.flush()
    log = logsetup.log_file().read_text(encoding="utf-8")
    assert "/summary" in log, "the log file is empty, so this test proves nothing"
    assert KEY not in log and "x-api-key" not in log.lower() and "Traceback" not in log


def test_the_summary_flow_and_schema_never_use_the_banned_word(
    tmp_path: Path, api: TestClient, hub: RecordingHub, fake_claude: FakeAnthropic
) -> None:
    """The header written to summary.md, the prompt and the messages, and the dumped schema."""
    from tala import summary

    m = make_meeting(tmp_path)
    post(api, hub, m.id)
    written = (tmp_path / "meeting" / "summary.md").read_text(encoding="utf-8")
    (call,) = fake_claude.messages.calls
    word = "min" + "utes"  # built in parts: test_guards scans this file for the plain word
    schema = (BACKEND.parent / "docs" / "openapi.json").read_text(encoding="utf-8")
    for text in (
        written,
        call["system"],
        summary.DISCLAIMER,
        summary.API_KEY_MISSING_MESSAGE,
        schema,
    ):
        assert word not in text.lower()
