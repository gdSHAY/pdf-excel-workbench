from __future__ import annotations

import re
import statistics
import uuid
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .models import BBox, CellData, ColumnSpec, RowType, TableRow, WordToken
from .text_tokens import join_tokens_text

HEADER_KEYWORDS = {
    "item": [r"^item$", r"^item\s*no\.?$", r"^no\.?$", r"^ref\.?$", r"^code$", r"^s/n$", r"^sn$", r"^序号$", r"^编号$", r"^项号$", r"^子目$"],
    "description": [r"^desc(ription)?$", r"^particulars$", r"^scope$", r"^work\s*description$", r"^name$", r"^名称$", r"^项目名称$", r"^工作内容$", r"^说明$", r"^摘要$", r"^规格$"],
    "qty": [r"^qty\.?$", r"^quantity$", r"^quant\.?$", r"^数量$", r"^工程量$"],
    "unit": [r"^unit$", r"^uom$", r"^单位$"],
    "rate": [r"^rate$", r"^unit\s*rate$", r"^unit\s*price$", r"^price$", r"^单价$", r"^综合单价$"],
    "amount": [r"^amount$", r"^total$", r"^sum$", r"^ext(ended)?$", r"^value$", r"^金额$", r"^合价$", r"^小计$", r"^总价$"],
}

SUMMARY_PATTERNS = [
    r"\btotal\s+for\b",
    r"\bcarried\s+to\b",
    r"\bbrought\s+forward\b",
    r"\bto\s+collection\b",
    r"\bto\s+summary\b",
    r"\bsub[-\s]?total\b",
    r"\bgrand\s+total\b",
    r"\bpage\s+total\b",
    r"合计",
    r"小计",
    r"总计",
    r"承前页",
    r"过次页",
]

FOOTER_CODE_PATTERNS = [
    r"^-?\s*\d{1,5}\s*-?$",
    r"^[a-z]{1,4}\s*\d{1,3}\s*/\s*\d{1,3}$",
    r"^page\s+\d+(\s+of\s+\d+)?$",
    r"^第\s*\d+\s*页(\s*共\s*\d+\s*页)?$",
]

ITEM_KEY_RE = re.compile(r"^(?:[A-Za-z]|[A-Za-z]\d+|\d{1,3}(?:\.\d{1,3}){0,3}[A-Za-z]?|\(?[A-Za-z0-9]{1,3}\)|[ivxlcdmIVXLCDM]{1,4}\.)$")


@dataclass
class VisualLine:
    tokens: List[WordToken] = field(default_factory=list)
    x0: float = 0.0
    y0: float = 0.0
    x1: float = 0.0
    y1: float = 0.0
    size: float = 10.0
    is_bold: bool = False

    def finalize(self) -> "VisualLine":
        self.tokens.sort(key=lambda t: t.x0)
        self.x0 = min(t.x0 for t in self.tokens)
        self.y0 = min(t.y0 for t in self.tokens)
        self.x1 = max(t.x1 for t in self.tokens)
        self.y1 = max(t.y1 for t in self.tokens)
        self.size = float(statistics.median(t.size for t in self.tokens))
        bold_chars = sum(len(t.text) for t in self.tokens if t.is_bold)
        total_chars = max(1, sum(len(t.text) for t in self.tokens))
        self.is_bold = (bold_chars / total_chars) >= 0.6
        return self

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @property
    def text(self) -> str:
        return join_tokens_text(self.tokens)


@dataclass
class HeaderCell:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    role: str = "other"


def infer_column_role(header_text: str) -> str:
    norm = re.sub(r"[^a-z0-9\u4e00-\u9fff/\s.]", "", header_text.strip().lower()).strip()
    if not norm:
        return "other"
    for role, patterns in HEADER_KEYWORDS.items():
        for pat in patterns:
            if re.match(pat, norm):
                return role
    # Soft substring fallback
    if any(k in norm for k in ("description", "particular", "名称", "说明", "内容")):
        return "description"
    if any(k in norm for k in ("quantity", "qty", "数量", "工程量")):
        return "qty"
    if any(k in norm for k in ("unit rate", "unit price", "rate", "price", "单价")):
        return "rate"
    if any(k in norm for k in ("amount", "total", "合价", "金额", "总价")):
        return "amount"
    if any(k in norm for k in ("unit", "uom", "单位")):
        return "unit"
    if any(k in norm for k in ("item", "序号", "编号", "项号")):
        return "item"
    return "other"


def _is_summary_text(text: str) -> bool:
    low = text.strip().lower()
    return any(re.search(pat, low) for pat in SUMMARY_PATTERNS)


def _is_footer_code(text: str) -> bool:
    low = text.strip().lower()
    return any(re.match(pat, low) for pat in FOOTER_CODE_PATTERNS)


def _is_all_caps_heading(text: str) -> bool:
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) < 3:
        return False
    upper_ratio = sum(1 for ch in letters if ch.isupper()) / len(letters)
    return upper_ratio >= 0.85 and len(text.split()) <= 10


def _median_token_size(tokens: List[WordToken]) -> float:
    if not tokens:
        return 10.0
    return float(statistics.median(t.size for t in tokens))


def group_into_visual_lines(tokens: List[WordToken], y_tol_ratio: float = 0.45) -> List[VisualLine]:
    if not tokens:
        return []
    med_sz = _median_token_size(tokens)
    sorted_toks = sorted(tokens, key=lambda t: (t.cy, t.x0))
    lines: List[VisualLine] = []

    for tok in sorted_toks:
        tol = max(2.2, y_tol_ratio * max(med_sz, tok.size))
        if lines and abs(tok.cy - lines[-1].cy) <= tol:
            lines[-1].tokens.append(tok)
            # Recompute running center lightly
            avg_cy = sum(t.cy for t in lines[-1].tokens) / len(lines[-1].tokens)
            lines[-1].y0 = min(t.y0 for t in lines[-1].tokens)
            lines[-1].y1 = max(t.y1 for t in lines[-1].tokens)
            _ = avg_cy
        else:
            vl = VisualLine(tokens=[tok], y0=tok.y0, y1=tok.y1, x0=tok.x0, x1=tok.x1, size=tok.size)
            lines.append(vl)

    return [ln.finalize() for ln in lines]


def _split_line_into_header_cells(line: VisualLine) -> List[HeaderCell]:
    toks = sorted(line.tokens, key=lambda t: t.x0)
    if not toks:
        return []
    gap_thresh = max(13.0, 1.4 * line.size)
    groups: List[List[WordToken]] = [[toks[0]]]
    for tok in toks[1:]:
        gap = tok.x0 - groups[-1][-1].x1
        if gap >= gap_thresh:
            groups.append([tok])
        else:
            groups[-1].append(tok)
    cells: List[HeaderCell] = []
    for g in groups:
        txt = join_tokens_text(g)
        cells.append(
            HeaderCell(
                text=txt,
                x0=min(t.x0 for t in g),
                y0=min(t.y0 for t in g),
                x1=max(t.x1 for t in g),
                y1=max(t.y1 for t in g),
                role=infer_column_role(txt),
            )
        )
    return cells


def _spans_disjoint(cells_a: List[HeaderCell], cells_b: List[HeaderCell], pad: float = 2.0) -> bool:
    for a in cells_a:
        for b in cells_b:
            if not (a.x1 + pad <= b.x0 or b.x1 + pad <= a.x0):
                return False
    return True


def _score_header_cells(cells: List[HeaderCell]) -> float:
    if len(cells) < 2:
        return -10.0
    score = 0.0
    matched_roles = set()
    pure_num = 0
    long_cells = 0
    for c in cells:
        if c.role != "other":
            matched_roles.add(c.role)
            score += 4.5
        if re.match(r"^-?\d[\d,.\s]*$", c.text.strip()):
            pure_num += 1
        if len(c.text.split()) >= 5:
            long_cells += 1
    score += len(cells) * 1.2
    score += len(matched_roles) * 2.0
    score -= pure_num * 5.0
    score -= long_cells * 3.0
    return score


def detect_header_band(
    lines: List[VisualLine], page_height: float
) -> Tuple[Optional[List[HeaderCell]], Optional[BBox], int, int]:
    """Detect a single-line or disjoint multi-line table header band.

    Returns (sorted_header_cells, header_bbox, start_line_idx, end_line_idx_exclusive).
    """
    if not lines:
        return None, None, -1, 0

    best_score = 4.0
    best_result: Tuple[Optional[List[HeaderCell]], Optional[BBox], int, int] = (None, None, -1, 0)

    max_y = page_height * 0.45
    for i, ln in enumerate(lines):
        if ln.y0 > max_y:
            break
        cells_a = _split_line_into_header_cells(ln)
        if len(cells_a) < 2:
            continue

        # Check single-line header
        sc_a = _score_header_cells(cells_a)
        if sc_a > best_score:
            best_score = sc_a
            sorted_a = sorted(cells_a, key=lambda c: c.x0)
            hb = BBox(
                x0=round(min(c.x0 for c in sorted_a), 2),
                y0=round(min(c.y0 for c in sorted_a), 2),
                x1=round(max(c.x1 for c in sorted_a), 2),
                y1=round(max(c.y1 for c in sorted_a), 2),
            )
            best_result = (sorted_a, hb, i, i + 1)

        # Check 2-line disjoint header merge (e.g., Page 1: ITEM DESC QTY UNIT / RATE AMOUNT)
        if i + 1 < len(lines):
            ln_next = lines[i + 1]
            line_h = max(ln.y1 - ln.y0, ln.size, 8.0)
            v_gap = ln_next.y0 - ln.y1
            size_ok = abs(ln_next.size - ln.size) <= 2.5
            if size_ok and -2.0 <= v_gap <= 2.2 * line_h:
                cells_b = _split_line_into_header_cells(ln_next)
                # Merge only if next line looks like continuation header labels (disjoint x, short, keyword-rich or all-caps)
                if cells_b and _spans_disjoint(cells_a, cells_b, pad=2.0):
                    b_non_num = all(not re.match(r"^-?\d[\d,.\s]*$", c.text.strip()) for c in cells_b)
                    b_short = all(len(c.text.split()) <= 3 for c in cells_b)
                    b_has_role = any(c.role != "other" for c in cells_b)
                    if b_non_num and b_short and b_has_role:
                        merged = sorted(cells_a + cells_b, key=lambda c: c.x0)
                        sc_m = _score_header_cells(merged) + 0.5
                        if sc_m > best_score:
                            best_score = sc_m
                            hb = BBox(
                                x0=round(min(c.x0 for c in merged), 2),
                                y0=round(min(c.y0 for c in merged), 2),
                                x1=round(max(c.x1 for c in merged), 2),
                                y1=round(max(c.y1 for c in merged), 2),
                            )
                            best_result = (merged, hb, i, i + 2)

    return best_result


def split_body_and_footer(
    body_lines: List[VisualLine], page_height: float
) -> Tuple[List[VisualLine], List[VisualLine]]:
    """Separate genuine table body (including summary rows) from isolated page footer lines."""
    if not body_lines:
        return [], []

    med_line_h = float(statistics.median(max(8.0, ln.y1 - ln.y0) for ln in body_lines))
    summary_indices = [idx for idx, ln in enumerate(body_lines) if _is_summary_text(ln.text)]
    footer_start = len(body_lines)

    # Lines strictly below the last summary line with a clear vertical gap are page footers.
    if summary_indices:
        last_sum = summary_indices[-1]
        sum_y1 = body_lines[last_sum].y1
        for idx in range(last_sum + 1, len(body_lines)):
            ln = body_lines[idx]
            # Wait: skip immediate wrapped continuation of summary (e.g., "TOTAL FOR ... / SUMMARY")
            gap = ln.y0 - body_lines[idx - 1].y1
            if idx == last_sum + 1 and gap <= 0.7 * med_line_h and _is_all_caps_heading(ln.text):
                continue
            if ln.y0 - sum_y1 >= max(8.0, 0.85 * med_line_h):
                if ln.y0 >= page_height * 0.72 or _is_footer_code(ln.text) or (ln.size + 0.5 < body_lines[last_sum].size):
                    footer_start = idx
                    break

    # Also check trailing isolated page number / code lines in bottom 12% of page.
    if footer_start == len(body_lines):
        idx = len(body_lines) - 1
        while idx >= 0:
            ln = body_lines[idx]
            if ln.y0 >= page_height * 0.87 and _is_footer_code(ln.text):
                footer_start = idx
                idx -= 1
            else:
                break

    return body_lines[:footer_start], body_lines[footer_start:]


def _infer_valleys_no_header(tokens: List[WordToken], page_width: float) -> List[float]:
    """Fallback 1D x-projection valley detection when a page has no explicit header band."""
    if not tokens:
        return []
    w_bins = max(1, int(page_width) + 2)
    occ = [0] * w_bins
    for t in tokens:
        if (t.x1 - t.x0) > page_width * 0.55:
            continue
        a = max(0, int(t.x0))
        b = min(w_bins - 1, int(t.x1))
        for x in range(a, b + 1):
            occ[x] += 1

    occupied = [x for x, v in enumerate(occ) if v > 0]
    if not occupied:
        return []
    left_x, right_x = occupied[0], occupied[-1]

    # Collect zero-occupancy valleys >= 14pt wide inside content bounds.
    valleys: List[Tuple[int, int]] = []
    start = None
    for x in range(left_x, right_x + 1):
        if occ[x] == 0:
            if start is None:
                start = x
        else:
            if start is not None and (x - start) >= 14:
                valleys.append((start, x))
            start = None

    return [round((a + b) / 2.0, 2) for a, b in valleys]


def compute_column_specs(
    header_cells: Optional[List[HeaderCell]],
    body_lines: List[VisualLine],
    page_width: float,
    custom_dividers: Optional[List[float]] = None,
) -> List[ColumnSpec]:
    """Compute column boundaries [x0, x1] using custom dividers, header-guided gutters, or projection valleys."""
    # Gather body tokens excluding summary lines so long total text doesn't bridge gutters.
    data_tokens: List[WordToken] = []
    for ln in body_lines:
        if _is_summary_text(ln.text):
            continue
        data_tokens.extend(ln.tokens)

    # Case 1: User-dragged custom column dividers
    if custom_dividers is not None:
        divs = sorted(d for d in custom_dividers if 5.0 < d < page_width - 5.0)
        bounds = [0.0] + divs + [round(page_width, 2)]
        num_cols = len(bounds) - 1
        specs: List[ColumnSpec] = []
        for idx in range(num_cols):
            bx0, bx1 = bounds[idx], bounds[idx + 1]
            # Map header text if available
            matched_hdr = []
            if header_cells:
                for hc in header_cells:
                    hcx = (hc.x0 + hc.x1) / 2.0
                    if bx0 <= hcx < bx1 or (idx == num_cols - 1 and hcx >= bx0):
                        matched_hdr.append(hc.text)
            hdr_text = " ".join(matched_hdr).strip() or f"Col {idx + 1}"
            role = infer_column_role(hdr_text)
            specs.append(ColumnSpec(index=idx, header=hdr_text, x0=round(bx0, 2), x1=round(bx1, 2), role=role))
        return specs

    # Case 2: No header detected — infer purely from whitespace valleys
    if not header_cells:
        valleys = _infer_valleys_no_header(data_tokens, page_width)
        bounds = [0.0] + valleys + [round(page_width, 2)]
        return [
            ColumnSpec(index=i, header=f"Col {i + 1}", x0=round(bounds[i], 2), x1=round(bounds[i + 1], 2), role="other")
            for i in range(len(bounds) - 1)
        ]

    # Case 3: Header-guided occupancy gutter detection
    w_bins = max(1, int(page_width) + 2)
    occ = [0] * w_bins
    for t in data_tokens:
        # Ignore full-width lines if any
        if (t.x1 - t.x0) > page_width * 0.65:
            continue
        a = max(0, int(t.x0))
        b = min(w_bins - 1, int(t.x1))
        for x in range(a, b + 1):
            occ[x] += 1

    def find_zero_valleys(lo: float, hi: float, min_w: int = 5) -> List[Tuple[int, int]]:
        il = max(0, int(lo))
        ih = min(w_bins - 1, int(hi))
        if il >= ih:
            return []
        res: List[Tuple[int, int]] = []
        st = None
        for x in range(il, ih + 1):
            if occ[x] == 0:
                if st is None:
                    st = x
            else:
                if st is not None and (x - st) >= min_w:
                    res.append((st, x))
                st = None
        if st is not None and (ih + 1 - st) >= min_w:
            res.append((st, ih + 1))
        return res

    # Also find floating-point exact zero valleys (critical when a narrow 3-4pt gap separates
    # DESCRIPTION text ending at 353.2 and QTY numbers starting at 357.4 — integer binning shrinks it!).
    def find_exact_zero_gap(lo: float, hi: float, min_w: float = 3.0) -> List[Tuple[float, float]]:
        spans = sorted(
            [(t.x0, t.x1) for t in data_tokens if (t.x1 - t.x0) <= page_width * 0.65 and t.x1 >= lo and t.x0 <= hi],
            key=lambda s: s[0],
        )
        if not spans:
            return []
        merged: List[List[float]] = []
        for s0, s1 in spans:
            if merged and s0 <= merged[-1][1] + 0.05:
                merged[-1][1] = max(merged[-1][1], s1)
            else:
                merged.append([s0, s1])
        gaps: List[Tuple[float, float]] = []
        for (a0, a1), (b0, b1) in zip(merged, merged[1:]):
            if b0 - a1 >= min_w and a1 >= lo - 2.0 and b0 <= hi + 2.0:
                gaps.append((a1, b0))
        return gaps

    dividers: List[float] = []
    n = len(header_cells)
    for i in range(n - 1):
        h_cur = header_cells[i]
        h_nxt = header_cells[i + 1]
        hdr_mid = (h_cur.x1 + h_nxt.x0) / 2.0
        prev_div = dividers[-1] if dividers else 0.0

        # Check if there is ANY body occupancy near the next header / trailing side
        has_occ_right = any(occ[x] > 0 for x in range(max(0, int(h_nxt.x0 - 20)), min(w_bins, int(h_nxt.x1 + 25))))
        has_occ_left = any(occ[x] > 0 for x in range(max(0, int(h_cur.x0 - 20)), min(w_bins, int(h_cur.x1 + 25))))

        chosen: Optional[float] = None

        if i == 0 and (h_cur.role == "item" or (h_nxt.role == "description")):
            # For ITEM | DESCRIPTION, body text for DESCRIPTION typically starts well LEFT of the
            # centered "DESCRIPTION" label, while ITEM letters sit compactly on the left.
            # Search from H_0.x0 + 2 up to H_1.x0 and pick the RIGHTMOST clear valley (>= 6pt)
            # that actually has body text to its left!
            search_lo = max(prev_div + 4.0, h_cur.x0 + 2.0)
            search_hi = max(search_lo + 10.0, h_nxt.x0)
            valleys = find_zero_valleys(search_lo, search_hi, min_w=6)
            valid = [v for v in valleys if any(occ[x] > 0 for x in range(max(0, int(prev_div)), v[0]))]
            if valid:
                # Choose the valley immediately before the main left edge of DESCRIPTION body
                chosen = (valid[-1][0] + valid[-1][1]) / 2.0
            elif valleys:
                chosen = (valleys[-1][0] + valleys[-1][1]) / 2.0
        else:
            # General column boundary (including DESCRIPTION | QTY | UNIT | RATE | AMOUNT)
            if not has_occ_right and (i >= 1):
                # Trailing column has zero body text (e.g., empty RATE / AMOUNT)
                chosen = hdr_mid
            else:
                # Search between H_cur center/x0 and H_nxt.x1 for clean zero-occupancy gutter
                if h_cur.role == "description":
                    search_lo = max(prev_div + 40.0, h_cur.x1)
                else:
                    search_lo = max(prev_div + 8.0, h_cur.x0 + 2.0)
                search_hi = min(page_width - 2.0, h_nxt.x1)
                valleys = find_zero_valleys(search_lo, search_hi, min_w=4)
                if valleys:
                    best_v = None
                    best_v_score = -1e9
                    for v0, v1 in valleys:
                        vw = v1 - v0
                        vmid = (v0 + v1) / 2.0
                        left_occ = any(occ[x] > 0 for x in range(max(0, int(prev_div)), v0))
                        right_occ = any(occ[x] > 0 for x in range(v1, min(w_bins, int(h_nxt.x1 + 35))))
                        sc = vw * 1.4 - abs(vmid - hdr_mid) * 0.30
                        if left_occ and right_occ:
                            sc += 18.0
                        if h_cur.role == "description" and vmid < h_nxt.x0:
                            sc += 14.0
                        if v0 <= hdr_mid <= v1:
                            sc += 12.0
                        if sc > best_v_score:
                            best_v_score = sc
                            best_v = (v0, v1)
                    if best_v is not None:
                        chosen = (best_v[0] + best_v[1]) / 2.0
                if h_cur.role == "description" and h_nxt.role == "qty":
                    # Scan exact floating-point zero gaps (even 3.0–4.5pt) to reliably separate
                    # wide DESCRIPTION text from compact numeric QTY clusters!
                    hdr_cx = (h_nxt.x0 + h_nxt.x1) / 2.0
                    exact_gaps = find_exact_zero_gap(max(prev_div + 40.0, h_cur.x1), min(page_width - 2.0, h_nxt.x1 + 5.0), min_w=3.0)
                    compact_hits = []
                    for g0, g1 in exact_gaps:
                        # Inspect the immediately following contiguous token cluster starting at g1
                        right_spans = sorted(
                            [(t.x0, t.x1, t.cx, t.text) for t in data_tokens if t.x0 >= g1 - 0.5 and (t.x1 - t.x0) <= page_width * 0.65],
                            key=lambda s: s[0],
                        )
                        if not right_spans:
                            continue
                        cl_start = right_spans[0][0]
                        cl_end = right_spans[0][1]
                        cl_toks = [right_spans[0]]
                        for sp in right_spans[1:]:
                            if sp[0] <= cl_end + 1.0:
                                cl_end = max(cl_end, sp[1])
                                cl_toks.append(sp)
                            else:
                                break
                        cw = cl_end - cl_start
                        ccx = (cl_start + cl_end) / 2.0
                        if 2.0 <= cw <= 42.0 and abs(ccx - hdr_cx) <= 28.0:
                            num_ratio = sum(1 for sp in cl_toks if re.match(r"^-?[\d,]+(?:\.\d+)?$", sp[3].strip())) / max(1, len(cl_toks))
                            if num_ratio >= 0.5:
                                compact_hits.append((abs(ccx - hdr_cx), g1 - g0, (g0 + g1) / 2.0))
                    if compact_hits:
                        compact_hits.sort(key=lambda x: (x[0] > 18.0, x[0], -x[1]))
                        chosen = compact_hits[0][2]

        if chosen is None or (not has_occ_left and not has_occ_right):
            chosen = hdr_mid

        # Enforce strictly increasing dividers
        if dividers and chosen <= dividers[-1] + 6.0:
            chosen = max(hdr_mid, dividers[-1] + 10.0)
        dividers.append(round(chosen, 2))

    bounds = [0.0] + dividers + [round(page_width, 2)]
    specs = []
    for i, hc in enumerate(header_cells):
        specs.append(
            ColumnSpec(
                index=i,
                header=hc.text,
                x0=round(bounds[i], 2),
                x1=round(bounds[i + 1], 2),
                role=hc.role,
            )
        )
    return specs


@dataclass
class ColLine:
    col: int
    tokens: List[WordToken]
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    is_bold: bool
    text: str

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0


def _assign_col(token: WordToken, columns: List[ColumnSpec]) -> int:
    cx = token.cx
    for col in columns:
        if col.x0 <= cx < col.x1:
            return col.index
    if cx < columns[0].x0:
        return 0
    return columns[-1].index


def _build_col_lines(body_lines: List[VisualLine], columns: List[ColumnSpec]) -> List[ColLine]:
    """Split visual lines into per-column text fragments (preserving vertical accuracy)."""
    col_lines: List[ColLine] = []
    for vl in body_lines:
        by_col: dict[int, List[WordToken]] = {}
        for tok in vl.tokens:
            ci = _assign_col(tok, columns)
            by_col.setdefault(ci, []).append(tok)
        for ci, toks in sorted(by_col.items()):
            toks.sort(key=lambda t: t.x0)
            txt = join_tokens_text(toks)
            if not txt:
                continue
            bold_chars = sum(len(t.text) for t in toks if t.is_bold)
            total_chars = max(1, sum(len(t.text) for t in toks))
            col_lines.append(
                ColLine(
                    col=ci,
                    tokens=toks,
                    x0=min(t.x0 for t in toks),
                    y0=min(t.y0 for t in toks),
                    x1=max(t.x1 for t in toks),
                    y1=max(t.y1 for t in toks),
                    size=float(statistics.median(t.size for t in toks)),
                    is_bold=(bold_chars / total_chars) >= 0.6,
                    text=txt,
                )
            )
    col_lines.sort(key=lambda cl: (cl.y0, cl.col, cl.x0))
    return col_lines


def _primary_desc_col(columns: List[ColumnSpec]) -> int:
    for c in columns:
        if c.role == "description":
            return c.index
    # Fallback: widest column (excluding last narrow cols if obvious)
    return max(columns, key=lambda c: c.x1 - c.x0).index


def _is_item_key(text: str) -> bool:
    t = text.strip()
    if not t or len(t) > 10:
        return False
    return bool(ITEM_KEY_RE.match(t))


def _assemble_row(
    row_type: RowType,
    frags: List[ColLine],
    num_cols: int,
    anchor_y0: Optional[float] = None,
) -> TableRow:
    by_col: dict[int, List[ColLine]] = {}
    for f in frags:
        by_col.setdefault(f.col, []).append(f)

    cells: List[CellData] = []
    y0_positions: List[float] = []
    for ci in range(num_cols):
        cfrags = sorted(by_col.get(ci, []), key=lambda f: (f.y0, f.x0))
        if not cfrags:
            cells.append(CellData(col=ci, text=""))
            continue
        all_toks: List[WordToken] = []
        for f in cfrags:
            all_toks.extend(f.tokens)
        text_parts = [f.text for f in cfrags if f.text.strip()]
        merged_text = re.sub(r"[ \t]+", " ", " ".join(text_parts)).strip()
        # Re-clean space before punctuation joined across line wraps
        merged_text = re.sub(r"\s+([,.;:?!])", r"\1", merged_text)
        bb = BBox(
            x0=round(min(f.x0 for f in cfrags), 2),
            y0=round(min(f.y0 for f in cfrags), 2),
            x1=round(max(f.x1 for f in cfrags), 2),
            y1=round(max(f.y1 for f in cfrags), 2),
        )
        min_conf = min(t.conf for t in all_toks) if all_toks else 1.0
        src = "ocr" if any(t.source == "ocr" for t in all_toks) else "pdf_text"
        staggered = False
        if anchor_y0 is not None and abs(bb.y0 - anchor_y0) > 6.5:
            staggered = True
        y0_positions.append(bb.y0)
        cells.append(
            CellData(
                col=ci,
                text=merged_text,
                bbox=bb,
                conf=round(min_conf, 4),
                source=src,
                staggered=staggered,
            )
        )

    all_boxes = [c.bbox for c in cells if c.bbox is not None]
    row_bbox = None
    if all_boxes:
        row_bbox = BBox(
            x0=round(min(b.x0 for b in all_boxes), 2),
            y0=round(min(b.y0 for b in all_boxes), 2),
            x1=round(max(b.x1 for b in all_boxes), 2),
            y1=round(max(b.y1 for b in all_boxes), 2),
        )
    spread = round(max(y0_positions) - min(y0_positions), 2) if len(y0_positions) >= 2 else 0.0
    notes: List[str] = []
    if row_type == "item" and spread > 8.0:
        notes.append(f"该行存在纵向错位排版（跨度 {spread:.1f}pt），已自动按项号区间归并")

    return TableRow(
        id=f"r-{uuid.uuid4().hex[:8]}",
        row_type=row_type,
        cells=cells,
        bbox=row_bbox,
        vertical_spread=spread,
        notes=notes,
    )


def _group_preamble_or_section_frags(frags: List[ColLine], line_h: float) -> List[Tuple[RowType, List[ColLine]]]:
    """Split non-item region fragments into crisp section heading rows and preamble rows."""
    if not frags:
        return []
    frags = sorted(frags, key=lambda f: (f.y0, f.col, f.x0))
    groups: List[Tuple[RowType, List[ColLine]]] = []

    def is_heading(f: ColLine) -> bool:
        return f.is_bold or _is_all_caps_heading(f.text)

    for f in frags:
        if _is_summary_text(f.text):
            groups.append(("summary", [f]))
            continue

        rtype: RowType = "section" if is_heading(f) else "preamble"

        if not groups:
            groups.append((rtype, [f]))
            continue

        prev_type, prev_list = groups[-1]
        prev_last = prev_list[-1]
        gap = f.y0 - prev_last.y1

        # Same visual baseline across columns (e.g., summary label + amount on same row)
        if abs(f.cy - prev_last.cy) <= max(4.0, 0.5 * line_h):
            prev_list.append(f)
            continue

        if prev_type == "summary" and gap <= 1.4 * line_h and not is_heading(f):
            prev_list.append(f)
            continue

        # Merge wrapped bold sentences (e.g., "Gypsum Board to BS1230 or other equal and / approved"
        # or "Prepare surfaces and apply undercoat...").
        # Keep distinct ALL-CAPS short headings (e.g., ELEMENT NO. 4 / FINISHES / INTERNAL FINISHES) separate!
        if prev_type == "section" and rtype == "section" and gap <= 0.9 * line_h:
            prev_text = prev_last.text
            both_short_caps = _is_all_caps_heading(prev_text) and _is_all_caps_heading(f.text) and len(prev_text) < 28
            if not both_short_caps and (len(prev_text) >= 28 or not _is_all_caps_heading(f.text)):
                prev_list.append(f)
                continue

        # Merge consecutive wrapped preamble description lines with tight spacing
        if prev_type == "preamble" and rtype == "preamble" and gap <= 1.1 * line_h:
            prev_list.append(f)
            continue

        groups.append((rtype, [f]))

    return groups


def reconstruct_logical_rows(body_lines: List[VisualLine], columns: List[ColumnSpec]) -> List[TableRow]:
    """Reconstruct logical rows handling item bands, staggered numeric values, headings, and totals."""
    if not body_lines or not columns:
        return []

    num_cols = len(columns)
    desc_col = _primary_desc_col(columns)
    col_lines = _build_col_lines(body_lines, columns)
    if not col_lines:
        return []

    med_h = float(statistics.median(max(8.0, f.y1 - f.y0) for f in col_lines))

    # Determine if column 0 is an item-key anchor column (BOQ / line-item style)
    col0_frags = [f for f in col_lines if f.col == 0]
    item_anchors = [f for f in col0_frags if _is_item_key(f.text)]
    has_item_anchors = (
        len(columns) >= 2
        and desc_col != 0
        and len(item_anchors) >= 2
        and (columns[0].role == "item" or len(item_anchors) / max(1, len(col0_frags)) >= 0.65)
    )

    if not has_item_anchors:
        return _reconstruct_generic_rows(col_lines, columns, desc_col, med_h)

    # Build ordered structural boundaries:
    # 1. Every item anchor (col 0)
    # 2. Bold or ALL-CAPS standalone heading lines in desc_col (not sharing baseline with item anchor)
    # 3. Summary/total lines
    item_anchors.sort(key=lambda f: f.y0)
    anchor_y_set = [a.y0 for a in item_anchors]

    def near_anchor_y(y0: float) -> bool:
        return any(abs(y0 - ay) <= 3.5 for ay in anchor_y_set)

    # Detect heading and summary boundary y-positions
    boundaries: List[Tuple[float, str, Optional[ColLine]]] = []
    for a in item_anchors:
        boundaries.append((a.y0, "item", a))

    for f in col_lines:
        if f.col == desc_col:
            if _is_summary_text(f.text):
                boundaries.append((f.y0, "summary", f))
            elif (f.is_bold or _is_all_caps_heading(f.text)) and not near_anchor_y(f.y0):
                boundaries.append((f.y0, "section", f))

    boundaries.sort(key=lambda b: (b[0], 0 if b[1] == "item" else 1))
    # Drop section boundaries that are immediate wrapped continuations of a preceding summary line
    # (e.g., "TOTAL FOR FLOOR FINISHES CARRIED TO" / "SUMMARY").
    cleaned_boundaries: List[Tuple[float, str, Optional[ColLine]]] = []
    for b in boundaries:
        if (
            b[1] == "section"
            and cleaned_boundaries
            and cleaned_boundaries[-1][1] == "summary"
            and 0 <= b[0] - cleaned_boundaries[-1][0] <= 2.4 * med_h
        ):
            continue
        cleaned_boundaries.append(b)
    boundaries = cleaned_boundaries

    # Build clean non-overlapping bands in y-order.
    # Consecutive section boundaries are merged into a single non-item band so headings/preambles
    # are grouped cleanly by _group_preamble_or_section_frags.
    rows: List[TableRow] = []

    def band_top(y: float) -> float:
        return y - 2.6

    # Collect fragments strictly before the very first boundary (e.g., top-of-page section title / preamble)
    first_b_y = boundaries[0][0]
    lead_frags = [f for f in col_lines if f.y0 < band_top(first_b_y)]
    if lead_frags:
        for rt, grp in _group_preamble_or_section_frags(lead_frags, med_h):
            rows.append(_assemble_row(rt, grp, num_cols))

    # Track which fragments have been consumed so zero text is duplicated or dropped!
    consumed_ids = {id(f) for f in lead_frags}

    i = 0
    while i < len(boundaries):
        b_y, b_kind, b_frag = boundaries[i]
        if b_kind == "item":
            # Active item band runs until the next boundary of ANY type (item, section, summary)
            y_start = band_top(b_y)
            if i + 1 < len(boundaries):
                y_end = band_top(boundaries[i + 1][0])
            else:
                y_end = 1e9
            band_frags = [f for f in col_lines if id(f) not in consumed_ids and y_start <= f.y0 < y_end]
            for f in band_frags:
                consumed_ids.add(id(f))
            if band_frags:
                rows.append(_assemble_row("item", band_frags, num_cols, anchor_y0=b_y))
            i += 1
        elif b_kind == "summary":
            y_start = band_top(b_y)
            j = i + 1
            while j < len(boundaries) and boundaries[j][1] == "summary" and boundaries[j][0] - boundaries[j - 1][0] <= 1.8 * med_h:
                j += 1
            y_end = band_top(boundaries[j][0]) if j < len(boundaries) else 1e9
            band_frags = [f for f in col_lines if id(f) not in consumed_ids and y_start <= f.y0 < y_end]
            for f in band_frags:
                consumed_ids.add(id(f))
            if band_frags:
                rows.append(_assemble_row("summary", band_frags, num_cols, anchor_y0=b_y))
            i = j
        else:
            # Non-item section/preamble band: absorb consecutive section boundaries until next item/summary
            j = i + 1
            while j < len(boundaries) and boundaries[j][1] == "section":
                j += 1
            y_start = band_top(b_y)
            y_end = band_top(boundaries[j][0]) if j < len(boundaries) else 1e9
            band_frags = [f for f in col_lines if id(f) not in consumed_ids and y_start <= f.y0 < y_end]
            for f in band_frags:
                consumed_ids.add(id(f))
            if band_frags:
                for rt, grp in _group_preamble_or_section_frags(band_frags, med_h):
                    rows.append(_assemble_row(rt, grp, num_cols))
            i = j

    # Safety net: guarantee no fragment is ever dropped.
    leftovers = [f for f in col_lines if id(f) not in consumed_ids]
    if leftovers:
        for rt, grp in _group_preamble_or_section_frags(leftovers, med_h):
            rows.append(_assemble_row(rt, grp, num_cols))

    return rows


def _reconstruct_generic_rows(
    col_lines: List[ColLine],
    columns: List[ColumnSpec],
    desc_col: int,
    med_h: float,
) -> List[TableRow]:
    """Generic borderless row clustering for tables without an item-key anchor column."""
    num_cols = len(columns)
    sorted_fl = sorted(col_lines, key=lambda f: (f.cy, f.col))
    clusters: List[List[ColLine]] = []
    for f in sorted_fl:
        if clusters:
            avg_cy = sum(x.cy for x in clusters[-1]) / len(clusters[-1])
            if abs(f.cy - avg_cy) <= max(3.5, 0.55 * med_h):
                clusters[-1].append(f)
                continue
        clusters.append([f])

    # Merge wrapped continuation lines inside the primary text column.
    merged: List[List[ColLine]] = []
    for cl in clusters:
        cols_present = {f.col for f in cl}
        line_text = " ".join(f.text for f in cl)
        is_sum = _is_summary_text(line_text)
        is_head = any(f.is_bold or _is_all_caps_heading(f.text) for f in cl)

        if merged and cols_present == {desc_col} and not is_sum and not is_head:
            prev = merged[-1]
            prev_text = " ".join(f.text for f in prev)
            prev_y1 = max(f.y1 for f in prev)
            cur_y0 = min(f.y0 for f in cl)
            if not _is_summary_text(prev_text) and (cur_y0 - prev_y1) <= 1.45 * med_h:
                prev.extend(cl)
                continue
        merged.append(cl)

    rows: List[TableRow] = []
    for cl in merged:
        text_all = " ".join(f.text for f in cl)
        if _is_summary_text(text_all):
            rt: RowType = "summary"
        elif len({f.col for f in cl}) == 1 and any(f.is_bold or _is_all_caps_heading(f.text) for f in cl):
            rt = "section"
        else:
            rt = "item"
        rows.append(_assemble_row(rt, cl, num_cols))
    return rows


def _build_meta_rows(
    lines: List[VisualLine],
    row_type: RowType,
    columns: List[ColumnSpec],
    desc_col: int,
) -> List[TableRow]:
    """Convert page header or footer visual lines into first-class TableRows with exact bboxes."""
    if not lines or not columns:
        return []

    num_cols = len(columns)
    groups: List[List[VisualLine]] = []
    for ln in lines:
        if not ln.text.strip():
            continue
        if groups and row_type == "meta_header":
            prev = groups[-1][-1]
            line_h = max(prev.y1 - prev.y0, prev.size, 8.0)
            v_gap = ln.y0 - prev.y1
            same_size = abs(prev.size - ln.size) <= 0.5
            # Merge consecutive wrapped title lines (e.g., Page 3 2-line centered title)
            if same_size and -2.0 <= v_gap <= 0.65 * line_h and len(prev.text) >= 40:
                groups[-1].append(ln)
                continue
        groups.append([ln])

    rows: List[TableRow] = []
    for grp in groups:
        all_toks: List[WordToken] = []
        for ln in grp:
            all_toks.extend(ln.tokens)
        merged_text = re.sub(r"[ \t]+", " ", " ".join(ln.text.strip() for ln in grp)).strip()
        bb = BBox(
            x0=round(min(ln.x0 for ln in grp), 2),
            y0=round(min(ln.y0 for ln in grp), 2),
            x1=round(max(ln.x1 for ln in grp), 2),
            y1=round(max(ln.y1 for ln in grp), 2),
        )
        min_conf = min(t.conf for t in all_toks) if all_toks else 1.0
        src = "ocr" if any(t.source == "ocr" for t in all_toks) else "pdf_text"
        cells: List[CellData] = []
        for ci in range(num_cols):
            if ci == desc_col:
                cells.append(CellData(col=ci, text=merged_text, bbox=bb, conf=round(min_conf, 4), source=src))
            else:
                cells.append(CellData(col=ci, text=""))
        rows.append(
            TableRow(
                id=f"r-{uuid.uuid4().hex[:8]}",
                row_type=row_type,
                cells=cells,
                bbox=bb,
                vertical_spread=0.0,
                notes=[],
            )
        )
    return rows


def extract_borderless_page(
    tokens: List[WordToken],
    page_width: float,
    page_height: float,
    custom_dividers: Optional[List[float]] = None,
    fallback_header_cells: Optional[List[HeaderCell]] = None,
) -> Tuple[List[ColumnSpec], List[TableRow], List[str], List[str], bool, Optional[BBox], List[HeaderCell]]:
    """Run full borderless table reconstruction on extracted page WordTokens."""
    if not tokens:
        return [], [], [], [], False, None, []

    lines = group_into_visual_lines(tokens)
    header_cells, header_bbox, h_start, h_end = detect_header_band(lines, page_height)

    has_header = header_cells is not None
    header_meta_lines: List[VisualLine] = []
    if header_cells is not None:
        header_meta_lines = [ln for ln in lines[:h_start] if ln.text.strip()]
        page_header_lines = [ln.text for ln in header_meta_lines]
        raw_body = lines[h_end:]
    elif fallback_header_cells is not None:
        header_cells = fallback_header_cells
        page_header_lines = []
        raw_body = lines
    else:
        page_header_lines = []
        raw_body = lines

    body_lines, footer_lines = split_body_and_footer(raw_body, page_height)
    page_footer_lines = [ln.text for ln in footer_lines if ln.text.strip()]

    columns = compute_column_specs(
        header_cells=header_cells,
        body_lines=body_lines,
        page_width=page_width,
        custom_dividers=custom_dividers,
    )
    rows = reconstruct_logical_rows(body_lines, columns)

    if columns:
        desc_col = _primary_desc_col(columns)
        meta_hdr_rows = _build_meta_rows(header_meta_lines, "meta_header", columns, desc_col)
        meta_ftr_rows = _build_meta_rows(footer_lines, "meta_footer", columns, desc_col)
        rows = meta_hdr_rows + rows + meta_ftr_rows

    return (
        columns,
        rows,
        page_header_lines,
        page_footer_lines,
        has_header,
        header_bbox,
        header_cells or [],
    )
