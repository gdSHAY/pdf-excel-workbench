from __future__ import annotations

import re
import uuid
from typing import Dict, List, Optional

from .models import AuditCheck, AuditIssue, ColumnSpec, PageResult

_NUM_CLEAN_RE = re.compile(r"^-?[\d,]+(?:\.\d+)?$")
_GLUED_UNIT_RE = re.compile(r"\b\d+(?:mm|cm|m|kg|gm|l)[a-zA-Z]{2,}\b")
_GLUED_CAMEL_RE = re.compile(r"\b[a-z]{3,}[A-Z][a-z]{3,}\b")
_GLUED_CODE_WORD_RE = re.compile(r"\b[A-Z]\d{2,4}[a-z]{4,}\b")

_ALLOWED_CAMEL_BRANDS = {
    "jumbochem",
    "linkedin",
    "github",
    "youtube",
    "pdfplumber",
    "pymupdf",
    "openpyxl",
}


def parse_number(value: str) -> Optional[float]:
    if not value:
        return None
    cleaned = value.strip().replace(" ", "").replace("\u00a0", "")
    # Strip trailing currency symbols only if simple
    cleaned = re.sub(r"^(?:Kshs?|KES|USD|CNY|RMB|￥|¥|\$)\s*", "", cleaned, flags=re.IGNORECASE)
    if cleaned in ("-", "—", "–", ""):
        return None
    if not _NUM_CLEAN_RE.match(cleaned):
        return None
    try:
        return float(cleaned.replace(",", ""))
    except ValueError:
        return None


def _role_map(columns: List[ColumnSpec]) -> Dict[str, int]:
    roles: Dict[str, int] = {}
    for col in columns:
        if col.role != "other" and col.role not in roles:
            roles[col.role] = col.index
    return roles


def _find_spacing_notices(text: str) -> List[str]:
    if not text or len(text) < 6:
        return []
    hits: List[str] = []
    for m in _GLUED_UNIT_RE.findall(text):
        hits.append(m)
    for m in _GLUED_CODE_WORD_RE.findall(text):
        hits.append(m)
    for m in _GLUED_CAMEL_RE.findall(text):
        if m.lower() not in _ALLOWED_CAMEL_BRANDS:
            hits.append(m)
    # Deduplicate preserving order
    return list(dict.fromkeys(hits))[:3]


def audit_page(page: PageResult) -> PageResult:
    """Run arithmetic verification (Qty * Rate = Amount, page totals) and quality notices."""
    checks: List[AuditCheck] = []
    issues: List[AuditIssue] = []

    rmap = _role_map(page.columns)
    qty_col = rmap.get("qty")
    rate_col = rmap.get("rate")
    amt_col = rmap.get("amount")

    # Clear previous auto-notices on cells before recomputing
    for row in page.rows:
        for cell in row.cells:
            cell.notice = ""

    item_amounts: List[float] = []

    for row in page.rows:
        # 1. Line item multiplication audit
        if row.row_type == "item" and amt_col is not None:
            amt_cell = row.cells[amt_col] if amt_col < len(row.cells) else None
            amt_val = parse_number(amt_cell.text) if amt_cell else None
            if amt_val is not None:
                item_amounts.append(amt_val)

            if qty_col is not None and rate_col is not None:
                q_cell = row.cells[qty_col] if qty_col < len(row.cells) else None
                r_cell = row.cells[rate_col] if rate_col < len(row.cells) else None
                q_val = parse_number(q_cell.text) if q_cell else None
                r_val = parse_number(r_cell.text) if r_cell else None

                if q_val is not None and r_val is not None and amt_val is not None:
                    expected = q_val * r_val
                    tol = max(0.01, 0.005 * abs(amt_val))
                    if abs(expected - amt_val) <= tol:
                        checks.append(
                            AuditCheck(
                                row_id=row.id,
                                kind="line_product",
                                status="passed",
                                message=f"{q_val:g} × {r_val:g} = {amt_val:,.2f}".rstrip("0").rstrip("."),
                                expected=round(expected, 4),
                                actual=round(amt_val, 4),
                            )
                        )
                    else:
                        msg = f"金额不符：{q_val:g} × {r_val:g} = {expected:,.2f}，原表为 {amt_val:,.2f}"
                        checks.append(
                            AuditCheck(
                                row_id=row.id,
                                kind="line_product",
                                status="mismatch",
                                message=msg,
                                expected=round(expected, 4),
                                actual=round(amt_val, 4),
                            )
                        )
                        if amt_cell:
                            amt_cell.notice = msg
                        issues.append(
                            AuditIssue(
                                id=f"iss-{uuid.uuid4().hex[:6]}",
                                row_id=row.id,
                                col=amt_col,
                                severity="error",
                                kind="arithmetic_mismatch",
                                message=msg,
                            )
                        )

        # 2. Summary total check
        if row.row_type == "summary" and amt_col is not None:
            amt_cell = row.cells[amt_col] if amt_col < len(row.cells) else None
            total_val = parse_number(amt_cell.text) if amt_cell else None
            if total_val is not None and item_amounts:
                s = sum(item_amounts)
                if abs(s - total_val) <= 0.02:
                    checks.append(
                        AuditCheck(
                            row_id=row.id,
                            kind="page_total",
                            status="passed",
                            message=f"页面明细合计 {s:,.2f}".rstrip("0").rstrip(".") + f" == 汇总 {total_val:,.2f}".rstrip("0").rstrip("."),
                            expected=round(s, 4),
                            actual=round(total_val, 4),
                        )
                    )
                else:
                    msg = f"汇总不符：明细累加 {s:,.2f}，汇总行显示 {total_val:,.2f}"
                    checks.append(
                        AuditCheck(
                            row_id=row.id,
                            kind="page_total",
                            status="mismatch",
                            message=msg,
                            expected=round(s, 4),
                            actual=round(total_val, 4),
                        )
                    )
                    if amt_cell:
                        amt_cell.notice = msg
                    issues.append(
                        AuditIssue(
                            id=f"iss-{uuid.uuid4().hex[:6]}",
                            row_id=row.id,
                            col=amt_col,
                            severity="error",
                            kind="total_mismatch",
                            message=msg,
                        )
                    )

        # 3. OCR low confidence & glued-word review notices
        for cell in row.cells:
            if not cell.text or cell.confirmed:
                continue
            if cell.source == "ocr" and cell.conf < 0.90:
                note = f"OCR 置信度偏低 ({cell.conf * 100:.1f}%)，请对照原图核对"
                cell.notice = note if not cell.notice else f"{cell.notice}；{note}"
                issues.append(
                    AuditIssue(
                        id=f"iss-{uuid.uuid4().hex[:6]}",
                        row_id=row.id,
                        col=cell.col,
                        severity="warning",
                        kind="low_ocr_confidence",
                        message=note,
                    )
                )
            elif cell.source == "pdf_text":
                glued = _find_spacing_notices(cell.text)
                if glued:
                    note = f"原 PDF 疑似粘连词：{', '.join(glued)}"
                    if not cell.notice:
                        cell.notice = note
                    issues.append(
                        AuditIssue(
                            id=f"iss-{uuid.uuid4().hex[:6]}",
                            row_id=row.id,
                            col=cell.col,
                            severity="info",
                            kind="spacing_notice",
                            message=note,
                        )
                    )

    page.audit_checks = checks
    page.audit_issues = issues
    return page
