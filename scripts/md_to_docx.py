"""Convert a delivery markdown (delivery-template format) to a Word document.

Handles what the delivery template uses: # / ## / ### headings, pipe tables,
``` / ~~~ code blocks (each prompt block becomes a shaded, bordered box so it
can be copied as one unit), "- " bullets, **bold**, and plain paragraphs.

Usage: python scripts/md_to_docx.py 交付稿.md [-o 交付稿.docx]
Needs python-docx. Landscape A4 so six-column tables stay readable.
"""
import argparse
import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

CJK_FONT = '微软雅黑'
BODY_FONT = '微软雅黑'
BOLD = re.compile(r'\*\*(.+?)\*\*')
TABLE_SEP = re.compile(r'^\|\s*:?-{2,}')


def set_font(run, size=None, bold=None, color=None):
    run.font.name = BODY_FONT
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), CJK_FONT)
    if size:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def add_inline(paragraph, text, size=10.5):
    """Add text with **bold** spans; strip markdown link syntax and backticks."""
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text).replace('`', '')
    pos = 0
    for m in BOLD.finditer(text):
        if m.start() > pos:
            set_font(paragraph.add_run(text[pos:m.start()]), size)
        set_font(paragraph.add_run(m.group(1)), size, bold=True)
        pos = m.end()
    if pos < len(text):
        set_font(paragraph.add_run(text[pos:]), size)


def shade(element, fill):
    pr = element.get_or_add_tcPr() if element.tag.endswith('}tc') else element.get_or_add_pPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), fill)
    pr.append(shd)


def code_box(doc, lines):
    """One-cell table, shaded and bordered: a prompt block to copy as a unit."""
    table = doc.add_table(rows=1, cols=1)
    table.style = 'Table Grid'
    cell = table.rows[0].cells[0]
    shade(cell._tc, 'F3F3F3')
    first = True
    for line in lines:
        p = cell.paragraphs[0] if first else cell.add_paragraph()
        first = False
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.line_spacing = 1.15
        heading = line.startswith('【') or line.startswith('▶') or line.startswith('最关键')
        set_font(p.add_run(line), 10, bold=heading)
    doc.add_paragraph()


def add_table(doc, rows):
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=cols)
    table.style = 'Table Grid'
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, row in enumerate(rows):
        for j in range(cols):
            cell = table.rows[i].cells[j]
            p = cell.paragraphs[0]
            add_inline(p, row[j] if j < len(row) else '', 9)
            if i == 0:
                for run in p.runs:
                    run.bold = True
                shade(cell._tc, 'D9E2F3')
    doc.add_paragraph()


def split_row(line):
    return [c.strip() for c in line.strip().strip('|').split('|')]


def convert(md_path, out_path):
    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = Cm(29.7), Cm(21.0)
    for side in ('left_margin', 'right_margin', 'top_margin', 'bottom_margin'):
        setattr(section, side, Cm(1.8))
    normal = doc.styles['Normal']
    normal.font.name = BODY_FONT
    normal.element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), CJK_FONT)
    normal.font.size = Pt(10.5)

    lines = Path(md_path).read_text(encoding='utf-8').splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        fence = re.match(r'^(```|~~~)', line)
        if fence:
            mark = fence.group(1)
            block = []
            i += 1
            while i < len(lines) and not lines[i].startswith(mark):
                block.append(lines[i])
                i += 1
            code_box(doc, block)
            i += 1
            continue
        if line.startswith('|'):
            rows = []
            while i < len(lines) and lines[i].startswith('|'):
                if not TABLE_SEP.match(lines[i]):
                    rows.append(split_row(lines[i]))
                i += 1
            add_table(doc, rows)
            continue
        m = re.match(r'^(#{1,3})\s+(.*)', line)
        if m:
            h = doc.add_heading(level=len(m.group(1)) - 1 if len(m.group(1)) > 1 else 0)
            add_inline(h, m.group(2), {1: 18, 2: 14, 3: 12}[len(m.group(1))])
            for run in h.runs:
                run.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
        elif re.match(r'^\s*[-*]\s+', line):
            p = doc.add_paragraph(style='List Bullet')
            add_inline(p, re.sub(r'^\s*[-*]\s+', '', line))
        elif re.match(r'^\d+\.\s+', line):
            p = doc.add_paragraph(style='List Number')
            add_inline(p, re.sub(r'^\d+\.\s+', '', line))
        elif line.strip():
            add_inline(doc.add_paragraph(), line)
        i += 1
    doc.save(out_path)
    return out_path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('markdown')
    ap.add_argument('-o', '--out')
    args = ap.parse_args(argv)
    out = args.out or str(Path(args.markdown).with_suffix('.docx'))
    print(convert(args.markdown, out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
