from __future__ import annotations

import argparse
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Literal, Optional
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from engine.audit import audit_page
from engine.borderless import infer_column_role
from engine.exporter import export_job_to_xlsx
from engine.glossary import build_glossary_template_xlsx, parse_glossary_file
from engine.models import ColumnSpec, ExtractionMode, GlossaryTerm, JobData, PageResult, TableRow, TranslatorConfig
from engine.pipeline import parse_pdf_document, parse_single_page
from engine.text_tokens import get_ocr_capability
from engine.translator import API_PRESETS, PROVIDER_META, test_translator_connection, translate_job, translate_page
from store import JobStore

ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"
STATIC_DIR = ROOT_DIR / "static"
SAMPLES_DIR = ROOT_DIR / "samples"

os.environ.setdefault("RAPIDOCR_HOME", str(DATA_DIR / "models"))

store = JobStore(DATA_DIR)
app = FastAPI(title="PDF → Excel 表格解析工作台", version="1.0.0")


class FromPathRequest(BaseModel):
    path: str
    mode: ExtractionMode = "auto"
    page_range: str = ""
    auto_translate: bool = False


class PageUpdateRequest(BaseModel):
    columns: List[ColumnSpec]
    rows: List[TableRow]
    page_header_lines: Optional[List[str]] = None
    page_header_lines_zh: Optional[List[str]] = None
    page_footer_lines: Optional[List[str]] = None
    page_footer_lines_zh: Optional[List[str]] = None


class ReparseRequest(BaseModel):
    mode: ExtractionMode = "borderless"
    custom_dividers: Optional[List[float]] = None
    auto_translate: bool = False


class TranslateRequest(BaseModel):
    page_num: Optional[int] = None
    force: bool = False
    config: Optional[TranslatorConfig] = None


class TranslateTestRequest(BaseModel):
    config: TranslatorConfig
    sample_text: str = "12mm thick to new masonry walls"


class GlossarySaveRequest(BaseModel):
    name: str
    domain: str = "自定义"
    description: str = ""
    terms: List[GlossaryTerm]


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _sanitize_filename(name: str, fallback: str = "export") -> str:
    base = Path(name or fallback).stem
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base).strip(" ._")
    return base or fallback


def _create_job_from_file(
    pdf_bytes: Optional[bytes],
    src_path: Optional[Path],
    filename: str,
    mode: ExtractionMode,
    page_range: str,
    auto_translate: bool = False,
) -> JobData:
    job_id, jdir = store.create_job_dir()
    dest_pdf = jdir / "source.pdf"
    if pdf_bytes is not None:
        dest_pdf.write_bytes(pdf_bytes)
    elif src_path is not None:
        shutil.copy2(src_path, dest_pdf)
    else:
        raise HTTPException(status_code=400, detail="缺少 PDF 文件数据")

    total_pages, pages, doc_warnings = parse_pdf_document(
        pdf_path=dest_pdf,
        images_dir=jdir / "images",
        model_dir=store.models_dir,
        mode=mode,
        page_range=page_range,
        dpi=144,
    )
    now = _now_iso()
    job = JobData(
        job_id=job_id,
        filename=filename,
        source_path=str(src_path) if src_path else None,
        created_at=now,
        updated_at=now,
        page_count=total_pages,
        mode=mode,
        pages=pages,
        warnings=doc_warnings,
    )
    if auto_translate:
        try:
            translate_job(job, store.translation_cache_path, force=False)
        except Exception as exc:
            job.warnings.append(f"自动中文翻译失败（可点击「翻译中文」重试）：{exc}")
    return store.save_job(job)


@app.get("/api/health")
def health():
    ocr_ok, ocr_info = get_ocr_capability()
    return {
        "status": "ok",
        "engines": {
            "pymupdf": True,
            "pdfplumber": True,
            "openpyxl": True,
            "ocr_available": ocr_ok,
            "ocr_info": ocr_info,
        },
        "storage_dir": str(DATA_DIR),
    }


@app.get("/api/samples")
def list_samples():
    items = []
    if SAMPLES_DIR.exists():
        preferred = SAMPLES_DIR / "example-boq.pdf"
        if preferred.exists():
            items.append(
                {
                    "name": preferred.name,
                    "path": str(preferred),
                    "size": preferred.stat().st_size,
                    "recommended": True,
                }
            )
        for p in sorted(SAMPLES_DIR.glob("*.pdf")):
            if p == preferred:
                continue
            items.append(
                {
                    "name": p.name,
                    "path": str(p),
                    "size": p.stat().st_size,
                    "recommended": False,
                }
            )
    return {"samples": items}


@app.get("/api/jobs")
def list_jobs():
    return {"jobs": [j.model_dump() for j in store.list_jobs()]}


@app.get("/api/translate/providers")
def list_translation_providers():
    return {"providers": PROVIDER_META, "presets": API_PRESETS}


@app.post("/api/translate/test")
def test_translation(req: TranslateTestRequest):
    g_terms, _g_sig = store.glossaries.merge_glossaries(req.config.glossary_ids or [])
    return test_translator_connection(req.config, sample_text=req.sample_text, glossary_terms=g_terms or None)


# ---------------- Glossary APIs ----------------
@app.get("/api/glossaries")
def list_glossaries():
    return {"glossaries": [g.model_dump() for g in store.glossaries.list_glossaries()]}


@app.get("/api/glossaries/template")
def download_glossary_template():
    xlsx_bytes = build_glossary_template_xlsx()
    encoded = quote("翻译词库模板.xlsx")
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=\"glossary_template.xlsx\"; filename*=UTF-8''{encoded}"},
    )


@app.get("/api/glossaries/{glossary_id}")
def get_glossary(glossary_id: str):
    try:
        g = store.glossaries.get_glossary(glossary_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if g is None:
        raise HTTPException(status_code=404, detail="词库不存在")
    return g


@app.post("/api/glossaries/import")
async def import_glossary(
    file: UploadFile = File(...),
    name: str = Form(""),
    domain: str = Form("自定义"),
    description: str = Form(""),
):
    fname = file.filename or "glossary.xlsx"
    content = await file.read()
    try:
        terms, skipped = parse_glossary_file(fname, content)
        g_name = name.strip() or Path(fname).stem
        g = store.glossaries.save_custom_glossary(
            name=g_name,
            domain=domain.strip() or "自定义",
            terms=terms,
            description=description.strip(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"词库导入失败：{exc}") from exc
    return {"glossary": g.model_dump(), "imported": len(terms), "skipped": skipped}


@app.post("/api/glossaries")
def create_glossary(req: GlossarySaveRequest):
    try:
        g = store.glossaries.save_custom_glossary(
            name=req.name,
            domain=req.domain,
            terms=req.terms,
            description=req.description,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return g


@app.put("/api/glossaries/{glossary_id}")
def update_glossary(glossary_id: str, req: GlossarySaveRequest):
    try:
        g = store.glossaries.save_custom_glossary(
            name=req.name,
            domain=req.domain,
            terms=req.terms,
            description=req.description,
            gid=glossary_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return g


@app.delete("/api/glossaries/{glossary_id}")
def delete_glossary(glossary_id: str):
    try:
        ok = store.glossaries.delete_glossary(glossary_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="词库不存在")
    return JSONResponse({"deleted": True, "id": glossary_id})


@app.post("/api/jobs")
async def upload_job(
    file: UploadFile = File(...),
    mode: ExtractionMode = Form("auto"),
    page_range: str = Form(""),
    auto_translate: bool = Form(False),
):
    fname = file.filename or "upload.pdf"
    if not fname.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="仅支持 .pdf 文件上传")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if not data.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="文件内容不是有效的 PDF 文档")
    if len(data) > 100 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="文件超过 100MB 限制")

    try:
        job = _create_job_from_file(data, None, fname, mode, page_range, auto_translate=auto_translate)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PDF 解析失败：{exc}") from exc
    return job


@app.post("/api/jobs/from-path")
def create_job_from_path(req: FromPathRequest):
    src = Path(req.path)
    if not src.exists() or not src.is_file():
        raise HTTPException(status_code=404, detail=f"找不到指定文件：{req.path}")
    if src.suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="仅支持加载 .pdf 文件")
    try:
        job = _create_job_from_file(None, src, src.name, req.mode, req.page_range, auto_translate=req.auto_translate)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PDF 解析失败：{exc}") from exc
    return job


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    try:
        job = store.load_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


@app.get("/api/jobs/{job_id}/pages/{page_num}/image")
def get_page_image(job_id: str, page_num: int):
    try:
        img_path = store.page_image(job_id, page_num)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="页面预览图不存在")
    return FileResponse(str(img_path), media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.put("/api/jobs/{job_id}/pages/{page_num}")
def update_page(job_id: str, page_num: int, payload: PageUpdateRequest):
    try:
        job = store.load_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    target: Optional[PageResult] = None
    for p in job.pages:
        if p.page_num == page_num:
            target = p
            break
    if target is None:
        raise HTTPException(status_code=404, detail="页面不存在")

    # Refresh column role inference when header text changes
    new_cols: List[ColumnSpec] = []
    for idx, col in enumerate(payload.columns):
        role = infer_column_role(col.header) if col.header.strip() else col.role
        new_cols.append(col.model_copy(update={"index": idx, "role": role}))

    target.columns = new_cols
    target.rows = payload.rows
    if payload.page_header_lines is not None:
        target.page_header_lines = payload.page_header_lines
    if payload.page_header_lines_zh is not None:
        target.page_header_lines_zh = payload.page_header_lines_zh
    if payload.page_footer_lines is not None:
        target.page_footer_lines = payload.page_footer_lines
    if payload.page_footer_lines_zh is not None:
        target.page_footer_lines_zh = payload.page_footer_lines_zh

    audit_page(target)
    store.save_job(job)
    return target


@app.post("/api/jobs/{job_id}/translate")
def translate_job_endpoint(job_id: str, req: TranslateRequest):
    try:
        job = store.load_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    try:
        cfg = req.config or TranslatorConfig()
        g_terms, g_sig = store.glossaries.merge_glossaries(cfg.glossary_ids or [])
        if req.page_num is not None:
            target = next((p for p in job.pages if p.page_num == req.page_num), None)
            if target is None:
                raise HTTPException(status_code=404, detail="页面不存在")
            translate_page(
                target,
                store.translation_cache_path,
                force=req.force,
                config=cfg,
                glossary_terms=g_terms or None,
                glossary_sig=g_sig,
            )
            if all(p.translated for p in job.pages):
                job.translated = True
                job.translation_engine = target.translation_engine
        else:
            translate_job(
                job,
                store.translation_cache_path,
                force=req.force,
                config=cfg,
                glossary_terms=g_terms or None,
                glossary_sig=g_sig,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"翻译失败：{exc}") from exc

    return store.save_job(job)


@app.post("/api/jobs/{job_id}/pages/{page_num}/reparse")
def reparse_page(job_id: str, page_num: int, req: ReparseRequest):
    try:
        job = store.load_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    pdf_path = store.source_pdf(job_id)
    if not pdf_path.exists():
        raise HTTPException(status_code=404, detail="原始 PDF 文件缺失")

    idx = next((i for i, p in enumerate(job.pages) if p.page_num == page_num), -1)
    if idx < 0:
        raise HTTPException(status_code=404, detail="页面不存在")

    try:
        new_page, _ = parse_single_page(
            pdf_path=pdf_path,
            page_num=page_num,
            image_path=store.page_image(job_id, page_num),
            model_dir=store.models_dir,
            mode=req.mode,
            custom_dividers=req.custom_dividers,
            dpi=144,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"重解析失败：{exc}") from exc

    if req.auto_translate:
        try:
            translate_page(new_page, store.translation_cache_path, force=True)
        except Exception as exc:
            new_page.warnings.append(f"自动中文翻译失败：{exc}")

    job.pages[idx] = new_page
    if all(p.translated for p in job.pages):
        job.translated = True
    store.save_job(job)
    return new_page


@app.get("/api/jobs/{job_id}/export")
def export_job(
    job_id: str,
    layout: Literal["per_page", "merged"] = Query("merged"),
    split_sheets: Optional[bool] = Query(None),
    bilingual: int = Query(1),
    number_mode: Literal["smart", "text"] = Query("smart"),
    include_meta: int = Query(1),
    include_images: int = Query(0),
    filename: str = Query(""),
):
    try:
        job = store.load_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    effective_bilingual = bool(bilingual)
    # Never auto-translate on export; bilingual mode exports parallel Chinese columns only when translated.

    effective_layout: Literal["per_page", "merged"] = (
        ("per_page" if split_sheets else "merged") if split_sheets is not None else layout
    )
    safe_stem = _sanitize_filename(filename or job.filename, fallback=f"pdf-table-{job_id}")
    suffix = "per_page" if effective_layout == "per_page" else "merged"
    bi_suffix = "_zh" if effective_bilingual else ""
    dl_name = f"{safe_stem}.xlsx" if (filename or (effective_layout == "merged" and effective_bilingual)) else f"{safe_stem}_{suffix}{bi_suffix}.xlsx"
    out_path = store.exports_dir / f"{job_id}_{suffix}{bi_suffix}_{number_mode}.xlsx"

    export_job_to_xlsx(
        job=job,
        out_path=out_path,
        images_dir=store.images_dir(job_id),
        layout=effective_layout,
        number_mode=number_mode,
        include_meta=bool(include_meta),
        include_images=bool(include_images),
        bilingual=effective_bilingual,
    )

    encoded = quote(dl_name)
    return FileResponse(
        str(out_path),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=\"export.xlsx\"; filename*=UTF-8''{encoded}",
        },
    )


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    try:
        ok = store.delete_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="任务不存在")
    return JSONResponse({"deleted": True, "job_id": job_id})


# Serve static frontend
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"), headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn

    parser = argparse.ArgumentParser(description="PDF → Excel 表格解析工作台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8795)
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
