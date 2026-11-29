# ruff: noqa: F401, F811
"""B16 QA probes: header safety, Markdown edge cases, docx/txt structure, save races and locks.
Fixtures come from `test_api_meetings`; helpers from `test_export`."""

import ctypes
import re
import sqlite3
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from tala import export, storage
from tests.helpers import run_threads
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
from tests.test_events_jobs import TOKEN
from tests.test_export import BODY, SEGS, docx_of, exp, style_name, summarized

DISPOSITION = re.compile(
    r"attachment; filename=\"([^\"]*)\"; filename\*=UTF-8''([A-Za-z0-9%._~-]*)"
)


def with_body(root: Path, body: str, title: str = "Weekly sync") -> storage.Meeting:
    m = seed(root, title)
    storage.replace_segments(m.id, SEGS)
    out = storage.update_meeting(m.id, summary_markdown=body, summary_model="claude-sonnet-5-5")
    assert out
    return out


def disposition(r: object) -> tuple[str, str]:
    """(ASCII fallback name, decoded filename*) of a response, after checking the header shape."""
    cd = r.headers["content-disposition"]  # type: ignore[attr-defined]
    m = DISPOSITION.fullmatch(cd)
    assert m, cd
    return m[1], unquote(m[2])


def summary_part(txt: str) -> str:
    return txt.split("\nTranscript\n")[0]


def words(text: str) -> set[str]:
    return set(re.findall(r"[A-Za-z0-9]+", text))


# ---------- Content-Disposition ----------

TITLES = [
    "x\r\nSet-Cookie: a=b",
    "x\nContent-Length: 0\n\nHTTP/1.1 200 OK",
    'say "hi"; filename="evil.exe"',
    "semi;colon, comma",
    "back\\slash\\..\\..\\x",
    "Café Müller 会議 é",
    "emoji \U0001f600\U0001f680 title",
    "A" * 200,
    "CON",
    "con.txt",
    "NUL ",
    "trailing dots...",
    "...",
    "%00 %0d%0a %s",
    "tab\there",
]


@pytest.mark.parametrize("title", TITLES)
def test_disposition_never_breaks_header(api: TestClient, root: Path, title: str) -> None:
    m = summarized(root, title)
    for fmt in ("md", "docx", "txt"):
        r = exp(api, m.id, fmt)
        assert r.status_code == 200
        assert [k for k, _ in r.headers.multi_items()].count("content-disposition") == 1
        for k, v in r.headers.multi_items():
            assert not re.search(r"[\x00-\x1f\x7f]", v), (k, v)
        ascii_name, real = disposition(r)
        assert ascii_name.isascii() and ascii_name.endswith("." + fmt)
        assert ascii_name.rsplit(".", 1)[0].strip()
        for n in (ascii_name, real):
            assert not set('<>:"/\\|?*') & set(n)
            assert len(n) <= 120
            stem = n.rsplit(".", 1)[0]
            assert stem == stem.rstrip(" .")
            assert stem.split(" ", 2)[-1].split(".")[0].upper() not in {"CON", "NUL"}


@pytest.mark.xfail(
    strict=True, reason="title with DEL (0x7f) puts a raw control byte in the ASCII filename"
)
def test_disposition_delete_char_not_in_header(api: TestClient, root: Path) -> None:
    m = summarized(root, "a\x7fb")
    cd = exp(api, m.id, "md").headers["content-disposition"]
    assert "\x7f" not in cd


@pytest.mark.xfail(
    strict=True, reason="title with U+202E reaches the file name (extension spoofing)"
)
def test_disposition_has_no_bidi_controls(api: TestClient, root: Path) -> None:
    m = summarized(root, "invoice‮gpj.exe")
    _, real = disposition(exp(api, m.id, "md"))
    assert not re.search("[‎‏‪-‮⁦-⁩]", real)


# ---------- big meeting ----------


def test_two_hour_meeting_exports_in_reasonable_time(api: TestClient, root: Path) -> None:
    m = seed(root, "Long one")
    lorem = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
    segs = [
        storage.StoredSegment(i * 2.8, i * 2.8 + 2.7, "me" if i % 2 else "others", lorem)
        for i in range(2100)  # 25,200 words, 2 h
    ]
    storage.replace_segments(m.id, segs)
    body = (
        "## Overview\n"
        + lorem
        + "\n\n## Discussion notes\n"
        + "\n".join(f"- [{i // 60:02d}:{i % 60:02d}:00] **point {i}** {lorem}" for i in range(500))
    )
    storage.update_meeting(m.id, summary_markdown=body, duration_s=7200)
    t0 = time.perf_counter()
    sizes = {f: len(exp(api, m.id, f).content) for f in ("md", "docx", "txt")}
    assert api.post(f"{M}/{m.id}/export/save").status_code == 200
    assert time.perf_counter() - t0 < 15
    assert sizes["txt"] > 150_000 and sizes["docx"] < 2_000_000
    assert len(docx_of(exp(api, m.id, "docx").content).paragraphs) > 500


def test_pathological_inline_marks_are_fast() -> None:
    t0 = time.perf_counter()
    export.summary_text("- " + "[a " * 6000 + "\n- " + "*x " * 6000 + "\n- " + "**" * 6000)
    assert time.perf_counter() - t0 < 3


# ---------- Markdown parser edge cases ----------

SNIPPETS = {
    "nested": "## Notes\n- top level\n  - nested one\n    - nested two\n- back",
    "numbered": "## Steps\n1. first step\n2. second step\n   1. sub step",
    "table_pipes": "## Action items\n| Action | Owner | Due |\n|:---|:---:|---:|\n"
    "| Use a\\|b pipe | Ana | Friday |\n| Empty owner | | Soon |",
    "table_bold": "## Action items\n| Action | Owner | Due |\n|---|---|---|\n"
    "| **Ship** it | **Ana** | *Monday* |",
    "heading4": "## Part\n#### Deep heading\nBody under deep",
    "quote": "## Q\n> quoted words here\n> second quoted",
    "html": "## H\nSome <b>bold</b> and <script>alert(1)</script> text",
    "link_parens": "## L\nSee [wiki page](https://en.wikipedia.org/wiki/Foo_(bar)) now",
    "underscores": "## U\nMaria_Santos owns snake_case_name and __init__ today",
    "math": "## M\nThe total is 2*3*4 = 24 and 5 * 6",
    "unicode_bullets": "## B\n• first bullet\n• second bullet",
    "none_recorded": "## Overview\nShort.\n\n## Action items\nNone recorded.",
    "no_actions": "## Overview\nShort.\n\n## Open questions and risks\n- one question",
}


@pytest.mark.parametrize("key", SNIPPETS)
def test_snippet_docx_opens_and_txt_loses_nothing(api: TestClient, root: Path, key: str) -> None:
    body = SNIPPETS[key]
    m = with_body(root, body)
    d = docx_of(exp(api, m.id, "docx").content)
    in_docx = " ".join(
        [p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells]
    )
    skip = {"b", "script", "alert", "1"} | ({"2"} if key == "numbered" else set())
    assert words(body) - skip <= words(in_docx), key
    txt = summary_part(exp(api, m.id, "txt").text)
    assert words(body) - skip <= words(txt), key
    assert ("|" not in txt or key == "table_pipes") and "**" not in txt, (
        key
    )  # an escaped pipe is text
    assert not re.search(r"^#", txt, re.M), key


@pytest.mark.xfail(strict=True, reason="txt drops table cells beyond the header width")
def test_txt_keeps_words_in_extra_table_cells(api: TestClient, root: Path) -> None:
    m = with_body(root, "## A\n| Action | Owner |\n|---|---|\n| do it | Ana | surplusword |")
    assert "surplusword" in exp(api, m.id, "txt").text


@pytest.mark.xfail(strict=True, reason="txt drops a table that has a header but no rows")
def test_txt_keeps_header_only_table(api: TestClient, root: Path) -> None:
    m = with_body(root, "## Action items\n| Action | Owner | Due |\n|---|---|---|\n")
    assert "Owner" in summary_part(exp(api, m.id, "txt").text)


@pytest.mark.xfail(strict=True, reason="*** and --- rules are copied into the txt")
def test_txt_horizontal_rule_has_no_stars(api: TestClient, root: Path) -> None:
    m = with_body(root, "## A\nbefore\n\n***\n\nafter\n\n---\n\nend")
    t = summary_part(exp(api, m.id, "txt").text)
    assert "**" not in t and "---" not in t


@pytest.mark.xfail(strict=True, reason="``` fence lines are copied into the txt")
def test_txt_code_fence_markers_removed(api: TestClient, root: Path) -> None:
    m = with_body(root, "## A\n```\nrun this\n```\nafter")
    t = summary_part(exp(api, m.id, "txt").text)
    assert "```" not in t and "run this" in t


@pytest.mark.xfail(strict=True, reason="an unclosed ** stays in the txt")
def test_txt_unclosed_bold_has_no_stars(api: TestClient, root: Path) -> None:
    m = with_body(root, "## A\n**Owner: Ana did not close this")
    assert "**" not in summary_part(exp(api, m.id, "txt").text)


@pytest.mark.xfail(strict=True, reason="> block-quote markers stay in the txt")
def test_txt_quote_marker_removed(api: TestClient, root: Path) -> None:
    m = with_body(root, "## A\n> quoted words")
    assert ">" not in summary_part(exp(api, m.id, "txt").text)


@pytest.mark.xfail(strict=True, reason="txt turns numbered items into plain bullets")
def test_txt_numbered_list_keeps_order_numbers(api: TestClient, root: Path) -> None:
    m = with_body(root, "## A\n1. first\n2. second")
    t = summary_part(exp(api, m.id, "txt").text)
    assert "1." in t and "2." in t


@pytest.mark.xfail(strict=True, reason="nested bullets are flattened")
def test_txt_nested_bullets_keep_indent(api: TestClient, root: Path) -> None:
    m = with_body(root, "## A\n- top\n  - child")
    assert "  - child" in summary_part(exp(api, m.id, "txt").text)


@pytest.mark.xfail(strict=True, reason="_HEADING strips a trailing # that belongs to the text (C#)")
def test_heading_ending_in_hash_is_kept(api: TestClient, root: Path) -> None:
    m = with_body(root, "## Moving to C#\ntext")
    assert "C#" in summary_part(exp(api, m.id, "txt").text)


def test_txt_keeps_literal_marks_inside_words(api: TestClient, root: Path) -> None:
    m = with_body(root, "## A\nMaria_Santos and snake_case and 2*3*4 and <b>x</b>")
    t = summary_part(exp(api, m.id, "txt").text)
    assert "Maria_Santos" in t and "snake_case" in t and "2*3*4" in t and "<b>x</b>" in t


def test_link_with_parentheses_keeps_whole_address(api: TestClient, root: Path) -> None:
    m = with_body(root, SNIPPETS["link_parens"])
    assert "https://en.wikipedia.org/wiki/Foo_(bar))" in exp(api, m.id, "txt").text


def test_escaped_pipe_stays_inside_cell(api: TestClient, root: Path) -> None:
    m = with_body(root, SNIPPETS["table_pipes"])
    d = docx_of(exp(api, m.id, "docx").content)
    (t,) = d.tables
    assert [c.text for c in t.rows[1].cells] == ["Use a|b pipe", "Ana", "Friday"]
    assert [c.text for c in t.rows[2].cells] == ["Empty owner", "", "Soon"]


# ---------- docx structure and hostile text ----------


@pytest.mark.xfail(strict=True, reason="docx table header row has no w:tblHeader")
def test_docx_overview_heading_and_table_header_row_is_marked(api: TestClient, root: Path) -> None:
    m = summarized(root)
    d = docx_of(exp(api, m.id, "docx").content)
    assert any(style_name(p).startswith("Heading") and p.text == "Overview" for p in d.paragraphs)
    (t,) = d.tables
    assert t.rows[0]._tr.xpath("./w:trPr/w:tblHeader")


def test_docx_without_action_items_has_no_table(api: TestClient, root: Path) -> None:
    m = with_body(root, SNIPPETS["no_actions"])
    d = docx_of(exp(api, m.id, "docx").content)
    assert d.tables == []
    assert "Action items" not in [p.text for p in d.paragraphs]


def test_docx_none_recorded_is_a_paragraph(api: TestClient, root: Path) -> None:
    m = with_body(root, SNIPPETS["none_recorded"])
    d = docx_of(exp(api, m.id, "docx").content)
    assert d.tables == [] and "None recorded." in [p.text for p in d.paragraphs]


@pytest.mark.xfail(strict=True, reason="every List Number paragraph shares one numbering instance")
def test_docx_numbered_lists_restart_per_list(api: TestClient, root: Path) -> None:
    m = with_body(root, "## A\n1. a1\n2. a2\n\n## B\n1. b1\n2. b2")
    d = docx_of(exp(api, m.id, "docx").content)
    ids = {
        (
            p._p.pPr.numPr
            if p._p.pPr is not None and p._p.pPr.numPr is not None
            else p.style.element.pPr.numPr  # type: ignore[union-attr]
        ).numId.val
        for p in d.paragraphs
        if style_name(p) == "List Number"
    }
    assert len(ids) == 2


_XML_BAD = pytest.mark.xfail(
    strict=True, reason="a control character in the summary makes python-docx raise: 500"
)


@pytest.mark.parametrize(
    "bad",
    [
        "x\x0cy",
        "x\x0by",
        pytest.param("x\x01y", marks=_XML_BAD),
        pytest.param("x\x00y", marks=_XML_BAD),
        pytest.param("x\x08y", marks=_XML_BAD),
    ],
)
def test_docx_survives_xml_control_chars_in_summary(api: TestClient, root: Path, bad: str) -> None:
    m = with_body(root, f"## Overview\nline {bad} end")
    assert exp(api, m.id, "docx").status_code == 200
    assert api.post(f"{M}/{m.id}/export/save").status_code == 200


def test_docx_survives_xml_control_chars_in_title(api: TestClient, root: Path) -> None:
    m = summarized(root, "ok title")
    storage.update_meeting(m.id, title="bad\x0ctitle", attendees="Ana\x0b")
    assert exp(api, m.id, "docx").status_code == 200
    assert exp(api, m.id, "txt").status_code == 200
    assert exp(api, m.id, "md").status_code == 200


def test_txt_is_plain_utf8_without_bom_or_crlf(api: TestClient, root: Path) -> None:
    m = summarized(root, "Café 会議")
    raw = exp(api, m.id, "txt").content
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw
    raw.decode("utf-8")
    assert api.post(f"{M}/{m.id}/export/save").status_code == 200
    assert (Path(m.folder_path) / "summary.txt").read_bytes() == raw


def test_saved_docx_is_the_downloaded_docx_content(api: TestClient, root: Path) -> None:
    m = summarized(root)
    assert api.post(f"{M}/{m.id}/export/save").status_code == 200
    a = docx_of((Path(m.folder_path) / "summary.docx").read_bytes())
    b = docx_of(exp(api, m.id, "docx").content)
    assert [p.text for p in a.paragraphs] == [p.text for p in b.paragraphs]


# ---------- state and concurrency ----------


def test_export_while_summary_job_writes_serves_old_summary(
    api: TestClient, root: Path, runner
) -> None:
    m = summarized(root)
    gen = hold_job(runner, m.id)
    next(gen)
    storage.update_meeting(m.id, status="writing_summary")
    for fmt in ("md", "docx", "txt"):
        assert exp(api, m.id, fmt).status_code == 200
    with pytest.raises(StopIteration):
        next(gen)


def test_first_summary_in_progress_md_docx_invalid_state(
    api: TestClient, root: Path, runner
) -> None:
    m = seed(root, status="writing_summary")
    storage.replace_segments(m.id, SEGS)
    gen = hold_job(runner, m.id)
    next(gen)
    assert error_code(exp(api, m.id, "md")) == "INVALID_STATE"
    assert error_code(exp(api, m.id, "docx")) == "INVALID_STATE"
    t = exp(api, m.id, "txt")
    assert t.status_code == 200 and "Overview" not in t.text
    with pytest.raises(StopIteration):
        next(gen)


def test_save_twice_concurrently_leaves_two_good_files(api: TestClient, root: Path) -> None:
    m = summarized(root)
    codes: list[int] = []
    errs = run_threads([lambda: codes.append(api.post(f"{M}/{m.id}/export/save").status_code)] * 2)
    assert not errs and codes == [200, 200]
    folder = Path(m.folder_path)
    docx_of((folder / "summary.docx").read_bytes())
    assert not list(folder.glob("*.tmp"))


def test_save_then_delete_removes_ours_keeps_users(api: TestClient, root: Path) -> None:
    m = summarized(root)
    folder = Path(m.folder_path)
    (folder / "my notes.pdf").write_bytes(b"mine")
    assert api.post(f"{M}/{m.id}/export/save").status_code == 200
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert sorted(p.name for p in folder.iterdir()) == ["my notes.pdf"]
    assert exp(api, m.id, "md").status_code == 404


def test_save_then_delete_without_user_files_removes_folder(api: TestClient, root: Path) -> None:
    m = summarized(root)
    folder = Path(m.folder_path)
    assert api.post(f"{M}/{m.id}/export/save").status_code == 200
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert not folder.exists()


# ---------- locked files (Windows only) ----------


@contextmanager
def held_open(path: Path) -> Iterator[None]:
    """Hold `path` open with no sharing, as Word does."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    assert h not in (None, ctypes.c_void_p(-1).value)
    try:
        yield
    finally:
        k32.CloseHandle(h)


win_only = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows file locking")


@win_only
def test_save_with_docx_open_in_word_keeps_old(api: TestClient, root: Path) -> None:
    m = summarized(root)
    folder = Path(m.folder_path)
    (folder / "summary.docx").write_bytes(b"old docx")
    with held_open(folder / "summary.docx"):
        r = api.post(f"{M}/{m.id}/export/save")
    assert (r.status_code, error_code(r)) == (409, "FILE_IN_USE")
    assert (folder / "summary.docx").read_bytes() == b"old docx"
    assert not list(folder.glob("*.tmp"))
    assert api.post(f"{M}/{m.id}/export/save").status_code == 200


@win_only
@pytest.mark.xfail(
    strict=True,
    reason="docx is replaced before summary.txt fails, yet the error says Nothing changed",
)
def test_save_with_txt_open_changes_nothing(api: TestClient, root: Path) -> None:
    """The error says "Nothing changed", so the docx must not be replaced when the txt fails."""
    m = summarized(root)
    folder = Path(m.folder_path)
    (folder / "summary.docx").write_bytes(b"old docx")
    (folder / "summary.txt").write_bytes(b"old txt")
    with held_open(folder / "summary.txt"):
        r = api.post(f"{M}/{m.id}/export/save")
    assert (r.status_code, error_code(r)) == (409, "FILE_IN_USE")
    assert (folder / "summary.docx").read_bytes() == b"old docx"
    assert not list(folder.glob("*.tmp"))


# ---------- tampered folder_path ----------


def set_folder(meeting_id: str, value: str) -> None:
    conn = sqlite3.connect(storage.db_path())
    try:
        conn.execute("UPDATE meetings SET folder_path = ? WHERE id = ?", (value, meeting_id))
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize(
    "kind", ["outside", "dotdot", "empty", "file", "root_itself", "nonexistent"]
)
def test_save_with_tampered_folder_writes_nothing(
    api: TestClient, root: Path, tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = summarized(root)
    outside = tmp_path / "2026-11-24 1000 elsewhere"
    outside.mkdir()
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    value = {
        "outside": str(outside),
        "dotdot": str(Path(m.folder_path) / ".." / ".." / outside.name),
        "empty": "",
        "file": str(outside / "x.txt"),
        "root_itself": str(root),
        "nonexistent": str(root / "2026-11-24 1000 gone"),
    }[kind]
    if kind == "file":
        (outside / "x.txt").write_text("x")
    set_folder(m.id, value)
    before = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))
    r = api.post(f"{M}/{m.id}/export/save")
    assert r.status_code in (404, 409), r.text
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*")) == before


@pytest.mark.xfail(
    strict=True, reason="md export reads summary.md from the stored path without _verified"
)
def test_md_export_does_not_read_summary_md_from_tampered_folder(
    api: TestClient, root: Path, tmp_path: Path
) -> None:
    m = summarized(root)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "summary.md").write_text("SECRET FROM ELSEWHERE", encoding="utf-8")
    set_folder(m.id, str(outside))
    assert "SECRET" not in exp(api, m.id, "md").text


# ---------- transport ----------


def test_token_in_query_is_refused_on_download(api: TestClient, root: Path) -> None:
    m = summarized(root)
    anon = TestClient(api.app, "http://127.0.0.1")
    r = anon.get(f"{M}/{m.id}/export?format=md&token={TOKEN}")
    assert r.status_code == 401 and "Overview" not in r.text


def test_token_in_query_is_refused_on_save(api: TestClient, root: Path) -> None:
    m = summarized(root)
    anon = TestClient(api.app, "http://127.0.0.1")
    r = anon.post(f"{M}/{m.id}/export/save?token={TOKEN}")
    assert r.status_code == 401
    assert not (Path(m.folder_path) / "summary.docx").exists()


def test_export_responses_are_not_cached_and_ignore_range(api: TestClient, root: Path) -> None:
    m = summarized(root)
    r = api.get(f"{M}/{m.id}/export", params={"format": "txt"}, headers={"Range": "bytes=0-9"})
    assert r.status_code == 200 and len(r.content) > 10
    assert r.headers["cache-control"] == "no-store" and "content-range" not in r.headers


def test_head_on_export_is_answered_or_refused_cleanly(api: TestClient, root: Path) -> None:
    m = summarized(root)
    r = api.head(f"{M}/{m.id}/export", params={"format": "md"})
    assert r.status_code in (200, 405)


@pytest.mark.parametrize("fmt", ["MD", "Docx", "TXT", "pdf", "", "md,txt", "md "])
def test_format_is_exact_lowercase(api: TestClient, root: Path, fmt: str) -> None:
    m = summarized(root)
    r = exp(api, m.id, fmt)
    assert (r.status_code, error_code(r)) == (422, "VALIDATION_ERROR")
