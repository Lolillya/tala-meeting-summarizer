# ruff: noqa: F401, F811
"""B16: export md/docx/txt downloads and Save to the meeting folder. Fixtures come from
`test_api_meetings`."""

import dataclasses
import io
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import docx
import pytest
from docx.document import Document as DocxDocument
from fastapi.testclient import TestClient

from tala import export, fsutil, storage
from tests.test_api_meetings import (
    M,
    _env,
    api,
    error_code,
    hold_job,
    hub,
    root,
    runner,
    seed,
)

BODY = (
    "## Overview\nThe team agreed to ship **offline recording** in 2.4.\n\n"
    "## Key decisions\n- Ship 2.4 on *Friday*\n- Keep `base` as the fallback\n\n"
    "## Action items\n| Action | Owner | Due |\n|---|---|---|\n"
    "| Draft the 2.4 release notes | Unassigned | Not stated |\n"
    "| Fix the **import** bug | Ana | 2026-12-01 |\n\n"
    "## Open questions and risks\n- Who owns legal review?\n\n"
    "## Discussion notes\n[00:14:02] The group talked about [the spec](https://x.test/s).\n"
)
SEGS = [
    storage.StoredSegment(1, 2, "me", "Hello there"),
    storage.StoredSegment(3, 4, "others", "Hi, let's start"),
]


def summarized(root: Path, title: str = "Weekly sync") -> storage.Meeting:
    m = seed(root, title)
    header = "# Weekly sync\n\n_Summary drafted by Claude._\n"
    fsutil.write_text_atomic(Path(m.folder_path) / "summary.md", header + "\n" + BODY)
    storage.replace_segments(m.id, SEGS)
    out = storage.update_meeting(m.id, summary_markdown=BODY, summary_model="claude-sonnet-5-5")
    assert out
    return out


def exp(api: TestClient, mid: str, fmt: str) -> Any:
    return api.get(f"{M}/{mid}/export", params={"format": fmt})


def docx_of(content: bytes) -> DocxDocument:
    return docx.Document(io.BytesIO(content))


# ---------- downloads ----------


def test_md_is_summary_md_as_is_with_safe_name(api: TestClient, root: Path) -> None:
    m = summarized(root, 'Plan: "Q4"? a/b*c')
    r = exp(api, m.id, "md")
    assert r.status_code == 200
    assert r.content == (Path(m.folder_path) / "summary.md").read_bytes()
    assert r.headers["content-type"].startswith("text/markdown")
    cd = r.headers["content-disposition"]
    name = cd.split('filename="')[1].split('"')[0]
    assert name.endswith(".md") and name.startswith("20")
    assert not set('<>:"/\\|?*') & set(name)


def test_md_rebuilt_when_file_missing(api: TestClient, root: Path) -> None:
    m = summarized(root)
    (Path(m.folder_path) / "summary.md").unlink()
    r = exp(api, m.id, "md")
    assert r.text.startswith("# Weekly sync") and "## Overview" in r.text


def test_non_ascii_name_uses_rfc5987(api: TestClient, root: Path) -> None:
    m = summarized(root, "Café Müller 会議")
    cd = exp(api, m.id, "txt").headers["content-disposition"]
    assert 'filename="' in cd and "filename*=UTF-8''" in cd
    cd.encode("ascii")
    star = cd.split("filename*=UTF-8''")[1]
    assert unquote(star).endswith("Café Müller 会議.txt")
    assert "é" not in cd.split("filename*")[0]


def test_docx_has_overview_heading_and_action_table(api: TestClient, root: Path) -> None:
    m = summarized(root)
    r = exp(api, m.id, "docx")
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert r.headers["content-disposition"].split('filename="')[1].split('"')[0].endswith(".docx")
    d = docx_of(r.content)
    heads = [p.text for p in d.paragraphs if style_name(p).startswith("Heading")]
    assert style_name(d.paragraphs[0]) == "Title" and d.paragraphs[0].text == "Weekly sync"
    assert heads[0] == "Overview"
    assert "Action items" in heads and "Discussion notes" in heads
    (t,) = d.tables
    rows = [[c.text for c in row.cells] for row in t.rows]
    assert rows == [
        ["Action", "Owner", "Due"],
        ["Draft the 2.4 release notes", "Unassigned", "Not stated"],
        ["Fix the import bug", "Ana", "2026-12-01"],
    ]
    bullets = [p.text for p in d.paragraphs if style_name(p) == "List Bullet"]
    assert "Ship 2.4 on Friday" in bullets
    bold = [r.text for p in d.paragraphs for r in p.runs if r.bold]
    assert "offline recording" in bold
    text = "\n".join(p.text for p in d.paragraphs)
    assert "**" not in text and "[the spec](" not in text and "the spec (https://x.test/s)" in text


def test_txt_has_no_markdown_then_transcript(api: TestClient, root: Path) -> None:
    m = summarized(root)
    text = exp(api, m.id, "txt").text
    assert not any(c in text for c in ("#", "|", "**"))
    assert text.index("Overview") < text.index("Transcript")
    assert "- Draft the 2.4 release notes (Owner: Unassigned; Due: Not stated)" in text
    assert "- Fix the import bug (Owner: Ana; Due: 2026-12-01)" in text
    assert "- Ship 2.4 on Friday" in text
    assert text.rstrip().endswith("[00:00:03] Others: Hi, let's start")
    assert "[00:00:01] Me: Hello there" in text


def test_txt_without_summary_is_transcript_only(api: TestClient, root: Path) -> None:
    m = seed(root, status="transcript_ready")
    storage.replace_segments(m.id, SEGS)
    text = exp(api, m.id, "txt").text
    assert "Transcript" in text and "Hello there" in text and "Overview" not in text


def test_without_summary_md_and_docx_are_invalid_state(api: TestClient, root: Path) -> None:
    m = seed(root, status="transcript_ready")
    storage.replace_segments(m.id, SEGS)
    for fmt in ("md", "docx"):
        r = exp(api, m.id, fmt)
        assert (r.status_code, error_code(r)) == (409, "INVALID_STATE")
        assert r.json()["error"]["details"] == {"status": "transcript_ready"}


def test_txt_with_nothing_is_invalid_state(api: TestClient, root: Path) -> None:
    m = seed(root, status="transcribing")
    assert error_code(exp(api, m.id, "txt")) == "INVALID_STATE"


def test_unknown_meeting_and_bad_format(api: TestClient, root: Path) -> None:
    assert error_code(exp(api, "nope", "md")) == "NOT_FOUND"
    m = summarized(root)
    r = exp(api, m.id, "pdf")
    assert (r.status_code, error_code(r)) == (422, "VALIDATION_ERROR")
    assert api.get(f"{M}/{m.id}/export").status_code == 422


def test_export_needs_token(api: TestClient, root: Path) -> None:
    m = summarized(root)
    anon = TestClient(api.app, "http://127.0.0.1")
    assert anon.get(f"{M}/{m.id}/export", params={"format": "md"}).status_code == 401


# ---------- save to folder ----------


def test_save_writes_both_files_and_publishes(api: TestClient, root: Path, hub) -> None:
    m = summarized(root)
    folder = Path(m.folder_path)
    (folder / "summary.txt").write_text("old")
    r = api.post(f"{M}/{m.id}/export/save")
    assert r.status_code == 200
    body = r.json()
    assert body["folder_path"] == str(folder)
    assert [f["name"] for f in body["files"]] == ["summary.docx", "summary.txt"]
    for f in body["files"]:
        assert f["size_bytes"] == (folder / f["name"]).stat().st_size > 0
    docx.Document(str(folder / "summary.docx"))
    assert "Overview" in (folder / "summary.txt").read_text(encoding="utf-8")
    assert not list(folder.glob("*.tmp"))
    assert any(
        e.name == "meeting.updated" and e.data == {"meeting_id": m.id, "status": "done"}
        for e in hub.events
    )
    files = api.get(f"{M}/{m.id}").json()["files"]
    assert {"summary.docx", "summary.txt"} <= {f["name"] for f in files}


def test_save_without_summary_is_invalid_state(api: TestClient, root: Path) -> None:
    m = seed(root, status="transcript_ready")
    r = api.post(f"{M}/{m.id}/export/save")
    assert (r.status_code, error_code(r)) == (409, "INVALID_STATE")
    assert not (Path(m.folder_path) / "summary.txt").exists()


def test_save_refused_while_busy(api: TestClient, root: Path, runner) -> None:
    m = summarized(root)
    gen = hold_job(runner, m.id)
    next(gen)
    r = api.post(f"{M}/{m.id}/export/save")
    assert (r.status_code, error_code(r)) == (409, "MEETING_BUSY")
    assert not (Path(m.folder_path) / "summary.docx").exists()
    with pytest.raises(StopIteration):
        next(gen)


def test_save_unknown_meeting(api: TestClient) -> None:
    assert error_code(api.post(f"{M}/nope/export/save")) == "NOT_FOUND"


def test_save_locked_file_is_file_in_use_and_keeps_old(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = summarized(root)
    folder = Path(m.folder_path)
    (folder / "summary.docx").write_bytes(b"old")

    def locked(src: object, dst: object) -> None:
        raise PermissionError(13, "in use")

    monkeypatch.setattr(os, "replace", locked)
    r = api.post(f"{M}/{m.id}/export/save")
    assert (r.status_code, error_code(r)) == (409, "FILE_IN_USE")
    assert (folder / "summary.docx").read_bytes() == b"old"
    assert not list(folder.glob("*.tmp"))


def test_save_disk_full(api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    m = summarized(root)
    folder = Path(m.folder_path)
    (folder / "summary.docx").write_bytes(b"old docx")
    (folder / "summary.txt").write_bytes(b"old txt")
    real = Path.write_text

    def full(self: Path, *a: Any, **kw: Any) -> int:  # the second file's temp write
        if self.name == "summary.txt.tmp":
            raise OSError(28, "No space left on device")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "write_text", full)
    r = api.post(f"{M}/{m.id}/export/save")
    assert (r.status_code, error_code(r)) == (507, "DISK_FULL")
    assert isinstance(r.json()["error"]["details"]["free_bytes"], int)
    assert (folder / "summary.docx").read_bytes() == b"old docx"
    assert (folder / "summary.txt").read_bytes() == b"old txt"
    assert not list(folder.glob("*.tmp"))


def test_save_txt_replace_fails_restores_old_docx(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = summarized(root)
    folder = Path(m.folder_path)
    (folder / "summary.docx").write_bytes(b"old docx")
    real = os.replace

    def locked_txt(src: Any, dst: Any) -> None:
        if str(dst).endswith("summary.txt"):
            raise PermissionError(13, "in use")
        real(src, dst)

    monkeypatch.setattr(os, "replace", locked_txt)
    r = api.post(f"{M}/{m.id}/export/save")
    assert (r.status_code, error_code(r)) == (409, "FILE_IN_USE")
    assert (folder / "summary.docx").read_bytes() == b"old docx"
    assert not list(folder.glob("*.tmp"))
    # no docx before: the new one is removed again
    (folder / "summary.docx").unlink()
    assert api.post(f"{M}/{m.id}/export/save").status_code == 409
    assert not (folder / "summary.docx").exists()


def test_save_restore_failure_is_internal_error(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = summarized(root)
    folder = Path(m.folder_path)
    (folder / "summary.docx").write_bytes(b"old docx")
    real = os.replace

    def fail(src: Any, dst: Any) -> None:
        if str(dst).endswith("summary.txt"):
            raise PermissionError(13, "in use")
        if str(dst).endswith("summary.docx") and Path(src).read_bytes() == b"old docx":
            raise OSError(5, "io")
        real(src, dst)

    monkeypatch.setattr(os, "replace", fail)
    r = api.post(f"{M}/{m.id}/export/save")
    assert (r.status_code, error_code(r)) == (500, "INTERNAL_ERROR")
    assert "Your summary is safe" in r.json()["error"]["message"]
    assert not list(folder.glob("*.tmp"))


def test_docx_table_of_300_rows_builds_fast(root: Path) -> None:
    rows = "\n".join(f"| task {i} | Ana | Friday |" for i in range(300))
    body = f"## Action items\n| Action | Owner | Due |\n|---|---|---|\n{rows}\n"
    m = dataclasses.replace(summarized(root), summary_markdown=body)
    t0 = time.perf_counter()
    d = docx_of(export.build_docx(m))
    assert time.perf_counter() - t0 < 1.5
    assert len(d.tables[0].rows) == 301 and d.tables[0].rows[300].cells[0].text == "task 299"


def test_save_refuses_folder_outside_output_root(
    api: TestClient, root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    m = storage.create_meeting(
        title="X",
        folder=outside,
        started_at="2026-11-24T10:00:00Z",
        consent_confirmed_at="2026-11-24T10:00:00Z",
        status="done",
    )
    storage.update_meeting(m.id, summary_markdown=BODY)
    r = api.post(f"{M}/{m.id}/export/save")
    assert r.status_code == 409
    assert not list(outside.iterdir())


# ---------- units ----------


def test_parse_and_plain_edge_cases() -> None:
    blocks = export.parse("# T\ntext\n1. one\n* two\n|a|b|\n|:-|-:|\n|1|2|\n")
    assert [b.kind for b in blocks] == ["heading", "para", "number", "bullet", "table"]
    assert blocks[-1].rows == (("a", "b"), ("1", "2"))
    assert export.plain("snake_case and 2*3*4") == "snake_case and 2*3*4"
    out = export.summary_text("## A\n| x | y |\n|-|-|\n| 1 | 2 |")
    assert out == "A\n\n- 1 (y: 2)"


def style_name(p: Any) -> str:
    return p.style.name if p.style else ""
