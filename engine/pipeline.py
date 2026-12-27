from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional, Set

import pymupdf
import pdfplumber

from .audit import audit_page
from .borderless import HeaderCell, extract_borderless_page
from .lattice import extract_lattice_page, has_lattice_grid
from .models import ColumnSpec, ExtractionMode, PageResult
from .text_tokens import extract_ocr_tokens, extract_pdf_tokens


def parse_page_range(spec: str, total_pages: int) -> List[int]:
    """Parse 1-based page range string like '1-3,5' into sorted unique 1-based indices."""
    s = (spec or "").strip()
    if not s:
        return list(range(1, total_pages + 1))
    pages: Set[int] = set()
    for part in s.split(","):
        p = part.strip()
        if not p:
            continue
        if "-" in p:
            ab = p.split("-", 1)
            try:
                a, b = int(ab[0].strip()), int(ab[1].strip())
                for num in range(max(1, a), min(total_pages, b) + 1):
                    pages.add(num)
            except ValueError:
                continue
        else:
            try:
                num = int(p)
                if 1 <= num <= total_pages:
                    pages.add(num)
            except ValueError:
                continue
    return sorted(pages) if pages else list(range(1, total_pages + 1))


def render_page_png(fitz_doc: pymupdf.Document, page_num: int, out_path: Path, dpi: int = 144) -> tuple[int, int, float]:
    """Render 1-based PDF page to PNG using PyMuPDF and return (img_w, img_h, scale)."""
    page = fitz_doc[page_num - 1]
    scale = dpi / 72.0
    mat = pymupdf.Matrix(scale, scale)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(out_path))
    return pix.width, pix.height, round(scale, 4)


def parse_single_page(
    pdf_path: Path,
    page_num: int,
    image_path: Path,
    model_dir: Path,
    mode: ExtractionMode = "auto",
    custom_dividers: Optional[List[float]] = None,
    fallback_header_cells: Optional[List[HeaderCell]] = None,
    dpi: int = 144,
) -> tuple[PageResult, List[HeaderCell]]:
    """Render (if needed), extract, and audit a single 1-based PDF page."""
    fitz_doc = pymupdf.open(str(pdf_path))
    try:
        img_w, img_h, scale = render_page_png(fitz_doc, page_num, image_path, dpi=dpi)
        fitz_page = fitz_doc[page_num - 1]
        has_images = len(fitz_page.get_images()) > 0
    finally:
        fitz_doc.close()

    warnings: List[str] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        pp_page = pdf.pages[page_num - 1]
        pw, ph = float(pp_page.width), float(pp_page.height)
        pdf_tokens = extract_pdf_tokens(pp_page)
        is_lattice = has_lattice_grid(pp_page)

        # Decide strategy
        strategy_used = "borderless"
        columns: List[ColumnSpec] = []
        rows = []
        page_header_lines: List[str] = []
        page_footer_lines: List[str] = []
        has_header = False
        header_bbox = None
        detected_headers: List[HeaderCell] = []

        if mode == "ocr" or (mode == "auto" and len(pdf_tokens) < 12 and has_images):
            ocr_tokens, ocr_warns = extract_ocr_tokens(image_path, scale=scale, model_dir=model_dir)
            warnings.extend(ocr_warns)
            if ocr_tokens:
                strategy_used = "ocr"
                (
                    columns,
                    rows,
                    page_header_lines,
                    page_footer_lines,
                    has_header,
                    header_bbox,
                    detected_headers,
                ) = extract_borderless_page(
                    ocr_tokens,
                    page_width=pw,
                    page_height=ph,
                    custom_dividers=custom_dividers,
                    fallback_header_cells=fallback_header_cells,
                )
            elif pdf_tokens:
                warnings.append("OCR 无结果，已回退到 PDF 原生文本解析。")
                (
                    columns,
                    rows,
                    page_header_lines,
                    page_footer_lines,
                    has_header,
                    header_bbox,
                    detected_headers,
                ) = extract_borderless_page(
                    pdf_tokens,
                    page_width=pw,
                    page_height=ph,
                    custom_dividers=custom_dividers,
                    fallback_header_cells=fallback_header_cells,
                )
            else:
                strategy_used = "empty"

        elif mode == "lattice" or (mode == "auto" and is_lattice and custom_dividers is None):
            lat_res = extract_lattice_page(pp_page, total_page_tokens=len(pdf_tokens))
            if lat_res is not None:
                strategy_used = "lattice"
                columns, rows, header_bbox = lat_res
                has_header = True
                # Collect header/footer lines outside table bbox
                if header_bbox:
                    hb_top = header_bbox.y0
                    top_toks = [t for t in pdf_tokens if t.y1 < hb_top - 2]
                    if top_toks:
                        page_header_lines = [" ".join(t.text for t in top_toks)]
            else:
                if mode == "lattice":
                    warnings.append("未检测到有效闭合框线表格，已回退到无框线增强解析。")
                (
                    columns,
                    rows,
                    page_header_lines,
                    page_footer_lines,
                    has_header,
                    header_bbox,
                    detected_headers,
                ) = extract_borderless_page(
                    pdf_tokens,
                    page_width=pw,
                    page_height=ph,
                    custom_dividers=custom_dividers,
                    fallback_header_cells=fallback_header_cells,
                )

        else:
            if not pdf_tokens:
                strategy_used = "empty"
                warnings.append("本页没有可提取的文本层，可切换为「扫描 OCR」模式尝试识别。")
            else:
                (
                    columns,
                    rows,
                    page_header_lines,
                    page_footer_lines,
                    has_header,
                    header_bbox,
                    detected_headers,
                ) = extract_borderless_page(
                    pdf_tokens,
                    page_width=pw,
                    page_height=ph,
                    custom_dividers=custom_dividers,
                    fallback_header_cells=fallback_header_cells,
                )

    result = PageResult(
        page_num=page_num,
        width=round(pw, 2),
        height=round(ph, 2),
        render_scale=scale,
        image_width=img_w,
        image_height=img_h,
        requested_mode=mode,
        strategy_used=strategy_used,  # type: ignore[arg-type]
        has_header_band=has_header,
        header_bbox=header_bbox,
        page_header_lines=page_header_lines,
        page_footer_lines=page_footer_lines,
        columns=columns,
        custom_dividers=custom_dividers,
        rows=rows,
        warnings=warnings,
    )
    audit_page(result)
    return result, detected_headers


def parse_pdf_document(
    pdf_path: Path,
    images_dir: Path,
    model_dir: Path,
    mode: ExtractionMode = "auto",
    page_range: str = "",
    dpi: int = 144,
) -> tuple[int, List[PageResult], List[str]]:
    """Parse requested pages of a PDF document and return (total_pages, page_results, warnings)."""
    fitz_doc = pymupdf.open(str(pdf_path))
    total_pages = len(fitz_doc)
    fitz_doc.close()

    selected = parse_page_range(page_range, total_pages)
    results: List[PageResult] = []
    doc_warnings: List[str] = []
    last_headers: Optional[List[HeaderCell]] = None

    for pno in selected:
        img_path = images_dir / f"page_{pno}.png"
        pr, detected = parse_single_page(
            pdf_path=pdf_path,
            page_num=pno,
            image_path=img_path,
            model_dir=model_dir,
            mode=mode,
            fallback_header_cells=last_headers if not detected_has_override(mode) else None,
            dpi=dpi,
        )
        if detected:
            last_headers = detected
        results.append(pr)

    return total_pages, results, doc_warnings


def detected_has_override(mode: ExtractionMode) -> bool:
    return mode == "lattice"
