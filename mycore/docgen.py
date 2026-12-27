"""mycore.docgen — local report and spreadsheet generation (P0 desk toolkit).

Capability-honest document generation with no new bundled dependencies:

  * Markdown/HTML -> HTML, and -> PDF. External renderers are used when the
    machine already has them (Chromium headless, wkhtmltopdf, WeasyPrint,
    LibreOffice). When none is present a small built-in PDF writer handles
    Latin-1 text; non-Latin content is refused with an honest error naming
    the missing renderer instead of emitting mojibake.
  * CSV via the standard library.
  * XLSX via a minimal OOXML writer (ZIP + XML, stdlib only), so structured
    tables work on every install.
  * Charts as SVG (bar / line / pie), optionally embedded in an HTML report.

Every generator writes real files, returns their measured size and SHA-256,
and never reports success for bytes it did not verify. Failures raise
`DocError` with a plain sentence the caller can show verbatim.

English-only source (repo i18n policy).
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

MAX_INPUT_CHARS = 400_000
MAX_TABLE_ROWS = 50_000
MAX_TABLE_COLS = 128
PDF_PAGE_W = 595
PDF_PAGE_H = 842
PDF_MARGIN = 54
PDF_LINE_H = 14
PDF_MAX_CHARS = 92

CHART_KINDS = ("bar", "line", "pie")
DOC_FORMATS = ("md", "html", "pdf", "csv", "xlsx", "svg", "chart")


class DocError(Exception):
    """A refusal or failure a caller shows verbatim."""


# ------------------------------------------------------------ capability --
def _which(name: str) -> str | None:
    return shutil.which(name)


def pdf_backends() -> list[str]:
    """Renderers present on this machine, in preference order."""
    found: list[str] = []
    for name in ("chromium", "chromium-browser", "google-chrome",
                 "google-chrome-stable", "chrome", "msedge"):
        hit = _which(name)
        if hit:
            found.append("chromium")
            break
    if _which("wkhtmltopdf"):
        found.append("wkhtmltopdf")
    try:
        import weasyprint  # noqa: F401
        found.append("weasyprint")
    except Exception:  # noqa: BLE001 — optional dependency probe
        pass
    if _which("libreoffice") or _which("soffice"):
        found.append("libreoffice")
    return found


def detect() -> dict:
    """What this install can generate right now, measured (never guessed)."""
    backends = pdf_backends()
    return {
        "formats": list(DOC_FORMATS),
        "pdf": {"backends": backends, "builtin": True,
                "builtin_scope": "latin-1 text"},
        "xlsx": {"builtin": True},
        "csv": {"builtin": True},
        "chart": {"builtin": True, "kinds": list(CHART_KINDS)},
    }


# --------------------------------------------------------------- helpers --
def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _out_path(out: Path) -> Path:
    out = Path(out)
    if out.exists() and out.is_dir():
        raise DocError(f"output path is a directory: {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def _result(path: Path, fmt: str, *, renderer: str, notes: str = "",
            extra: dict | None = None) -> dict:
    size = path.stat().st_size
    if size <= 0:
        raise DocError(f"generated file is empty: {path.name}")
    out = {"ok": True, "path": str(path), "format": fmt, "bytes": size,
           "sha256": _sha256_file(path), "renderer": renderer}
    if notes:
        out["notes"] = notes
    if extra:
        out.update(extra)
    return out


# --------------------------------------------------------- markdown -> html
_INLINE_BOLD = re.compile(r"\*\*(.+?)\*\*")
_INLINE_CODE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


def md_to_html(text: str) -> str:
    """Small, safe Markdown subset -> HTML fragment.

    Raw HTML in the input is escaped; only the Markdown we understand becomes
    markup, so a report built from untrusted text cannot inject script tags.
    """
    if not isinstance(text, str):
        raise DocError("content must be a string")
    if len(text) > MAX_INPUT_CHARS:
        raise DocError(f"content too large ({len(text)} > {MAX_INPUT_CHARS})")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    in_list = False
    in_code = False
    para: list[str] = []

    def inline(s: str) -> str:
        safe = html.escape(s, quote=True)
        safe = _INLINE_CODE.sub(lambda m: "<code>" + m.group(1) + "</code>", safe)
        safe = _INLINE_BOLD.sub(lambda m: "<strong>" + m.group(1) + "</strong>", safe)
        safe = _LINK.sub(lambda m: '<a href="' + m.group(2) + '">'
                         + m.group(1) + "</a>", safe)
        return safe

    def flush_para() -> None:
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
            para.clear()

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    for line in lines:
        if line.strip().startswith("```"):
            flush_para()
            close_list()
            if in_code:
                out.append("</pre>")
                in_code = False
            else:
                out.append("<pre>")
                in_code = True
            continue
        if in_code:
            out.append(html.escape(line))
            continue
        stripped = line.strip()
        if not stripped:
            flush_para()
            close_list()
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            flush_para()
            close_list()
            level = len(heading.group(1))
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
            continue
        if stripped.startswith(("- ", "* ")):
            flush_para()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append("<li>" + inline(stripped[2:]) + "</li>")
            continue
        if stripped.startswith(">"):
            flush_para()
            close_list()
            out.append("<blockquote>" + inline(stripped[1:].strip())
                       + "</blockquote>")
            continue
        para.append(stripped)
    flush_para()
    close_list()
    if in_code:
        out.append("</pre>")
    return "\n".join(out)


_BLOCK_HTML = re.compile(
    r"<(?:html|body|div|section|article|table|p|ul|ol|li|h[1-6]|br|hr|pre|"
    r"blockquote)\b", re.I)


def sanitize_html(text: str) -> str:
    """Strip active content from supplied HTML before embedding/rendering."""
    out = re.sub(r"(?is)<(script|style|iframe|object|embed|link|meta|form)\b"
                 r"[^>]*>.*?</\1\s*>", "", text)
    out = re.sub(r"(?is)<(script|style|iframe|object|embed|link|meta|form)\b"
                 r"[^>]*/?>", "", out)
    out = re.sub(r"(?i)\s+on[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", out)
    out = re.sub(r"(?i)(href|src)\s*=\s*([\"'])\s*javascript:[^\"']*\2",
                 r"\1=\2#\2", out)
    return out


def html_document(title: str, body_html: str, *, lang: str = "en") -> str:
    safe_title = html.escape(str(title or "Report"), quote=True)
    safe_lang = "zh" if str(lang).lower().startswith("zh") else "en"
    return (
        "<!doctype html>\n<html lang=\"" + safe_lang + "\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
        "<title>" + safe_title + "</title>\n"
        "<style>body{font:16px/1.55 system-ui,-apple-system,'Segoe UI',sans-serif;"
        "max-width:820px;margin:36px auto;padding:0 20px;color:#001633;"
        "background:#fcfcfa}h1,h2,h3{line-height:1.25}"
        "pre{background:#f2f4f7;padding:12px;overflow:auto;border-radius:6px}"
        "blockquote{border-left:3px solid #2892ff;margin:0;padding:2px 14px;"
        "color:#44546a}table{border-collapse:collapse;margin:12px 0}"
        "th,td{border:1px solid #a5b7ca;padding:6px 10px;text-align:left}"
        "svg{max-width:100%;height:auto}</style>\n</head>\n<body>\n"
        "<h1>" + safe_title + "</h1>\n" + body_html + "\n</body>\n</html>\n")


# ------------------------------------------------------------ built-in PDF
def _html_to_text(doc: str) -> str:
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", doc)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|pre|blockquote)>", "\n", text)
    text = re.sub(r"(?i)<li\b[^>]*>", "- ", text)
    text = re.sub(r"(?i)<h([1-6])\b[^>]*>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _pdf_escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace("(", "\\(")
            .replace(")", "\\)"))


def _wrap(line: str, width: int = PDF_MAX_CHARS) -> list[str]:
    if len(line) <= width:
        return [line]
    out: list[str] = []
    while len(line) > width:
        cut = line.rfind(" ", 0, width + 1)
        if cut < width // 2:
            cut = width
        out.append(line[:cut].rstrip())
        line = line[cut:].lstrip()
    if line:
        out.append(line)
    return out


def _builtin_pdf(text: str) -> bytes:
    """Minimal valid PDF 1.4 with Latin-1 (WinAnsi) text, multipage."""
    try:
        text.encode("cp1252")
    except UnicodeEncodeError as e:
        bad = text[e.start:e.start + 1]
        raise DocError(
            "PDF renderer missing for non-Latin text (character "
            f"{bad!r}): install chromium, wkhtmltopdf or WeasyPrint, or set "
            "AIDOG_PDF_RENDERER") from None
    lines: list[str] = []
    for raw in text.splitlines() or [""]:
        lines.extend(_wrap(raw) or [""])
    max_lines = (PDF_PAGE_H - 2 * PDF_MARGIN) // PDF_LINE_H
    pages = [lines[i:i + max_lines] for i in range(0, len(lines), max_lines)] \
        or [[""]]
    objs: list[bytes] = []
    # 1 catalog, 2 pages, 3 font
    page_ids: list[int] = []
    next_id = 4
    page_objs: list[tuple[int, int, int]] = []
    for page in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        page_objs.append((page_id, content_id, len(page_objs)))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>"
                .encode("ascii"))
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                b"/Encoding /WinAnsiEncoding >>")
    for page_id, content_id, idx in page_objs:
        page = pages[idx]
        parts = ["BT", "/F1 11 Tf",
                 f"{PDF_MARGIN} {PDF_PAGE_H - PDF_MARGIN} Td",
                 f"{PDF_LINE_H} TL"]
        for i, line in enumerate(page):
            if i:
                parts.append("T*")
            encoded = line.encode("cp1252")
            parts.append("(" + _pdf_escape(encoded.decode("latin-1")) + ") Tj")
        parts.append("ET")
        stream = "\n".join(parts).encode("latin-1")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
                    + stream + b"\nendstream")
        objs.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 "
                     f"{PDF_PAGE_W} {PDF_PAGE_H}] /Resources << /Font "
                     f"<< /F1 3 0 R >> >> /Contents {content_id} 0 R >>")
                    .encode("ascii"))
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for n, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode("ascii"))
        out.write(body)
        out.write(b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n".encode("ascii"))
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write((f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
               f"startxref\n{xref}\n%%EOF\n").encode("ascii"))
    return out.getvalue()


def _render_external_pdf(backend: str, html_text: str, out: Path) -> str:
    """Render with a local tool; returns a note or raises DocError."""
    if backend == "weasyprint":
        try:
            from weasyprint import HTML  # type: ignore
        except Exception as e:  # noqa: BLE001
            raise DocError("WeasyPrint is not importable") from e
        HTML(string=html_text).write_pdf(str(out))
        if not out.is_file() or out.stat().st_size == 0:
            raise DocError("WeasyPrint produced no PDF")
        return "weasyprint"
    if backend in ("chromium", "wkhtmltopdf"):
        with tempfile.TemporaryDirectory(prefix="aidog-pdf-") as td:
            src = Path(td) / "doc.html"
            src.write_text(html_text, encoding="utf-8")
            if backend == "chromium":
                binary = next((p for p in (
                    _which("chromium"), _which("chromium-browser"),
                    _which("google-chrome"), _which("google-chrome-stable"),
                    _which("chrome"), _which("msedge")) if p), None)
                if not binary:
                    raise DocError("no Chromium binary found")
                cmd = [binary, "--headless=new", "--no-sandbox",
                       "--disable-gpu", f"--print-to-pdf={out}",
                       src.as_uri()]
            else:
                cmd = [_which("wkhtmltopdf") or "wkhtmltopdf",
                       "--quiet", str(src), str(out)]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True,
                                      timeout=90)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise DocError(f"{backend} failed: {type(e).__name__}") from None
            if proc.returncode != 0 or not out.is_file() \
                    or out.stat().st_size == 0:
                tail = (proc.stderr or "").strip().splitlines()[-1:] or [""]
                raise DocError(f"{backend} failed (exit {proc.returncode})"
                               + (": " + tail[0][:160] if tail[0] else ""))
            return backend
    if backend == "libreoffice":
        binary = _which("libreoffice") or _which("soffice")
        if not binary:
            raise DocError("no LibreOffice binary found")
        with tempfile.TemporaryDirectory(prefix="aidog-pdf-") as td:
            src = Path(td) / "doc.html"
            src.write_text(html_text, encoding="utf-8")
            try:
                proc = subprocess.run(
                    [binary, "--headless", f"-env:UserInstallation=file://{td}/lo",
                     "--convert-to", "pdf", "--outdir", td, str(src)],
                    capture_output=True, text=True, timeout=120)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise DocError(f"libreoffice failed: {type(e).__name__}") from None
            produced = Path(td) / "doc.pdf"
            if proc.returncode != 0 or not produced.is_file() \
                    or produced.stat().st_size == 0:
                raise DocError(f"libreoffice produced no PDF (exit {proc.returncode})")
            shutil.copyfile(produced, out)
            return "libreoffice"
    raise DocError(f"unknown PDF renderer: {backend}")


def make_pdf(html_or_md: str, out: str | Path, *,
             title: str = "Report", is_html: bool = False,
             renderer: str | None = None) -> dict:
    """Render HTML/Markdown to a real PDF file and verify its header."""
    out = _out_path(Path(out))
    if not out.name.lower().endswith(".pdf"):
        raise DocError("PDF output path must end with .pdf")
    body = sanitize_html(html_or_md) if is_html else md_to_html(html_or_md)
    full = html_document(title, body) if is_html or "<" not in body \
        else html_document(title, body)
    backends = pdf_backends()
    want = str(renderer or os.environ.get("AIDOG_PDF_RENDERER")
               or "").strip().lower()
    if want:
        if want == "builtin":
            chosen = "builtin"
        elif want in backends:
            chosen = want
        else:
            raise DocError(f"requested PDF renderer '{want}' is not "
                           f"available here (have: {', '.join(backends) or 'builtin'})")
    else:
        chosen = backends[0] if backends else "builtin"
    note = ""
    if chosen == "builtin":
        text = _html_to_text(full)
        data = _builtin_pdf(text)
        out.write_bytes(data)
        note = "built-in plain-text PDF (Latin-1); CSS layout was not applied"
        used = "builtin"
    else:
        used = _render_external_pdf(chosen, full, out)
    head = out.read_bytes()[:5]
    if head != b"%PDF-":
        raise DocError("rendered file is not a PDF (missing %PDF- header)")
    return _result(out, "pdf", renderer=used, notes=note)


# -------------------------------------------------------------- CSV / XLSX
def _norm_rows(rows: object) -> list[list[object]]:
    if not isinstance(rows, (list, tuple)):
        raise DocError("rows must be a list of rows (each a list of cells)")
    if len(rows) > MAX_TABLE_ROWS:
        raise DocError(f"too many rows ({len(rows)} > {MAX_TABLE_ROWS})")
    out: list[list[object]] = []
    for n, row in enumerate(rows):
        if not isinstance(row, (list, tuple)):
            raise DocError(f"row {n + 1} is not a list")
        if len(row) > MAX_TABLE_COLS:
            raise DocError(f"row {n + 1} has too many columns")
        out.append(list(row))
    return out


def make_csv(rows: object, out: str | Path) -> dict:
    rows = _norm_rows(rows)
    out = _out_path(Path(out))
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for row in rows:
        writer.writerow(["" if c is None else c for c in row])
    out.write_text(buf.getvalue(), encoding="utf-8")
    return _result(out, "csv", renderer="builtin",
                   extra={"rows": len(rows)})


def _xml_escape(value: object) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    return html.escape(text, quote=True)


def _col_letter(idx: int) -> str:
    name = ""
    n = idx + 1
    while n:
        n, rem = divmod(n - 1, 26)
        name = chr(65 + rem) + name
    return name


def make_xlsx(sheets: object, out: str | Path) -> dict:
    """Minimal valid XLSX. `sheets` = [{"name": str, "rows": [[...]]}] or
    {"Sheet1": [[...]]}."""
    if isinstance(sheets, dict):
        sheets = [{"name": str(k), "rows": v} for k, v in sheets.items()]
    if not isinstance(sheets, (list, tuple)) or not sheets:
        raise DocError("sheets must be a non-empty list of {name, rows}")
    if len(sheets) > 32:
        raise DocError("at most 32 sheets")
    clean: list[dict] = []
    used_names: set[str] = set()
    for i, sheet in enumerate(sheets):
        if not isinstance(sheet, dict):
            raise DocError(f"sheet {i + 1} must be an object")
        name = re.sub(r"[\[\]:*?/\\]", "_", str(sheet.get("name") or ""))[:31]
        if not name:
            name = f"Sheet{i + 1}"
        base = name
        n = 2
        while name.lower() in used_names:
            suffix = f"_{n}"
            name = base[:31 - len(suffix)] + suffix
            n += 1
        used_names.add(name.lower())
        clean.append({"name": name, "rows": _norm_rows(sheet.get("rows") or [])})
    out = _out_path(Path(out))
    content_types = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
        "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
        "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
        "<Override PartName=\"/xl/workbook.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml\"/>"
        "<Override PartName=\"/xl/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml\"/>"
        + "".join(
            f"<Override PartName=\"/xl/worksheets/sheet{i + 1}.xml\" "
            "ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>"
            for i in range(len(clean)))
        + "</Types>")
    rels = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
        "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"xl/workbook.xml\"/>"
        "</Relationships>")
    wb_sheets = "".join(
        f'<sheet name="{_xml_escape(s["name"])}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
        for i, s in enumerate(clean))
    workbook = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<workbook xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" "
        "xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">"
        f"<sheets>{wb_sheets}</sheets></workbook>")
    wb_rels = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
        + "".join(
            f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
            for i in range(len(clean)))
        + f'<Relationship Id="rId{len(clean) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>")
    styles = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<styleSheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\">"
        "<fonts count=\"1\"><font><sz val=\"11\"/><name val=\"Calibri\"/></font></fonts>"
        "<fills count=\"1\"><fill><patternFill patternType=\"none\"/></fill></fills>"
        "<borders count=\"1\"><border/></borders>"
        "<cellStyleXfs count=\"1\"><xf/></cellStyleXfs>"
        "<cellXfs count=\"1\"><xf xfId=\"0\"/></cellXfs>"
        "</styleSheet>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/styles.xml", styles)
        for i, sheet in enumerate(clean):
            rows_xml: list[str] = []
            for r_idx, row in enumerate(sheet["rows"], start=1):
                cells: list[str] = []
                for c_idx, value in enumerate(row):
                    ref = f"{_col_letter(c_idx)}{r_idx}"
                    if isinstance(value, bool):
                        cells.append(f'<c r="{ref}" t="b"><v>{1 if value else 0}</v></c>')
                    elif isinstance(value, (int, float)):
                        cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                    else:
                        cells.append(
                            f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">'
                            f"{_xml_escape(value)}</t></is></c>")
                rows_xml.append(f'<row r="{r_idx}">' + "".join(cells) + "</row>")
            sheet_xml = (
                "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
                "<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\">"
                f"<sheetData>{''.join(rows_xml)}</sheetData></worksheet>")
            zf.writestr(f"xl/worksheets/sheet{i + 1}.xml", sheet_xml)
    data = buf.getvalue()
    out.write_bytes(data)
    row_count = sum(len(s["rows"]) for s in clean)
    return _result(out, "xlsx", renderer="builtin",
                   extra={"sheets": len(clean), "rows": row_count})


# ------------------------------------------------------------------ charts
def _num_list(values: object) -> list[float]:
    if not isinstance(values, (list, tuple)) or not values:
        raise DocError("values must be a non-empty list of numbers")
    if len(values) > 200:
        raise DocError("too many chart points (max 200)")
    out: list[float] = []
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise DocError("chart values must be numbers")
        out.append(float(v))
    return out


def make_chart(kind: str, labels: object, values: object, out: str | Path, *,
               title: str = "") -> dict:
    """Write a self-contained SVG chart (bar, line or pie)."""
    kind = str(kind or "bar").strip().lower()
    if kind not in CHART_KINDS:
        raise DocError("chart kind must be one of: " + ", ".join(CHART_KINDS))
    nums = _num_list(values)
    if not isinstance(labels, (list, tuple)) or len(labels) != len(nums):
        raise DocError("labels must be a list with the same length as values")
    labs = [str(x) for x in labels]
    out = _out_path(Path(out))
    w, h = 720, 380
    pad_l, pad_r, pad_t, pad_b = 60, 24, 44, 64
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b
    lo = min(0.0, min(nums))
    hi = max(0.0, max(nums))
    if hi == lo:
        hi = lo + 1.0
    palette = ["#2892ff", "#70e4fd", "#001633", "#e98667", "#5b8def",
               "#9b7bff", "#2bb673", "#f2b544"]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" '
             f'height="{h}" viewBox="0 0 {w} {h}" role="img">',
             f'<rect width="{w}" height="{h}" fill="#fcfcfa"/>']
    if title:
        parts.append(f'<text x="{pad_l}" y="26" font-family="sans-serif" '
                     f'font-size="16" fill="#001633">{html.escape(title)}</text>')

    def ypos(v: float) -> float:
        return pad_t + plot_h * (hi - v) / (hi - lo)

    if kind == "pie":
        total = sum(abs(x) for x in nums)
        if total <= 0:
            raise DocError("pie chart needs a positive total")
        cx, cy, r = w / 2, h / 2 + 8, min(w, h) / 2 - 54
        angle = -1.5707963267948966
        for i, v in enumerate(nums):
            frac = abs(v) / total
            end = angle + frac * 6.283185307179586
            x1, y1 = cx + r * __import__("math").cos(angle), cy + r * __import__("math").sin(angle)
            x2, y2 = cx + r * __import__("math").cos(end), cy + r * __import__("math").sin(end)
            large = 1 if frac > 0.5 else 0
            color = palette[i % len(palette)]
            parts.append(
                f'<path d="M {cx:.1f} {cy:.1f} L {x1:.1f} {y1:.1f} '
                f'A {r} {r} 0 {large} 1 {x2:.1f} {y2:.1f} Z" '
                f'fill="{color}" stroke="#fcfcfa" stroke-width="1"/>')
            mid = (angle + end) / 2
            lx = cx + (r + 16) * __import__("math").cos(mid)
            ly = cy + (r + 16) * __import__("math").sin(mid)
            parts.append(f'<text x="{lx:.1f}" y="{ly:.1f}" '
                         f'font-family="sans-serif" font-size="11" '
                         f'fill="#001633">{html.escape(labs[i])} '
                         f'{frac * 100:.1f}%</text>')
            angle = end
    else:
        parts.append(f'<line x1="{pad_l}" y1="{ypos(0):.1f}" x2="{w - pad_r}" '
                     f'y2="{ypos(0):.1f}" stroke="#a5b7ca"/>')
        parts.append(f'<line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" '
                     f'y2="{pad_t + plot_h}" stroke="#a5b7ca"/>')
        for tick in (lo, (lo + hi) / 2, hi):
            ty = ypos(tick)
            parts.append(f'<text x="{pad_l - 6}" y="{ty + 4:.1f}" '
                         f'text-anchor="end" font-family="sans-serif" '
                         f'font-size="10" fill="#44546a">{tick:g}</text>')
        step = plot_w / len(nums)
        if kind == "bar":
            bw = max(4.0, step * 0.62)
            for i, v in enumerate(nums):
                x = pad_l + step * i + (step - bw) / 2
                y = ypos(max(0.0, v)) if v >= 0 else ypos(0)
                bh = abs(ypos(v) - ypos(0))
                parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" '
                             f'height="{bh:.1f}" fill="{palette[i % len(palette)]}"/>')
                lx = pad_l + step * i + step / 2
                parts.append(f'<text x="{lx:.1f}" y="{h - pad_b + 16}" '
                             f'text-anchor="middle" font-family="sans-serif" '
                             f'font-size="10" fill="#44546a">{html.escape(labs[i])}</text>')
        else:
            pts = []
            for i, v in enumerate(nums):
                x = pad_l + step * i + step / 2
                pts.append(f"{x:.1f},{ypos(v):.1f}")
                parts.append(f'<text x="{x:.1f}" y="{h - pad_b + 16}" '
                             f'text-anchor="middle" font-family="sans-serif" '
                             f'font-size="10" fill="#44546a">{html.escape(labs[i])}</text>')
            parts.append(f'<polyline fill="none" stroke="#2892ff" '
                         f'stroke-width="2" points="{" ".join(pts)}"/>')
            for p in pts:
                x, y = p.split(",")
                parts.append(f'<circle cx="{x}" cy="{y}" r="3" fill="#2892ff"/>')
    parts.append("</svg>\n")
    out.write_text("\n".join(parts), encoding="utf-8")
    return _result(out, "svg", renderer="builtin",
                   extra={"kind": kind, "points": len(nums)})


# --------------------------------------------------------------- high level
def make_document(kind: str, out: str | Path, *, title: str = "Report",
                  content: str = "", rows: object = None,
                  sheets: object = None, labels: object = None,
                  values: object = None, chart_kind: str = "bar",
                  include_chart: bool = False, lang: str = "en",
                  renderer: str | None = None) -> dict:
    """One entry point for the desk tool and HTTP route."""
    kind = str(kind or "").strip().lower()
    if kind in ("md", "markdown"):
        out = _out_path(Path(out))
        text = str(content or "")
        if len(text) > MAX_INPUT_CHARS:
            raise DocError("content too large")
        out.write_text(text, encoding="utf-8")
        return _result(out, "md", renderer="builtin")
    if kind == "html":
        out = _out_path(Path(out))
        body = str(content or "")
        body = sanitize_html(body) if _BLOCK_HTML.search(body) else md_to_html(body)
        full = html_document(title, body, lang=lang)
        out.write_text(full, encoding="utf-8")
        return _result(out, "html", renderer="builtin")
    if kind == "pdf":
        raw = str(content or "")
        is_html = bool(_BLOCK_HTML.search(raw)) or raw.lstrip().lower().startswith(
            ("<!doctype", "<html"))
        if is_html:
            raw = sanitize_html(raw)
        return make_pdf(raw, out, title=title,
                        is_html=is_html, renderer=renderer)
    if kind == "csv":
        if rows is None:
            raise DocError("csv output needs rows")
        return make_csv(rows, out)
    if kind == "xlsx":
        if sheets is None:
            if rows is None:
                raise DocError("xlsx output needs sheets or rows")
            sheets = [{"name": title or "Sheet1", "rows": rows}]
        return make_xlsx(sheets, out)
    if kind in ("chart", "svg"):
        if values is None:
            raise DocError("chart output needs values")
        return make_chart(chart_kind, labels or [], values, out, title=title)
    raise DocError("kind must be one of: md, html, pdf, csv, xlsx, chart")


def make_report(out: str | Path, *, title: str = "Report",
                content: str = "", rows: object = None,
                chart: dict | None = None, lang: str = "en",
                renderer: str | None = None) -> dict:
    """Markdown report + optional table + optional chart -> HTML or PDF."""
    out = _out_path(Path(out))
    body = md_to_html(str(content or ""))
    if chart:
        tmp = out.with_name(out.stem + "-chart.svg")
        make_chart(str(chart.get("kind") or "bar"), chart.get("labels") or [],
                   chart.get("values") or [], tmp,
                   title=str(chart.get("title") or ""))
        body += ("\n<h2>Chart</h2>\n" + tmp.read_text(encoding="utf-8"))
    if rows:
        rows = _norm_rows(rows)
        body += "\n<table>\n"
        for i, row in enumerate(rows):
            tag = "th" if i == 0 else "td"
            body += "<tr>" + "".join(
                f"<{tag}>{html.escape('' if c is None else str(c))}</{tag}>"
                for c in row) + "</tr>\n"
        body += "</table>\n"
    html_text = html_document(title, body, lang=lang)
    if out.name.lower().endswith(".pdf"):
        return make_pdf(html_text, out, title=title, is_html=True,
                        renderer=renderer)
    out.write_text(html_text, encoding="utf-8")
    return _result(out, "html", renderer="builtin")
