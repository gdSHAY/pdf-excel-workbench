from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field


ExtractionMode = Literal["auto", "borderless", "lattice", "ocr"]
RowType = Literal["meta_header", "item", "section", "preamble", "summary", "meta_footer", "other"]
TranslationProvider = Literal["google", "sogou", "youdao", "alibaba", "bing", "mymemory", "deepl", "openai_compatible"]


class GlossaryTerm(BaseModel):
    source: str
    target: str
    note: str = ""


class GlossaryData(BaseModel):
    id: str
    name: str
    domain: str = "通用"
    description: str = ""
    builtin: bool = False
    terms: List[GlossaryTerm] = Field(default_factory=list)
    updated_at: str = ""


class GlossarySummary(BaseModel):
    id: str
    name: str
    domain: str
    description: str
    builtin: bool
    term_count: int
    sample_terms: List[GlossaryTerm] = Field(default_factory=list)


class TranslatorConfig(BaseModel):
    provider: TranslationProvider = "google"
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    deepl_pro: bool = False
    custom_prompt: str = ""
    glossary_ids: List[str] = Field(default_factory=list)


class BBox(BaseModel):
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0


class WordToken(BaseModel):
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float = 10.0
    fontname: str = ""
    is_bold: bool = False
    conf: float = 1.0
    source: Literal["pdf_text", "ocr"] = "pdf_text"

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @property
    def height(self) -> float:
        return max(0.1, self.y1 - self.y0)


class ColumnSpec(BaseModel):
    index: int
    header: str
    header_zh: str = ""
    x0: float
    x1: float
    role: str = "other"  # item | description | qty | unit | rate | amount | other


class CellData(BaseModel):
    col: int
    text: str = ""
    text_zh: str = ""
    bbox: Optional[BBox] = None
    conf: float = 1.0
    confirmed: bool = False
    source: Literal["pdf_text", "ocr", "manual"] = "pdf_text"
    staggered: bool = False
    notice: str = ""


class TableRow(BaseModel):
    id: str
    row_type: RowType = "item"
    cells: List[CellData] = Field(default_factory=list)
    bbox: Optional[BBox] = None
    vertical_spread: float = 0.0
    notes: List[str] = Field(default_factory=list)


class AuditCheck(BaseModel):
    row_id: str
    kind: Literal["line_product", "page_total"]
    status: Literal["passed", "mismatch"]
    message: str
    expected: Optional[float] = None
    actual: Optional[float] = None


class AuditIssue(BaseModel):
    id: str
    row_id: str
    col: Optional[int] = None
    severity: Literal["error", "warning", "info"]
    kind: str
    message: str


class PageResult(BaseModel):
    page_num: int
    width: float
    height: float
    render_scale: float = 2.0
    image_width: int = 0
    image_height: int = 0
    requested_mode: ExtractionMode = "auto"
    strategy_used: Literal["borderless", "lattice", "ocr", "empty"] = "borderless"
    has_header_band: bool = False
    header_bbox: Optional[BBox] = None
    page_header_lines: List[str] = Field(default_factory=list)
    page_header_lines_zh: List[str] = Field(default_factory=list)
    page_footer_lines: List[str] = Field(default_factory=list)
    page_footer_lines_zh: List[str] = Field(default_factory=list)
    columns: List[ColumnSpec] = Field(default_factory=list)
    custom_dividers: Optional[List[float]] = None
    rows: List[TableRow] = Field(default_factory=list)
    audit_checks: List[AuditCheck] = Field(default_factory=list)
    audit_issues: List[AuditIssue] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    translated: bool = False
    translation_engine: str = ""


class JobSummary(BaseModel):
    job_id: str
    filename: str
    source_path: Optional[str] = None
    created_at: str
    updated_at: str
    page_count: int
    mode: ExtractionMode = "auto"
    total_rows: int = 0
    item_rows: int = 0
    audit_passed: int = 0
    audit_failed: int = 0
    warning_count: int = 0
    translated: bool = False


class JobData(BaseModel):
    job_id: str
    filename: str
    source_path: Optional[str] = None
    created_at: str
    updated_at: str
    page_count: int
    mode: ExtractionMode = "auto"
    pages: List[PageResult] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    translated: bool = False
    translation_engine: str = ""
