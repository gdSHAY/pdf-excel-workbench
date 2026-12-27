from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .models import GlossaryData, GlossarySummary, GlossaryTerm


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _builtin_definitions() -> List[GlossaryData]:
    now = _now_iso()
    return [
        GlossaryData(
            id="arch_finishes",
            name="建筑与装饰装修 (BOQ)",
            domain="装饰装修",
            description="适用于墙地面饰面、抹灰、批腻子、石膏吊顶、油漆涂料及防潮层工程量清单。",
            builtin=True,
            updated_at=now,
            terms=[
                GlossaryTerm(source="Element", target="分部工程"),
                GlossaryTerm(source="Floor finish", target="楼地面饰面"),
                GlossaryTerm(source="Floor finishes", target="楼地面饰面"),
                GlossaryTerm(source="Wall finishes", target="墙面饰面"),
                GlossaryTerm(source="Internal finishes", target="室内饰面"),
                GlossaryTerm(source="Plinth finishes", target="勒脚饰面"),
                GlossaryTerm(source="Plinth", target="勒脚"),
                GlossaryTerm(source="Plinths", target="勒脚"),
                GlossaryTerm(source="Skimming", target="批腻子"),
                GlossaryTerm(source="Skimming paste", target="腻子膏"),
                GlossaryTerm(source="Screed", target="找平层"),
                GlossaryTerm(source="Lime plaster", target="石灰抹灰"),
                GlossaryTerm(source="Cement sand render", target="水泥砂浆抹灰"),
                GlossaryTerm(source="Plaster", target="抹灰"),
                GlossaryTerm(source="Render", target="抹灰"),
                GlossaryTerm(source="Skirting", target="踢脚线"),
                GlossaryTerm(source="Gypsum board", target="石膏板"),
                GlossaryTerm(source="Gypsum ceiling", target="石膏吊顶"),
                GlossaryTerm(source="Gypsum cornice", target="石膏阴角线"),
                GlossaryTerm(source="Bulkhead", target="跌级吊顶"),
                GlossaryTerm(source="Silk vinyl paint", target="丝光乳胶漆"),
                GlossaryTerm(source="Silk vinyl emulsion paint", target="丝光乳胶漆"),
                GlossaryTerm(source="Butt insulation", target="对接保温层"),
                GlossaryTerm(source="Damp proof membrane", target="防潮膜"),
                GlossaryTerm(source="Damp proof course", target="防潮层"),
                GlossaryTerm(source="Damp proofing", target="防潮工程"),
                GlossaryTerm(source="BRC fabric mesh", target="BRC焊接钢筋网片"),
                GlossaryTerm(source="Ceramic floor tiles", target="陶瓷地砖"),
                GlossaryTerm(source="Painting and decoration", target="油漆与装饰工程"),
                GlossaryTerm(source="Carried to collection", target="转入汇总页"),
                GlossaryTerm(source="Carried to summary", target="转入总汇总表"),
            ],
        ),
        GlossaryData(
            id="civil_structural",
            name="土建与结构工程",
            domain="土建结构",
            description="适用于地基基础、钢筋混凝土主体结构、模板与土石方工程。",
            builtin=True,
            updated_at=now,
            terms=[
                GlossaryTerm(source="Substructure", target="基础工程"),
                GlossaryTerm(source="Superstructure", target="主体结构"),
                GlossaryTerm(source="Formwork", target="模板工程"),
                GlossaryTerm(source="Reinforcement", target="钢筋"),
                GlossaryTerm(source="Reinforcements", target="钢筋"),
                GlossaryTerm(source="Blinding", target="混凝土垫层"),
                GlossaryTerm(source="Hardcore", target="碎石垫层"),
                GlossaryTerm(source="Mass concrete", target="素混凝土"),
                GlossaryTerm(source="Reinforced concrete", target="钢筋混凝土"),
                GlossaryTerm(source="Excavation", target="土方开挖"),
                GlossaryTerm(source="Backfilling", target="土方回填"),
                GlossaryTerm(source="Curing", target="养护"),
                GlossaryTerm(source="Aggregate", target="骨料"),
                GlossaryTerm(source="Plinth", target="基础勒脚"),
                GlossaryTerm(source="Plinths", target="基础勒脚"),
                GlossaryTerm(source="Slab", target="楼板"),
                GlossaryTerm(source="Beam", target="梁"),
                GlossaryTerm(source="Column", target="柱"),
                GlossaryTerm(source="Footing", target="独立基础"),
            ],
        ),
        GlossaryData(
            id="mep_electrical",
            name="机电与暖通安装 (MEP)",
            domain="机电安装",
            description="适用于强弱电照明、配电箱、给排水管道及暖通空调安装清单。",
            builtin=True,
            updated_at=now,
            terms=[
                GlossaryTerm(source="Lighting point", target="照明点位"),
                GlossaryTerm(source="Power point", target="插座点位"),
                GlossaryTerm(source="Conduit", target="穿线管"),
                GlossaryTerm(source="Trunking", target="线槽"),
                GlossaryTerm(source="Distribution board", target="配电箱"),
                GlossaryTerm(source="Switchgear", target="开关柜"),
                GlossaryTerm(source="Earthing", target="接地装置"),
                GlossaryTerm(source="Riser", target="立管"),
                GlossaryTerm(source="Sleeve", target="套管"),
                GlossaryTerm(source="Valve", target="阀门"),
                GlossaryTerm(source="Chiller", target="冷水机组"),
                GlossaryTerm(source="Ductwork", target="风管工程"),
                GlossaryTerm(source="Finish", target="表面涂层"),
                GlossaryTerm(source="Point", target="点位"),
                GlossaryTerm(source="Testing and commissioning", target="调试与试运行"),
            ],
        ),
        GlossaryData(
            id="roads_municipal",
            name="市政道路与桥梁",
            domain="市政道桥",
            description="适用于路基路面、沥青铺装、排水涵洞及市政附属设施清单。",
            builtin=True,
            updated_at=now,
            terms=[
                GlossaryTerm(source="Subgrade", target="路基"),
                GlossaryTerm(source="Sub-base", target="底基层"),
                GlossaryTerm(source="Base course", target="基层"),
                GlossaryTerm(source="Wearing course", target="沥青面层"),
                GlossaryTerm(source="Culvert", target="涵洞"),
                GlossaryTerm(source="Kerb", target="路缘石"),
                GlossaryTerm(source="Manhole", target="检查井"),
                GlossaryTerm(source="Carriageway", target="车行道"),
                GlossaryTerm(source="Shoulder", target="路肩"),
                GlossaryTerm(source="Bituminous", target="沥青"),
                GlossaryTerm(source="Prime coat", target="透层"),
                GlossaryTerm(source="Tack coat", target="粘层"),
                GlossaryTerm(source="Drainage", target="排水工程"),
            ],
        ),
        GlossaryData(
            id="tender_general",
            name="招投标与造价通用",
            domain="造价通用",
            description="适用于工程量清单商务总则、暂列金、汇总页及合同角色标准译法。",
            builtin=True,
            updated_at=now,
            terms=[
                GlossaryTerm(source="Bill of Quantities", target="工程量清单"),
                GlossaryTerm(source="Preliminaries", target="开办费与总则"),
                GlossaryTerm(source="Provisional Sum", target="暂列金额"),
                GlossaryTerm(source="Prime Cost Sum", target="暂估价"),
                GlossaryTerm(source="Daywork", target="计日工"),
                GlossaryTerm(source="Contingency", target="不可预见费"),
                GlossaryTerm(source="Tender No.", target="招标编号"),
                GlossaryTerm(source="Carried to Collection", target="转入汇总页"),
                GlossaryTerm(source="Carried to Summary", target="转入总汇总表"),
                GlossaryTerm(source="Brought Forward", target="承前页"),
                GlossaryTerm(source="Measured Separately", target="另行计量"),
                GlossaryTerm(source="Project Manager", target="项目经理"),
                GlossaryTerm(source="Architect", target="建筑师"),
            ],
        ),
    ]


def _normalize_terms(terms: List[GlossaryTerm]) -> List[GlossaryTerm]:
    seen: Dict[str, int] = {}
    out: List[GlossaryTerm] = []
    for t in terms:
        src = (t.source or "").strip()
        tgt = (t.target or "").strip()
        note = (t.note or "").strip()
        if not src or not tgt:
            continue
        key = src.lower()
        item = GlossaryTerm(source=src, target=tgt, note=note)
        if key in seen:
            out[seen[key]] = item
        else:
            seen[key] = len(out)
            out.append(item)
    return out


class GlossaryStore:
    def __init__(self, glossaries_dir: Path) -> None:
        self.dir = glossaries_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.ensure_builtins()

    def _safe_id(self, gid: str) -> str:
        safe = "".join(ch for ch in gid if ch.isalnum() or ch in ("-", "_"))
        if not safe or safe != gid:
            raise ValueError("非法的词库 ID")
        return safe

    def _path(self, gid: str) -> Path:
        return self.dir / f"{self._safe_id(gid)}.json"

    def ensure_builtins(self) -> None:
        for g in _builtin_definitions():
            p = self._path(g.id)
            if not p.exists():
                self._write(g)

    def _write(self, g: GlossaryData) -> GlossaryData:
        g.updated_at = _now_iso()
        g.terms = _normalize_terms(g.terms)
        p = self._path(g.id)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(g.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(p)
        return g

    def get_glossary(self, gid: str) -> Optional[GlossaryData]:
        p = self._path(gid)
        if not p.exists():
            return None
        return GlossaryData.model_validate_json(p.read_text(encoding="utf-8"))

    def list_glossaries(self) -> List[GlossarySummary]:
        items: List[GlossarySummary] = []
        for p in sorted(self.dir.glob("*.json")):
            try:
                g = GlossaryData.model_validate_json(p.read_text(encoding="utf-8"))
                items.append(
                    GlossarySummary(
                        id=g.id,
                        name=g.name,
                        domain=g.domain,
                        description=g.description,
                        builtin=g.builtin,
                        term_count=len(g.terms),
                        sample_terms=g.terms[:4],
                    )
                )
            except Exception:
                continue
        # Built-ins first, then custom newest/alphabetical
        builtin_order = {g.id: i for i, g in enumerate(_builtin_definitions())}
        items.sort(key=lambda s: (0 if s.builtin else 1, builtin_order.get(s.id, 99), s.name))
        return items

    def save_custom_glossary(
        self,
        name: str,
        domain: str,
        terms: List[GlossaryTerm],
        description: str = "",
        gid: Optional[str] = None,
    ) -> GlossaryData:
        clean_id = self._safe_id(gid) if gid else f"custom_{uuid.uuid4().hex[:8]}"
        existing = self.get_glossary(clean_id)
        if existing and existing.builtin:
            raise ValueError("内置专业词库不可直接修改，请复制为自定义词库后编辑")
        g = GlossaryData(
            id=clean_id,
            name=(name or "自定义词库").strip(),
            domain=(domain or "自定义").strip(),
            description=(description or "").strip(),
            builtin=False,
            terms=_normalize_terms(terms),
            updated_at=_now_iso(),
        )
        return self._write(g)

    def delete_glossary(self, gid: str) -> bool:
        g = self.get_glossary(gid)
        if g is None:
            return False
        if g.builtin:
            raise ValueError("内置专业词库不可删除")
        self._path(gid).unlink(missing_ok=True)
        return True

    def merge_glossaries(self, glossary_ids: List[str]) -> Tuple[Dict[str, str], str]:
        """Merge selected glossaries: built-ins first, custom glossaries override on conflicts."""
        if not glossary_ids:
            return {}, ""
        loaded: List[GlossaryData] = []
        for gid in dict.fromkeys(glossary_ids):
            try:
                g = self.get_glossary(gid)
            except ValueError:
                continue
            if g is not None:
                loaded.append(g)
        if not loaded:
            return {}, ""

        # Built-ins first, then custom in selection order so custom always wins!
        loaded.sort(key=lambda g: 0 if g.builtin else 1)
        merged_ci: Dict[str, Tuple[str, str]] = {}
        for g in loaded:
            for t in g.terms:
                src = t.source.strip()
                tgt = t.target.strip()
                if src and tgt:
                    merged_ci[src.lower()] = (src, tgt)

        term_map = {src: tgt for src, tgt in merged_ci.values()}
        sig_payload = json.dumps(sorted((k, v[1]) for k, v in merged_ci.items()), ensure_ascii=False)
        sig = hashlib.sha1(sig_payload.encode("utf-8")).hexdigest()[:8]
        return term_map, sig


_SRC_HDR_WORDS = {"source", "src", "en", "english", "term", "原文", "英文", "术语", "原文术语", "原文术语(source)"}
_TGT_HDR_WORDS = {"target", "tgt", "zh", "cn", "chinese", "translation", "译文", "中文", "中文译文", "中文专业译文", "中文专业译文(target)"}
_NOTE_HDR_WORDS = {"note", "notes", "remark", "remarks", "comment", "备注", "说明"}


def _is_header_row(row_vals: List[str]) -> Tuple[bool, int, int, int]:
    """Return (looks_like_header, src_col, tgt_col, note_col)."""
    norm = [re.sub(r"\s+", "", v.strip().lower()) for v in row_vals]
    src_idx = -1
    tgt_idx = -1
    note_idx = -1
    for i, cell in enumerate(norm):
        if src_idx < 0 and (cell in _SRC_HDR_WORDS or any(k in cell for k in ("原文", "source", "english"))):
            src_idx = i
        elif tgt_idx < 0 and (cell in _TGT_HDR_WORDS or any(k in cell for k in ("译文", "中文", "target", "chinese"))):
            tgt_idx = i
        elif note_idx < 0 and (cell in _NOTE_HDR_WORDS or any(k in cell for k in ("备注", "note", "remark"))):
            note_idx = i
    if src_idx >= 0 and tgt_idx >= 0:
        return True, src_idx, tgt_idx, note_idx
    return False, 0, 1, 2


def parse_glossary_file(filename: str, content: bytes) -> Tuple[List[GlossaryTerm], int]:
    """Parse .xlsx / .csv / .tsv / .txt / .json glossary file into (terms, skipped_count)."""
    if not content:
        raise ValueError("上传的词库文件为空")

    ext = Path(filename or "").suffix.lower()
    raw_terms: List[GlossaryTerm] = []
    skipped = 0

    if ext in (".xlsx", ".xlsm"):
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.active
        rows = [["" if c is None else str(c).strip() for c in r] for r in ws.iter_rows(values_only=True)]
        wb.close()
        rows = [r for r in rows if any(c for c in r)]
        if not rows:
            raise ValueError("Excel 词库中没有有效数据行")
        is_hdr, sc, tc, nc = _is_header_row(rows[0])
        data_rows = rows[1:] if is_hdr else rows
        for r in data_rows:
            src = r[sc].strip() if sc < len(r) else ""
            tgt = r[tc].strip() if tc < len(r) else ""
            note = r[nc].strip() if (nc >= 0 and nc < len(r)) else ""
            if src and tgt:
                raw_terms.append(GlossaryTerm(source=src, target=tgt, note=note))
            else:
                skipped += 1

    elif ext == ".json":
        text = content.decode("utf-8-sig")
        obj = json.loads(text)
        if isinstance(obj, dict) and "terms" in obj and isinstance(obj["terms"], list):
            items = obj["terms"]
        elif isinstance(obj, dict):
            items = [{"source": k, "target": v} for k, v in obj.items()]
        elif isinstance(obj, list):
            items = obj
        else:
            raise ValueError("不支持的 JSON 词库格式，需为 {原文: 译文} 或 [{source, target}]")
        for it in items:
            if isinstance(it, dict):
                src = str(it.get("source") or it.get("src") or it.get("en") or "").strip()
                tgt = str(it.get("target") or it.get("tgt") or it.get("zh") or "").strip()
                note = str(it.get("note") or it.get("remark") or "").strip()
                if src and tgt:
                    raw_terms.append(GlossaryTerm(source=src, target=tgt, note=note))
                else:
                    skipped += 1
            else:
                skipped += 1

    elif ext in (".csv", ".tsv"):
        text = None
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = content.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("无法识别文件编码，请另存为 UTF-8 CSV")
        delimiter = "\t" if ext == ".tsv" else ","
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        rows = [[c.strip() for c in r] for r in reader if any(c.strip() for c in r)]
        if not rows:
            raise ValueError("CSV/TSV 词库为空")
        is_hdr, sc, tc, nc = _is_header_row(rows[0])
        data_rows = rows[1:] if is_hdr else rows
        for r in data_rows:
            src = r[sc].strip() if sc < len(r) else ""
            tgt = r[tc].strip() if tc < len(r) else ""
            note = r[nc].strip() if (nc >= 0 and nc < len(r)) else ""
            if src and tgt:
                raw_terms.append(GlossaryTerm(source=src, target=tgt, note=note))
            else:
                skipped += 1

    elif ext == ".txt":
        text = None
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = content.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("无法识别 TXT 编码，请保存为 UTF-8")
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = None
            for sep in ("\t", "=>", "->", "|", "=", ","):
                if sep in s:
                    parts = [p.strip() for p in s.split(sep, 2)]
                    break
            if parts and len(parts) >= 2 and parts[0] and parts[1]:
                note = parts[2] if len(parts) >= 3 else ""
                raw_terms.append(GlossaryTerm(source=parts[0], target=parts[1], note=note))
            else:
                skipped += 1
    else:
        raise ValueError(f"不支持的词库格式：{ext or '未知'}（支持 .xlsx / .csv / .tsv / .txt / .json）")

    terms = _normalize_terms(raw_terms)
    if not terms:
        raise ValueError("未从文件中解析出有效词条，请检查列格式是否为「原文 | 中文译文」")
    return terms, skipped


def build_glossary_template_xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "专业词库模板"

    headers = ["原文术语 (Source)", "中文专业译文 (Target)", "备注 (可选)"]
    hdr_fill = PatternFill(start_color="0F4C5C", end_color="0F4C5C", fill_type="solid")
    hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    for ci, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=ci, value=h)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24

    examples = [
        ("Plinth", "勒脚", "建筑装饰专业"),
        ("Skimming", "批腻子", "墙顶面基层处理"),
        ("Screed", "找平层", "楼地面工程"),
        ("Bulkhead", "跌级吊顶", "室内吊顶节点"),
    ]
    for ri, (src, tgt, note) in enumerate(examples, 2):
        ws.cell(row=ri, column=1, value=src)
        ws.cell(row=ri, column=2, value=tgt)
        ws.cell(row=ri, column=3, value=note)
        ws.row_dimensions[ri].height = 20

    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 28
    ws.column_dimensions["C"].width = 24
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
