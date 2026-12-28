"""Convert the showcase Markdown to styled HTML and print it to PDF with Chrome."""

from __future__ import annotations

import html
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MARKDOWN = ROOT / "Ocean_Protection_Gap_Intelligence_Project_Journey.md"
HTML = ROOT / "Ocean_Protection_Gap_Intelligence_Project_Journey.html"
PDF = ROOT / "Ocean_Protection_Gap_Intelligence_Project_Journey.pdf"
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")


def inline(text: str) -> str:
    escaped = html.escape(text, quote=False)
    escaped = re.sub(r"!\[([^]]*)\]\(([^)]+)\)", r'<img src="\2" alt="\1">', escaped)
    escaped = re.sub(r"\[([^]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return escaped


def markdown_to_html(source: str) -> str:
    lines = source.splitlines()
    output: list[str] = []
    paragraph: list[str] = []
    in_list = False
    in_ordered = False
    index = 0

    def flush_paragraph() -> None:
        nonlocal paragraph
        if paragraph:
            output.append(f"<p>{inline(' '.join(part.strip() for part in paragraph))}</p>")
            paragraph = []

    def close_lists() -> None:
        nonlocal in_list, in_ordered
        if in_list:
            output.append("</ul>")
            in_list = False
        if in_ordered:
            output.append("</ol>")
            in_ordered = False

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            flush_paragraph(); close_lists(); index += 1; continue
        if stripped == "---":
            flush_paragraph(); close_lists(); output.append("<hr>"); index += 1; continue
        if stripped.startswith("#"):
            flush_paragraph(); close_lists()
            level = len(stripped) - len(stripped.lstrip("#"))
            text = stripped[level:].strip()
            output.append(f"<h{level}>{inline(text)}</h{level}>")
            index += 1; continue
        if stripped.startswith("> "):
            flush_paragraph(); close_lists(); output.append(f"<blockquote>{inline(stripped[2:])}</blockquote>"); index += 1; continue
        if stripped.startswith("!["):
            flush_paragraph(); close_lists(); output.append(f"<figure>{inline(stripped)}</figure>"); index += 1; continue
        if stripped.startswith("|") and index + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-+", lines[index + 1]):
            flush_paragraph(); close_lists()
            headers = [cell.strip() for cell in stripped.strip("|").split("|")]
            index += 2
            rows: list[list[str]] = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append([cell.strip() for cell in lines[index].strip().strip("|").split("|")])
                index += 1
            output.append("<table><thead><tr>" + "".join(f"<th>{inline(cell)}</th>" for cell in headers) + "</tr></thead><tbody>")
            for row in rows:
                output.append("<tr>" + "".join(f"<td>{inline(cell)}</td>" for cell in row) + "</tr>")
            output.append("</tbody></table>")
            continue
        if re.match(r"^-\s+", stripped):
            flush_paragraph()
            if in_ordered: output.append("</ol>"); in_ordered = False
            if not in_list: output.append("<ul>"); in_list = True
            output.append(f"<li>{inline(re.sub(r'^-\s+', '', stripped))}</li>")
            index += 1; continue
        ordered_match = re.match(r"^\d+\.\s+(.+)", stripped)
        if ordered_match:
            flush_paragraph()
            if in_list: output.append("</ul>"); in_list = False
            if not in_ordered: output.append("<ol>"); in_ordered = True
            output.append(f"<li>{inline(ordered_match.group(1))}</li>")
            index += 1; continue
        paragraph.append(stripped)
        index += 1

    flush_paragraph(); close_lists()
    return "\n".join(output)


CSS = r"""
@page { size: A4; margin: 18mm 16mm 19mm; }
* { box-sizing: border-box; }
body { margin:0; color:#17323d; font-family:"Segoe UI",Arial,sans-serif; font-size:10.5pt; line-height:1.52; }
body::before { content:"PROJECT SHOWCASE · OCEAN PROTECTION GAP INTELLIGENCE"; position:fixed; top:-12mm; left:0; right:0; color:#5b7b83; font-size:7.5pt; letter-spacing:.12em; border-bottom:1px solid #d5e5e2; padding-bottom:2.5mm; }
body::after { content:"Global Data Science Challenge · December 2026"; position:fixed; bottom:-12mm; left:0; right:0; color:#6f888d; text-align:center; font-size:7.5pt; border-top:1px solid #d5e5e2; padding-top:2.5mm; }
h1 { color:#06394b; font-size:28pt; line-height:1.05; margin:0 0 5mm; letter-spacing:-.03em; }
h1 + h2 { color:#0a7e78; font-size:16pt; font-weight:500; margin-top:0; }
h2 { color:#07576b; font-size:19pt; line-height:1.15; margin:10mm 0 3mm; break-after:avoid; }
h3 { color:#0a7e78; font-size:13.5pt; margin:7mm 0 2mm; break-after:avoid; }
p { margin:0 0 3.6mm; orphans:3; widows:3; }
strong { color:#06394b; }
a { color:#087d78; text-decoration:none; }
code { font-family:Consolas,monospace; font-size:9pt; color:#07576b; background:#edf7f5; padding:.3mm 1mm; border-radius:2px; }
figure { margin:5mm 0 7mm; }
figure img { display:block; width:100%; max-height:112mm; object-fit:cover; border-radius:4mm; box-shadow:0 3mm 8mm rgba(0,45,56,.18); }
p img { max-width:100%; }
blockquote { margin:6mm 0; padding:5mm 6mm; background:#eaf8f5; border-left:4px solid #0aa38f; color:#07576b; font-size:12pt; font-weight:600; }
hr { border:0; height:1px; background:linear-gradient(90deg,#0aa38f,#d7ebe7,transparent); margin:8mm 0; }
ul,ol { margin:0 0 4mm 6mm; padding-left:5mm; }
li { margin:1.2mm 0; padding-left:1mm; }
table { width:100%; border-collapse:collapse; margin:4mm 0 7mm; font-size:9.2pt; break-inside:auto; }
thead { display:table-header-group; }
th { padding:2.6mm 3mm; color:white; background:#07576b; text-align:left; font-weight:700; }
td { padding:2.5mm 3mm; border-bottom:1px solid #d8e7e4; vertical-align:top; }
tbody tr:nth-child(even) { background:#f2f8f7; }
tr { break-inside:avoid; }
h2:nth-of-type(1) { margin-top:7mm; }
@media print { a { color:#07576b; } }
"""


def main() -> None:
    body = markdown_to_html(MARKDOWN.read_text(encoding="utf-8"))
    document = f"<!doctype html><html><head><meta charset='utf-8'><title>Ocean Protection Gap Intelligence — Project Journey</title><style>{CSS}</style></head><body>{body}</body></html>"
    HTML.write_text(document, encoding="utf-8")
    command = [
        str(CHROME), "--headless=new", "--disable-gpu", "--disable-extensions", "--no-pdf-header-footer",
        "--allow-file-access-from-files", f"--print-to-pdf={PDF}", HTML.as_uri(),
    ]
    subprocess.run(command, check=True, capture_output=True)
    print(f"Created {PDF}")


if __name__ == "__main__":
    main()
