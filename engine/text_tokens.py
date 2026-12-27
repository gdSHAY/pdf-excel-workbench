from __future__ import annotations

import os
import re
import statistics
import threading
from pathlib import Path
from typing import Any, List, Optional, Tuple

from .models import BBox, WordToken

_SUPERSCRIPT_MAP = {
    "0": "⁰",
    "1": "¹",
    "2": "²",
    "3": "³",
    "4": "⁴",
    "5": "⁵",
    "6": "⁶",
    "7": "⁷",
    "8": "⁸",
    "9": "⁹",
}

_UNIT_BASE_CHARS = set("mM")

_ocr_lock = threading.Lock()
_ocr_engine: Any = None
_ocr_init_error: Optional[str] = None


def _is_bold_font(fontname: str) -> bool:
    if not fontname:
        return False
    low = fontname.lower()
    return any(k in low for k in ("bold", "black", "heavy", "demi", "semi", "medi"))


def _median_size(chars: List[dict]) -> float:
    sizes = [float(c.get("size", 10.0)) for c in chars if c.get("text", "").strip()]
    if not sizes:
        return 10.0
    return float(statistics.median(sizes))


def _union_bbox(chars: List[dict]) -> BBox:
    return BBox(
        x0=round(min(float(c["x0"]) for c in chars), 2),
        y0=round(min(float(c["top"]) for c in chars), 2),
        x1=round(max(float(c["x1"]) for c in chars), 2),
        y1=round(max(float(c["bottom"]) for c in chars), 2),
    )


def _group_chars_into_runs(chars: List[dict]) -> List[List[dict]]:
    """Group PDF chars into baseline-aligned horizontal lines and attach superscripts."""
    raw = [c for c in chars if c.get("text")]
    if not raw:
        return []

    med_sz = _median_size(raw)
    # Sort main characters roughly top-to-bottom then left-to-right.
    # Separate tiny superscript/subscript candidates so they attach to their parent run cleanly.
    main_chars: List[dict] = []
    script_chars: List[dict] = []

    for c in raw:
        txt = c["text"]
        sz = float(c.get("size", med_sz))
        if txt.strip() and sz <= 0.78 * med_sz and txt.strip() in _SUPERSCRIPT_MAP:
            script_chars.append(c)
        else:
            main_chars.append(c)

    if not main_chars:
        main_chars = raw
        script_chars = []

    main_chars.sort(key=lambda c: ((float(c["top"]) + float(c["bottom"])) / 2.0, float(c["x0"])))

    runs: List[List[dict]] = []
    run_meta: List[Tuple[float, float, float, float]] = []  # (mid_y, top, bottom, med_sz)

    for c in main_chars:
        c_top = float(c["top"])
        c_bot = float(c["bottom"])
        c_mid = (c_top + c_bot) / 2.0
        c_sz = float(c.get("size", med_sz))

        placed = False
        best_idx = -1
        best_dy = 1e9
        for idx, (r_mid, r_top, r_bot, r_sz) in enumerate(run_meta):
            tol = max(2.2, 0.48 * max(r_sz, c_sz))
            dy = abs(c_mid - r_mid)
            if dy <= tol and dy < best_dy:
                best_dy = dy
                best_idx = idx
                placed = True

        if placed and best_idx >= 0:
            runs[best_idx].append(c)
            rc = runs[best_idx]
            non_sp = [x for x in rc if x["text"].strip()]
            if non_sp:
                avg_mid = sum((float(x["top"]) + float(x["bottom"])) / 2.0 for x in non_sp) / len(non_sp)
                min_top = min(float(x["top"]) for x in non_sp)
                max_bot = max(float(x["bottom"]) for x in non_sp)
                rsz = statistics.median(float(x.get("size", med_sz)) for x in non_sp)
                run_meta[best_idx] = (avg_mid, min_top, max_bot, float(rsz))
        else:
            runs.append([c])
            run_meta.append((c_mid, c_top, c_bot, c_sz))

    # Attach superscript/subscript chars to nearest overlapping baseline run.
    for sc in script_chars:
        s_top = float(sc["top"])
        s_bot = float(sc["bottom"])
        s_x0 = float(sc["x0"])
        s_mid = (s_top + s_bot) / 2.0

        best_idx = -1
        best_dist = 1e9
        for idx, (r_mid, r_top, r_bot, r_sz) in enumerate(run_meta):
            # Must overlap vertically near the parent run (superscripts sit slightly above top).
            if not (s_top >= r_top - 6.0 and s_bot <= r_bot + 3.0):
                continue
            # Must be horizontally adjacent to a non-space char in this run.
            for pc in runs[idx]:
                if not pc["text"].strip():
                    continue
                gap_right = s_x0 - float(pc["x1"])
                if -1.5 <= gap_right <= 3.5:
                    dist = abs(gap_right) + abs(s_mid - r_mid) * 0.25
                    if dist < best_dist:
                        best_dist = dist
                        best_idx = idx

        if best_idx >= 0:
            sc_copy = dict(sc)
            sc_copy["_is_script"] = True
            sc_copy["_script_kind"] = "sup" if s_mid < run_meta[best_idx][0] else "sub"
            runs[best_idx].append(sc_copy)
        else:
            runs.append([sc])
            run_meta.append((s_mid, s_top, s_bot, float(sc.get("size", med_sz))))

    # Sort chars strictly left-to-right within each run.
    for r in runs:
        r.sort(key=lambda c: (float(c["x0"]), float(c["x1"])))

    return runs


def _build_tokens_from_run(
    run: List[dict],
    has_explicit_spaces: bool,
    split_gap_ratio: float = 0.062,
    min_split_gap: float = 0.52,
    large_gap_ratio: float = 0.17,
) -> List[WordToken]:
    """Convert one baseline-aligned char run into clean WordTokens."""
    if not run:
        return []

    non_sp = [c for c in run if c["text"].strip()]
    if not non_sp:
        return []

    base_sizes = [float(c.get("size", 10.0)) for c in non_sp if not c.get("_is_script")]
    run_sz = float(statistics.median(base_sizes)) if base_sizes else float(statistics.median(float(c.get("size", 10.0)) for c in non_sp))

    # Determine inter-word threshold.
    # For PDFs that encode NO space characters (like ReportLab), positioned word breaks
    # can be as narrow as ~0.8–1.0pt for 10pt text, while normal intra-word kerning is <= 0.35pt.
    if has_explicit_spaces:
        gap_thresh = max(1.6, large_gap_ratio * run_sz)
    else:
        gap_thresh = max(min_split_gap, split_gap_ratio * run_sz)

    # Also detect column-level gaps to keep them cleanly split.
    tokens: List[WordToken] = []
    cur: List[dict] = []

    def flush() -> None:
        nonlocal cur
        if not cur:
            return
        chars_only = [c for c in cur if c["text"] != " "]
        if not chars_only:
            cur = []
            return
        parts: List[str] = []
        for idx, ch in enumerate(chars_only):
            t = ch["text"]
            if ch.get("_is_script") and ch.get("_script_kind") == "sup" and t in _SUPERSCRIPT_MAP:
                prev_ch = chars_only[idx - 1]["text"] if idx > 0 else ""
                if prev_ch in _UNIT_BASE_CHARS or prev_ch.isalpha():
                    t = _SUPERSCRIPT_MAP[t]
                else:
                    t = _SUPERSCRIPT_MAP[t]
            parts.append(t)
        text = "".join(parts).strip()
        if text:
            bb = _union_bbox(chars_only)
            non_script = [c for c in chars_only if not c.get("_is_script")] or chars_only
            fonts = [str(c.get("fontname", "")) for c in non_script]
            primary_font = max(set(fonts), key=fonts.count) if fonts else ""
            bold_ratio = sum(1 for f in fonts if _is_bold_font(f)) / max(1, len(fonts))
            avg_sz = float(statistics.median(float(c.get("size", run_sz)) for c in non_script))
            tokens.append(
                WordToken(
                    text=text,
                    x0=bb.x0,
                    y0=bb.y0,
                    x1=bb.x1,
                    y1=bb.y1,
                    size=round(avg_sz, 2),
                    fontname=primary_font,
                    is_bold=bold_ratio >= 0.5,
                    conf=1.0,
                    source="pdf_text",
                )
            )
        cur = []

    prev_non_sp: Optional[dict] = None
    saw_space = False

    for c in run:
        txt = c["text"]
        if not txt or txt in ("\r", "\n", "\t") or txt.isspace():
            saw_space = True
            continue

        if prev_non_sp is not None:
            gap = float(c["x0"]) - float(prev_non_sp["x1"])
            prev_is_script = bool(prev_non_sp.get("_is_script"))
            curr_is_script = bool(c.get("_is_script"))

            should_split = False
            if saw_space:
                should_split = True
            elif not curr_is_script and not prev_is_script:
                # Never split tightly kerned pairs inside normal words; split clear visual gaps.
                if gap >= gap_thresh:
                    should_split = True
            elif prev_is_script and not curr_is_script:
                # Closing parenthesis like `20m²)` stays attached; next word after gap splits.
                if gap >= max(gap_thresh, 0.12 * run_sz):
                    should_split = True

            # Extra safety: if font boldness changes cleanly across a small positive gap
            if not should_split and not curr_is_script and not prev_is_script and gap >= 0.35:
                if _is_bold_font(str(prev_non_sp.get("fontname", ""))) != _is_bold_font(str(c.get("fontname", ""))):
                    should_split = True

            if should_split:
                flush()

        cur.append(c)
        prev_non_sp = c
        saw_space = False

    flush()
    return tokens


def extract_pdf_tokens(page: Any, clip_bbox: Optional[Tuple[float, float, float, float]] = None) -> List[WordToken]:
    """Extract smart-spaced WordTokens from a pdfplumber page (or clipped sub-region)."""
    target = page.crop(clip_bbox) if clip_bbox is not None else page
    chars = target.chars
    if not chars:
        return []

    space_count = sum(1 for c in chars if c.get("text") == " ")
    non_space_count = sum(1 for c in chars if c.get("text", "").strip())
    # Treat page as having explicit spaces only when meaningful space characters exist.
    has_explicit_spaces = (non_space_count > 0) and (space_count / max(1, non_space_count) >= 0.04)

    runs = _group_chars_into_runs(chars)
    tokens: List[WordToken] = []
    for run in runs:
        tokens.extend(_build_tokens_from_run(run, has_explicit_spaces=has_explicit_spaces))

    # Deterministic reading order (y, then x)
    tokens.sort(key=lambda t: (round(t.y0, 1), round(t.x0, 1)))
    return tokens


def join_tokens_text(tokens: List[WordToken]) -> str:
    """Join tokens cleanly into readable text without ugly spaces before punctuation."""
    if not tokens:
        return ""
    out: List[str] = []
    for tok in tokens:
        txt = tok.text.strip()
        if not txt:
            continue
        if not out:
            out.append(txt)
            continue
        prev = out[-1]
        # Attach closing punctuation and superscripts tightly.
        if txt in (")", "]", "}", ",", ".", ";", ":", "!", "?", "%", "²", "³"):
            out[-1] = prev + txt
        elif prev.endswith(("(", "[", "{")):
            out[-1] = prev + txt
        else:
            out.append(txt)
    text = " ".join(out)
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text


def get_ocr_capability() -> Tuple[bool, str]:
    """Check if RapidOCR is importable without downloading models or touching C drive."""
    try:
        import rapidocr  # noqa: F401
        return True, "rapidocr"
    except Exception:
        try:
            import rapidocr_onnxruntime  # noqa: F401
            return True, "rapidocr_onnxruntime"
        except Exception as exc:
            return False, f"unavailable: {exc}"


def _ensure_ocr_engine(model_dir: Path) -> Any:
    """Lazy-init RapidOCR redirecting model storage strictly under D-drive model_dir."""
    global _ocr_engine, _ocr_init_error
    if _ocr_engine is not None:
        return _ocr_engine
    if _ocr_init_error is not None:
        raise RuntimeError(_ocr_init_error)

    with _ocr_lock:
        if _ocr_engine is not None:
            return _ocr_engine
        model_dir.mkdir(parents=True, exist_ok=True)
        os.environ["RAPIDOCR_HOME"] = str(model_dir)
        try:
            from rapidocr import RapidOCR
            _ocr_engine = RapidOCR()
            return _ocr_engine
        except Exception as exc1:
            try:
                from rapidocr_onnxruntime import RapidOCR as RapidOCROnnx
                _ocr_engine = RapidOCROnnx()
                return _ocr_engine
            except Exception as exc2:
                _ocr_init_error = f"RapidOCR 初始化失败: {exc1} / {exc2}"
                raise RuntimeError(_ocr_init_error) from exc2


def extract_ocr_tokens(image_path: Path, scale: float, model_dir: Path) -> Tuple[List[WordToken], List[str]]:
    """Run local OCR on rendered PNG and convert boxes back to PDF point coordinates."""
    warnings: List[str] = []
    try:
        engine = _ensure_ocr_engine(model_dir)
    except Exception as exc:
        return [], [f"OCR 引擎不可用，已跳过识别：{exc}"]

    try:
        result = engine(str(image_path))
    except Exception as exc:
        return [], [f"OCR 识别执行失败：{exc}"]

    tokens: List[WordToken] = []
    # Support RapidOCR 3.x (RapidOCROutput with .boxes, .txts, .scores)
    if hasattr(result, "boxes") and hasattr(result, "txts"):
        boxes = result.boxes if result.boxes is not None else []
        txts = result.txts if result.txts is not None else []
        scores = result.scores if result.scores is not None else [0.0] * len(txts)
        for box, txt, score in zip(boxes, txts, scores):
            txt = str(txt).strip()
            if not txt:
                continue
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            x0, x1 = min(xs) / scale, max(xs) / scale
            y0, y1 = min(ys) / scale, max(ys) / scale
            tokens.append(
                WordToken(
                    text=txt,
                    x0=round(x0, 2),
                    y0=round(y0, 2),
                    x1=round(x1, 2),
                    y1=round(y1, 2),
                    size=round(max(6.0, (y1 - y0) * 0.85), 2),
                    fontname="OCR",
                    is_bold=False,
                    conf=round(float(score), 4),
                    source="ocr",
                )
            )
    else:
        # Support rapidocr-onnxruntime tuple (items, elapse)
        items = result[0] if isinstance(result, tuple) else result
        if items:
            for item in items:
                if len(item) < 3:
                    continue
                box, txt, score = item[0], str(item[1]).strip(), float(item[2])
                if not txt:
                    continue
                xs = [float(p[0]) for p in box]
                ys = [float(p[1]) for p in box]
                x0, x1 = min(xs) / scale, max(xs) / scale
                y0, y1 = min(ys) / scale, max(ys) / scale
                tokens.append(
                    WordToken(
                        text=txt,
                        x0=round(x0, 2),
                        y0=round(y0, 2),
                        x1=round(x1, 2),
                        y1=round(y1, 2),
                        size=round(max(6.0, (y1 - y0) * 0.85), 2),
                        fontname="OCR",
                        is_bold=False,
                        conf=round(score, 4),
                        source="ocr",
                    )
                )

    tokens.sort(key=lambda t: (round(t.y0, 1), round(t.x0, 1)))
    if not tokens:
        warnings.append("OCR 未在该页面检测到文字。")
    return tokens, warnings
