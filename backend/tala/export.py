"""Export (B16): the summary as Markdown, Word or plain text. Everything is local.

The summary body is the fixed-section Markdown Claude wrote (`summary.py`): `## ` headings,
`- ` bullets and one pipe table (Action | Owner | Due). The parser below handles only that
subset, plus `###` headings, numbered items and the inline marks `**bold**`, `*italic*`,
`code` and `[text](url)`. Anything else is kept as a plain paragraph.
"""

import datetime as dt
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import quote

import docx
from docx.document import Document as DocxDocument
from docx.oxml import OxmlElement
from docx.shared import Inches
from docx.text.paragraph import Paragraph

from tala import storage, summary, transcription

MEDIA_TYPES = {
    "md": "text/markdown; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
TRANSCRIPT_HEADING = "Transcript"
_XML_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _xml_safe(s: str) -> str:
    """Characters Word's XML (and so python-docx) can't hold, removed."""
    return _XML_ILLEGAL.sub("", s)


_BULLET_STYLES = ("List Bullet", "List Bullet 2", "List Bullet 3")
_TABLE_RULE = re.compile(r"[\s|:-]*")
_BULLET = re.compile(r"[-*+]\s+(.*)")
_NUMBERED = re.compile(r"(\d+)[.)]\s+(.*)")
_HEADING = re.compile(r"(#{1,6})\s+(.*?)(?:\s+#+)?\s*")
_INLINE = re.compile(
    r"\*\*(?P<b>.+?)\*\*|`(?P<c>[^`]+)`|\[(?P<lt>[^\]]+)\]\((?P<lu>[^)\s]+)\)"
    r"|(?<![\w*])\*(?P<i>[^*\s][^*]*?)\*(?![\w*])"
)


@dataclass(frozen=True)
class Block:
    kind: str  # "heading" | "bullet" | "number" | "para" | "table"
    text: str = ""
    level: int = 1  # heading 1-3; bullet and number: nesting 0-2
    num: str = ""  # number: the list number as written
    rows: tuple[tuple[str, ...], ...] = ()  # table: header row first, rule row dropped


def _cells(line: str) -> tuple[str, ...]:
    return tuple(c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line[1:-1]))


def parse(body: str) -> list[Block]:
    blocks: list[Block] = []
    table: list[tuple[str, ...]] = []

    def flush() -> None:
        if table:
            blocks.append(Block("table", rows=tuple(table)))
            table.clear()

    for raw in body.splitlines():
        line = raw.strip()
        if len(line) > 1 and line.startswith("|") and line.endswith("|"):
            if not _TABLE_RULE.fullmatch(line):
                table.append(_cells(line))
            continue
        flush()
        if not line:
            continue
        indent = min((len(raw) - len(raw.lstrip(" "))) // 2, 2)
        if m := _HEADING.fullmatch(line):
            blocks.append(Block("heading", m[2], min(len(m[1]), 3)))
        elif m := _BULLET.fullmatch(line):
            blocks.append(Block("bullet", m[1], indent))
        elif m := _NUMBERED.fullmatch(line):
            blocks.append(Block("number", m[2], indent, m[1]))
        else:
            blocks.append(Block("para", line))
    flush()
    return blocks


def plain(text: str) -> str:
    """Inline Markdown marks removed; a link keeps its address in brackets."""

    def sub(m: re.Match[str]) -> str:
        if m["lt"]:
            return f"{m['lt']} ({m['lu']})"
        return m["b"] or m["c"] or m["i"]

    return _INLINE.sub(sub, text).replace("**", "")  # a stray unclosed ** is just noise


# ---------- plain text ----------


def _table_lines(rows: Sequence[tuple[str, ...]]) -> list[str]:
    head, *data = rows
    if not data:
        return ["- " + ", ".join(plain(h) for h in head)]
    lines = []
    for row in data:
        rest = "; ".join(
            f"{head[i] if i < len(head) else f'Column {i + 1}'}: {c}"
            for i, c in enumerate(row)
            if i
        )
        first = plain(row[0]) if row else ""
        lines.append(f"- {first} ({plain(rest)})" if rest else f"- {first}")
    return lines


def summary_text(body: str) -> str:
    """The summary body without Markdown: no `#`, `|` or `**`. Table rows become
    "- Action (Owner: ...; Due: ...)" lines."""
    out: list[str] = []
    for b in parse(body):
        if b.kind == "heading":
            out += ["", plain(b.text), ""]
        elif b.kind == "table":
            out += _table_lines(b.rows)
        elif b.kind in ("bullet", "number"):
            out.append("  " * b.level + (f"{b.num}. " if b.num else "- ") + plain(b.text))
        else:
            out.append(plain(b.text))
    return "\n".join(out).strip("\n")


def _title(meeting: storage.Meeting) -> str:
    return " ".join(meeting.title.split()) or "Meeting"


def _info_lines(meeting: storage.Meeting) -> list[str]:
    info = []
    if date := local_date(meeting.started_at):
        info.append(f"Date: {date}")
    if meeting.duration_s:
        info.append(f"Length: {summary.fmt_duration(meeting.duration_s)}")
    if attendees := " ".join(meeting.attendees.split()):
        info.append(f"Attendees: {attendees}")
    return info


def build_txt(meeting: storage.Meeting, segments: Sequence[storage.StoredSegment]) -> str:
    """Summary (when there is one) then the transcript; the transcript alone otherwise."""
    text = "\n".join([_title(meeting), *_info_lines(meeting)]) + "\n"
    if meeting.summary_markdown:
        text += f"\n{summary.DISCLAIMER}\n\n{summary_text(meeting.summary_markdown)}\n"
    text += f"\n{TRANSCRIPT_HEADING}\n\n{transcription.format_transcript(segments)}"
    return _xml_safe(text)


# ---------- Word ----------


def _runs(paragraph: Paragraph, text: str) -> None:
    pos = 0
    for m in _INLINE.finditer(text):
        paragraph.add_run(text[pos : m.start()])
        if m["lt"]:
            paragraph.add_run(f"{m['lt']} ({m['lu']})")
        elif m["b"]:
            paragraph.add_run(m["b"]).bold = True
        elif m["c"]:
            paragraph.add_run(m["c"]).font.name = "Consolas"
        else:
            paragraph.add_run(m["i"]).italic = True
        pos = m.end()
    paragraph.add_run(text[pos:])


def build_docx(meeting: storage.Meeting) -> bytes:
    """Word file from the summary body: title, details, headings, bullets, the action table."""
    doc = docx.Document()
    doc.add_heading(_xml_safe(_title(meeting)), 0)
    for line in _info_lines(meeting):
        doc.add_paragraph(_xml_safe(line))
    doc.add_paragraph().add_run(summary.DISCLAIMER).italic = True
    for b in parse(_xml_safe(meeting.summary_markdown or "")):
        if b.kind == "heading":
            doc.add_heading(plain(b.text), b.level)
        elif b.kind == "bullet":
            _runs(doc.add_paragraph(style=_BULLET_STYLES[b.level]), b.text)
        elif b.kind == "number":
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.25 * (b.level + 1))
            _runs(p, f"{b.num}. {b.text}")
        elif b.kind == "table":
            _docx_table(doc, b.rows)
        else:
            _runs(doc.add_paragraph(), b.text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _docx_table(doc: DocxDocument, rows: Sequence[tuple[str, ...]]) -> None:
    width = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=width, style="Table Grid")
    # Each _Row.cells call rebuilds the whole grid (quadratic), so walk the XML rows once.
    for r, (tr, row) in enumerate(zip(table._tbl.tr_lst, rows, strict=True)):
        for c, tc in enumerate(tr.tc_lst):
            p = Paragraph(tc.p_lst[0], table)
            _runs(p, row[c] if c < len(row) else "")
            if r == 0:
                for run in p.runs:
                    run.bold = True
        if r == 0:
            tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))


# ---------- Markdown and names ----------


def local_date(started_at: str) -> str:
    try:
        t = dt.datetime.fromisoformat(started_at.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    return t.strftime("%Y-%m-%d %H:%M")


def build_md(meeting: storage.Meeting, on_disk: str | None) -> str:
    """summary.md as it is; rebuilt from the stored body when the file is missing."""
    if on_disk is not None:
        return on_disk
    header = summary.summary_header(
        meeting.title, local_date(meeting.started_at), meeting.duration_s or 0, meeting.attendees
    )
    return header + "\n" + (meeting.summary_markdown or "")


def download_name(meeting: storage.Meeting, ext: str) -> str:
    """ "2026-11-24 1000 Weekly product sync.md": the folder's stamp, a Windows-safe title."""
    stamp = local_date(meeting.started_at).replace(":", "")
    return f"{stamp + ' ' if stamp else ''}{storage.safe_name(meeting.title)}.{ext}"


def content_disposition(filename: str) -> str:
    """ASCII `filename` for old clients plus the RFC 5987 `filename*` with the real name."""
    ascii_name = filename.encode("ascii", "replace").decode().replace("?", "_")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"
