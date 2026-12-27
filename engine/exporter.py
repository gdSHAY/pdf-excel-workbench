from __future__ import annotations

import math
import re
from pathlib import Path
from typing import List, Literal, Optional, Tuple

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .models import JobData, PageResult

_STRICT_NUM_RE = re.compile(r"^-?(?:0|[1-9]\d*)(?:\.\d+)?$")
_COMMA_NUM_RE = re.compile(r"^-?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")

_THIN_BORDER_COLOR = "CBD5E1"
_DARK_HEADER_FILL = "1E293B"
_ZH_HEADER_FILL = "0F4C5C"
_ZH_GROUP_FILL = "0B3B48"
_ZH_BODY_FILL = "F6FBFC"
_ZH_SECTION_FILL = "E8F3F5"
_ZH_PREAMBLE_FILL = "F1F7F8"
_ZH_SUMMARY_FILL = "E0F2F1"
_SECTION_FILL = "F1F5F9"
_PREAMBLE_FILL = "F8FAFC"
_SUMMARY_FILL = "EFF6FF"
_META_FONT_COLOR = "334155"

_BORDER_CELL = Border(
    left=Side(style="thin", color=_THIN_BORDER_COLOR),
    right=Side(style="thin", color=_THIN_BORDER_COLOR),
    top=Side(style="thin", color=_THIN_BORDER_COLOR),
    bottom=Side(style="thin", color=_THIN_BORDER_COLOR),
)
_BORDER_HEADER = Border(
    left=Side(style="thin", color="334155"),
    right=Side(style="thin", color="334155"),
    top=Side(style="thin", color="0F172A"),
    bottom=Side(style="medium", color="0F172A"),
)
_BORDER_ZH_HEADER = Border(
    left=Side(style="thin", color="155E75"),
    right=Side(style="thin", color="155E75"),
    top=Side(style="thin", color="083344"),
    bottom=Side(style="medium", color="083344"),
)
_BORDER_SUMMARY = Border(
    left=Side(style="thin", color=_THIN_BORDER_COLOR),
    right=Side(style="thin", color=_THIN_BORDER_COLOR),
    top=Side(style="thin", color="1E293B"),
    bottom=Side(style="double", color="1E293B"),
)

_FONT_HEADER = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_FONT_META = Font(name="Calibri", size=10, bold=True, color=_META_FONT_COLOR)
_FONT_BODY = Font(name="Calibri", size=10, bold=False, color="0F172A")
_FONT_SECTION = Font(name="Calibri", size=10, bold=True, color="0F172A")
_FONT_SUMMARY = Font(name="Calibri", size=10, bold=True, color="0F172A")


def _convert_cell_value(raw: str, number_mode: Literal["smart", "text"]) -> Tuple[object, Optional[str], bool]:
    """Convert cell text into Excel value safely.

    Returns (excel_value, number_format, force_text).
    Never emits Excel formulas; preserves leading zeros, >15-digit numbers, and '=' prefixed text.
    """
    if raw is None:
        return "", None, True
    text = str(raw)
    if text == "":
        return "", None, True
    if number_mode == "text":
        return text, "@", True

    s = text.strip()
    # Never interpret formulas or leading-zero codes as numbers
    if s.startswith(("=", "+", "@")):
        return text, "@", True
    if re.match(r"^-?0\d+", s):
        return text, "@", True

    if _STRICT_NUM_RE.match(s) or _COMMA_NUM_RE.match(s):
        digits_only = re.sub(r"[^0-9]", "", s)
        if len(digits_only) > 15:
            return text, "@", True
        clean = s.replace(",", "")
        if "." in clean:
            val = float(clean)
            decs = len(clean.split(".")[1])
            fmt = f"#,##0.{'0' * min(decs, 4)}"
            return val, fmt, False
        val = int(clean)
        return val, "#,##0", False

    return text, "@", True


def _estimate_row_height(texts_and_widths: List[Tuple[str, float]], min_h: float = 19.0, line_h: float = 14.5) -> float:
    max_lines = 1
    for txt, col_w in texts_and_widths:
        if not txt:
            continue
        # Account for CJK characters being ~2x width
        eff_chars_per_line = max(8.0, col_w * 0.92)
        lines = 0
        for part in str(txt).split("\n"):
            visual_len = sum(1.85 if ord(ch) > 127 else 1.0 for ch in part)
            lines += max(1, math.ceil(visual_len / eff_chars_per_line))
        if lines > max_lines:
            max_lines = lines
    return max(min_h, round(max_lines * line_h + 6.0, 1))


def _auto_col_widths(page_list: List[PageResult], headers: List[str], roles: List[str]) -> List[float]:
    widths: List[float] = []
    for ci, hdr in enumerate(headers):
        role = roles[ci] if ci < len(roles) else "other"
        if role == "item":
            widths.append(9.0)
        elif role == "description":
            widths.append(56.0)
        elif role == "qty":
            widths.append(12.0)
        elif role == "unit":
            widths.append(10.0)
        elif role == "rate":
            widths.append(13.0)
        elif role == "amount":
            widths.append(15.0)
        else:
            w = max(12.0, min(36.0, len(hdr) + 6.0))
            widths.append(w)

    # Expand narrow non-description columns slightly if content is wider
    for p in page_list:
        for row in p.rows:
            for c in row.cells:
                if c.col >= len(widths):
                    continue
                role = roles[c.col] if c.col < len(roles) else "other"
                if role == "description":
                    continue
                vlen = sum(1.8 if ord(ch) > 127 else 1.0 for ch in c.text)
                if row.row_type == "item" and vlen + 3.0 > widths[c.col]:
                    widths[c.col] = min(42.0, round(vlen + 3.0, 1))
    return widths


def _write_cell(ws, row_idx: int, col_idx: int, raw: str, number_mode: Literal["smart", "text"], font: Font, fill: Optional[PatternFill], border: Border, role: str, is_header: bool = False):
    val, num_fmt, is_text = _convert_cell_value(raw, number_mode) if not is_header else (raw, "@", True)
    cell = ws.cell(row=row_idx, column=col_idx)
    cell.value = val
    if is_text:
        cell.data_type = "s"
    if num_fmt:
        cell.number_format = num_fmt
    cell.font = font
    if fill is not None:
        cell.fill = fill
    cell.border = border

    if is_header:
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    elif role in ("item", "unit"):
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    elif role in ("qty", "rate", "amount") and not is_text:
        cell.alignment = Alignment(horizontal="right", vertical="center", wrap_text=False)
    else:
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)


_META_HDR_FILL = "EEF2FF"
_META_HDR_ZH_FILL = "E6F4F6"
_META_FTR_FILL = "F8FAFC"
_META_FTR_ZH_FILL = "F1F7F8"
_FONT_META_HDR = Font(name="Calibri", size=10, bold=True, color="1E293B")
_FONT_META_FTR = Font(name="Calibri", size=9.5, italic=True, color="475569")


def _job_has_translation(pages: List[PageResult]) -> bool:
    for p in pages:
        if p.translated:
            return True
        if any(c.header_zh for c in p.columns):
            return True
        for r in p.rows:
            if any(cell.text_zh for cell in r.cells):
                return True
    return False


def _populate_sheet(
    ws,
    page: PageResult,
    number_mode: Literal["smart", "text"],
    include_meta: bool,
    bilingual: bool = False,
) -> None:
    headers = [c.header for c in page.columns]
    headers_zh = [c.header_zh or c.header for c in page.columns]
    roles = [c.role for c in page.columns]
    num_cols = max(1, len(headers))
    col_widths = _auto_col_widths([page], headers, roles)
    col_widths_zh = [max(w, 12.0 if roles[i] == "other" else w) for i, w in enumerate(col_widths)]
    sep_col = num_cols + 1
    zh_start_col = num_cols + 2

    for ci, w in enumerate(col_widths, 1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    if bilingual:
        ws.column_dimensions[get_column_letter(sep_col)].width = 2.8
        for ci, w in enumerate(col_widths_zh):
            ws.column_dimensions[get_column_letter(zh_start_col + ci)].width = w

    has_meta_hdr_rows = any(r.row_type == "meta_header" for r in page.rows)
    has_meta_ftr_rows = any(r.row_type == "meta_footer" for r in page.rows)

    cur_row = 1
    if include_meta and page.page_header_lines and not has_meta_hdr_rows:
        for i_line, meta_line in enumerate(page.page_header_lines):
            c = ws.cell(row=cur_row, column=1, value=meta_line)
            c.data_type = "s"
            c.font = _FONT_META
            c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            if num_cols > 1:
                ws.merge_cells(start_row=cur_row, start_column=1, end_row=cur_row, end_column=num_cols)
            if bilingual:
                zh_meta = (
                    page.page_header_lines_zh[i_line]
                    if i_line < len(page.page_header_lines_zh)
                    else meta_line
                )
                cz = ws.cell(row=cur_row, column=zh_start_col, value=zh_meta)
                cz.data_type = "s"
                cz.font = Font(name="Calibri", size=10, bold=True, color="0F4C5C")
                cz.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                if num_cols > 1:
                    ws.merge_cells(
                        start_row=cur_row,
                        start_column=zh_start_col,
                        end_row=cur_row,
                        end_column=zh_start_col + num_cols - 1,
                    )
            ws.row_dimensions[cur_row].height = 19.0
            cur_row += 1
        cur_row += 1  # clean spacer row

    hdr_fill = PatternFill(start_color=_DARK_HEADER_FILL, end_color=_DARK_HEADER_FILL, fill_type="solid")
    zh_grp_fill = PatternFill(start_color=_ZH_GROUP_FILL, end_color=_ZH_GROUP_FILL, fill_type="solid")
    zh_hdr_fill = PatternFill(start_color=_ZH_HEADER_FILL, end_color=_ZH_HEADER_FILL, fill_type="solid")

    if bilingual:
        g_orig = ws.cell(row=cur_row, column=1, value="原文清单 (Original)")
        g_orig.data_type = "s"
        g_orig.font = _FONT_HEADER
        g_orig.fill = hdr_fill
        g_orig.alignment = Alignment(horizontal="center", vertical="center")
        g_orig.border = _BORDER_HEADER
        if num_cols > 1:
            ws.merge_cells(start_row=cur_row, start_column=1, end_row=cur_row, end_column=num_cols)

        g_zh = ws.cell(row=cur_row, column=zh_start_col, value="中文翻译清单 (Chinese)")
        g_zh.data_type = "s"
        g_zh.font = _FONT_HEADER
        g_zh.fill = zh_grp_fill
        g_zh.alignment = Alignment(horizontal="center", vertical="center")
        g_zh.border = _BORDER_ZH_HEADER
        if num_cols > 1:
            ws.merge_cells(
                start_row=cur_row,
                start_column=zh_start_col,
                end_row=cur_row,
                end_column=zh_start_col + num_cols - 1,
            )
        ws.row_dimensions[cur_row].height = 22.0
        cur_row += 1

    # Table header row
    for ci, htxt in enumerate(headers, 1):
        _write_cell(ws, cur_row, ci, htxt, "text", _FONT_HEADER, hdr_fill, _BORDER_HEADER, roles[ci - 1], is_header=True)
    if bilingual:
        for ci, htxt_zh in enumerate(headers_zh):
            _write_cell(
                ws,
                cur_row,
                zh_start_col + ci,
                htxt_zh,
                "text",
                _FONT_HEADER,
                zh_hdr_fill,
                _BORDER_ZH_HEADER,
                roles[ci],
                is_header=True,
            )
    ws.row_dimensions[cur_row].height = 24.0
    ws.freeze_panes = f"A{cur_row + 1}"
    cur_row += 1

    # Table data rows
    sec_fill = PatternFill(start_color=_SECTION_FILL, end_color=_SECTION_FILL, fill_type="solid")
    pre_fill = PatternFill(start_color=_PREAMBLE_FILL, end_color=_PREAMBLE_FILL, fill_type="solid")
    sum_fill = PatternFill(start_color=_SUMMARY_FILL, end_color=_SUMMARY_FILL, fill_type="solid")
    zh_body_fill = PatternFill(start_color=_ZH_BODY_FILL, end_color=_ZH_BODY_FILL, fill_type="solid")
    zh_sec_fill = PatternFill(start_color=_ZH_SECTION_FILL, end_color=_ZH_SECTION_FILL, fill_type="solid")
    zh_pre_fill = PatternFill(start_color=_ZH_PREAMBLE_FILL, end_color=_ZH_PREAMBLE_FILL, fill_type="solid")
    zh_sum_fill = PatternFill(start_color=_ZH_SUMMARY_FILL, end_color=_ZH_SUMMARY_FILL, fill_type="solid")

    meta_hdr_fill = PatternFill(start_color=_META_HDR_FILL, end_color=_META_HDR_FILL, fill_type="solid")
    meta_hdr_zh_fill = PatternFill(start_color=_META_HDR_ZH_FILL, end_color=_META_HDR_ZH_FILL, fill_type="solid")
    meta_ftr_fill = PatternFill(start_color=_META_FTR_FILL, end_color=_META_FTR_FILL, fill_type="solid")
    meta_ftr_zh_fill = PatternFill(start_color=_META_FTR_ZH_FILL, end_color=_META_FTR_ZH_FILL, fill_type="solid")

    for r in page.rows:
        if not include_meta and r.row_type in ("meta_header", "meta_footer"):
            continue
        if r.row_type == "meta_header":
            font, fill, border, z_fill = _FONT_META_HDR, meta_hdr_fill, _BORDER_CELL, meta_hdr_zh_fill
        elif r.row_type == "meta_footer":
            font, fill, border, z_fill = _FONT_META_FTR, meta_ftr_fill, _BORDER_CELL, meta_ftr_zh_fill
        elif r.row_type == "section":
            font, fill, border, z_fill = _FONT_SECTION, sec_fill, _BORDER_CELL, zh_sec_fill
        elif r.row_type == "preamble":
            font, fill, border, z_fill = _FONT_BODY, pre_fill, _BORDER_CELL, zh_pre_fill
        elif r.row_type == "summary":
            font, fill, border, z_fill = _FONT_SUMMARY, sum_fill, _BORDER_SUMMARY, zh_sum_fill
        else:
            font, fill, border, z_fill = _FONT_BODY, None, _BORDER_CELL, zh_body_fill

        tw_pairs: List[Tuple[str, float]] = []
        for ci in range(num_cols):
            cell_txt = r.cells[ci].text if ci < len(r.cells) else ""
            _write_cell(ws, cur_row, ci + 1, cell_txt, number_mode, font, fill, border, roles[ci])
            tw_pairs.append((cell_txt, col_widths[ci]))
            if bilingual:
                cell_zh = (r.cells[ci].text_zh or r.cells[ci].text) if ci < len(r.cells) else ""
                _write_cell(ws, cur_row, zh_start_col + ci, cell_zh, number_mode, font, z_fill, border, roles[ci])
                tw_pairs.append((cell_zh, col_widths_zh[ci]))
        ws.row_dimensions[cur_row].height = _estimate_row_height(tw_pairs, min_h=20.0)
        cur_row += 1

    if include_meta and page.page_footer_lines and not has_meta_ftr_rows:
        cur_row += 1
        for i_line, fl in enumerate(page.page_footer_lines):
            c = ws.cell(row=cur_row, column=1, value=fl)
            c.data_type = "s"
            c.font = Font(name="Calibri", size=9, italic=True, color="64748B")
            c.alignment = Alignment(horizontal="center", vertical="center")
            if num_cols > 1:
                ws.merge_cells(start_row=cur_row, start_column=1, end_row=cur_row, end_column=num_cols)
            if bilingual:
                fl_zh = page.page_footer_lines_zh[i_line] if i_line < len(page.page_footer_lines_zh) else fl
                cz = ws.cell(row=cur_row, column=zh_start_col, value=fl_zh)
                cz.data_type = "s"
                cz.font = Font(name="Calibri", size=9, italic=True, color="0F4C5C")
                cz.alignment = Alignment(horizontal="center", vertical="center")
                if num_cols > 1:
                    ws.merge_cells(
                        start_row=cur_row,
                        start_column=zh_start_col,
                        end_row=cur_row,
                        end_column=zh_start_col + num_cols - 1,
                    )
            cur_row += 1

    ws.views.sheetView[0].showGridLines = True


def _populate_merged_sheet(
    ws,
    pages: List[PageResult],
    number_mode: Literal["smart", "text"],
    bilingual: bool = False,
    include_meta: bool = True,
) -> None:
    if not pages:
        return

    # Align columns by semantic role when compatible, else use widest page header set
    base_page = max(pages, key=lambda p: len(p.columns))
    table_cols = len(base_page.columns)
    orig_headers = [c.header for c in base_page.columns]
    zh_headers = [c.header_zh or c.header for c in base_page.columns]
    table_roles = [c.role for c in base_page.columns]

    base_headers = ["页码"] + orig_headers
    base_roles = ["item"] + table_roles
    col_widths = _auto_col_widths(pages, base_headers, base_roles)
    col_widths[0] = 8.0

    orig_start_col = 2
    sep_col = 2 + table_cols
    zh_start_col = 3 + table_cols

    for ci, w in enumerate(col_widths, 1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    if bilingual:
        ws.column_dimensions[get_column_letter(sep_col)].width = 2.8
        for ti in range(table_cols):
            ws.column_dimensions[get_column_letter(zh_start_col + ti)].width = col_widths[1 + ti]

    hdr_fill = PatternFill(start_color=_DARK_HEADER_FILL, end_color=_DARK_HEADER_FILL, fill_type="solid")
    zh_grp_fill = PatternFill(start_color=_ZH_GROUP_FILL, end_color=_ZH_GROUP_FILL, fill_type="solid")
    zh_hdr_fill = PatternFill(start_color=_ZH_HEADER_FILL, end_color=_ZH_HEADER_FILL, fill_type="solid")

    cur_row = 1
    if bilingual:
        # Row 1: Group banner row
        p_cell = ws.cell(row=1, column=1, value="页码")
        p_cell.data_type = "s"
        p_cell.font = _FONT_HEADER
        p_cell.fill = hdr_fill
        p_cell.alignment = Alignment(horizontal="center", vertical="center")
        p_cell.border = _BORDER_HEADER
        ws.merge_cells(start_row=1, start_column=1, end_row=2, end_column=1)

        g_orig = ws.cell(row=1, column=orig_start_col, value="原文清单 (Original)")
        g_orig.data_type = "s"
        g_orig.font = _FONT_HEADER
        g_orig.fill = hdr_fill
        g_orig.alignment = Alignment(horizontal="center", vertical="center")
        g_orig.border = _BORDER_HEADER
        if table_cols > 1:
            ws.merge_cells(
                start_row=1,
                start_column=orig_start_col,
                end_row=1,
                end_column=orig_start_col + table_cols - 1,
            )

        g_zh = ws.cell(row=1, column=zh_start_col, value="中文翻译清单 (Chinese)")
        g_zh.data_type = "s"
        g_zh.font = _FONT_HEADER
        g_zh.fill = zh_grp_fill
        g_zh.alignment = Alignment(horizontal="center", vertical="center")
        g_zh.border = _BORDER_ZH_HEADER
        if table_cols > 1:
            ws.merge_cells(
                start_row=1,
                start_column=zh_start_col,
                end_row=1,
                end_column=zh_start_col + table_cols - 1,
            )
        ws.row_dimensions[1].height = 22.0
        cur_row = 2

        for ti in range(table_cols):
            _write_cell(
                ws,
                2,
                orig_start_col + ti,
                orig_headers[ti],
                "text",
                _FONT_HEADER,
                hdr_fill,
                _BORDER_HEADER,
                table_roles[ti],
                is_header=True,
            )
            _write_cell(
                ws,
                2,
                zh_start_col + ti,
                zh_headers[ti],
                "text",
                _FONT_HEADER,
                zh_hdr_fill,
                _BORDER_ZH_HEADER,
                table_roles[ti],
                is_header=True,
            )
        ws.row_dimensions[2].height = 24.0
        ws.freeze_panes = "A3"
        cur_row = 3
    else:
        for ci, htxt in enumerate(base_headers, 1):
            _write_cell(ws, 1, ci, htxt, "text", _FONT_HEADER, hdr_fill, _BORDER_HEADER, base_roles[ci - 1], is_header=True)
        ws.row_dimensions[1].height = 24.0
        ws.freeze_panes = "A2"
        cur_row = 2

    sec_fill = PatternFill(start_color=_SECTION_FILL, end_color=_SECTION_FILL, fill_type="solid")
    pre_fill = PatternFill(start_color=_PREAMBLE_FILL, end_color=_PREAMBLE_FILL, fill_type="solid")
    sum_fill = PatternFill(start_color=_SUMMARY_FILL, end_color=_SUMMARY_FILL, fill_type="solid")
    zh_body_fill = PatternFill(start_color=_ZH_BODY_FILL, end_color=_ZH_BODY_FILL, fill_type="solid")
    zh_sec_fill = PatternFill(start_color=_ZH_SECTION_FILL, end_color=_ZH_SECTION_FILL, fill_type="solid")
    zh_pre_fill = PatternFill(start_color=_ZH_PREAMBLE_FILL, end_color=_ZH_PREAMBLE_FILL, fill_type="solid")
    zh_sum_fill = PatternFill(start_color=_ZH_SUMMARY_FILL, end_color=_ZH_SUMMARY_FILL, fill_type="solid")

    meta_hdr_fill = PatternFill(start_color=_META_HDR_FILL, end_color=_META_HDR_FILL, fill_type="solid")
    meta_hdr_zh_fill = PatternFill(start_color=_META_HDR_ZH_FILL, end_color=_META_HDR_ZH_FILL, fill_type="solid")
    meta_ftr_fill = PatternFill(start_color=_META_FTR_FILL, end_color=_META_FTR_FILL, fill_type="solid")
    meta_ftr_zh_fill = PatternFill(start_color=_META_FTR_ZH_FILL, end_color=_META_FTR_ZH_FILL, fill_type="solid")

    for p in pages:
        p_role_to_col = {}
        for col in p.columns:
            if col.role != "other" and col.role not in p_role_to_col:
                p_role_to_col[col.role] = col.index

        for r in p.rows:
            if not include_meta and r.row_type in ("meta_header", "meta_footer"):
                continue
            if r.row_type == "meta_header":
                font, fill, border, z_fill = _FONT_META_HDR, meta_hdr_fill, _BORDER_CELL, meta_hdr_zh_fill
            elif r.row_type == "meta_footer":
                font, fill, border, z_fill = _FONT_META_FTR, meta_ftr_fill, _BORDER_CELL, meta_ftr_zh_fill
            elif r.row_type == "section":
                font, fill, border, z_fill = _FONT_SECTION, sec_fill, _BORDER_CELL, zh_sec_fill
            elif r.row_type == "preamble":
                font, fill, border, z_fill = _FONT_BODY, pre_fill, _BORDER_CELL, zh_pre_fill
            elif r.row_type == "summary":
                font, fill, border, z_fill = _FONT_SUMMARY, sum_fill, _BORDER_SUMMARY, zh_sum_fill
            else:
                font, fill, border, z_fill = _FONT_BODY, None, _BORDER_CELL, zh_body_fill

            _write_cell(ws, cur_row, 1, str(p.page_num), "smart", font, fill, border, "item")
            tw_pairs: List[Tuple[str, float]] = [(str(p.page_num), col_widths[0])]
            for ti in range(table_cols):
                b_role = table_roles[ti]
                src_ci = p_role_to_col.get(b_role, ti) if b_role != "other" else ti
                txt = r.cells[src_ci].text if src_ci < len(r.cells) else ""
                _write_cell(ws, cur_row, orig_start_col + ti, txt, number_mode, font, fill, border, b_role)
                tw_pairs.append((txt, col_widths[1 + ti]))
                if bilingual:
                    txt_zh = (r.cells[src_ci].text_zh or r.cells[src_ci].text) if src_ci < len(r.cells) else ""
                    _write_cell(ws, cur_row, zh_start_col + ti, txt_zh, number_mode, font, z_fill, border, b_role)
                    tw_pairs.append((txt_zh, col_widths[1 + ti]))
            ws.row_dimensions[cur_row].height = _estimate_row_height(tw_pairs, min_h=20.0)
            cur_row += 1

    ws.views.sheetView[0].showGridLines = True


def export_job_to_xlsx(
    job: JobData,
    out_path: Path,
    images_dir: Optional[Path] = None,
    layout: Literal["per_page", "merged"] = "merged",
    number_mode: Literal["smart", "text"] = "smart",
    include_meta: bool = True,
    include_images: bool = False,
    bilingual: bool = True,
) -> Path:
    """Export JobData into a clean, formula-free, readable .xlsx workbook."""
    wb = Workbook()
    default_ws = wb.active
    effective_bilingual = bool(bilingual and _job_has_translation(job.pages))

    if layout == "merged":
        title = "中英对照汇总" if effective_bilingual else "提取汇总"
        ws = wb.create_sheet(title=title)
        _populate_merged_sheet(
            ws,
            job.pages,
            number_mode=number_mode,
            bilingual=effective_bilingual,
            include_meta=include_meta,
        )
    else:
        for p in job.pages:
            ws = wb.create_sheet(title=f"Page_{p.page_num}")
            _populate_sheet(ws, p, number_mode=number_mode, include_meta=include_meta, bilingual=effective_bilingual)

    if not wb.sheetnames or (len(wb.sheetnames) == 1 and wb.sheetnames[0] == default_ws.title):
        default_ws.title = "Empty"
    else:
        wb.remove(default_ws)

    if include_images and images_dir is not None:
        img_ws = wb.create_sheet(title="页面参照图")
        img_ws.views.sheetView[0].showGridLines = False
        anchor_row = 1
        for p in job.pages:
            png_path = images_dir / f"page_{p.page_num}.png"
            if not png_path.exists():
                continue
            xl_img = XLImage(str(png_path))
            # Fit cleanly within ~620px width
            target_w = 620.0
            ratio = target_w / max(1.0, xl_img.width)
            xl_img.width = int(xl_img.width * ratio)
            xl_img.height = int(xl_img.height * ratio)
            img_ws.add_image(xl_img, f"A{anchor_row}")
            anchor_row += max(12, math.ceil(xl_img.height / 20.0) + 2)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_path))
    return out_path
