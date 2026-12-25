"""Zero-dependency standard-library text & table extractor for `.docx`, `.xlsx`, `.md`, `.txt`, `.csv`."""

from __future__ import annotations

import csv
import io
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def extract_docx_to_markdown(path: Path) -> str:
    lines: list[str] = []
    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            return ""
        root = ET.fromstring(zf.read("word/document.xml"))
        body = root.find(f"{_W_NS}body")
        if body is None:
            return ""
        for child in body:
            if child.tag == f"{_W_NS}p":
                texts = [t.text for t in child.iter(f"{_W_NS}t") if t.text]
                para = "".join(texts).strip()
                if para:
                    lines.append(para)
            elif child.tag == f"{_W_NS}tbl":
                rows_md: list[list[str]] = []
                for tr in child.findall(f"{_W_NS}tr"):
                    cells: list[str] = []
                    for tc in tr.findall(f"{_W_NS}tc"):
                        c_txt = " ".join(
                            "".join(t.text for t in p.iter(f"{_W_NS}t") if t.text).strip()
                            for p in tc.findall(f"{_W_NS}p")
                        ).strip()
                        cells.append(c_txt.replace("|", "\\|"))
                    if cells:
                        rows_md.append(cells)
                if rows_md:
                    col_count = max(len(r) for r in rows_md)
                    padded = [r + [""] * (col_count - len(r)) for r in rows_md]
                    lines.append("| " + " | ".join(padded[0]) + " |")
                    lines.append("| " + " | ".join(["---"] * col_count) + " |")
                    for r in padded[1:]:
                        lines.append("| " + " | ".join(r) + " |")
    return "\n\n".join(lines).strip()


def extract_xlsx_to_markdown(path: Path) -> str:
    out: list[str] = []
    with zipfile.ZipFile(path, "r") as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            s_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in s_root.findall(f"{_S_NS}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{_S_NS}t")))

        sheets = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        for idx, sheet_name in enumerate(sheets, 1):
            w_root = ET.fromstring(zf.read(sheet_name))
            rows: list[list[str]] = []
            for row_el in w_root.iter(f"{_S_NS}row"):
                vals: list[str] = []
                for c in row_el.findall(f"{_S_NS}c"):
                    c_type = c.attrib.get("t", "")
                    v_el = c.find(f"{_S_NS}v")
                    raw = v_el.text if v_el is not None and v_el.text is not None else ""
                    if c_type == "s" and raw.isdigit() and int(raw) < len(shared):
                        vals.append(shared[int(raw)].strip().replace("|", "\\|"))
                    else:
                        vals.append(raw.strip().replace("|", "\\|"))
                if any(vals):
                    rows.append(vals)
            if rows:
                out.append(f"### Sheet {idx}")
                cols = max(len(r) for r in rows)
                padded = [r + [""] * (cols - len(r)) for r in rows]
                out.append("| " + " | ".join(padded[0]) + " |")
                out.append("| " + " | ".join(["---"] * cols) + " |")
                for r in padded[1:]:
                    out.append("| " + " | ".join(r) + " |")
    return "\n\n".join(out).strip()


def maybe_extract_sidecar_markdown(file_path: Path) -> Path | None:
    """If `file_path` is `.docx` / `.xlsx` / `.csv`, write `<name>.extracted.md` beside it."""
    suffix = file_path.suffix.lower()
    content = ""
    try:
        if suffix == ".docx":
            content = extract_docx_to_markdown(file_path)
        elif suffix == ".xlsx":
            content = extract_xlsx_to_markdown(file_path)
        elif suffix == ".csv":
            raw = file_path.read_text(encoding="utf-8", errors="replace")
            reader = list(csv.reader(io.StringIO(raw)))
            if reader:
                cols = max(len(r) for r in reader)
                padded = [r + [""] * (cols - len(r)) for r in reader]
                lines = [
                    "| " + " | ".join(padded[0]) + " |",
                    "| " + " | ".join(["---"] * cols) + " |",
                    *("| " + " | ".join(r) + " |" for r in padded[1:]),
                ]
                content = "\n".join(lines)
    except (OSError, zipfile.BadZipFile, ET.ParseError):
        return None

    if not content:
        return None
    sidecar = file_path.with_name(file_path.name + ".extracted.md")
    sidecar.write_text(content + "\n", encoding="utf-8")
    return sidecar
