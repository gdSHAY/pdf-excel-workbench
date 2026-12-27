from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import httpx
from deep_translator import DeeplTranslator, GoogleTranslator, MyMemoryTranslator

from .models import JobData, PageResult, TranslatorConfig

_cache_lock = threading.Lock()

PROVIDER_META: List[Dict[str, Any]] = [
    {"id": "google", "label": "Google 翻译", "short": "Google", "free": True, "requires_key": False, "desc": "免费 · 通用准确度高"},
    {"id": "sogou", "label": "搜狗翻译", "short": "搜狗", "free": True, "requires_key": False, "desc": "免费 · 国内直连快（已实测可用）"},
    {"id": "youdao", "label": "有道翻译", "short": "有道", "free": True, "requires_key": False, "desc": "免费 · 中文表达自然（已实测可用）"},
    {"id": "alibaba", "label": "阿里翻译", "short": "阿里", "free": True, "requires_key": False, "desc": "免费 · 工程词汇稳定（已实测可用）"},
    {"id": "bing", "label": "必应翻译 (Bing)", "short": "必应", "free": True, "requires_key": False, "desc": "免费 · 如当前网络受限可切搜狗/有道"},
    {"id": "mymemory", "label": "MyMemory", "short": "MyMemory", "free": True, "requires_key": False, "desc": "免费 · 备选接口"},
    {"id": "deepl", "label": "DeepL API", "short": "DeepL", "free": False, "requires_key": True, "desc": "需 API Key · 译文流畅"},
    {"id": "openai_compatible", "label": "自定义大模型 API", "short": "自定义API", "free": False, "requires_key": False, "desc": "OpenAI / DeepSeek / Gemini / 本地 Ollama"},
]

PROVIDER_SHORT = {p["id"]: p["short"] for p in PROVIDER_META}

API_PRESETS: List[Dict[str, str]] = [
    {"id": "deepseek", "label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    {"id": "openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    {"id": "gemini", "label": "Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.5-flash"},
    {"id": "ollama", "label": "本地 Ollama", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b"},
]

# Standardized BOQ column header dictionary
HEADER_ZH_MAP: Dict[str, str] = {
    "item": "项号",
    "item no": "项号",
    "item no.": "项号",
    "no": "序号",
    "no.": "序号",
    "ref": "编号",
    "ref.": "编号",
    "code": "编码",
    "s/n": "序号",
    "sn": "序号",
    "description": "项目特征及描述",
    "desc": "项目特征及描述",
    "particulars": "项目说明",
    "work description": "工作内容",
    "qty": "数量",
    "qty.": "数量",
    "quantity": "数量",
    "unit": "单位",
    "uom": "单位",
    "rate": "单价",
    "unit rate": "综合单价",
    "unit price": "单价",
    "price": "单价",
    "amount": "合价",
    "total": "合计",
    "sum": "金额",
    "remarks": "备注",
    "remark": "备注",
}

HEADER_ROLE_ZH: Dict[str, str] = {
    "item": "项号",
    "description": "项目特征及描述",
    "qty": "数量",
    "unit": "单位",
    "rate": "单价",
    "amount": "合价",
}

# Standardized BOQ unit dictionary
UNIT_ZH_MAP: Dict[str, str] = {
    "sm": "㎡",
    "sqm": "㎡",
    "sq.m": "㎡",
    "sq.m.": "㎡",
    "m2": "㎡",
    "m²": "㎡",
    "m": "m",
    "lm": "m",
    "l.m": "m",
    "rm": "m",
    "cm": "m³",
    "m3": "m³",
    "m³": "m³",
    "cum": "m³",
    "item": "项",
    "items": "项",
    "ls": "项",
    "l/s": "项",
    "sum": "项",
    "no": "个",
    "no.": "个",
    "nos": "个",
    "nr": "个",
    "pc": "件",
    "pcs": "件",
    "set": "套",
    "sets": "套",
    "kg": "kg",
    "kgs": "kg",
    "ton": "t",
    "tons": "t",
    "t": "t",
    "l": "L",
    "lt": "L",
    "ltr": "L",
}

_CURRENCY_KEEP = {"kshs", "ksh", "kes", "usd", "eur", "gbp", "cny", "rmb"}
_PURE_NUM_RE = re.compile(r"^-?[\d,.\s/–—-]+$")
_PAGE_CODE_RE = re.compile(r"^(?:-\s*\d+\s*-|[a-z]{1,4}\s*\d{1,3}\s*/\s*\d{1,3}|\d+)$", re.IGNORECASE)
_HAS_CHINESE_RE = re.compile(r"[\u4e00-\u9fff]")
_HAS_ALPHA_RE = re.compile(r"[A-Za-z]")


def _is_already_chinese(text: str) -> bool:
    zh_count = len(_HAS_CHINESE_RE.findall(text))
    en_count = len(re.findall(r"[A-Za-z]", text))
    return zh_count > 0 and zh_count >= en_count * 0.4


def _should_skip_translation(text: str, role: str = "other") -> bool:
    s = (text or "").strip()
    if not s:
        return True
    if not _HAS_ALPHA_RE.search(s):
        return True
    if _is_already_chinese(s):
        return True
    if _PURE_NUM_RE.match(s):
        return True
    if _PAGE_CODE_RE.match(s):
        return True
    if role == "item" and len(s) <= 8:
        return True
    if s.lower() in _CURRENCY_KEEP:
        return True
    return False


def prepare_query_text(text: str) -> str:
    """Clean glued PDF tokens strictly for the translation query (original text is NEVER mutated)."""
    s = (text or "").strip()
    if not s:
        return ""

    s = re.sub(r"(\d+(?:mm|cm|m|kg|gm|gauge))([A-Za-z]{2,})", r"\1 \2", s)
    s = re.sub(r"([A-Z]\d{2,4})([a-z]{3,})", r"\1 \2", s)
    s = re.sub(r"([a-z])([A-Z][a-z]{2,})", r"\1 \2", s)
    s = re.sub(r"([®™\"”])([A-Za-z]{2,})", r"\1 \2", s)
    s = re.sub(r"([A-Z]{3,})AND\b", r"\1 AND", s)
    s = re.sub(r"\b(Skimming|Painting|Supplying|Fixing|Plastering|Finishing|Sealing)and\b", r"\1 and", s)
    s = re.sub(r"^Ditto\s+", "Same as above, ", s, flags=re.IGNORECASE)
    s = re.sub(r"\(\s*m\.s\.?\s*\)", "(measured separately)", s, flags=re.IGNORECASE)
    s = re.sub(r"\(\s*m/s\s*\)", "(measured separately)", s, flags=re.IGNORECASE)
    s = re.sub(r"[…\.]{3,}\s*$", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _cache_namespace(cfg: TranslatorConfig, glossary_sig: str = "") -> str:
    g_part = glossary_sig if glossary_sig else "nogloss"
    if cfg.provider == "openai_compatible":
        model = (cfg.model or "default").strip()
        return f"openai_compatible:{model}:{g_part}"
    return f"{cfg.provider}:{g_part}"


def _exact_glossary_match(query: str, glossary_terms: Optional[Dict[str, str]]) -> Optional[str]:
    if not glossary_terms:
        return None
    s = (query or "").strip()
    if not s:
        return None
    trailing = ""
    core = s
    m = re.match(r"^(.*?)([:;,.。；，]+)$", s)
    if m:
        core = m.group(1).strip()
        trailing = m.group(2)
    core_norm = re.sub(r"\s+", " ", core).lower()
    for src, tgt in glossary_terms.items():
        if re.sub(r"\s+", " ", src.strip()).lower() == core_norm:
            if trailing:
                zh_punct = trailing.replace(":", "：").replace(";", "；").replace(",", "，").replace(".", "。")
                return f"{tgt}{zh_punct}"
            return tgt
    return None


def _mask_with_glossary(query: str, glossary_terms: Optional[Dict[str, str]]) -> Tuple[str, List[Tuple[str, str, str]]]:
    """Replace matched glossary terms with MT-safe uppercase codes.

    Returns (masked_text, list_of_(placeholder, original_src, zh_target)).
    """
    if not glossary_terms:
        return query, []

    sorted_items = sorted(glossary_terms.items(), key=lambda kv: len(kv[0]), reverse=True)
    mappings: List[Tuple[str, str, str]] = []
    masked = query
    idx = 1
    for src, tgt in sorted_items:
        src_clean = src.strip()
        if not src_clean or not tgt.strip():
            continue
        pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(src_clean)}(?![A-Za-z0-9])", re.IGNORECASE)
        if pat.search(masked):
            code = f"QZX{idx:02d}Q"
            # Avoid replacing inside previously inserted QZX placeholders
            if code in masked:
                continue
            masked_new = pat.sub(code, masked)
            if masked_new != masked:
                masked = masked_new
                mappings.append((code, src_clean, tgt.strip()))
                idx += 1
    return masked, mappings


def _unmask_glossary(translated: str, mappings: List[Tuple[str, str, str]]) -> Optional[str]:
    """Restore placeholders back to exact glossary Chinese terms.

    Returns None if any placeholder was dropped/corrupted by MT (triggers safe fallback).
    """
    if not mappings:
        return translated
    out = translated
    for code, _src, tgt in mappings:
        pat = re.compile(re.escape(code), re.IGNORECASE)
        if not pat.search(out):
            return None
        out = pat.sub(tgt, out)
    # Remove stray ASCII spaces introduced directly beside Chinese characters around restored terms
    out = re.sub(r"([\u4e00-\u9fff])\s+([\u4e00-\u9fff])", r"\1\2", out)
    return out.strip()


def _translate_with_glossary(query: str, cfg: TranslatorConfig, glossary_terms: Optional[Dict[str, str]]) -> str:
    exact = _exact_glossary_match(query, glossary_terms)
    if exact is not None:
        return exact

    if cfg.provider == "openai_compatible":
        out = _translate_openai_batch([query], cfg, glossary_terms=glossary_terms)
        if query in out and out[query].strip():
            return out[query].strip()
        raise RuntimeError("自定义 API 返回为空")

    masked, mappings = _mask_with_glossary(query, glossary_terms)
    if not mappings:
        return _translate_single_provider(query, cfg)

    raw_mt = _translate_single_provider(masked, cfg)
    restored = _unmask_glossary(raw_mt, mappings)
    if restored is not None and not re.search(r"QZX\d{2}Q", restored, re.IGNORECASE):
        return restored

    # Safe fallback: if MT dropped/altered any placeholder, re-translate unmasked so zero placeholders leak!
    return _translate_single_provider(query, cfg)


def _load_cache(cache_path: Path) -> Dict[str, str]:
    if not cache_path.exists():
        return {}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except Exception:
        pass
    return {}


def _save_cache(cache_path: Path, cache: Dict[str, str]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(cache_path)


def _translate_sogou(query: str) -> str:
    try:
        import translators as ts
        out = ts.translate_text(query, translator="sogou", from_language="auto", to_language="zh-CHS", timeout=10)
        if out and str(out).strip():
            return str(out).strip()
    except Exception:
        pass

    # Direct Sogou web API fallback
    with httpx.Client(
        timeout=10.0,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
            "Referer": "https://fanyi.sogou.com/text",
        },
    ) as client:
        r0 = client.get("https://fanyi.sogou.com/text")
        m = re.search(r'secretCode["\']?\s*[:=]\s*["\']?(\w+)', r0.text)
        sc = m.group(1) if m else "109984457"
        sign = hashlib.md5(f"autozh-CHS{query}{sc}".encode("utf-8")).hexdigest()
        payload = {
            "from": "auto",
            "to": "zh-CHS",
            "text": query,
            "client": "pc",
            "fr": "browser_pc",
            "needQc": 1,
            "s": sign,
            "uuid": str(uuid.uuid4()),
            "exchange": False,
        }
        r1 = client.post("https://fanyi.sogou.com/api/transpc/text/result", json=payload)
        r1.raise_for_status()
        data = r1.json()
        dit = data.get("data", {}).get("translate", {}).get("dit")
        if dit and str(dit).strip():
            return str(dit).strip()
    raise RuntimeError("搜狗翻译返回为空")


def _translate_bing(query: str) -> str:
    # Try direct Bing ttranslatev3 first
    try:
        with httpx.Client(
            follow_redirects=True,
            timeout=10.0,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Edg/126.0.0.0 Safari/537.36",
            },
        ) as client:
            r = client.get("https://www.bing.com/translator")
            ig = re.search(r'IG:"([^"]+)"', r.text)
            iid = re.search(r'data-iid="([^"]+)"', r.text)
            params = re.search(r'params_AbusePreventionHelper\s*=\s*\[(\d+),\s*"([^"]+)",\s*(\d+)\]', r.text)
            if ig and params:
                key, token = params.group(1), params.group(2)
                iid_val = iid.group(1) if iid else "translator.5028"
                tr = client.post(
                    "https://www.bing.com/ttranslatev3",
                    params={"isVertical": "1", "IG": ig.group(1), "IID": f"{iid_val}.1"},
                    data={
                        "fromLang": "auto-detect",
                        "to": "zh-Hans",
                        "text": query,
                        "token": token,
                        "key": key,
                    },
                    headers={"Origin": "https://www.bing.com", "Referer": "https://www.bing.com/translator"},
                )
                if tr.status_code == 200 and tr.text.strip():
                    arr = tr.json()
                    if isinstance(arr, list) and arr and arr[0].get("translations"):
                        txt = arr[0]["translations"][0].get("text", "").strip()
                        if txt:
                            return txt
    except Exception:
        pass

    # Try translators package Bing adapter
    try:
        import translators as ts
        out = ts.translate_text(query, translator="bing", from_language="auto", to_language="zh-Hans", timeout=10)
        if out and str(out).strip():
            return str(out).strip()
    except Exception as exc:
        raise RuntimeError(f"必应翻译当前不可用或受到网络限制（可切换 Google/搜狗/有道/阿里）：{exc}") from exc

    raise RuntimeError("必应翻译返回为空，当前网络环境可能受限（请切换 Google、搜狗、有道或阿里翻译）")


def _translate_google(query: str) -> str:
    # Prefer direct GTX endpoint (fewer rate-limits & faster) then fall back to deep_translator
    try:
        with httpx.Client(timeout=10.0) as client:
            r = client.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "auto", "tl": "zh-CN", "dt": "t", "q": query},
            )
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list) and data and isinstance(data[0], list):
                    joined = "".join(str(seg[0]) for seg in data[0] if seg and seg[0])
                    if joined.strip():
                        return joined.strip()
    except Exception:
        pass

    res = GoogleTranslator(source="auto", target="zh-CN").translate(query)
    if res and str(res).strip():
        return str(res).strip()
    raise RuntimeError("Google 翻译返回为空或触发限流（可切换搜狗/有道/阿里翻译）")


def _translate_single_provider(query: str, cfg: TranslatorConfig) -> str:
    p = cfg.provider
    if p == "google":
        return _translate_google(query)

    if p == "sogou":
        return _translate_sogou(query)

    if p == "youdao":
        import translators as ts
        out = ts.translate_text(query, translator="youdao", from_language="auto", to_language="zh-CHS", timeout=10)
        if out and str(out).strip():
            return str(out).strip()
        raise RuntimeError("有道翻译返回为空")

    if p == "alibaba":
        import translators as ts
        out = ts.translate_text(query, translator="alibaba", from_language="en", to_language="zh", timeout=10)
        if out and str(out).strip():
            return str(out).strip()
        raise RuntimeError("阿里翻译返回为空")

    if p == "bing":
        return _translate_bing(query)

    if p == "mymemory":
        res = MyMemoryTranslator(source="en-GB", target="zh-CN").translate(query)
        if res and str(res).strip():
            return str(res).strip()
        raise RuntimeError("MyMemory 翻译返回为空")

    if p == "deepl":
        if not (cfg.api_key or "").strip():
            raise RuntimeError("请先填写 DeepL API Key")
        res = DeeplTranslator(
            api_key=cfg.api_key.strip(),
            source="en",
            target="zh",
            use_free_api=not cfg.deepl_pro,
        ).translate(query)
        if res and str(res).strip():
            return str(res).strip()
        raise RuntimeError("DeepL API 返回为空")

    if p == "openai_compatible":
        out = _translate_openai_batch([query], cfg)
        if query in out and out[query].strip():
            return out[query].strip()
        raise RuntimeError("自定义 API 返回为空")

    raise RuntimeError(f"不支持的翻译引擎：{p}")


def _translate_openai_batch(
    queries: List[str],
    cfg: TranslatorConfig,
    glossary_terms: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    base_url = (cfg.base_url or "").strip().rstrip("/")
    if not base_url:
        raise RuntimeError("请填写自定义 API Base URL（如 https://api.deepseek.com/v1）")
    model = (cfg.model or "").strip() or "gpt-4o-mini"
    api_key = (cfg.api_key or "").strip()
    is_local = any(h in base_url for h in ("127.0.0.1", "localhost"))
    if not api_key and not is_local:
        raise RuntimeError("请填写 API Key（本地 Ollama 可留空）")

    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    sys_prompt = (cfg.custom_prompt or "").strip() or (
        "你是资深工程造价(BOQ/QS)翻译专家。请将输入的 JSON 数组中的每条文本精准翻译为简体中文，"
        "严格保留数字、规格尺寸、标准编号(如 BS1230/BS4483)和货币代码。"
        "仅返回一个 JSON 对象，格式为 {\"translations\": [\"译文0\", \"译文1\", ...]}，长度必须与输入完全一致。"
    )
    if glossary_terms:
        joined_low = " \n ".join(queries).lower()
        hits = [f"- {src} => {tgt}" for src, tgt in glossary_terms.items() if src.lower() in joined_low]
        if hits:
            sys_prompt += "\n\n请严格遵循以下专业术语对照表（优先使用表内指定译法）：\n" + "\n".join(hits[:80])

    out: Dict[str, str] = {}
    batch_size = 20
    with httpx.Client(timeout=45.0) as client:
        for i in range(0, len(queries), batch_size):
            chunk = queries[i : i + batch_size]
            user_msg = json.dumps(chunk, ensure_ascii=False)
            payload: Dict[str, Any] = {
                "model": model,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_msg},
                ],
                "temperature": 0.1,
            }
            resp = client.post(endpoint, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"API 请求失败 ({resp.status_code})：{resp.text[:220]}")
            data = resp.json()
            content = data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
            # Strip optional markdown code fences
            content = re.sub(r"^```(?:json)?\s*", "", content)
            content = re.sub(r"\s*```$", "", content)
            parsed = json.loads(content)
            arr = parsed.get("translations") if isinstance(parsed, dict) else parsed
            if not isinstance(arr, list) or len(arr) != len(chunk):
                raise RuntimeError("自定义 API 返回的 JSON 译文数量与输入不一致")
            for q, zh in zip(chunk, arr):
                out[q] = str(zh).strip()
    return out


def _translate_batch(
    queries: List[str],
    cache_path: Path,
    cfg: TranslatorConfig,
    glossary_terms: Optional[Dict[str, str]] = None,
    glossary_sig: str = "",
) -> Tuple[Dict[str, str], str]:
    """Translate unique prepared query strings with provider+glossary-scoped JSON cache."""
    if not queries:
        return {}, f"{cfg.provider}_zh"

    ns = _cache_namespace(cfg, glossary_sig=glossary_sig)
    unique = list(dict.fromkeys(q for q in queries if q.strip()))
    with _cache_lock:
        cache = _load_cache(cache_path)

    results: Dict[str, str] = {}
    missing: List[str] = []
    for q in unique:
        # Exact glossary match never even needs cache or network
        exact = _exact_glossary_match(q, glossary_terms)
        if exact is not None:
            results[q] = exact
            continue
        key = f"{ns}::{q}"
        if key in cache and cache[key].strip():
            results[q] = cache[key]
        else:
            missing.append(q)

    errors: List[str] = []
    new_entries: Dict[str, str] = {}
    if missing:
        if cfg.provider == "openai_compatible":
            batch_out = _translate_openai_batch(missing, cfg, glossary_terms=glossary_terms)
            for q, zh in batch_out.items():
                results[q] = zh
                new_entries[f"{ns}::{q}"] = zh
        else:
            workers = 2 if cfg.provider == "google" else (3 if cfg.provider in ("sogou", "youdao", "alibaba", "bing") else 4)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = {}
                for q in missing:
                    def _run(text: str = q) -> str:
                        last_e: Optional[Exception] = None
                        for attempt in range(2):
                            try:
                                return _translate_with_glossary(text, cfg, glossary_terms)
                            except Exception as exc:
                                last_e = exc
                                time.sleep(0.3 * (attempt + 1))
                        raise last_e or RuntimeError("翻译失败")
                    futs[pool.submit(_run)] = q

                for fut in as_completed(futs):
                    q = futs[fut]
                    try:
                        zh = fut.result()
                        results[q] = zh
                        new_entries[f"{ns}::{q}"] = zh
                    except Exception as exc:
                        errors.append(str(exc))
                        results[q] = q

        if new_entries:
            with _cache_lock:
                latest = _load_cache(cache_path)
                latest.update(new_entries)
                _save_cache(cache_path, latest)

        # If EVERY missing query failed, raise so UI surfaces the real provider error!
        if missing and not new_entries and errors:
            raise RuntimeError(errors[0])

    return results, f"{cfg.provider}_zh"


def test_translator_connection(
    cfg: TranslatorConfig,
    sample_text: str = "12mm thick to new masonry walls",
    glossary_terms: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    matched_terms: List[str] = []
    if glossary_terms:
        low = sample_text.lower()
        for src, tgt in glossary_terms.items():
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(src)}(?![A-Za-z0-9])", low, re.IGNORECASE):
                matched_terms.append(f"{src}→{tgt}")
    try:
        translated = _translate_with_glossary(sample_text, cfg, glossary_terms)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": True,
            "provider": cfg.provider,
            "sample": sample_text,
            "translated": translated,
            "matched_terms": matched_terms[:8],
            "elapsed_ms": elapsed_ms,
            "error": "",
        }
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": False,
            "provider": cfg.provider,
            "sample": sample_text,
            "translated": "",
            "matched_terms": matched_terms[:8],
            "elapsed_ms": elapsed_ms,
            "error": str(exc),
        }


def _translate_header_text(header: str, role: str) -> Tuple[str, Optional[str]]:
    raw = (header or "").strip()
    if not raw:
        return "", None
    if _is_already_chinese(raw):
        return raw, None
    key = re.sub(r"\s+", " ", raw.lower()).strip()
    if key in HEADER_ZH_MAP:
        return HEADER_ZH_MAP[key], None
    if role in HEADER_ROLE_ZH:
        return HEADER_ROLE_ZH[role], None
    if not _HAS_ALPHA_RE.search(raw):
        return raw, None
    return "", prepare_query_text(raw)


def _translate_unit_text(unit_text: str) -> Optional[str]:
    return UNIT_ZH_MAP.get((unit_text or "").strip().lower())


def _apply_page_translation(page: PageResult, cache_map: Dict[str, str], engine_name: str, force: bool = False) -> None:
    role_by_col = {c.index: c.role for c in page.columns}

    for col in page.columns:
        if col.header_zh and not force:
            continue
        imm, q = _translate_header_text(col.header, col.role)
        col.header_zh = imm if q is None else cache_map.get(q, col.header)

    hdr_zh: List[str] = []
    for line in page.page_header_lines:
        if _should_skip_translation(line):
            hdr_zh.append(line)
        else:
            hdr_zh.append(cache_map.get(prepare_query_text(line), line))
    page.page_header_lines_zh = hdr_zh

    ftr_zh: List[str] = []
    for line in page.page_footer_lines:
        if _should_skip_translation(line):
            ftr_zh.append(line)
        else:
            ftr_zh.append(cache_map.get(prepare_query_text(line), line))
    page.page_footer_lines_zh = ftr_zh

    for row in page.rows:
        for cell in row.cells:
            if cell.text_zh and not force:
                continue
            txt = (cell.text or "").strip()
            if not txt:
                cell.text_zh = ""
                continue
            role = role_by_col.get(cell.col, "other")
            if role == "unit":
                mapped = _translate_unit_text(txt)
                if mapped is not None:
                    cell.text_zh = mapped
                    continue
            if _should_skip_translation(txt, role=role):
                cell.text_zh = cell.text
                continue
            cell.text_zh = cache_map.get(prepare_query_text(txt), cell.text)

    page.translated = True
    page.translation_engine = engine_name


def _collect_page_queries(page: PageResult, force: bool = False) -> List[str]:
    queries: List[str] = []
    role_by_col = {c.index: c.role for c in page.columns}

    for col in page.columns:
        if col.header_zh and not force:
            continue
        _, q = _translate_header_text(col.header, col.role)
        if q:
            queries.append(q)

    for line in page.page_header_lines + page.page_footer_lines:
        if not _should_skip_translation(line):
            queries.append(prepare_query_text(line))

    for row in page.rows:
        for cell in row.cells:
            if cell.text_zh and not force:
                continue
            txt = (cell.text or "").strip()
            if not txt:
                continue
            role = role_by_col.get(cell.col, "other")
            if role == "unit" and _translate_unit_text(txt) is not None:
                continue
            if _should_skip_translation(txt, role=role):
                continue
            queries.append(prepare_query_text(txt))

    return queries


def translate_page(
    page: PageResult,
    cache_path: Path,
    force: bool = False,
    config: Optional[TranslatorConfig] = None,
    glossary_terms: Optional[Dict[str, str]] = None,
    glossary_sig: str = "",
) -> PageResult:
    cfg = config or TranslatorConfig()
    queries = _collect_page_queries(page, force=force)
    cache_map, eng = _translate_batch(queries, cache_path, cfg, glossary_terms=glossary_terms, glossary_sig=glossary_sig)
    _apply_page_translation(page, cache_map, eng, force=force)
    return page


def translate_job(
    job: JobData,
    cache_path: Path,
    force: bool = False,
    config: Optional[TranslatorConfig] = None,
    glossary_terms: Optional[Dict[str, str]] = None,
    glossary_sig: str = "",
) -> JobData:
    cfg = config or TranslatorConfig()
    all_queries: List[str] = []
    for p in job.pages:
        all_queries.extend(_collect_page_queries(p, force=force))
    cache_map, eng = _translate_batch(all_queries, cache_path, cfg, glossary_terms=glossary_terms, glossary_sig=glossary_sig)
    for p in job.pages:
        _apply_page_translation(p, cache_map, eng, force=force)
    job.translated = True
    job.translation_engine = eng
    return job
