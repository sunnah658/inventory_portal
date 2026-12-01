"""
exports.py - formatted Excel (.xlsx) and PDF files for records and reports.

Used by: routes_bulk.py (exports, reports) and routes_records.py (one-record PDF).
Uses:    openpyxl (Excel), reportlab (PDF), branding.py (logo), static/fonts (PDF font)

Excel: styled header row, frozen header, filter buttons, sensible column widths, numbers
stored as real numbers. PDF: logo and company on top, wrapped table, page numbers.
The PDF font (Noto Sans) covers English and most European letters. Characters it does not
contain print as '?' in PDF; Excel keeps every character.
"""
import io
import json
import os
import re
from datetime import datetime

from flask import Response, current_app
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from branding import custom_logo_path

BLUE = "0B6E99"
_FONT = {}


def _fonts():
    """Register the bundled Noto Sans once. Falls back to Helvetica if the files are missing."""
    if not _FONT:
        folder = os.path.join(current_app.static_folder, "fonts")
        try:
            pdfmetrics.registerFont(TTFont("NotoSans", os.path.join(folder, "NotoSans-Regular.ttf")))
            pdfmetrics.registerFont(TTFont("NotoSans-Bold", os.path.join(folder, "NotoSans-Bold.ttf")))
            _FONT.update(regular="NotoSans", bold="NotoSans-Bold",
                         glyphs=pdfmetrics.getFont("NotoSans").face.charToGlyph)
        except Exception:
            _FONT.update(regular="Helvetica", bold="Helvetica-Bold", glyphs=None)
    return _FONT


def _pdf_text(value):
    """Escape for the PDF paragraph and replace letters the font does not have."""
    text = "" if value is None else str(value)
    glyphs = _fonts()["glyphs"]
    if glyphs is not None:
        text = "".join(ch if (ord(ch) in glyphs or ch in "\n\t") else "?" for ch in text)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")


def _signatures_table(sigs, usable, font):
    """Signature blocks, aligned by count (approved in sig-alignment-demo.jpg).
    Each block is one quarter of the page wide; inside a block the title,
    the name and the designation stay CENTRED in respect to the name.
    Only where the blocks sit on the page changes with the count:
    1 signature sits at the left (never in the middle), 2 sit at the
    left and the right, 3 sit at the left, the centre and the right,
    4 spread evenly across the page. More than four wrap in groups of four.
    Returns None when there are no signatures."""
    if not sigs:
        return None
    small = ParagraphStyle("cell", fontName=font["regular"], fontSize=9, leading=12)
    _sig_title = ParagraphStyle("sigt", fontName=font["bold"], fontSize=9, leading=12, alignment=1)
    _sig_line = ParagraphStyle("sigl", fontName=font["regular"], fontSize=9, leading=12, alignment=1)
    _sig_name = ParagraphStyle("sign", fontName=font["bold"], fontSize=9, leading=12, alignment=1)
    _sig_role = ParagraphStyle("sigr", fontName=font["regular"], fontSize=9, leading=12, textColor=colors.HexColor("#506A7B"), alignment=1)

    def _block(t, n, d):
        return Table([
            [Paragraph(f"<b>{_pdf_text(t)}</b>", _sig_title)],
            [Spacer(1, 48)],
            [Paragraph("_________________________", _sig_line)],
            [Paragraph(f"<b>{_pdf_text(n)}</b>", _sig_name)],
            [Paragraph(_pdf_text(d), _sig_role)],
        ], colWidths=[usable / 4], style=[
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("VALIGN", (0, 0), (-1, -1), "TOP")])

    def _block_img(t, n, d, dept, image):
        # A chain step: the saved signature image on top at a fixed height
        # (a blank space of the same height when the step has not signed
        # yet, so the lines align), then the role label, the name, the
        # designation and the department, all centred.
        _rows = [[_sig_image_fixed_height(image, 1.4 * cm)],
                 [Paragraph(f"<b>{_pdf_text(t)}</b>", _sig_title)],
                 [Paragraph(f"<b>{_pdf_text(n)}</b>", _sig_name)],
                 [Paragraph(_pdf_text(d), _sig_role)]]
        if dept:
            _rows.append([Paragraph(_pdf_text(dept), _sig_role)])
        return Table(_rows, colWidths=[usable / 4], style=[
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "TOP")])

    _blocks = [_block_img(*s) if len(s) == 5 else _block(s[0], s[1], s[2]) for s in sigs]
    _w = usable / 4
    _n = len(_blocks)
    if _n == 1:
        _data, _cw = [[_blocks[0]]], [_w]
    elif _n == 2:
        _data, _cw = [[_blocks[0], "", _blocks[1]]], [_w, usable / 2, _w]
    elif _n == 3:
        _data, _cw = [[_blocks[0], "", _blocks[1], "", _blocks[2]]], [_w, usable / 8, _w, usable / 8, _w]
    else:
        _data, _cw = [], [_w] * 4
        for _i in range(0, _n, 4):
            _chunk = _blocks[_i:_i + 4]
            _chunk += [""] * (4 - len(_chunk))
            _data.append(_chunk)
    return Table(_data, colWidths=_cw, hAlign="LEFT", style=[
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP")])


def _sig_image_fixed_height(path, height):
    """A signature image drawn at exactly `height` tall, width proportional.
    Every signature image in a row is the same height, so the line under
    each signature (which sits at the same place inside its image) lines up
    across the blocks. Drawing by width (or fitting a box) makes wider
    signatures shorter, and their lines sit higher — the misalignment the
    user reported. Returns a Spacer when the file is missing."""
    try:
        if not path or not os.path.exists(path):
            return Spacer(1, height)
        ir = ImageReader(path)
        iw, ih = ir.getSize()
        if not iw or not ih:
            return Spacer(1, height)
        return Image(path, width=height * iw / ih, height=height)
    except Exception:
        return Spacer(1, height)


def _number(value):
    try:
        text = str(value).replace(",", "")
        number = float(text)
        return int(number) if number.is_integer() and "." not in text else number
    except (TypeError, ValueError):
        return value


def safe_name(text, default="export"):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text or "").strip("_") or default


def _safe_excel_cell(cell):
    """Stop Excel formula injection: a text cell starting with =, +, -, @,
    tab or carriage return must stay text, never a formula.

    openpyxl turns a value starting with '=' into a formula cell (<f>).
    Forcing data_type to 's' after setting the value writes it as plain
    inline text instead, with the exact characters preserved (unlike a
    leading-apostrophe prefix, which would change the visible value).
    CSV exports already prefix such values; this is the Excel equivalent."""
    try:
        v = cell.value
    except Exception:
        return
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        cell.data_type = "s"


# ------------------------------------------------------------------ Excel
def workbook_xlsx(sheets, company=""):
    """sheets = [{'title','header','rows','kinds','subtitle'}]. Returns the file as bytes."""
    wb = Workbook()
    thin = Side(style="thin", color="D3DBE0")
    for index, sheet in enumerate(sheets):
        ws = wb.active if index == 0 else wb.create_sheet()
        ws.title = re.sub(r"[\[\]\*\?/\\:]", " ", sheet["title"])[:31] or "Sheet"
        header, rows = sheet["header"], sheet["rows"]
        kinds = sheet.get("kinds") or ["text"] * len(header)
        ws["A1"] = (company + " - " if company else "") + sheet["title"]
        ws["A1"].font = Font(size=14, bold=True, color=BLUE)
        ws["A2"] = sheet.get("subtitle") or datetime.now().strftime("Created %d %b %Y %H:%M")
        ws["A2"].font = Font(size=9, color="506A7B")
        for col, name in enumerate(header, start=1):
            cell = ws.cell(row=4, column=col, value=name)
            _safe_excel_cell(cell)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor=BLUE)
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        widths = [min(max(len(str(h)) + 2, 10), 40) for h in header]
        for r, row in enumerate(rows, start=5):
            for c, value in enumerate(row, start=1):
                if value is not None and kinds[c - 1] == "number":
                    value = _number(value)
                cell = ws.cell(row=r, column=c, value=value)
                _safe_excel_cell(cell)
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
                if r % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor="F3F7FA")
                if isinstance(value, float):
                    cell.number_format = "#,##0.00"
                elif isinstance(value, int) and kinds[c - 1] == "number":
                    cell.number_format = "#,##0"
                widths[c - 1] = min(max(widths[c - 1], len(str(value or "")) + 2), 50)
        for c, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(c)].width = w
        ws.freeze_panes = "A5"
        if rows:
            ws.auto_filter.ref = f"A4:{get_column_letter(len(header))}{4 + len(rows)}"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ PDF
def document_pdf(title, subtitle, sections, company=""):
    """sections = [(heading, header, rows)]. Returns the PDF as bytes."""
    font = _fonts()
    widest = max([len(s[1]) for s in sections] + [1])
    page = landscape(A4) if widest > 5 else A4
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=page, leftMargin=1.2 * cm, rightMargin=1.2 * cm,
                            topMargin=1.2 * cm, bottomMargin=1.5 * cm, title=title)
    small = 9 if widest <= 6 else 7.5 if widest <= 10 else 6.5
    cell = ParagraphStyle("cell", fontName=font["regular"], fontSize=small, leading=small + 2.5)
    head = ParagraphStyle("head", fontName=font["bold"], fontSize=small, leading=small + 2.5, textColor=colors.white)
    h1 = ParagraphStyle("h1", fontName=font["bold"], fontSize=15, textColor=colors.HexColor("#" + BLUE), leading=19)
    h2 = ParagraphStyle("h2", fontName=font["bold"], fontSize=11, textColor=colors.HexColor("#10283A"), leading=14, spaceBefore=10)
    meta = ParagraphStyle("meta", fontName=font["regular"], fontSize=8.5, textColor=colors.HexColor("#506A7B"), leading=11)

    story = []
    banner = [[Paragraph(_pdf_text(company), h2), Paragraph(_pdf_text(subtitle), meta)]]
    logo = custom_logo_path() or os.path.join(current_app.static_folder, "logo.png")
    try:
        banner[0].insert(0, Image(logo, width=2.6 * cm, height=1.6 * cm, kind="proportional"))
    except Exception:                                  # unsupported logo type: skip the picture
        banner[0].insert(0, "")
    story.append(Table(banner, colWidths=[3 * cm, None, 8 * cm],
                       style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, 0), 1.2, colors.HexColor("#49C7F5"))]))
    story += [Spacer(1, 6), Paragraph(_pdf_text(title), h1), Spacer(1, 4)]
    usable = page[0] - 2.4 * cm
    for heading, header, rows in sections:
        if heading:
            story.append(Paragraph(_pdf_text(heading), h2))
        data = [[Paragraph(_pdf_text(h), head) for h in header]]
        data += [[Paragraph(_pdf_text(v), cell) for v in row] for row in rows] or \
                [[Paragraph(_pdf_text("No data."), cell)] + [""] * (len(header) - 1)]
        table = Table(data, colWidths=[usable / len(header)] * len(header), repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#" + BLUE)),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F7FA")]),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D3DBE0")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
        story += [table, Spacer(1, 8)]

    def footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont(font["regular"], 8)
        canvas.setFillColor(colors.HexColor("#506A7B"))
        canvas.drawRightString(page[0] - 1.2 * cm, 0.8 * cm, f"Page {canvas.getPageNumber()}")
        canvas.drawString(1.2 * cm, 0.8 * cm, datetime.now().strftime("%d %b %Y %H:%M"))
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


# ------------------------------------------------------------------ one call for the routes
def table_file(fmt, title, header, rows, kinds=None, subtitle="", company="", filename="export"):
    """Build an xlsx or pdf download of one table."""
    stamp = datetime.now().strftime("%Y-%m-%d")
    if fmt == "pdf":
        data = document_pdf(title, subtitle, [("", header, rows)], company)
        mime, ext = "application/pdf", "pdf"
    else:
        data = workbook_xlsx([{"title": title, "header": header, "rows": rows, "kinds": kinds,
                               "subtitle": subtitle}], company)
        mime, ext = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
    resp = Response(data, mimetype=mime)
    resp.headers["Content-Disposition"] = f'attachment; filename="{safe_name(filename)}_{stamp}.{ext}"'
    return resp


def sheets_file(fmt, title, sheets, company="", filename="report", subtitle=""):
    """Several tables in one download. sheets = [{'title','header','rows','kinds'}]."""
    stamp = datetime.now().strftime("%Y-%m-%d")
    if fmt == "pdf":
        data = document_pdf(title, subtitle, [(s["title"], s["header"], s["rows"]) for s in sheets], company)
        mime, ext = "application/pdf", "pdf"
    else:
        data = workbook_xlsx([dict(s, subtitle=subtitle) for s in sheets], company)
        mime, ext = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
    resp = Response(data, mimetype=mime)
    resp.headers["Content-Disposition"] = f'attachment; filename="{safe_name(filename)}_{stamp}.{ext}"'
    return resp


# ------------------------------------------------------------------ Sales Pipeline report (build 66)
def _fmt_money(x):
    """1,035,000 — a whole-number amount with commas."""
    return f"{x:,.0f}"


def _fmt_m(x):
    """1.03 M — a large amount in millions, two decimals."""
    return f"{x / 1000000:.2f} M"


def _fmt_k(x):
    """355K — an amount in thousands, whole."""
    return f"{x / 1000:.0f}K"


def _kpi_row(items, font, col_width):
    """A row of stat blocks: big coloured number, bold label, small grey
    note, each with a coloured bar on the left. items = [(number, label,
    sub, colour_hex), ...]."""
    num = ParagraphStyle("kpin", fontName=font["bold"], fontSize=16, leading=18)
    lab = ParagraphStyle("kpil", fontName=font["bold"], fontSize=9, leading=11,
                         textColor=colors.HexColor("#10283A"))
    sub = ParagraphStyle("kpis", fontName=font["regular"], fontSize=8, leading=10,
                         textColor=colors.HexColor("#506A7B"))
    row = []
    style = []
    for i, (number, label, note, colour) in enumerate(items):
        st_num = ParagraphStyle("kpin" + str(i), parent=num, textColor=colors.HexColor("#" + colour))
        row.append([Paragraph(_pdf_text(number), st_num),
                    Paragraph(_pdf_text(label), lab),
                    Paragraph(_pdf_text(note), sub)])
        style += [("BACKGROUND", (i, 0), (i, 0), colors.HexColor("#F2F6FA")),
                  ("LINEBEFORE", (i, 0), (i, 0), 4, colors.HexColor("#" + colour))]
    t = Table([row], colWidths=[col_width] * len(items))
    t.setStyle(TableStyle(style + [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return t


# ------------------------------------------------------------------ Invoice PDF (v4 layout)
def invoice_pdf(title, subtitle, meta, bill_to, kind, colour, cols, rows, totals, words, terms, sigs, code, company="",
                company_address="", show_address=True,
                logo_left=None, logo_right=None, watermark_on=False, watermark_text="", qr_url="", is_approved=False, is_pending=False, is_rejected=False, hide_watermark=False):
    """Invoice PDF, layout v5 (approved in invoice-format-v5.jpg):
    Top row: left logo + company name and address CENTRED in the middle,
    right second logo in the top right corner. Then meta, one field per
    line: "Invoice No. - JOY-0001", then Reference (only when set) under
    it, then Bill to under that; Date on the right, also one line
    ("Date - 2026-11-09"). Then the invoice type centred ON TOP OF THE
    TABLE, then the table (moved lower). Currency is beside every amount
    (the caller formats amounts as '18,500.00 BDT'). Signatures are
    aligned by count (see _signatures_table): 1 at the left, 2 at the
    left and right, 3 at left, centre and right, 4 spread evenly; the
    title, name and designation stay centred in respect to the name
    inside each block. No footer text between the QR and the page number.
    The QR encodes qr_url (the portal's real address); the old
    https://portal host is never used. Watermark: OFF by default; the
    grey APPROVED seal is drawn at the bottom right when the invoice's
    status is Approved (is_approved); the grey PENDING stamp is drawn
    at the bottom right when the status is Pending (is_pending). A newly created invoice shows
    no watermark at all; the seal and the stamp come ONLY from the
    invoice's status, never from the template's watermark text."""
    import segno as _segno
    font = _fonts()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.4 * cm, rightMargin=1.4 * cm,
                            topMargin=1.2 * cm, bottomMargin=1.4 * cm, title=title)
    accent = colors.HexColor("#" + colour.lstrip("#"))
    small = ParagraphStyle("cell", fontName=font["regular"], fontSize=9, leading=12)
    head = ParagraphStyle("head", fontName=font["bold"], fontSize=9, leading=12, textColor=colors.white)
    h1 = ParagraphStyle("h1", fontName=font["bold"], fontSize=22, textColor=accent, leading=26, alignment=1)
    sub = ParagraphStyle("sub", fontName=font["regular"], fontSize=9, textColor=colors.HexColor("#506A7B"), leading=12, alignment=1)
    meta_s = ParagraphStyle("meta", fontName=font["regular"], fontSize=8.5, textColor=colors.HexColor("#506A7B"), leading=11)
    meta_b = ParagraphStyle("metab", fontName=font["bold"], fontSize=10, textColor=colors.HexColor("#10283A"), leading=13)
    meta_r = ParagraphStyle("metar", fontName=font["regular"], fontSize=8.5, textColor=colors.HexColor("#506A7B"), leading=11, alignment=2)
    right_s = ParagraphStyle("right", fontName=font["regular"], fontSize=9, leading=12, alignment=2)
    right_b = ParagraphStyle("rightb", fontName=font["bold"], fontSize=10, leading=13, alignment=2)
    story = []
    # top row
    def _img(path, w=2.6 * cm, h=1.6 * cm):
        try:
            return Image(path, width=w, height=h, kind="proportional")
        except Exception:
            return ""
    left_logo = _img(logo_left) if logo_left else _img(custom_logo_path() or os.path.join(current_app.static_folder, "logo.png"))
    right_logo = _img(logo_right, w=2.2 * cm, h=1.4 * cm) if logo_right else ""
    # Top row: the company name and address come from the template that made
    # this invoice (chosen by the dept admin); no email is ever shown here.
    # The name and address sit CENTRED in the middle of the top row.
    if show_address and company_address:
        company_para = Paragraph(f"<b>{_pdf_text(company)}</b><br/><font color='#506A7B'>{_pdf_text(company_address)}</font>",
                                 ParagraphStyle("comp", fontName=font["bold"], fontSize=11, leading=14, alignment=1))
    else:
        company_para = Paragraph(f"<b>{_pdf_text(company)}</b>",
                                 ParagraphStyle("comp", fontName=font["bold"], fontSize=11, leading=14, alignment=1))
    banner = Table([[left_logo, company_para, right_logo]], colWidths=[3 * cm, None, 3 * cm],
                   style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, 0), 1.5, accent)])
    story += [banner, Spacer(1, 10)]
    # meta: one field per line — "Invoice No. - JOY-0001", then
    # Reference (only when the user put one in) under it, then Bill to
    # under that; Date on the right, also one line.
    _lab_map = {"INVOICE NO.": "Invoice No.", "REFERENCE": "Reference", "DATE": "Date"}
    meta_d = {lab: val for lab, val in meta}
    left_rows = []
    for _lab in ("INVOICE NO.", "REFERENCE"):
        if _lab in meta_d:
            left_rows.append([Paragraph(f"<font color='#506A7B'>{_pdf_text(_lab_map.get(_lab, _lab))} -</font> <font size='10'><b>{_pdf_text(meta_d[_lab])}</b></font>", meta_s)])
    # "Bill to" only appears when there is a customer to bill: a
    # Conveyance, Admin Expense or Purchase Request invoice has no
    # customer (its form has no customer field), so the line used to
    # print empty. A Billing invoice still shows it, and a customer
    # that exists but is hidden from strangers still shows the "—".
    if bill_to and ((bill_to[0] or "").strip() or (bill_to[1] or "").strip()):
        _bill = f"<font color='#506A7B'>Bill to -</font> <font size='10'><b>{_pdf_text(bill_to[0])}</b></font>"
        if bill_to[1]:
            _bill += f"<br/>{_pdf_text(bill_to[1])}"
        left_rows.append([Paragraph(_bill, meta_s)])
    _left = Table(left_rows, colWidths=[9 * cm],
                  style=[("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                         ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)])
    _date = Paragraph(f"<font color='#506A7B'>Date -</font> <font size='10'><b>{_pdf_text(meta_d.get('DATE', ''))}</b></font>", meta_r)
    story.append(Table([[_left, _date]], colWidths=[None, 5 * cm], style=[("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(Spacer(1, 12))
    # invoice type on top of the table
    story += [Paragraph(_pdf_text(title), h1), Paragraph(_pdf_text(subtitle), sub), Spacer(1, 10)]
    # table (lower than the old top-right title layout)
    usable = A4[0] - 2.8 * cm
    data = [[Paragraph(_pdf_text(h), head) for h in cols]]
    data += [[Paragraph(_pdf_text(v), small) for v in row] for row in rows] or [[Paragraph("No lines.", small)]]
    table = Table(data, colWidths=[usable / len(cols)] * len(cols), repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), accent), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F7FA")]),
                               ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D3DBE0")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
    story += [table, Spacer(1, 10)]
    # totals, right aligned
    tot_data = [[Paragraph(_pdf_text(lab), small), Paragraph(_pdf_text(val), ParagraphStyle("tot", fontName=font["bold"], fontSize=10, leading=13, alignment=2))] for lab, val in totals]
    story.append(Table(tot_data, colWidths=[usable - 5 * cm, 5 * cm], style=[("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EFF4F8")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(Spacer(1, 10))
    if words:
        story.append(Table([[Paragraph(_pdf_text("In words: " + words), small)]], colWidths=[usable], style=[("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F2F6F9")), ("LINEBEFORE", (0, 0), (0, 0), 3, accent)]))
        story.append(Spacer(1, 8))
    if terms:
        story.append(Paragraph(_pdf_text("Terms: " + terms), small))
    # Signatures, aligned by count (see _signatures_table): 1 at the
    # left, 2 at the left and right, 3 at left, centre and right, 4 spread
    # evenly. The title, name and designation stay centred in respect to
    # the name inside each block.
    _sig_table = _signatures_table(sigs, usable, font)
    if _sig_table is not None:
        story.append(_sig_table)
        story.append(Spacer(1, 24))
    # No footer text: the QR and share code are drawn in the page footer
    # at the bottom left (see _on_page) and the page number at the bottom
    # right, with nothing in between.
    def _on_page(canvas, _doc):
        _wm = (watermark_text or "").strip().lower() if watermark_text else ""
        # The seal and the stamps come ONLY from the invoice's status:
        # the APPROVED seal when the last step in the chain approved, the
        # grey PENDING stamp while the chain is still running, and the
        # grey REJECTED stamp as soon as any step rejects. A newly created
        # invoice shows no watermark at all. The template's watermark text
        # never makes one appear on its own. hide_watermark (the PDF
        # download without a watermark) draws nothing at all.
        if hide_watermark:
            pass
        elif is_pending:
            # The PENDING stamp (the grey rectangular stamp the user
            # supplied), at the bottom right of the page, in the empty
            # space below the signatures. It appears when the owner set
            # the invoice's status to Pending. The stamp is a wide
            # rectangle (about 3:1), drawn 7.5 cm wide.
            try:
                _seal = os.path.join(current_app.static_folder, "pending-stamp.png")
                _sw = 7.5 * cm
                _sh = _sw * 146 / 436
                canvas.drawImage(ImageReader(_seal), A4[0] - 1.4 * cm - _sw, 6.2 * cm, width=_sw, height=_sh, mask="auto")
            except Exception:
                pass
        elif is_approved:
            # The APPROVED seal (grey), at the bottom right of the page,
            # in the empty space below the signatures. It appears when the
            # last step in the chain has approved.
            try:
                _seal = os.path.join(current_app.static_folder, "approved-seal-grey.png")
                _sw = 5.5 * cm
                canvas.drawImage(ImageReader(_seal), A4[0] - 1.4 * cm - _sw, 6.2 * cm, width=_sw, height=_sw, mask="auto")
            except Exception:
                pass
        elif is_rejected:
            # The REJECTED stamp (grey), at the bottom right of the page,
            # in the empty space below the signatures. It appears as soon
            # as any step in the chain rejects. The stamp is a wide
            # rectangle (612x369), drawn 7.5 cm wide like the PENDING stamp.
            try:
                _seal = os.path.join(current_app.static_folder, "rejected-stamp-grey.png")
                _sw = 7.5 * cm
                _sh = _sw * 369 / 612
                canvas.drawImage(ImageReader(_seal), A4[0] - 1.4 * cm - _sw, 6.2 * cm, width=_sw, height=_sh, mask="auto")
            except Exception:
                pass
        elif watermark_on and watermark_text and _wm not in ("approved", "pending"):
            # Any other watermark text keeps the old diagonal rendering.
            canvas.saveState()
            try:
                canvas.setFillAlpha(0.08)
            except Exception:
                pass
            canvas.setFillColor(colors.HexColor("#1E8A5A"))
            canvas.setFont(font["bold"], 90)
            canvas.translate(A4[0] / 2, A4[1] / 2)
            canvas.rotate(30)
            canvas.drawCentredString(0, 0, watermark_text)
            canvas.restoreState()
        canvas.saveState(); canvas.setFont(font["regular"], 8); canvas.setFillColor(colors.HexColor("#506A7B"))
        canvas.drawRightString(A4[0] - 1.4 * cm, 0.8 * cm, f"Page {canvas.getPageNumber()}")
        if code:
            canvas.setFont(font["bold"], 9); canvas.setFillColor(colors.HexColor("#10283A"))
            canvas.drawString(1.4 * cm, 0.8 * cm, f"Share code: {code}")
            # Smaller QR (1.9 cm, was 2.8 cm), directly on top of the
            # share code, at the bottom left corner of the page.
            if qr_url:
                try:
                    _q = io.BytesIO()
                    _segno.make(qr_url, error="m").save(_q, kind="png", scale=4, border=1)
                    _q.seek(0)
                    canvas.drawImage(ImageReader(_q), 1.4 * cm, 1.25 * cm, width=1.9 * cm, height=1.9 * cm, mask="auto")
                except Exception:
                    pass
        canvas.restoreState()
    doc.build(story, onFirstPage=_on_page, onLaterPages=_on_page)
    return buf.getvalue()


def _display_heading(heading):
    """A format heading for the SOF PDF and the SOF View page (build
    133): the form keeps the headings as the portal admin typed them —
    the paper sheet's capitals — while the PDF and the View use title
    case, the way their headings always read. Small words stay
    lowercase, and a short all-caps word (GGC, FNA) stays as it is. A
    heading that is not all capitals already — \"Internet\", or one the
    admin typed in mixed case — is left alone."""
    _h = (heading or "").strip()
    if not _h or _h != _h.upper():
        return _h
    _words = _h.split()
    if len(_words) == 1 and len(_h) <= 4:
        return _h
    _small = {"of", "to", "be", "and", "the", "a", "an", "in", "on", "for", "by", "with"}
    return " ".join(w.lower() if (i and w.lower() in _small) else w.capitalize()
                    for i, w in enumerate(_words))


def _merged_cell_style(col, start, count):
    """The style commands that make one merged run read as a single
    cell (build 134): the run's own background, flat across its rows,
    over the zebra that ROWBACKGROUNDS paints through it — the zebra
    colour the run starts on, white on an even data row, #F3F7FA on
    an odd one — and the merged text vertically centred in the run,
    instead of sitting at its top. `start` and `count` are in data-row
    coordinates; the table's header row is row 0. The commands go
    AFTER the ROWBACKGROUNDS entry, so they win over it, and the
    neighbouring columns keep their own zebra."""
    _bg = colors.white if start % 2 == 0 else colors.HexColor("#F3F7FA")
    return [("BACKGROUND", (col, 1 + start), (col, start + count), _bg),
            ("VALIGN", (col, 1 + start), (col, start + count), "MIDDLE")]


def sof_pdf(client, service, contacts, custom, code, company="",
            company_address="", qr_url="", fmt=None, commercial=None, approver=None,
            fmt_def=None):
    """One Service Order Form per SOF (build 128, approved in
    sof-pdf-preview.jpg): three pages. Page 1 is the client
    information — the client and SOF meta in two columns, the two
    contact tables (Client, then HRC Technologies Ltd), and the notes.
    Page 2 is the services — the locations, Internet, GGC, FNA, Data
    Connectivity and Others tables, each sub-heading's Technical
    details comment under its table, and the Work order file. Page 3
    is the commercial details — the Payment breakdown with its Total
    row, the two VAT lines (one for the OTC, one for the MRC, each
    shown only when its own VAT is ticked), the In Word totals in Lac
    and Crore, and the two signature blocks after a gap: on the left
    "FOR AND ON BEHALF OF HRC TECHNOLOGIES LTD" with the Sales
    admin's signature (blank before approval, his signature, name,
    designation and department once he approves), on the right "FOR
    AND ON BEHALF OF CUSTOMER" with a blank line to sign and the
    NAME / DESIGNATION / DATE table the account manager typed in.
    The old single "Service" block (and the admin's extra fields in
    `custom`, which the form no longer renders) is gone — the Services
    page replaces it. No amounts on an SOF before the Commercial
    Details page. The footer is only the page number at the bottom
    right (build 131: no QR, no share code on the SOF PDF)."""
    from reportlab.platypus import PageBreak
    font = _fonts()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.4 * cm, rightMargin=1.4 * cm,
                            topMargin=1.2 * cm, bottomMargin=1.4 * cm, title="Service Order Form")
    accent = colors.HexColor("#0F7CA6")
    ink = colors.HexColor("#10283A")
    muted = colors.HexColor("#506A7B")
    light = colors.HexColor("#F3F7FA")
    border = colors.HexColor("#D3DBE0")
    small = ParagraphStyle("cell", fontName=font["regular"], fontSize=9, leading=12)
    small_r = ParagraphStyle("cellr", fontName=font["regular"], fontSize=9, leading=12, alignment=2)
    small85 = ParagraphStyle("cell85", fontName=font["regular"], fontSize=8.5, leading=11)
    head = ParagraphStyle("head", fontName=font["bold"], fontSize=9, leading=12, textColor=colors.white)
    head_r = ParagraphStyle("headr", fontName=font["bold"], fontSize=9, leading=12, textColor=colors.white, alignment=2)
    head85 = ParagraphStyle("head85", fontName=font["bold"], fontSize=8.5, leading=11, textColor=colors.white)
    h1 = ParagraphStyle("h1", fontName=font["bold"], fontSize=18, textColor=accent, leading=22, alignment=2)
    sub = ParagraphStyle("sub", fontName=font["regular"], fontSize=9, textColor=muted, leading=12, alignment=2)
    h2 = ParagraphStyle("h2", fontName=font["bold"], fontSize=11, textColor=ink, leading=14, spaceBefore=10, spaceAfter=4)
    h3 = ParagraphStyle("h3", fontName=font["bold"], fontSize=10, textColor=ink, leading=13, spaceBefore=8, spaceAfter=4)
    meta_s = ParagraphStyle("meta", fontName=font["regular"], fontSize=9, textColor=muted, leading=12)
    meta_b = ParagraphStyle("metab", fontName=font["bold"], fontSize=10, textColor=ink, leading=13)
    comment_s = ParagraphStyle("comment", fontName=font["regular"], fontSize=8.5, textColor=muted, leading=11, spaceBefore=3)
    page_line = ParagraphStyle("pageline", fontName=font["regular"], fontSize=9, textColor=muted, leading=12, spaceAfter=6)
    story = []
    usable = A4[0] - 2.8 * cm

    def _p(text, style=small):
        return Paragraph(_pdf_text(text), style)

    def _section(header_cells, rows, widths, align_right=(), cell_style=None, head_style=None, pad=4,
                 spans=None):
        """A header row (accent) + data rows in one table, zebra rows, grid.
        Build 133: `spans` is a list of (column, start, count) in data-row
        coordinates — a merged cell from the portal admin's format. A
        merged cell is drawn like the payment table's (build 132): no
        full GRID, the lines by hand — the outer box, the verticals, and
        one horizontal line under each row, the line stopping at a merged
        column where two rows share it, so the merge stays one clean
        block. Rows after the first of a run carry an empty cell there."""
        cs = cell_style or small
        hs = head_style or head
        data = [[Paragraph(_pdf_text(c), hs) for c in header_cells]]
        for r in rows:
            data.append([Paragraph(_pdf_text(c), small_r if i in align_right else cs)
                         for i, c in enumerate(r)])
        t = Table(data, colWidths=widths, repeatRows=1)
        _style = [("BACKGROUND", (0, 0), (-1, 0), accent),
                  ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, light]),
                  ("VALIGN", (0, 0), (-1, -1), "TOP"),
                  ("LEFTPADDING", (0, 0), (-1, -1), pad), ("RIGHTPADDING", (0, 0), (-1, -1), pad),
                  ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
        if spans:
            _style.append(("BOX", (0, 0), (-1, -1), 0.4, border))
            _style.append(("LINEBELOW", (0, 0), (-1, 0), 0.4, border))
            for _c in range(1, len(header_cells)):
                _style.append(("LINEBEFORE", (_c, 0), (_c, -1), 0.4, border))
            for _i in range(len(rows) - 1):
                _spanned = sorted({c for (c, s, n) in spans if s <= _i < s + n - 1})
                if not _spanned:
                    _style.append(("LINEBELOW", (0, 1 + _i), (-1, 1 + _i), 0.4, border))
                else:
                    _prev = 0
                    for _c in _spanned + [len(header_cells)]:
                        if _c > _prev:
                            _style.append(("LINEBELOW", (_prev, 1 + _i), (_c - 1, 1 + _i), 0.4, border))
                        _prev = _c + 1
            for (_c, _s, _n) in spans:
                _style.append(("SPAN", (_c, 1 + _s), (_c, _s + _n)))
                _style.extend(_merged_cell_style(_c, _s, _n))
        else:
            _style.append(("GRID", (0, 0), (-1, -1), 0.4, border))
        t.setStyle(TableStyle(_style))
        return t

    def _meta(label, value, bold=False):
        st = meta_b if bold else meta_s
        return [Paragraph(f"<font color='#506A7B'>{_pdf_text(label)} -</font> {_pdf_text(value)}", st)]

    # ---- header (logo + company left, title right), on the first page ----
    logo = custom_logo_path() or os.path.join(current_app.static_folder, "logo.png")
    _comp = Paragraph(f"<b>{_pdf_text(company)}</b><br/>"
                      f"<font size='8.5' color='#506A7B'>{_pdf_text(company_address)}</font>",
                      ParagraphStyle("comp", fontName=font["bold"], fontSize=11, leading=14))
    _logo_cell = ""
    try:
        _logo_cell = Image(logo, width=2.6 * cm, height=1.6 * cm, kind="proportional")
    except Exception:
        pass
    _left_t = Table([[_logo_cell, _comp]], colWidths=[3 * cm, usable - 7 * cm - 3 * cm],
                    style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)])
    _right_t = Table([[Paragraph("Service Order Form", h1)], [Paragraph("SOF · Client onboarding", sub)]],
                     colWidths=[7 * cm],
                     style=[("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)])
    story.append(Table([[_left_t, _right_t]], colWidths=[usable - 7 * cm, 7 * cm],
                       style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                              ("LINEBELOW", (0, 0), (-1, 0), 1.5, accent)]))
    story.append(Spacer(1, 10))

    # ---- page 1: client information ----
    story.append(Paragraph("Client Information", h2))
    _cl = []
    _cl.append([Paragraph(f"<font color='#506A7B'>Client -</font> <font size='10'><b>{_pdf_text(client.get('client_name') or '')}</b></font>"
                          + (f" · {_pdf_text(client.get('client_no') or '')}" if client.get('client_no') else ""), meta_s)])
    if client.get("business_type"):
        _cl.append(_meta("Business type", client["business_type"]))
    if client.get("address"):
        _cl.append(_meta("Address", client["address"]))
    if client.get("phone"):
        _cl.append(_meta("Phone", client["phone"]))
    if client.get("email"):
        _cl.append(_meta("Email", client["email"]))
    if client.get("bin"):
        _cl.append(_meta("BIN", client["bin"]))
    if client.get("bin_address"):
        _cl.append(_meta("BIN address", client["bin_address"]))
    if client.get("tin"):
        _cl.append(_meta("TIN", client["tin"]))
    _or = []
    _or.append(_meta("SOF No.", service.get("sof_number") or "", bold=True))
    if service.get("created_at"):
        _or.append(_meta("Date", str(service["created_at"])[:10]))
    if service.get("billing_type"):
        _or.append(_meta("Billing Mode", service["billing_type"]))
    _or.append(_meta("Activation date", service.get("activation_date") or "—", bold=True))
    _or.append(_meta("Commercial impact date", service.get("commercial_impact_date") or "—"))
    _or.append(_meta("Service end date", service.get("termination_date") or "—"))
    if client.get("account_manager"):
        _or.append(_meta("Account manager", client["account_manager"]))
    _left_meta = Table(_cl, colWidths=[usable / 2],
                       style=[("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                              ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)])
    _right_meta = Table(_or, colWidths=[usable / 2],
                        style=[("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)])
    story.append(Table([[_left_meta, _right_meta]], colWidths=[usable / 2, usable / 2],
                       style=[("VALIGN", (0, 0), (-1, -1), "TOP")]))
    if contacts:
        story.append(Paragraph("Contacts", h2))
        _cw = [usable * x for x in (0.15, 0.15, 0.16, 0.14, 0.14, 0.26)]
        for _side, _label in (("client", "Client contacts"), ("hrc", "HRC Technologies Ltd contacts")):
            _rows = [[c.get("kind_label") or c.get("ctype") or "", c.get("name") or "",
                      c.get("department_name") or "", c.get("designation") or "",
                      c.get("phone") or "", c.get("email") or ""]
                     for c in contacts if c.get("side") == _side]
            if not _rows:
                continue
            story.append(Paragraph(_label, h3))
            story.append(_section(["Type", "Name", "Department", "Designation", "Phone", "Email"],
                                  _rows, _cw, cell_style=small85, head_style=head85, pad=3))
    if client.get("notes"):
        story.append(Paragraph("Notes", h2))
        story.append(Paragraph(_pdf_text(client["notes"]), small))

    # ---- page 2: services ----
    story.append(PageBreak())
    story.append(Paragraph("Services", h2))
    _svc_line = (service.get("sof_number") or "") + " · " + (client.get("client_name") or "")
    if service.get("service_type"):
        _svc_line += " · " + service["service_type"]
    story.append(Paragraph(_svc_line, page_line))
    fmt = fmt or {}
    # Build 133: the tables, their headings, their columns and the
    # comments come from the service's format definition — the same
    # definition the form renders. Without one, the default Internet/Data
    # format, so the tables read exactly as before.
    from models import SOF_FORMAT_DEFAULTS
    _defn = fmt_def or SOF_FORMAT_DEFAULTS["Internet/Data"]
    _comments = fmt.get("comments") or {}
    _extra = fmt.get("extra") or {}
    _BUILTIN_COLS = {"locations": ("name", "address", "coordinates"),
                     "service_locations": ("name", "bandwidth", "remarks"),
                     "ggc": ("name", "bandwidth", "remarks"),
                     "fna": ("name", "bandwidth", "remarks"),
                     "data_connectivity": ("location_a", "location_b", "bandwidth", "remarks"),
                     "others": ("location_name", "service", "service_details", "remarks")}
    _BUILTIN_W = {"locations": [30, 150, usable - 30 - 150 - 120, 120],
                  "service_locations": [36, 200, 130, usable - 36 - 200 - 130],
                  "ggc": [36, 200, 130, usable - 36 - 200 - 130],
                  "fna": [36, 200, 130, usable - 36 - 200 - 130],
                  "data_connectivity": [36, 150, 150, 110, usable - 36 - 150 - 150 - 110],
                  "others": [36, 120, 100, usable - 36 - 120 - 100 - 90, 90]}
    _rendered_any = False
    for _sec in _defn.get("sections") or []:
        if _sec.get("kind") == "heading":
            # Build 134: a heading the portal admin added to the page
            # (build 133 had no heading-only block) — its sub-heading
            # prints as the blue bar it is on the form, its heading as
            # a heading under it. A block with neither prints nothing.
            if _sec.get("bar"):
                story.append(Spacer(1, 8))
                _bar_s = ParagraphStyle("hbar", fontName=font["bold"], fontSize=10, leading=13,
                                        textColor=colors.white)
                story.append(Table([[Paragraph(_pdf_text(_sec["bar"]), _bar_s)]],
                                   colWidths=[usable],
                                   style=[("BACKGROUND", (0, 0), (-1, -1), accent),
                                          ("LEFTPADDING", (0, 0), (-1, -1), 6),
                                          ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                                          ("TOPPADDING", (0, 0), (-1, -1), 4),
                                          ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
                _rendered_any = True
            if _sec.get("heading"):
                _h3c = ParagraphStyle("h3close", fontName=font["bold"], fontSize=10, textColor=ink,
                                      leading=13, spaceBefore=2 if _sec.get("bar") else 8, spaceAfter=4)
                story.append(Paragraph(_display_heading(_sec["heading"]), _h3c))
                _rendered_any = True
            continue
        if _sec.get("kind") != "table":
            continue
        _key = _sec["key"]
        _builtin = _key in _BUILTIN_COLS
        _rows = (fmt.get(_key) or []) if _builtin else (_extra.get(_key) or [])
        _xrows = (_extra.get(_key) or []) if _builtin else []
        if not _rows:
            continue
        _rendered_any = True
        story.append(Paragraph(_display_heading(_sec.get("heading") or _key), h3))
        _header = ["SI" if _key == "locations" else "SL"] + [c.get("heading") or c.get("key") or ""
                                                             for c in _sec.get("columns") or []]
        _widths = _BUILTIN_W.get(_key)
        if _widths is None:
            _n = max(len(_sec.get("columns") or []), 1)
            _widths = [36] + [(usable - 36) / _n] * _n
        _data = []
        for _j, _r in enumerate(_rows):
            _x = _xrows[_j] if _j < len(_xrows) else {}
            _vals = [str(_j + 1)]
            for _col in _sec.get("columns") or []:
                _ck = _col.get("key")
                _v = (_r.get(_ck) or "") if (_builtin and _ck in _BUILTIN_COLS[_key]) else (_x.get(_ck) or "")
                if _col.get("type") == "attachment" and _v:
                    try:
                        _fv = json.loads(_v)
                        _v = _fv.get("original") or _v
                    except Exception:
                        pass
                _vals.append(_v)
            _data.append(_vals)
        _spans = []
        _col_keys = [c.get("key") for c in _sec.get("columns") or []]
        for _sp in _sec.get("spans") or []:
            if _sp.get("column") not in _col_keys:
                continue
            _ci = _col_keys.index(_sp["column"]) + 1
            _st, _n = int(_sp.get("start") or 0), int(_sp.get("count") or 0)
            if _n > 1 and 0 <= _st and _st + _n <= len(_rows):
                _spans.append((_ci, _st, _n))
                for _j in range(_st + 1, _st + _n):
                    _data[_j][_ci] = ""
        story.append(_section(_header, _data, _widths, spans=_spans or None))
        if _sec.get("comments") and _sec["comments"].get("enabled") and _comments.get(_key):
            story.append(Paragraph((_sec["comments"].get("heading") or "Technical details")
                                   + " comment: " + _comments[_key], comment_s))
    if not _rendered_any:
        # A service type with no format (IPTSP, Mail, Domain Hosting):
        # the SOF file carries the service details.
        story.append(Paragraph("Service: " + (service.get("service") or service.get("service_type") or "—"), small))
    story.append(Spacer(1, 10))
    _wo_heading = "Work order"
    for _sec in _defn.get("sections") or []:
        if _sec.get("kind") == "attachment":
            _wo_heading = _sec.get("heading") or "Work order"
    if service.get("work_order_file"):
        story.append(Paragraph(_display_heading(_wo_heading), h3))
        story.append(Paragraph("Work order file - " + service["work_order_file"], small))

    # ---- page 3: commercial details ----
    story.append(PageBreak())
    story.append(Paragraph("Commercial Details", h2))
    story.append(Paragraph((service.get("sof_number") or "") + " · " + (client.get("client_name") or ""), page_line))
    commercial = commercial or {}
    story.append(Paragraph("Payment Breakdown", h3))
    _pay_w = [30, 100, 150, 70, 55, 55, usable - 30 - 100 - 150 - 70 - 55 - 55]
    _pay_data = [[Paragraph(_pdf_text(c), head_r if i in (4, 5, 6) else head)
                  for i, c in enumerate(["SL", "Service", "Location name", "Quantity",
                                         "OTC(BDT)", "MRC/UNIT(BDT)", "MRC(BDT)"])]]
    _pay_rows = commercial.get("payments") or []
    # Build 131: the Service cell merges over a service's consecutive
    # locations, the same merge the Commercial Details form does — the
    # first row of a run carries the name, the rest carry an empty cell,
    # and a SPAN command joins them.
    for _i, _p in enumerate(_pay_rows):
        _first = (_i == 0 or (_pay_rows[_i - 1].get("service") or "") != (_p.get("service") or ""))
        _pay_data.append([Paragraph(_pdf_text(v), small_r if _j in (4, 5, 6) else small)
                          for _j, v in enumerate([str(_i + 1), (_p.get("service") or "") if _first else "",
                                                  _p.get("location_name") or "", _p.get("quantity") or "",
                                                  _p.get("otc") or "", _p.get("mrc_unit") or "",
                                                  _p.get("mrc") or ""])])
    _pay_spans = []
    _pay_fixes = []
    _i = 0
    while _i < len(_pay_rows):
        _j = _i + 1
        while _j < len(_pay_rows) and (_pay_rows[_j].get("service") or "") == (_pay_rows[_i].get("service") or ""):
            _j += 1
        if _j - _i > 1:
            _pay_spans.append(("SPAN", (1, 1 + _i), (1, _j)))
            _pay_fixes.extend(_merged_cell_style(1, _i, _j - _i))
        _i = _j
    _pay_t = Table(_pay_data, colWidths=_pay_w, repeatRows=1)
    # Build 132: no GRID here — a full grid draws a horizontal line
    # straight through a merged Service cell, so the merge reads as
    # separate cells. The lines are drawn by hand instead: the outer
    # box, the verticals, and one horizontal line under each row — but
    # where two rows share a service, the line stops at the Service
    # column, so the merged cell stays one clean block. Build 134:
    # the merged run also gets its own flat background over the zebra
    # and its name centred vertically — the zebra banding through the
    # cell and the top alignment are what was left after build 132.
    _pay_lines = [("BOX", (0, 0), (-1, -1), 0.4, border),
                  ("LINEBELOW", (0, 0), (-1, 0), 0.4, border)]
    for _c in range(1, 7):
        _pay_lines.append(("LINEBEFORE", (_c, 0), (_c, -1), 0.4, border))
    for _i in range(len(_pay_rows) - 1):
        if (_pay_rows[_i].get("service") or "") == (_pay_rows[_i + 1].get("service") or ""):
            _pay_lines.append(("LINEBELOW", (0, 1 + _i), (0, 1 + _i), 0.4, border))
            _pay_lines.append(("LINEBELOW", (2, 1 + _i), (-1, 1 + _i), 0.4, border))
        else:
            _pay_lines.append(("LINEBELOW", (0, 1 + _i), (-1, 1 + _i), 0.4, border))
    _pay_t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), accent),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, light]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)] + _pay_lines + _pay_spans + _pay_fixes))
    story.append(_pay_t)
    _tot_r = ParagraphStyle("totr", fontName=font["bold"], fontSize=9, leading=12, alignment=2)
    _tot = Table([[Paragraph("<b>Total</b>", ParagraphStyle("tot", fontName=font["bold"], fontSize=9, leading=12, alignment=2)),
                   Paragraph(f"<b>{_pdf_text(commercial.get('total_otc') or '')}</b>", _tot_r),
                   Paragraph(f"<b>{_pdf_text(commercial.get('total_mrc') or '')}</b>", _tot_r)]],
                 colWidths=[usable - 55 - 55, 55, 55])
    _tot.setStyle(TableStyle([
        ("LINEABOVE", (0, 0), (-1, 0), 0.8, ink),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story.append(_tot)
    story.append(Spacer(1, 10))
    if commercial.get("include_vat_otc"):
        story.append(Paragraph(f"Total OTC with {_pdf_text(commercial.get('vat_percent_otc') or '')}% vat = "
                               f"<b>{_pdf_text(commercial.get('total_otc_vat') or '')}</b>", small))
    if commercial.get("include_vat_mrc"):
        story.append(Paragraph(f"Total MRC with {_pdf_text(commercial.get('vat_percent_mrc') or '')}% vat = "
                               f"<b>{_pdf_text(commercial.get('total_mrc_vat') or '')}</b>", small))
    story.append(Spacer(1, 8))
    story.append(Paragraph("In Word Total OTC: " + (commercial.get("words_otc") or ""), small))
    story.append(Paragraph("In Word Total MRC: " + (commercial.get("words_mrc") or ""), small))

    # ---- signature blocks, after a gap under the In Word lines ----
    story.append(Spacer(1, 28))
    _sig_head = ParagraphStyle("sighead", fontName=font["bold"], fontSize=9, leading=12)
    _sig_name = ParagraphStyle("signame", fontName=font["bold"], fontSize=9, leading=12)
    _sig_role = ParagraphStyle("sigrole", fontName=font["regular"], fontSize=9, leading=12, textColor=muted)
    _sig_lab = ParagraphStyle("siglab", fontName=font["bold"], fontSize=9, leading=12)
    _sig_val = ParagraphStyle("sigval", fontName=font["regular"], fontSize=9, leading=12)
    _sig_w = usable / 2 - 12
    # Left: the Sales admin's signature. Blank before approval; once he
    # approves, his signature image (fixed height, so its line sits at
    # the same place as the customer's blank line) with his full name,
    # designation and department under the line. An approver with no
    # uploaded signature shows the name block with a blank space above it.
    def _sig_img(path, height, max_w):
        """The approver's signature at a fixed height, capped at max_w
        so a wide signature never runs past its column."""
        try:
            if not path or not os.path.exists(path):
                return Spacer(1, height)
            _ir = ImageReader(path)
            _iw, _ih = _ir.getSize()
            if not _iw or not _ih:
                return Spacer(1, height)
            _w = height * _iw / _ih
            if _w > max_w:
                _w = max_w
                height = _w * _ih / _iw
            return Image(path, width=_w, height=height)
        except Exception:
            return Spacer(1, height)

    _left_rows = [[Paragraph("FOR AND ON BEHALF OF HRC TECHNOLOGIES LTD", _sig_head)],
                  [Spacer(1, 6)]]
    if approver:
        if approver.get("signature_path"):
            _left_rows.append([_sig_img(approver["signature_path"], 1.4 * cm, _sig_w)])
        else:
            _left_rows.append([Spacer(1, 1.4 * cm)])
        _left_rows.append([Paragraph(approver.get("full_name") or "", _sig_name)])
        if approver.get("designation"):
            _left_rows.append([Paragraph(approver["designation"], _sig_role)])
        if approver.get("department"):
            _left_rows.append([Paragraph(approver["department"], _sig_role)])
    else:
        _left_rows.append([Spacer(1, 1.4 * cm)])
    _left_sig = Table(_left_rows, colWidths=[_sig_w], style=[
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("VALIGN", (0, 0), (-1, -1), "TOP")])
    # Right: the customer — a blank line to sign, then the NAME /
    # DESIGNATION / DATE table the account manager typed in.
    _cust = Table([
        [Paragraph("NAME", _sig_lab), Paragraph(commercial.get("customer_name") or "", _sig_val)],
        [Paragraph("DESIGNATION", _sig_lab), Paragraph(commercial.get("customer_designation") or "", _sig_val)],
        [Paragraph("DATE", _sig_lab), Paragraph(commercial.get("customer_date") or "", _sig_val)],
    ], colWidths=[100, _sig_w - 100], style=[
        ("GRID", (0, 0), (-1, -1), 0.8, ink),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])
    _right_sig = Table([
        [Paragraph("FOR AND ON BEHALF OF CUSTOMER", _sig_head)],
        [Spacer(1, 6)],
        [Spacer(1, 1.4 * cm)],
        [Table([[""]], colWidths=[_sig_w], style=[
            ("LINEBELOW", (0, 0), (-1, -1), 1, ink),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)])],
        [Spacer(1, 6)],
        [_cust],
    ], colWidths=[_sig_w], style=[
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("VALIGN", (0, 0), (-1, -1), "TOP")])
    story.append(Table([[_left_sig, _right_sig]], colWidths=[usable / 2, usable / 2],
                       style=[("VALIGN", (0, 0), (-1, -1), "TOP"),
                              ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                              ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))

    # Build 131: the footer is only the page number at the bottom right
    # — the QR and share code are gone from the SOF PDF (invoices and
    # requests keep theirs). The share code still lives in the portal.
    def _on_page(canvas, _doc):
        canvas.saveState(); canvas.setFont(font["regular"], 8); canvas.setFillColor(muted)
        canvas.drawRightString(A4[0] - 1.4 * cm, 0.8 * cm, f"Page {canvas.getPageNumber()}")
        canvas.restoreState()
    doc.build(story, onFirstPage=_on_page, onLaterPages=_on_page)
    return buf.getvalue()


def request_pdf(meta_left, meta_right, cols, rows, totals, words, terms, sigs, code, company="",
                company_address="", show_address=True, logo_left=None, logo_right=None, qr_url="",
                is_approved=False, is_rejected=False, hide_watermark=False):
    """Item Request PDF, layout v5 (same header as the invoice, approved in
    invoice-format-v5.jpg): top row: left logo + company name and address
    CENTRED in the middle, right second logo in the top right corner (the
    portal logo when the kind has no right logo, so there are always two
    logos on the two top corners). Then meta, one field per line:
    "Request No. - REQ-0003", then Requested by, Department and Requested
    to under it; Date and Status on the right, also one line each. Then
    the CENTRED "Item Request" title, then the table.
    The kind name is NOT shown on the document at all — the document is
    just "Item Request". Currency is beside every amount (the caller
    formats amounts as '3,500.00 BDT'). Signatures are aligned by count
    (see _signatures_table): 1 at the left, 2 at the left and right, 3 at
    left, centre and right, 4 spread evenly; the title, name and
    designation stay centred in respect to the name inside each block.
    There are as many as the dept admin set on the kind.
    No footer text between the QR and the page number. The QR (1.9 cm)
    and share code stay at the bottom left of every page, with the page
    number at the bottom right. The QR encodes qr_url (the portal's real
    address); the old https://portal host is never used."""
    import segno as _segno
    font = _fonts()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.4 * cm, rightMargin=1.4 * cm,
                            topMargin=1.2 * cm, bottomMargin=1.4 * cm, title="Item Request")
    accent = colors.HexColor("#0B6E99")
    small = ParagraphStyle("cell", fontName=font["regular"], fontSize=9, leading=12)
    head = ParagraphStyle("head", fontName=font["bold"], fontSize=9, leading=12, textColor=colors.white)
    h1 = ParagraphStyle("h1", fontName=font["bold"], fontSize=22, textColor=accent, leading=26, alignment=1)
    meta_s = ParagraphStyle("meta", fontName=font["regular"], fontSize=8.5, textColor=colors.HexColor("#506A7B"), leading=11)
    meta_b = ParagraphStyle("metab", fontName=font["bold"], fontSize=10, textColor=colors.HexColor("#10283A"), leading=13)
    meta_r = ParagraphStyle("metar", fontName=font["regular"], fontSize=8.5, textColor=colors.HexColor("#506A7B"), leading=11, alignment=2)
    story = []
    # top row: left logo + company, centred title, right logo
    def _img(path, w=2.6 * cm, h=1.6 * cm):
        try:
            return Image(path, width=w, height=h, kind="proportional")
        except Exception:
            return ""
    default_logo = custom_logo_path() or os.path.join(current_app.static_folder, "logo.png")
    left_logo = _img(logo_left) if logo_left else _img(default_logo)
    # Two logos on the two top corners: when the kind has no right logo, the
    # portal logo fills the right corner too (as in the approved JPG).
    right_logo = _img(logo_right, w=2.2 * cm, h=1.4 * cm) if logo_right else _img(default_logo, w=2.2 * cm, h=1.4 * cm)
    # Top row: left logo + company name and address CENTRED in the middle,
    # right second logo in the top right corner.
    if show_address and company_address:
        company_para = Paragraph(f"<b>{_pdf_text(company)}</b><br/><font color='#506A7B'>{_pdf_text(company_address)}</font>",
                                 ParagraphStyle("comp", fontName=font["bold"], fontSize=11, leading=14, alignment=1))
    else:
        company_para = Paragraph(f"<b>{_pdf_text(company)}</b>",
                                 ParagraphStyle("comp", fontName=font["bold"], fontSize=11, leading=14, alignment=1))
    banner = Table([[left_logo, company_para, right_logo]], colWidths=[3 * cm, None, 3 * cm],
                   style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, 0), 1.5, accent)])
    story += [banner, Spacer(1, 10)]
    # meta: one field per line — "Request No. - REQ-0003", then
    # Requested by, Department and Requested to under it; Date and Status
    # on the right, also one line each.
    def _meta_table(pairs, style, width=9 * cm):
        _lab_map = {"REQUEST NO.": "Request No.", "DATE": "Date", "STATUS": "Status"}
        _rows = [[Paragraph(f"<font color='#506A7B'>{_pdf_text(_lab_map.get(lab, lab))} -</font> <font size='10'><b>{_pdf_text(val)}</b></font>", style)] for lab, val in pairs]
        return Table(_rows, colWidths=[width],
                     style=[("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)])
    story.append(Table([[_meta_table(meta_left, meta_s), _meta_table(meta_right, meta_r, 5 * cm)]],
                       colWidths=[None, 5 * cm], style=[("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(Spacer(1, 12))
    story += [Paragraph("Item Request", h1), Spacer(1, 10)]
    # table — Item name and Description get the most room; # and Qty the least.
    usable = A4[0] - 2.8 * cm
    data = [[Paragraph(_pdf_text(h), head) for h in cols]]
    data += [[Paragraph(_pdf_text(v), small) for v in row] for row in rows] or [[Paragraph("No items.", small)]]
    _w = {"#": 0.6, "Item name": 2.6, "Description": 3.2, "Qty": 0.9, "Quantity": 0.9, "Rate": 2.0, "Amount": 2.2}
    _weights = [_w.get(h, 1.0) for h in cols]
    _tot = sum(_weights) or 1.0
    table = Table(data, colWidths=[usable * w / _tot for w in _weights], repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), accent), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F7FA")]),
                               ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D3DBE0")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
    story += [table, Spacer(1, 10)]
    # totals, right aligned
    tot_data = [[Paragraph(_pdf_text(lab), small), Paragraph(_pdf_text(val), ParagraphStyle("tot", fontName=font["bold"], fontSize=10, leading=13, alignment=2))] for lab, val in totals]
    story.append(Table(tot_data, colWidths=[usable - 5 * cm, 5 * cm], style=[("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EFF4F8")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(Spacer(1, 10))
    if words:
        story.append(Table([[Paragraph(_pdf_text("In words: " + words), small)]], colWidths=[usable], style=[("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F2F6F9")), ("LINEBEFORE", (0, 0), (0, 0), 3, accent)]))
        story.append(Spacer(1, 8))
    if terms:
        story.append(Paragraph(_pdf_text("Terms: " + terms), small))
    # Signatures, aligned by count (see _signatures_table): 1 at the
    # left, 2 at the left and right, 3 at left, centre and right, 4 spread
    # evenly. The title, name and designation stay centred in respect to
    # the name inside each block. There are as many as the dept admin set
    # on the kind.
    story.append(Spacer(1, 12))
    _sig_table = _signatures_table(sigs, usable, font)
    if _sig_table is not None:
        story.append(_sig_table)
        story.append(Spacer(1, 24))
    # No footer text: the QR and share code are drawn in the page footer
    # at the bottom left (see _on_page) and the page number at the bottom
    # right, with nothing in between.
    def _on_page(canvas, _doc):
        # The watermark comes ONLY from the request's status: the grey
        # APPROVED seal when the last step in the chain approved, and the
        # grey REJECTED stamp as soon as any step rejects. Requests never
        # had a watermark before this build. hide_watermark (the PDF
        # download without a watermark) draws nothing at all.
        if not hide_watermark:
            if is_approved:
                try:
                    _seal = os.path.join(current_app.static_folder, "approved-seal-grey.png")
                    _sw = 5.5 * cm
                    canvas.drawImage(ImageReader(_seal), A4[0] - 1.4 * cm - _sw, 6.2 * cm, width=_sw, height=_sw, mask="auto")
                except Exception:
                    pass
            elif is_rejected:
                try:
                    _seal = os.path.join(current_app.static_folder, "rejected-stamp-grey.png")
                    _sw = 7.5 * cm
                    _sh = _sw * 369 / 612
                    canvas.drawImage(ImageReader(_seal), A4[0] - 1.4 * cm - _sw, 6.2 * cm, width=_sw, height=_sh, mask="auto")
                except Exception:
                    pass
        canvas.saveState(); canvas.setFont(font["regular"], 8); canvas.setFillColor(colors.HexColor("#506A7B"))
        canvas.drawRightString(A4[0] - 1.4 * cm, 0.8 * cm, f"Page {canvas.getPageNumber()}")
        if code:
            canvas.setFont(font["bold"], 9); canvas.setFillColor(colors.HexColor("#10283A"))
            canvas.drawString(1.4 * cm, 0.8 * cm, f"Share code: {code}")
            # Smaller QR (1.9 cm), directly on top of the share code, at
            # the bottom left corner of the page.
            if qr_url:
                try:
                    _q = io.BytesIO()
                    _segno.make(qr_url, error="m").save(_q, kind="png", scale=4, border=1)
                    _q.seek(0)
                    canvas.drawImage(ImageReader(_q), 1.4 * cm, 1.25 * cm, width=1.9 * cm, height=1.9 * cm, mask="auto")
                except Exception:
                    pass
        canvas.restoreState()
    doc.build(story, onFirstPage=_on_page, onLaterPages=_on_page)
    return buf.getvalue()


_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December"]

def _long_date(iso):
    """YYYY-MM-DD -> '16 November 2026' for the formal letter."""
    try:
        y, m, d = [int(p) for p in (iso or "").split("-")]
        return f"{d} {_MONTHS[m - 1]} {y}"
    except Exception:
        return iso or ""

def _times_text(value):
    """Escape for a Times (WinAnsi) paragraph: keep only characters the
    font can print, escape HTML, and turn newlines into line breaks."""
    text = "" if value is None else str(value)
    out = []
    for ch in text:
        try:
            ch.encode("cp1252")
            out.append(ch)
        except Exception:
            out.append("?")
    text = "".join(out)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")
