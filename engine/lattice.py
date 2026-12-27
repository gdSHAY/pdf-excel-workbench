from __future__ import annotations

import re
import uuid
from typing import Any, List, Optional, Tuple

from .borderless import _is_all_caps_heading, _is_summary_text, infer_column_role
from .models import BBox, CellData, ColumnSpec, RowType, TableRow
from .text_tokens import extract_pdf_tokens, join_tokens_text


def has_lattice_grid(page: Any) -> bool:
    """Detect whether a pdfplumber page actually contains a drawn bordered table grid."""
    h_count = 0
    v_count = 0

    for ln in getattr(page, "lines", []) or []:
        dx = abs(float(ln["x1"]) - float(ln["x0"]))
        dy = abs(float(ln["bottom"]) - float(ln["top"]))
        if dy <= 2.5 and dx >= 35.0:
            h_count += 1
        elif dx <= 2.5 and dy >= 18.0:
            v_count += 1

    # Also count stroked/outlined rectangles that form table borders
    for r in getattr(page, "rects", []) or []:
        w = abs(float(r["x1"]) - float(r["x0"]))
        h = abs(float(r["bottom"]) - float(r["top"]))
        if w >= 35.0 and h >= 10.0 and r.get("stroke", True):
            h_count += 2
            v_count += 2
        elif w >= 35.0 and h <= 2.5:
            h_count += 1
        elif h >= 18.0 and w <= 2.5:
            v_count += 1

    return h_count >= 4 and v_count >= 3


def extract_lattice_page(
    page: Any, total_page_tokens: int
) -> Optional[Tuple[List[ColumnSpec], List[TableRow], Optional[BBox]]]:
    """Extract bordered PDF table using pdfplumber find_tables() + smart-spaced cell text."""
    try:
        tables = page.find_tables(
            table_settings={
                "vertical_strategy": "lines",
                "horizontal_strategy": "lines",
                "intersection_tolerance": 5,
            }
        )
    except Exception:
        return None

    if not tables:
        return None

    # Choose the table covering the largest area with meaningful structure.
    candidates = [t for t in tables if len(t.rows) >= 2 and len(t.columns) >= 2]
    if not candidates:
        return None

    best = max(candidates, key=lambda t: (t.bbox[2] - t.bbox[0]) * (t.bbox[3] - t.bbox[1]))
    raw_rows = best.rows
    num_cols = max(len(r.cells) for r in raw_rows)
    if num_cols < 2 or len(raw_rows) < 2:
        return None

    # Determine column x-bounds from the row with the cleanest full cells.
    col_x0 = [page.width] * num_cols
    col_x1 = [0.0] * num_cols
    for r in raw_rows:
        for ci, cb in enumerate(r.cells):
            if cb is None:
                continue
            col_x0[ci] = min(col_x0[ci], float(cb[0]))
            col_x1[ci] = max(col_x1[ci], float(cb[2]))

    # Extract smart-spaced cell text for every grid row.
    grid_texts: List[List[Tuple[str, Optional[BBox]]]] = []
    captured_words = 0
    for r in raw_rows:
        row_cells: List[Tuple[str, Optional[BBox]]] = []
        for ci in range(num_cols):
            cb = r.cells[ci] if ci < len(r.cells) else None
            if cb is None:
                row_cells.append(("", None))
                continue
            cx0, cy0, cx1, cy1 = max(0.0, float(cb[0])), max(0.0, float(cb[1])), min(float(page.width), float(cb[2])), min(float(page.height), float(cb[3]))
            if cx1 - cx0 < 1.0 or cy1 - cy0 < 1.0:
                row_cells.append(("", None))
                continue
            toks = extract_pdf_tokens(page, clip_bbox=(cx0, cy0, cx1, cy1))
            captured_words += len(toks)
            txt = re.sub(r"[ \t]+", " ", join_tokens_text(toks)).strip()
            row_cells.append((txt, BBox(x0=round(cx0, 2), y0=round(cy0, 2), x1=round(cx1, 2), y1=round(cy1, 2))))
        grid_texts.append(row_cells)

    # Guard against degenerate lattice detection that misses most of the page text,
    # OR outer-frame-only boxes that cram multiple line items into 1-2 giant cells
    # (common in Word/Excel-exported BOQs that draw vertical borders but omit row lines!).
    if total_page_tokens >= 10 and captured_words < total_page_tokens * 0.35:
        return None
    if len(raw_rows) <= 3 and total_page_tokens >= 30:
        return None
    # Also check if any single data row spans > 45% of page height with lots of text
    for r in raw_rows[1:]:
        r_heights = [(float(cb[3]) - float(cb[1])) for cb in r.cells if cb is not None]
        if r_heights and max(r_heights) > page.height * 0.45 and len(raw_rows) <= 4:
            return None

    # First non-empty row is treated as header row.
    hdr_idx = 0
    for idx, rt in enumerate(grid_texts):
        if any(t for t, _ in rt):
            hdr_idx = idx
            break

    columns: List[ColumnSpec] = []
    hdr_boxes: List[BBox] = []
    for ci in range(num_cols):
        htxt, hbb = grid_texts[hdr_idx][ci]
        if hbb is not None:
            hdr_boxes.append(hbb)
        x0 = col_x0[ci] if col_x0[ci] < col_x1[ci] else (ci * page.width / num_cols)
        x1 = col_x1[ci] if col_x0[ci] < col_x1[ci] else ((ci + 1) * page.width / num_cols)
        label = htxt.strip() or f"Col {ci + 1}"
        columns.append(
            ColumnSpec(
                index=ci,
                header=label,
                x0=round(x0, 2),
                x1=round(x1, 2),
                role=infer_column_role(label),
            )
        )

    header_bbox = None
    if hdr_boxes:
        header_bbox = BBox(
            x0=round(min(b.x0 for b in hdr_boxes), 2),
            y0=round(min(b.y0 for b in hdr_boxes), 2),
            x1=round(max(b.x1 for b in hdr_boxes), 2),
            y1=round(max(b.y1 for b in hdr_boxes), 2),
        )

    rows: List[TableRow] = []
    for rt in grid_texts[hdr_idx + 1 :]:
        if not any(t.strip() for t, _ in rt):
            continue
        joined = " ".join(t for t, _ in rt if t.strip())
        non_empty = [ci for ci, (t, _) in enumerate(rt) if t.strip()]
        if _is_summary_text(joined):
            row_type: RowType = "summary"
        elif len(non_empty) == 1 and _is_all_caps_heading(joined):
            row_type = "section"
        else:
            row_type = "item"

        cells = [
            CellData(col=ci, text=rt[ci][0], bbox=rt[ci][1], conf=1.0, source="pdf_text")
            for ci in range(num_cols)
        ]
        bbs = [c.bbox for c in cells if c.bbox is not None]
        rbb = (
            BBox(
                x0=round(min(b.x0 for b in bbs), 2),
                y0=round(min(b.y0 for b in bbs), 2),
                x1=round(max(b.x1 for b in bbs), 2),
                y1=round(max(b.y1 for b in bbs), 2),
            )
            if bbs
            else None
        )
        rows.append(TableRow(id=f"r-{uuid.uuid4().hex[:8]}", row_type=row_type, cells=cells, bbox=rbb))

    return columns, rows, header_bbox
