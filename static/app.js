(() => {
  "use strict";

  const STRATEGY_LABELS = {
    borderless: "无框线",
    lattice: "有框线",
    ocr: "OCR",
    empty: "空白",
  };

  const PROVIDER_LABELS = {
    google: "Google",
    sogou: "搜狗",
    youdao: "有道",
    alibaba: "阿里",
    bing: "必应",
    mymemory: "MyMemory",
    deepl: "DeepL",
    openai_compatible: "自定义API",
  };

  const API_PRESETS = {
    deepseek: { base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
    openai: { base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
    gemini: { base_url: "https://generativelanguage.googleapis.com/v1beta/openai", model: "gemini-2.5-flash" },
    ollama: { base_url: "http://127.0.0.1:11434/v1", model: "qwen2.5:7b" },
  };

  const ROW_TYPE_ORDER = ["meta_header", "item", "section", "preamble", "summary", "meta_footer", "other"];
  const ROW_TYPE_LABELS = {
    meta_header: "页眉",
    item: "清单项",
    section: "分部标题",
    preamble: "说明行",
    summary: "汇总行",
    meta_footer: "页脚",
    other: "其他",
  };

  const state = {
    job: null,
    activePageNum: 1,
    selectedPageNum: null,
    selectedRowId: null,
    selectedCol: null,
    zoom: 1.0,
    thumbWidth: 118,
    showBoxes: true,
    showDividers: true,
    syncScroll: true,
    showParallelZh: true,
    filterIssues: false,
    auditOpen: false,
    draftDividersByPage: {}, // { [pageNum]: number[] }
    saveTimers: {},          // { [pageNum]: timerId }
    samples: [],
    isSyncingScroll: false,
    syncUnlockTimer: null,
    scrollRaf: null,
    transConfig: {
      provider: "google",
      api_key: "",
      base_url: "",
      model: "",
      deepl_pro: false,
      custom_prompt: "",
      remember_key: true,
      glossary_ids: [],
    },
    glossaries: [],
    draftGlossaryIds: [],
    pendingImportFile: null,
    editingGlossary: null, // { id, name, domain, builtin, terms: [] }
  };

  const $ = (id) => document.getElementById(id);

  function toast(msg, kind = "info") {
    const stack = $("toastStack");
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => el.remove(), 3500);
  }

  function setLoading(show, msg = "正在解析 PDF 表格...") {
    $("loadingMessage").textContent = msg;
    $("loadingOverlay").classList.toggle("hidden", !show);
  }

  function setSaveState(kind, text) {
    const el = $("saveIndicator");
    el.className = `save-indicator ${kind}`;
    el.textContent = text;
  }

  function getPage(pageNum) {
    if (!state.job || !state.job.pages.length) return null;
    return state.job.pages.find((p) => p.page_num === pageNum) || null;
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const data = await res.json();
        detail = data.detail || detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return res;
  }

  function engineShortName(eng) {
    if (!eng) return "";
    const key = String(eng).replace(/_zh$/, "");
    return PROVIDER_LABELS[key] || key;
  }

  // ---------------- Translation Config Persistence ----------------
  function loadTransConfig() {
    try {
      const raw = localStorage.getItem("px_translator_cfg");
      if (raw) {
        const parsed = JSON.parse(raw);
        state.transConfig = Object.assign({}, state.transConfig, parsed);
      }
    } catch (_) {}
    updateProviderPill();
  }

  function saveTransConfig() {
    try {
      const toStore = Object.assign({}, state.transConfig);
      if (!toStore.remember_key) toStore.api_key = "";
      localStorage.setItem("px_translator_cfg", JSON.stringify(toStore));
    } catch (_) {}
    updateProviderPill();
  }

  function updateProviderPill() {
    const name = PROVIDER_LABELS[state.transConfig.provider] || state.transConfig.provider;
    const gids = state.transConfig.glossary_ids || [];
    let suffix = "";
    if (gids.length === 1) {
      const found = state.glossaries.find((g) => g.id === gids[0]);
      suffix = found ? ` · ${found.domain || found.name}` : " · 1词库";
    } else if (gids.length > 1) {
      suffix = ` · ${gids.length}词库`;
    }
    $("providerPillLabel").textContent = `翻译设置 (${name}${suffix})`;
  }

  function buildRequestTransConfig(cfgOverride = null) {
    const c = cfgOverride || state.transConfig;
    return {
      provider: c.provider,
      api_key: c.api_key || "",
      base_url: c.base_url || "",
      model: c.model || "",
      deepl_pro: Boolean(c.deepl_pro),
      custom_prompt: c.custom_prompt || "",
      glossary_ids: Array.isArray(c.glossary_ids) ? c.glossary_ids : [],
    };
  }

  // ---------------- Domain Glossaries ----------------
  async function loadGlossaries() {
    try {
      const res = await api("/api/glossaries");
      const data = await res.json();
      state.glossaries = data.glossaries || [];
      renderGlossaryGrid();
      updateProviderPill();
    } catch (_) {}
  }

  function renderGlossaryGrid() {
    const grid = $("glossaryGrid");
    if (!grid) return;
    grid.innerHTML = "";
    const selectedSet = new Set(state.draftGlossaryIds || []);

    if (!state.glossaries.length) {
      grid.innerHTML = `<div style="font-size:12px;color:#64748b;grid-column:1/-1;padding:6px;">暂无词库，可点击「导入词库」或「新建词库」</div>`;
      return;
    }

    state.glossaries.forEach((g) => {
      const card = document.createElement("div");
      const isSel = selectedSet.has(g.id);
      card.className = `glossary-card ${isSel ? "selected" : ""}`;

      const top = document.createElement("div");
      top.className = "gc-top";
      const lbl = document.createElement("label");
      lbl.className = "gc-check";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = isSel;
      chk.addEventListener("change", () => {
        const s = new Set(state.draftGlossaryIds || []);
        if (chk.checked) s.add(g.id);
        else s.delete(g.id);
        state.draftGlossaryIds = Array.from(s);
        card.classList.toggle("selected", chk.checked);
      });
      const nm = document.createElement("span");
      nm.className = "gc-name";
      nm.textContent = g.name;
      nm.title = g.description || g.name;
      lbl.appendChild(chk);
      lbl.appendChild(nm);

      const tag = document.createElement("span");
      tag.className = `gc-tag ${g.builtin ? "" : "custom"}`;
      tag.textContent = g.builtin ? g.domain : `自定义·${g.domain}`;
      top.appendChild(lbl);
      top.appendChild(tag);

      const meta = document.createElement("div");
      meta.className = "gc-meta";
      const sample = (g.sample_terms || []).slice(0, 2).map((t) => `${t.source}→${t.target}`).join("、");
      const cntSpan = document.createElement("span");
      cntSpan.style.overflow = "hidden";
      cntSpan.style.textOverflow = "ellipsis";
      cntSpan.style.whiteSpace = "nowrap";
      cntSpan.textContent = `${g.term_count} 条${sample ? " · " + sample : ""}`;
      cntSpan.title = sample;

      const btns = document.createElement("div");
      btns.className = "gc-btns";
      const btnView = document.createElement("button");
      btnView.type = "button";
      btnView.className = "gc-link";
      btnView.textContent = g.builtin ? "查看" : "编辑";
      btnView.addEventListener("click", () => openGlossaryEditor(g.id));
      btns.appendChild(btnView);

      if (!g.builtin) {
        const btnDel = document.createElement("button");
        btnDel.type = "button";
        btnDel.className = "gc-link del";
        btnDel.textContent = "删除";
        btnDel.addEventListener("click", () => deleteCustomGlossary(g.id, g.name));
        btns.appendChild(btnDel);
      }

      meta.appendChild(cntSpan);
      meta.appendChild(btns);
      card.appendChild(top);
      card.appendChild(meta);
      grid.appendChild(card);
    });
  }

  async function openGlossaryEditor(gid) {
    try {
      const res = await api(`/api/glossaries/${gid}`);
      const g = await res.json();
      state.editingGlossary = {
        id: g.id,
        name: g.name,
        domain: g.domain,
        description: g.description || "",
        builtin: Boolean(g.builtin),
        terms: (g.terms || []).map((t) => ({ source: t.source, target: t.target, note: t.note || "" })),
      };
      renderGlossaryEditor();
    } catch (err) {
      toast(`读取词库失败：${err.message}`, "error");
    }
  }

  function openNewGlossaryEditor() {
    state.editingGlossary = {
      id: null,
      name: "我的专业词库",
      domain: "自定义",
      description: "",
      builtin: false,
      terms: [],
    };
    renderGlossaryEditor();
  }

  function renderGlossaryEditor() {
    const g = state.editingGlossary;
    const box = $("glossaryEditorBox");
    if (!g) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    $("geName").value = g.name;
    $("geName").disabled = g.builtin;
    $("geDomain").value = g.domain;
    $("geDomain").disabled = g.builtin;
    $("geBadge").textContent = g.builtin ? "内置只读" : "自定义可编辑";
    $("geBadge").className = `ge-badge ${g.builtin ? "" : "custom"}`;
    $("btnCloneGlossary").classList.toggle("hidden", !g.builtin);
    $("btnSaveGlossary").classList.toggle("hidden", g.builtin);
    $("geAddRow").classList.toggle("hidden", g.builtin);

    const tbody = $("geTermsBody");
    tbody.innerHTML = "";
    if (!g.terms.length) {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td colspan="3" style="text-align:center;color:#64748b;padding:12px;">暂无词条，请在上方添加或导入文件</td>`;
      tbody.appendChild(tr);
      return;
    }
    g.terms.forEach((t, idx) => {
      const tr = document.createElement("tr");
      const tdS = document.createElement("td");
      tdS.textContent = t.source;
      const tdT = document.createElement("td");
      tdT.textContent = t.target;
      const tdA = document.createElement("td");
      tdA.style.textAlign = "center";
      if (!g.builtin) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "gc-link del";
        b.textContent = "删";
        b.addEventListener("click", () => {
          g.terms.splice(idx, 1);
          renderGlossaryEditor();
        });
        tdA.appendChild(b);
      } else {
        tdA.textContent = "—";
        tdA.style.color = "#94a3b8";
      }
      tr.appendChild(tdS);
      tr.appendChild(tdT);
      tr.appendChild(tdA);
      tbody.appendChild(tr);
    });
  }

  async function saveEditingGlossary() {
    const g = state.editingGlossary;
    if (!g || g.builtin) return;
    const name = $("geName").value.trim() || "自定义词库";
    const domain = $("geDomain").value.trim() || "自定义";
    try {
      const url = g.id ? `/api/glossaries/${g.id}` : "/api/glossaries";
      const method = g.id ? "PUT" : "POST";
      const res = await api(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, domain, description: g.description || "", terms: g.terms }),
      });
      const saved = await res.json();
      if (!state.draftGlossaryIds.includes(saved.id)) {
        state.draftGlossaryIds.push(saved.id);
      }
      state.editingGlossary = null;
      renderGlossaryEditor();
      await loadGlossaries();
      toast(`词库「${saved.name}」已保存（${saved.terms.length} 条）`, "success");
    } catch (err) {
      toast(`保存词库失败：${err.message}`, "error");
    }
  }

  async function deleteCustomGlossary(gid, gname) {
    try {
      await api(`/api/glossaries/${gid}`, { method: "DELETE" });
      state.draftGlossaryIds = (state.draftGlossaryIds || []).filter((id) => id !== gid);
      state.transConfig.glossary_ids = (state.transConfig.glossary_ids || []).filter((id) => id !== gid);
      saveTransConfig();
      if (state.editingGlossary && state.editingGlossary.id === gid) {
        state.editingGlossary = null;
        renderGlossaryEditor();
      }
      await loadGlossaries();
      toast(`已删除词库「${gname}」`, "info");
    } catch (err) {
      toast(`删除词库失败：${err.message}`, "error");
    }
  }

  async function confirmGlossaryImport() {
    const f = state.pendingImportFile;
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    fd.append("name", $("impGlossaryName").value.trim() || f.name.replace(/\.[^.]+$/, ""));
    fd.append("domain", $("impGlossaryDomain").value.trim() || "自定义");
    try {
      const res = await api("/api/glossaries/import", { method: "POST", body: fd });
      const data = await res.json();
      const gid = data.glossary.id;
      if (!state.draftGlossaryIds.includes(gid)) state.draftGlossaryIds.push(gid);
      state.pendingImportFile = null;
      $("glossaryImportBar").classList.add("hidden");
      await loadGlossaries();
      toast(`成功导入词库「${data.glossary.name}」：${data.imported} 条（跳过 ${data.skipped} 行）`, "success");
    } catch (err) {
      toast(`导入词库失败：${err.message}`, "error");
    }
  }

  async function openTranslateModal() {
    const c = state.transConfig;
    const radio = document.querySelector(`input[name="transProvider"][value="${c.provider}"]`);
    if (radio) radio.checked = true;
    $("deeplApiKey").value = c.provider === "deepl" ? (c.api_key || "") : "";
    $("deeplPro").checked = Boolean(c.deepl_pro);
    $("apiBaseUrl").value = c.base_url || "";
    $("apiKeyInput").value = c.provider === "openai_compatible" ? (c.api_key || "") : "";
    $("apiModel").value = c.model || "";
    $("apiPrompt").value = c.custom_prompt || "";
    $("chkRememberKey").checked = Boolean(c.remember_key);
    state.draftGlossaryIds = Array.isArray(c.glossary_ids) ? c.glossary_ids.slice() : [];
    state.editingGlossary = null;
    state.pendingImportFile = null;
    $("glossaryImportBar").classList.add("hidden");
    $("glossaryEditorBox").classList.add("hidden");
    $("transTestResult").classList.add("hidden");
    syncModalProviderBoxes();
    $("translateModal").classList.remove("hidden");
    await loadGlossaries();
  }

  function readModalTransConfig() {
    const checked = document.querySelector('input[name="transProvider"]:checked');
    const provider = checked ? checked.value : "google";
    const api_key =
      provider === "deepl"
        ? $("deeplApiKey").value.trim()
        : provider === "openai_compatible"
        ? $("apiKeyInput").value.trim()
        : "";
    return {
      provider,
      api_key,
      base_url: $("apiBaseUrl").value.trim(),
      model: $("apiModel").value.trim(),
      deepl_pro: $("deeplPro").checked,
      custom_prompt: $("apiPrompt").value.trim(),
      remember_key: $("chkRememberKey").checked,
      glossary_ids: Array.isArray(state.draftGlossaryIds) ? state.draftGlossaryIds.slice() : [],
    };
  }

  function syncModalProviderBoxes() {
    const checked = document.querySelector('input[name="transProvider"]:checked');
    const p = checked ? checked.value : "google";
    $("deeplConfigBox").classList.toggle("hidden", p !== "deepl");
    $("customApiBox").classList.toggle("hidden", p !== "openai_compatible");
  }

  async function testModalConnection() {
    const cfg = readModalTransConfig();
    const box = $("transTestResult");
    const sample =
      cfg.glossary_ids && cfg.glossary_ids.length
        ? "12mm thick plaster on plinths; skimming and floor finish"
        : "12mm thick to new masonry walls";
    box.className = "test-result-box";
    box.textContent = `正在测试 ${PROVIDER_LABELS[cfg.provider] || cfg.provider}...`;
    box.classList.remove("hidden");
    try {
      const res = await api("/api/translate/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          config: buildRequestTransConfig(cfg),
          sample_text: sample,
        }),
      });
      const data = await res.json();
      if (data.ok) {
        box.className = "test-result-box ok";
        const hits = data.matched_terms && data.matched_terms.length ? ` ｜ 命中词库：${data.matched_terms.join("、")}` : "";
        box.textContent = `✓ 连接成功 (${data.elapsed_ms}ms)：${data.translated}${hits}`;
      } else {
        box.className = "test-result-box err";
        box.textContent = `✕ 测试失败 (${data.elapsed_ms}ms)：${data.error}`;
      }
    } catch (err) {
      box.className = "test-result-box err";
      box.textContent = `✕ 请求异常：${err.message}`;
    }
  }

  // ---------------- Samples & History ----------------
  async function loadSamples() {
    try {
      const res = await api("/api/samples");
      const data = await res.json();
      state.samples = data.samples || [];
      const host = $("sampleList");
      host.innerHTML = "";
      state.samples.slice(0, 6).forEach((s) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `sample-chip ${s.recommended ? "rec" : ""}`;
        btn.textContent = s.recommended ? `推荐：${s.name}` : s.name;
        btn.addEventListener("click", () => loadFromPath(s.path));
        host.appendChild(btn);
      });
    } catch (_) {}
  }

  async function refreshHistory() {
    try {
      const res = await api("/api/jobs");
      const data = await res.json();
      const jobs = data.jobs || [];
      $("historyCount").textContent = String(jobs.length);
      const list = $("historyList");
      list.innerHTML = "";
      if (!jobs.length) {
        list.innerHTML = `<div style="padding:18px;color:#64748b;text-align:center;">暂无历史任务</div>`;
        return;
      }
      jobs.forEach((j) => {
        const card = document.createElement("div");
        card.className = "history-card";
        const auditText =
          j.audit_failed > 0
            ? `异常 ${j.audit_failed}`
            : j.audit_passed > 0
            ? `校验通过 ${j.audit_passed}`
            : "无金额校验";
        const transTag = j.translated ? " · 已翻译" : "";
        card.innerHTML = `
          <div class="history-card-top">
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(j.filename)}</span>
            <button type="button" class="btn btn-xs btn-danger-ghost" data-del="${j.job_id}">删除</button>
          </div>
          <div class="history-card-meta">
            <span>${j.page_count} 页 · ${j.item_rows} 清单项${transTag}</span>
            <span>${auditText}</span>
          </div>
        `;
        card.addEventListener("click", (ev) => {
          if (ev.target && ev.target.dataset && ev.target.dataset.del) {
            ev.stopPropagation();
            deleteJob(ev.target.dataset.del);
            return;
          }
          openJob(j.job_id);
          $("historyDrawer").classList.add("hidden");
        });
        list.appendChild(card);
      });
    } catch (_) {}
  }

  // ---------------- Job Operations ----------------
  async function uploadFile(file) {
    if (!file) return;
    setLoading(true, `正在上传并解析 ${file.name}...`);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("mode", $("modeSelect").value);
      fd.append("auto_translate", "false");
      const res = await api("/api/jobs", { method: "POST", body: fd });
      const job = await res.json();
      setJob(job);
      refreshHistory();
      toast(`解析完成：${job.filename}（共 ${job.pages.length} 页）`, "success");
    } catch (err) {
      toast(`上传解析失败：${err.message}`, "error");
    } finally {
      setLoading(false);
    }
  }

  async function loadFromPath(filePath) {
    setLoading(true, "正在加载并解析测试样本...");
    try {
      const res = await api("/api/jobs/from-path", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          path: filePath,
          mode: $("modeSelect").value,
          auto_translate: false,
        }),
      });
      const job = await res.json();
      setJob(job);
      refreshHistory();
      toast(`已加载：${job.filename}（共 ${job.pages.length} 页，点击「翻译中文」可按需翻译）`, "success");
    } catch (err) {
      toast(`加载样本失败：${err.message}`, "error");
    } finally {
      setLoading(false);
    }
  }

  async function openJob(jobId) {
    setLoading(true, "正在读取任务数据...");
    try {
      const res = await api(`/api/jobs/${jobId}`);
      const job = await res.json();
      setJob(job);
    } catch (err) {
      toast(`读取任务失败：${err.message}`, "error");
    } finally {
      setLoading(false);
    }
  }

  async function deleteJob(jobId) {
    try {
      await api(`/api/jobs/${jobId}`, { method: "DELETE" });
      if (state.job && state.job.job_id === jobId) {
        state.job = null;
        $("emptyState").classList.remove("hidden");
        $("splitContainer").classList.add("hidden");
        $("btnExport").disabled = true;
        $("btnReparse").disabled = true;
        $("btnTranslate").disabled = true;
        $("pageJumpInput").disabled = true;
        $("pageJumpTotal").textContent = "/ 0 页";
        $("fileMeta").textContent = "尚未加载 PDF 文件";
        $("transStatusBadge").textContent = "未翻译";
        $("transStatusBadge").className = "trans-status-badge";
      }
      refreshHistory();
      toast("任务已删除", "info");
    } catch (err) {
      toast(`删除失败：${err.message}`, "error");
    }
  }

  function setJob(job) {
    // Clear pending timers from previous job
    Object.values(state.saveTimers).forEach((t) => clearTimeout(t));
    state.saveTimers = {};
    state.job = job;
    state.activePageNum = job.pages.length ? job.pages[0].page_num : 1;
    state.selectedPageNum = null;
    state.selectedRowId = null;
    state.selectedCol = null;
    state.draftDividersByPage = {};
    state.filterIssues = false;

    $("emptyState").classList.add("hidden");
    $("splitContainer").classList.remove("hidden");
    $("btnExport").disabled = false;
    $("btnReparse").disabled = false;
    $("btnTranslate").disabled = false;
    $("pageJumpInput").disabled = false;
    $("pageJumpInput").max = String(job.pages.length);
    $("pageJumpInput").value = String(state.activePageNum);
    $("pageJumpTotal").textContent = `/ ${job.pages.length} 页`;

    const stem = job.filename.replace(/\.pdf$/i, "");
    $("exportName").value = stem;
    $("fileMeta").textContent = `${job.filename} · 共 ${job.page_count} 页`;
    $("statusText").textContent = `当前任务：${job.filename}`;
    setSaveState("saved", "已同步");

    updateTransStatusBadge();
    renderAll();

    $("pdfViewport").scrollTop = 0;
    $("gridViewport").scrollTop = 0;
    requestAnimationFrame(() => {
      fitZoomToWidth();
      updateThumbViewportIndicator();
    });
  }

  function updateTransStatusBadge() {
    if (!state.job) return;
    const anyTrans = state.job.pages.some((p) => p.translated);
    const badge = $("transStatusBadge");
    if (anyTrans) {
      const eng = state.job.translation_engine || state.job.pages.find((p) => p.translation_engine)?.translation_engine || "";
      badge.className = "trans-status-badge done";
      badge.textContent = eng ? `已翻译 · ${engineShortName(eng)}` : "已翻译";
      $("btnTranslate").textContent = "重新翻译";
    } else {
      badge.className = "trans-status-badge";
      badge.textContent = "未翻译";
      $("btnTranslate").textContent = "翻译中文";
    }
  }

  // ---------------- Rendering All 3 Columns ----------------
  function renderAll() {
    if (!state.job) return;
    updateTransStatusBadge();
    renderThumbSidebar();
    renderPdfStack();
    renderTableStack();
    renderDocMetricsAndAudit();
    renderInspector();
    updateRowActionButtons();
    requestAnimationFrame(() => updateThumbViewportIndicator());
  }

  // Column 1: Figure-1 Thumbnail Sidebar
  function renderThumbSidebar() {
    const list = $("thumbList");
    list.innerHTML = "";
    if (!state.job) return;

    state.job.pages.forEach((p) => {
      const card = document.createElement("div");
      card.className = `thumb-card ${p.page_num === state.activePageNum ? "active" : ""}`;
      card.dataset.pageNum = String(p.page_num);

      const hasErr = p.audit_checks.some((c) => c.status === "mismatch");
      const dotCls = hasErr ? "error" : p.translated ? "translated" : "";
      const imgUrl = `/api/jobs/${state.job.job_id}/pages/${p.page_num}/image?t=${encodeURIComponent(state.job.updated_at)}`;

      const wrap = document.createElement("div");
      wrap.className = "thumb-img-wrap";
      wrap.style.width = `${state.thumbWidth}px`;

      const img = document.createElement("img");
      img.src = imgUrl;
      img.loading = "lazy";
      img.alt = `第${p.page_num}页缩略图`;
      img.draggable = false;
      wrap.appendChild(img);

      // Figure-1 shaded masks + crisp red viewport border
      const shadeTop = document.createElement("div");
      shadeTop.className = "thumb-shade-top";
      const shadeBot = document.createElement("div");
      shadeBot.className = "thumb-shade-bottom";
      const rect = document.createElement("div");
      rect.className = "thumb-viewport-rect";
      wrap.appendChild(shadeTop);
      wrap.appendChild(shadeBot);
      wrap.appendChild(rect);

      // Click or vertical drag inside thumbnail jumps PDF & table seamlessly
      const jumpAtClientY = (clientY) => {
        const wRect = wrap.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (clientY - wRect.top) / Math.max(1, wRect.height)));
        jumpToPageRatio(p.page_num, ratio);
      };
      wrap.addEventListener("mousedown", (ev) => {
        ev.preventDefault();
        jumpAtClientY(ev.clientY);
        const onMove = (mv) => jumpAtClientY(mv.clientY);
        const onUp = () => {
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
        };
        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });

      const cap = document.createElement("div");
      cap.className = "thumb-caption";
      cap.innerHTML = `<span class="thumb-dot ${dotCls}"></span><span>第${p.page_num}页</span>`;

      card.appendChild(wrap);
      card.appendChild(cap);
      card.addEventListener("click", (ev) => {
        if (ev.target === wrap || wrap.contains(ev.target)) return;
        jumpToPage(p.page_num, true);
      });
      list.appendChild(card);
    });
  }

  function applyThumbZoom() {
    document.querySelectorAll(".thumb-img-wrap").forEach((el) => {
      el.style.width = `${state.thumbWidth}px`;
    });
    updateThumbViewportIndicator();
  }

  function updateThumbViewportIndicator() {
    if (!state.job) return;
    const vp = $("pdfViewport");
    const vpRect = vp.getBoundingClientRect();
    const vpTop = vpRect.top;
    const vpBot = vpRect.bottom;
    const vpMid = vpTop + vpRect.height * 0.38;

    let bestPage = state.activePageNum;
    let bestOverlap = -1;

    document.querySelectorAll(".pdf-page-block").forEach((block) => {
      const pno = Number(block.dataset.pageNum);
      const frame = block.querySelector(".page-frame");
      const card = document.querySelector(`.thumb-card[data-page-num="${pno}"]`);
      if (!frame || !card) return;

      const fRect = frame.getBoundingClientRect();
      const visTop = Math.max(fRect.top, vpTop);
      const visBot = Math.min(fRect.bottom, vpBot);
      const overlap = visBot - visTop;

      if (overlap > bestOverlap) {
        bestOverlap = overlap;
        bestPage = pno;
      }
      if (fRect.top <= vpMid && fRect.bottom >= vpMid) {
        bestPage = pno;
      }

      if (overlap > 10 && fRect.height > 0) {
        const topPct = Math.max(0, Math.min(100, ((visTop - fRect.top) / fRect.height) * 100));
        const botPct = Math.max(0, Math.min(100, ((visBot - fRect.top) / fRect.height) * 100));
        const hPct = Math.max(4, botPct - topPct);

        card.classList.add("has-viewport");
        const st = card.querySelector(".thumb-shade-top");
        const sb = card.querySelector(".thumb-shade-bottom");
        const vr = card.querySelector(".thumb-viewport-rect");
        st.style.top = "0%";
        st.style.height = `${topPct}%`;
        sb.style.top = `${Math.min(100, topPct + hPct)}%`;
        sb.style.height = `${Math.max(0, 100 - (topPct + hPct))}%`;
        vr.style.top = `${topPct}%`;
        vr.style.height = `${hPct}%`;
      } else {
        card.classList.remove("has-viewport");
      }
    });

    if (bestPage !== state.activePageNum) {
      setActivePageIndicator(bestPage);
    }
  }

  function setActivePageIndicator(pageNum) {
    state.activePageNum = pageNum;
    $("pageJumpInput").value = String(pageNum);
    document.querySelectorAll(".thumb-card").forEach((c) => {
      c.classList.toggle("active", Number(c.dataset.pageNum) === pageNum);
    });
    document.querySelectorAll(".pdf-page-block").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.pageNum) === pageNum);
    });
    document.querySelectorAll(".page-table-section").forEach((s) => {
      s.classList.toggle("active", Number(s.dataset.pageNum) === pageNum);
    });
  }

  // Column 2: Seamless Continuous Vertical PDF Stack
  function renderPdfStack() {
    const stack = $("pdfContinuousStack");
    stack.innerHTML = "";
    if (!state.job) return;

    state.job.pages.forEach((p) => {
      const block = document.createElement("div");
      block.className = `pdf-page-block ${p.page_num === state.activePageNum ? "active" : ""}`;
      block.dataset.pageNum = String(p.page_num);

      const ribbon = document.createElement("div");
      ribbon.className = "pdf-page-ribbon";
      const stratLbl = STRATEGY_LABELS[p.strategy_used] || p.strategy_used;
      ribbon.innerHTML = `
        <span>第 ${p.page_num} 页 <span class="strat-tag ${p.strategy_used}">${stratLbl}</span> · ${p.rows.length} 行</span>
        <span class="ribbon-actions"></span>
      `;
      const btnApply = document.createElement("button");
      btnApply.type = "button";
      btnApply.className = "btn btn-xs btn-primary";
      btnApply.textContent = "按列线重析";
      btnApply.dataset.applyPage = String(p.page_num);
      btnApply.classList.toggle("hidden", !state.draftDividersByPage[p.page_num]);
      btnApply.addEventListener("click", () => reparsePage(p.page_num, state.draftDividersByPage[p.page_num]));
      ribbon.querySelector(".ribbon-actions").appendChild(btnApply);

      const ruler = document.createElement("div");
      ruler.className = "divider-ruler";
      ruler.title = "点击标尺新增列线 · 拖动列线调整 · 双击移除";
      ruler.addEventListener("click", (ev) => {
        if (!state.showDividers) return;
        const rect = ruler.getBoundingClientRect();
        const xPt = Number(((ev.clientX - rect.left) / state.zoom).toFixed(1));
        if (xPt <= 10 || xPt >= p.width - 10) return;
        const list = getActiveDividers(p).slice();
        if (list.some((d) => Math.abs(d - xPt) < 8)) return;
        list.push(xPt);
        list.sort((a, b) => a - b);
        state.draftDividersByPage[p.page_num] = list;
        btnApply.classList.remove("hidden");
        renderPageDividers(p, block);
      });

      const frame = document.createElement("div");
      frame.className = "page-frame";

      const img = document.createElement("img");
      img.src = `/api/jobs/${state.job.job_id}/pages/${p.page_num}/image?t=${encodeURIComponent(state.job.updated_at)}`;
      img.loading = "lazy";
      img.draggable = false;
      img.alt = `第 ${p.page_num} 页预览`;

      const bboxLayer = document.createElement("div");
      bboxLayer.className = "bbox-layer";
      const dividerLayer = document.createElement("div");
      dividerLayer.className = "divider-layer";

      frame.appendChild(img);
      frame.appendChild(bboxLayer);
      frame.appendChild(dividerLayer);

      block.appendChild(ribbon);
      block.appendChild(ruler);
      block.appendChild(frame);
      stack.appendChild(block);

      applyBlockGeometry(p, block);
    });
  }

  function applyBlockGeometry(page, block) {
    const w = Math.round(page.width * state.zoom);
    const h = Math.round(page.height * state.zoom);
    const frame = block.querySelector(".page-frame");
    const img = frame.querySelector("img");
    const ruler = block.querySelector(".divider-ruler");
    const ribbon = block.querySelector(".pdf-page-ribbon");
    frame.style.width = `${w}px`;
    frame.style.height = `${h}px`;
    img.style.width = `${w}px`;
    img.style.height = `${h}px`;
    ruler.style.width = `${w}px`;
    ribbon.style.width = `${w}px`;
    ruler.classList.toggle("hidden", !state.showDividers);

    renderPageBoxes(page, block);
    renderPageDividers(page, block);
  }

  function applyZoomToAllPages() {
    if (!state.job) return;
    $("zoomLabel").textContent = `${Math.round(state.zoom * 100)}%`;
    state.job.pages.forEach((p) => {
      const block = document.querySelector(`.pdf-page-block[data-page-num="${p.page_num}"]`);
      if (block) applyBlockGeometry(p, block);
    });
    updateThumbViewportIndicator();
  }

  function fitZoomToWidth() {
    if (!state.job || !state.job.pages.length) return;
    const maxW = Math.max(...state.job.pages.map((p) => p.width));
    const vp = $("pdfViewport");
    const avail = Math.max(220, vp.clientWidth - 36);
    state.zoom = Math.max(0.4, Math.min(2.2, avail / maxW));
    applyZoomToAllPages();
  }

  function renderPageBoxes(page, block) {
    const layer = block.querySelector(".bbox-layer");
    layer.innerHTML = "";
    if (!state.showBoxes) return;

    const issueKeys = new Set();
    const errorKeys = new Set();
    page.audit_issues.forEach((iss) => {
      const k = `${iss.row_id}:${iss.col}`;
      if (iss.severity === "error") errorKeys.add(k);
      else issueKeys.add(k);
    });

    page.rows.forEach((row) => {
      row.cells.forEach((cell) => {
        if (!cell.bbox || !cell.text) return;
        const div = document.createElement("div");
        const key = `${row.id}:${cell.col}`;
        const cls = ["cell-box", `row-${row.row_type}`];
        if (errorKeys.has(key)) cls.push("has-error");
        else if (issueKeys.has(key)) cls.push("has-issue");
        if (state.selectedPageNum === page.page_num && state.selectedRowId === row.id && state.selectedCol === cell.col) {
          cls.push("selected");
        }
        div.className = cls.join(" ");
        div.style.left = `${cell.bbox.x0 * state.zoom}px`;
        div.style.top = `${cell.bbox.y0 * state.zoom}px`;
        div.style.width = `${Math.max(4, (cell.bbox.x1 - cell.bbox.x0) * state.zoom)}px`;
        div.style.height = `${Math.max(4, (cell.bbox.y1 - cell.bbox.y0) * state.zoom)}px`;
        div.title = cell.notice ? `${cell.text}\n⚠ ${cell.notice}` : cell.text;
        div.addEventListener("click", (ev) => {
          ev.stopPropagation();
          selectCell(page.page_num, row.id, cell.col, true, false);
        });
        layer.appendChild(div);
      });
    });
  }

  function getActiveDividers(page) {
    if (state.draftDividersByPage[page.page_num] !== undefined) {
      return state.draftDividersByPage[page.page_num];
    }
    if (!page.columns || page.columns.length <= 1) return [];
    return page.columns.slice(0, -1).map((c) => Number(c.x1.toFixed(1)));
  }

  function renderPageDividers(page, block) {
    const layer = block.querySelector(".divider-layer");
    layer.innerHTML = "";
    if (!state.showDividers) return;

    const btnApply = block.querySelector(`[data-apply-page="${page.page_num}"]`);
    const divs = getActiveDividers(page);
    divs.forEach((xPt, idx) => {
      const handle = document.createElement("div");
      handle.className = "col-divider";
      handle.style.left = `${xPt * state.zoom}px`;
      handle.title = `列线 ${idx + 1} (${xPt.toFixed(1)}pt) · 拖动调整 · 双击移除`;

      handle.addEventListener("mousedown", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        handle.classList.add("dragging");
        const startX = ev.clientX;
        const origPt = xPt;
        const list = getActiveDividers(page).slice();

        const onMove = (mv) => {
          const dxPx = mv.clientX - startX;
          const newPt = Math.max(12, Math.min(page.width - 12, origPt + dxPx / state.zoom));
          list[idx] = Number(newPt.toFixed(1));
          handle.style.left = `${newPt * state.zoom}px`;
        };
        const onUp = () => {
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
          handle.classList.remove("dragging");
          list.sort((a, b) => a - b);
          state.draftDividersByPage[page.page_num] = list;
          if (btnApply) btnApply.classList.remove("hidden");
          renderPageDividers(page, block);
        };
        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });

      handle.addEventListener("dblclick", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        const list = getActiveDividers(page).slice();
        list.splice(idx, 1);
        state.draftDividersByPage[page.page_num] = list;
        if (btnApply) btnApply.classList.remove("hidden");
        renderPageDividers(page, block);
      });

      layer.appendChild(handle);
    });
  }

  // Column 3: Seamless Continuous Multi-Page Table Editor
  function renderTableStack() {
    const stack = $("tableContinuousStack");
    stack.innerHTML = "";
    if (!state.job) return;

    state.job.pages.forEach((p) => {
      stack.appendChild(buildPageTableSection(p));
    });
  }

  function buildPageTableSection(page) {
    const sec = document.createElement("section");
    sec.className = `page-table-section ${page.page_num === state.activePageNum ? "active" : ""}`;
    sec.dataset.pageNum = String(page.page_num);

    const items = page.rows.filter((r) => r.row_type === "item").length;
    const passed = page.audit_checks.filter((c) => c.status === "passed").length;
    const failed = page.audit_checks.filter((c) => c.status === "mismatch").length;
    const auditPill =
      failed > 0
        ? `<span class="metric-pill pill-audit err">异常 ${failed}/${passed + failed}</span>`
        : passed > 0
        ? `<span class="metric-pill pill-audit ok">校验 ${passed}/${passed}</span>`
        : "";
    const stratLbl = STRATEGY_LABELS[page.strategy_used] || page.strategy_used;

    const banner = document.createElement("div");
    banner.className = "table-page-banner";
    banner.innerHTML = `
      <div class="banner-meta">
        <span>第 ${page.page_num} 页</span>
        <span class="strat-tag ${page.strategy_used}">${stratLbl}</span>
        <span style="font-weight:500;opacity:0.85;">${page.rows.length} 行 · ${items} 清单项</span>
        ${auditPill}
      </div>
      <div class="banner-actions"></div>
    `;
    const btnLocate = document.createElement("button");
    btnLocate.type = "button";
    btnLocate.className = "btn btn-xs btn-ghost";
    btnLocate.textContent = "定位原图";
    btnLocate.addEventListener("click", () => jumpToPage(page.page_num, false));

    const btnRep = document.createElement("button");
    btnRep.type = "button";
    btnRep.className = "btn btn-xs btn-outline";
    btnRep.textContent = "重析此页";
    btnRep.addEventListener("click", () => reparsePage(page.page_num, null));

    banner.querySelector(".banner-actions").appendChild(btnLocate);
    banner.querySelector(".banner-actions").appendChild(btnRep);
    sec.appendChild(banner);

    const table = document.createElement("table");
    table.className = "data-grid";
    const thead = document.createElement("thead");
    const tbody = document.createElement("tbody");

    const hasZhData =
      page.translated ||
      page.columns.some((c) => c.header_zh) ||
      page.rows.some((r) => r.cells.some((c) => c.text_zh));
    const showZh = state.showParallelZh && hasZhData;
    const k = page.columns.length;

    if (showZh) {
      const grpTr = document.createElement("tr");
      const thIdx = document.createElement("th");
      thIdx.className = "col-idx";
      thIdx.rowSpan = 2;
      thIdx.textContent = "#";
      grpTr.appendChild(thIdx);

      const thType = document.createElement("th");
      thType.className = "col-type";
      thType.rowSpan = 2;
      thType.textContent = "行类型";
      grpTr.appendChild(thType);

      const gOrig = document.createElement("th");
      gOrig.className = "group-orig";
      gOrig.colSpan = Math.max(1, k);
      gOrig.textContent = "原文清单 (Original)";
      grpTr.appendChild(gOrig);

      const thSep = document.createElement("th");
      thSep.className = "col-sep";
      thSep.rowSpan = 2;
      grpTr.appendChild(thSep);

      const gZh = document.createElement("th");
      gZh.className = "group-zh";
      gZh.colSpan = Math.max(1, k);
      gZh.textContent = "中文翻译清单 (并列对照)";
      grpTr.appendChild(gZh);
      thead.appendChild(grpTr);

      const htr = document.createElement("tr");
      page.columns.forEach((col) => {
        const th = document.createElement("th");
        const inp = document.createElement("input");
        inp.className = "hdr-input";
        inp.value = col.header;
        inp.addEventListener("change", () => {
          col.header = inp.value;
          scheduleSave(page.page_num);
        });
        th.appendChild(inp);
        htr.appendChild(th);
      });
      page.columns.forEach((col) => {
        const th = document.createElement("th");
        th.className = "th-zh";
        const inp = document.createElement("input");
        inp.className = "hdr-input";
        inp.value = col.header_zh || col.header;
        inp.addEventListener("change", () => {
          col.header_zh = inp.value;
          scheduleSave(page.page_num);
        });
        th.appendChild(inp);
        htr.appendChild(th);
      });
      thead.appendChild(htr);
    } else {
      const htr = document.createElement("tr");
      const thIdx = document.createElement("th");
      thIdx.className = "col-idx";
      thIdx.textContent = "#";
      htr.appendChild(thIdx);

      const thType = document.createElement("th");
      thType.className = "col-type";
      thType.textContent = "行类型";
      htr.appendChild(thType);

      page.columns.forEach((col) => {
        const th = document.createElement("th");
        const inp = document.createElement("input");
        inp.className = "hdr-input";
        inp.value = col.header;
        inp.addEventListener("change", () => {
          col.header = inp.value;
          scheduleSave(page.page_num);
        });
        th.appendChild(inp);
        htr.appendChild(th);
      });
      thead.appendChild(htr);
    }

    const issueMap = new Map();
    page.audit_issues.forEach((iss) => {
      const key = `${iss.row_id}:${iss.col}`;
      const prev = issueMap.get(key);
      if (!prev || iss.severity === "error") issueMap.set(key, iss);
    });

    const visibleRows = state.filterIssues
      ? page.rows.filter((r) => page.audit_issues.some((i) => i.row_id === r.id) || r.notes.length > 0)
      : page.rows;

    if (!visibleRows.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = showZh ? k * 2 + 3 : k + 2;
      td.style.padding = "18px";
      td.style.textAlign = "center";
      td.style.color = "#64748b";
      td.textContent = state.filterIssues ? "此页无待复核项" : "未提取到表格数据";
      tr.appendChild(td);
      tbody.appendChild(tr);
    } else {
      visibleRows.forEach((row) => {
        const origIndex = page.rows.indexOf(row);
        const allConfirmed = row.cells.some((c) => c.text) && row.cells.filter((c) => c.text).every((c) => c.confirmed);
        const tr = document.createElement("tr");
        tr.dataset.pageNum = String(page.page_num);
        tr.dataset.rowId = row.id;
        tr.className = `row-${row.row_type}`;
        if (state.selectedPageNum === page.page_num && state.selectedRowId === row.id) tr.classList.add("row-selected");
        if (allConfirmed) tr.classList.add("row-confirmed");

        const tdIdx = document.createElement("td");
        tdIdx.className = "td-idx";
        tdIdx.textContent = String(origIndex + 1);
        tdIdx.addEventListener("click", () => selectCell(page.page_num, row.id, state.selectedCol ?? 0, false, true));
        tr.appendChild(tdIdx);

        const tdType = document.createElement("td");
        tdType.className = "td-type";
        const badge = document.createElement("button");
        badge.type = "button";
        badge.className = `type-badge ${row.row_type}`;
        badge.textContent = ROW_TYPE_LABELS[row.row_type] || row.row_type;
        badge.title = "点击切换行类型";
        badge.addEventListener("click", () => {
          const next = ROW_TYPE_ORDER[(ROW_TYPE_ORDER.indexOf(row.row_type) + 1) % ROW_TYPE_ORDER.length];
          row.row_type = next;
          replacePageSection(page);
          const block = document.querySelector(`.pdf-page-block[data-page-num="${page.page_num}"]`);
          if (block) renderPageBoxes(page, block);
          renderDocMetricsAndAudit();
          scheduleSave(page.page_num);
        });
        tdType.appendChild(badge);
        tr.appendChild(tdType);

        page.columns.forEach((col, ci) => {
          let cell = row.cells[ci];
          if (!cell) {
            cell = { col: ci, text: "", text_zh: "", bbox: null, conf: 1.0, confirmed: false, source: "manual", staggered: false, notice: "" };
            row.cells[ci] = cell;
          }
          const td = document.createElement("td");
          td.dataset.pageNum = String(page.page_num);
          td.dataset.rowId = row.id;
          td.dataset.col = String(ci);
          const iss = issueMap.get(`${row.id}:${ci}`);
          if (iss) td.classList.add(iss.severity === "error" ? "cell-error" : "cell-notice");
          if (cell.staggered) td.classList.add("cell-staggered");
          if (state.selectedPageNum === page.page_num && state.selectedRowId === row.id && state.selectedCol === ci) {
            td.classList.add("cell-selected");
          }

          const edit = document.createElement("div");
          edit.className = `cell-edit role-${col.role}`;
          edit.contentEditable = "true";
          edit.spellcheck = false;
          edit.textContent = cell.text;
          edit.addEventListener("focus", () => selectCell(page.page_num, row.id, ci, false, true));
          edit.addEventListener("input", () => {
            cell.text = edit.textContent || "";
            cell.source = "manual";
            scheduleSave(page.page_num);
          });
          td.appendChild(edit);
          tr.appendChild(td);
        });

        if (showZh) {
          const tdSep = document.createElement("td");
          tdSep.className = "td-sep";
          tr.appendChild(tdSep);

          page.columns.forEach((col, ci) => {
            const cell = row.cells[ci];
            const td = document.createElement("td");
            td.className = "td-zh";
            td.dataset.pageNum = String(page.page_num);
            td.dataset.rowId = row.id;
            td.dataset.col = String(ci);
            if (state.selectedPageNum === page.page_num && state.selectedRowId === row.id && state.selectedCol === ci) {
              td.classList.add("cell-selected");
            }

            const edit = document.createElement("div");
            edit.className = `cell-edit role-${col.role}`;
            edit.contentEditable = "true";
            edit.spellcheck = false;
            edit.textContent = cell.text_zh || "";
            edit.addEventListener("focus", () => selectCell(page.page_num, row.id, ci, false, true));
            edit.addEventListener("input", () => {
              cell.text_zh = edit.textContent || "";
              scheduleSave(page.page_num);
            });
            td.appendChild(edit);
            tr.appendChild(td);
          });
        }

        tbody.appendChild(tr);
      });
    }

    table.appendChild(thead);
    table.appendChild(tbody);
    sec.appendChild(table);
    return sec;
  }

  function replacePageSection(page) {
    const oldSec = document.querySelector(`.page-table-section[data-page-num="${page.page_num}"]`);
    if (oldSec) {
      oldSec.replaceWith(buildPageTableSection(page));
    }
  }

  // ---------------- Selection & Cross-Pane Sync ----------------
  function selectCell(pageNum, rowId, colIdx, scrollGrid, scrollPdf) {
    state.selectedPageNum = pageNum;
    state.selectedRowId = rowId;
    state.selectedCol = colIdx;
    setActivePageIndicator(pageNum);

    const page = getPage(pageNum);
    if (!page) return;

    document.querySelectorAll(".data-grid tbody tr").forEach((tr) => {
      tr.classList.toggle("row-selected", Number(tr.dataset.pageNum) === pageNum && tr.dataset.rowId === rowId);
    });
    document.querySelectorAll(".data-grid tbody td").forEach((td) => {
      td.classList.toggle(
        "cell-selected",
        Number(td.dataset.pageNum) === pageNum && td.dataset.rowId === rowId && Number(td.dataset.col) === colIdx
      );
    });

    // Update bounding box highlight across all pages
    state.job.pages.forEach((p) => {
      const block = document.querySelector(`.pdf-page-block[data-page-num="${p.page_num}"]`);
      if (block) renderPageBoxes(p, block);
    });

    if (scrollGrid) {
      const td = document.querySelector(
        `.data-grid tbody td[data-page-num="${pageNum}"][data-row-id="${rowId}"][data-col="${colIdx}"]`
      );
      if (td) {
        lockSyncScroll();
        td.scrollIntoView({ block: "center", inline: "nearest", behavior: "smooth" });
      }
    }

    if (scrollPdf) {
      const row = page.rows.find((r) => r.id === rowId);
      const cell = row && row.cells[colIdx];
      const block = document.querySelector(`.pdf-page-block[data-page-num="${pageNum}"]`);
      if (cell && cell.bbox && block) {
        const frame = block.querySelector(".page-frame");
        const vp = $("pdfViewport");
        const frameTopInVp = frame.offsetTop - vp.offsetTop;
        const targetY = frameTopInVp + cell.bbox.y0 * state.zoom - vp.clientHeight * 0.35;
        if (targetY < vp.scrollTop || targetY > vp.scrollTop + vp.clientHeight * 0.5) {
          lockSyncScroll();
          vp.scrollTo({ top: Math.max(0, targetY), behavior: "smooth" });
        }
      }
    }

    renderInspector();
    updateRowActionButtons();
  }

  function lockSyncScroll() {
    state.isSyncingScroll = true;
    if (state.syncUnlockTimer) clearTimeout(state.syncUnlockTimer);
    state.syncUnlockTimer = setTimeout(() => {
      state.isSyncingScroll = false;
    }, 520);
  }

  function jumpToPage(pageNum, alsoScrollTable) {
    const pno = Math.max(1, Math.min(state.job ? state.job.pages.length : 1, Number(pageNum) || 1));
    setActivePageIndicator(pno);
    const block = document.querySelector(`.pdf-page-block[data-page-num="${pno}"]`);
    if (block) {
      lockSyncScroll();
      const vp = $("pdfViewport");
      vp.scrollTo({ top: Math.max(0, block.offsetTop - vp.offsetTop - 10), behavior: "smooth" });
    }
    if (alsoScrollTable) {
      const sec = document.querySelector(`.page-table-section[data-page-num="${pno}"]`);
      if (sec) {
        const gvp = $("gridViewport");
        gvp.scrollTo({ top: Math.max(0, sec.offsetTop - gvp.offsetTop), behavior: "smooth" });
      }
    }
    requestAnimationFrame(() => updateThumbViewportIndicator());
  }

  function jumpToPageRatio(pageNum, ratio) {
    const block = document.querySelector(`.pdf-page-block[data-page-num="${pageNum}"]`);
    if (!block) return;
    setActivePageIndicator(pageNum);
    const frame = block.querySelector(".page-frame");
    const vp = $("pdfViewport");
    const targetTop = (frame.offsetTop - vp.offsetTop) + ratio * frame.offsetHeight - vp.clientHeight * 0.45;
    lockSyncScroll();
    vp.scrollTop = Math.max(0, targetTop);
    updateThumbViewportIndicator();
    if (state.syncScroll) {
      const sec = document.querySelector(`.page-table-section[data-page-num="${pageNum}"]`);
      if (sec) {
        const gvp = $("gridViewport");
        gvp.scrollTop = Math.max(0, (sec.offsetTop - gvp.offsetTop) + ratio * Math.max(0, sec.offsetHeight - gvp.clientHeight * 0.5));
      }
    }
  }

  function renderInspector() {
    const loc = $("inspLoc");
    const detail = $("inspDetail");
    if (!state.selectedPageNum || !state.selectedRowId) {
      loc.textContent = "点击右侧单元格或左侧识别框进行联动校对";
      detail.textContent = "";
      return;
    }
    const page = getPage(state.selectedPageNum);
    if (!page) return;
    const rIdx = page.rows.findIndex((r) => r.id === state.selectedRowId);
    if (rIdx < 0) return;
    const row = page.rows[rIdx];
    const col = page.columns[state.selectedCol ?? 0];
    const cell = row.cells[state.selectedCol ?? 0];
    loc.textContent = `第 ${page.page_num} 页 · 第 ${rIdx + 1} 行 · ${col ? col.header : "—"}`;
    const parts = [];
    if (cell && cell.source === "ocr") parts.push(`OCR 置信度 ${(cell.conf * 100).toFixed(1)}%`);
    if (cell && cell.staggered) parts.push("原表纵向错位排版，已自动归并");
    if (cell && cell.notice) parts.push(cell.notice);
    else if (row.notes && row.notes.length) parts.push(row.notes[0]);
    if (cell && cell.bbox) parts.push(`坐标 (${cell.bbox.x0.toFixed(0)}, ${cell.bbox.y0.toFixed(0)})`);
    detail.textContent = parts.join(" · ") || "原生文本 · 无异常";
  }

  function renderDocMetricsAndAudit() {
    if (!state.job) return;
    let totalRows = 0;
    let totalItems = 0;
    let totalSections = 0;
    let passed = 0;
    let failed = 0;
    let issuesCount = 0;

    const entries = [];
    state.job.pages.forEach((p) => {
      totalRows += p.rows.length;
      totalItems += p.rows.filter((r) => r.row_type === "item").length;
      totalSections += p.rows.filter((r) => r.row_type === "section").length;
      p.audit_checks.forEach((c) => {
        if (c.status === "passed") passed += 1;
        else failed += 1;
        entries.push({
          pageNum: p.page_num,
          rowId: c.row_id,
          col: p.columns.find((x) => x.role === "amount")?.index ?? 0,
          badge: c.status,
          badgeText: `P${p.page_num} ${c.status === "passed" ? "通过" : "不符"}`,
          msg: c.message,
        });
      });
      p.audit_issues.forEach((i) => {
        issuesCount += 1;
        entries.push({
          pageNum: p.page_num,
          rowId: i.row_id,
          col: i.col ?? 0,
          badge: i.severity === "error" ? "mismatch" : i.severity,
          badgeText: `P${p.page_num} ${i.severity === "error" ? "错误" : i.severity === "warning" ? "需核对" : "提示"}`,
          msg: i.message,
        });
      });
    });

    $("metricRows").textContent = `${totalRows} 行`;
    $("metricItems").textContent = `${totalItems} 清单项`;
    $("metricSections").textContent = `${totalSections} 分部`;

    const auditBtn = $("btnAuditToggle");
    if (failed > 0) {
      auditBtn.className = "metric-pill pill-audit err";
      auditBtn.textContent = `算术异常 ${failed}/${passed + failed}`;
    } else if (passed > 0) {
      auditBtn.className = "metric-pill pill-audit ok";
      auditBtn.textContent = `算术校验通过 ${passed}/${passed}`;
    } else {
      auditBtn.className = "metric-pill pill-audit";
      auditBtn.textContent = `提示 ${issuesCount}`;
    }

    $("btnFilterIssues").classList.toggle("active", state.filterIssues);

    const drawer = $("auditDrawer");
    drawer.classList.toggle("hidden", !state.auditOpen);
    drawer.innerHTML = "";
    if (!state.auditOpen) return;

    if (!entries.length) {
      drawer.innerHTML = `<div style="font-size:12px;color:#64748b;padding:4px;">暂无校验记录或异常提示</div>`;
      return;
    }
    entries.forEach((e) => {
      const el = document.createElement("div");
      el.className = "audit-item";
      el.innerHTML = `<span class="audit-badge ${e.badge}">${e.badgeText}</span><span>${escapeHtml(e.msg)}</span>`;
      el.addEventListener("click", () => selectCell(e.pageNum, e.rowId, e.col, true, true));
      drawer.appendChild(el);
    });
  }

  function updateRowActionButtons() {
    const hasSel = Boolean(state.selectedPageNum && state.selectedRowId);
    const page = hasSel ? getPage(state.selectedPageNum) : null;
    const idx = page ? page.rows.findIndex((r) => r.id === state.selectedRowId) : -1;
    $("btnAddAbove").disabled = !hasSel;
    $("btnAddBelow").disabled = !hasSel;
    $("btnDeleteRow").disabled = !hasSel;
    $("btnConfirmRow").disabled = !hasSel;
    $("btnMergeUp").disabled = idx <= 0;
  }

  function makeEmptyRow(numCols) {
    return {
      id: `r-m-${Math.random().toString(16).slice(2, 8)}`,
      row_type: "item",
      cells: Array.from({ length: numCols }, (_, ci) => ({
        col: ci,
        text: "",
        text_zh: "",
        bbox: null,
        conf: 1.0,
        confirmed: true,
        source: "manual",
        staggered: false,
        notice: "",
      })),
      bbox: null,
      vertical_spread: 0,
      notes: [],
    };
  }

  // ---------------- Per-Page Save / Reparse / Translate / Export ----------------
  function scheduleSave(pageNum) {
    setSaveState("saving", "待保存...");
    if (state.saveTimers[pageNum]) clearTimeout(state.saveTimers[pageNum]);
    state.saveTimers[pageNum] = setTimeout(() => flushPageSave(pageNum), 450);
  }

  async function flushAllSaves() {
    const pendingPages = Object.keys(state.saveTimers).map(Number);
    await Promise.all(pendingPages.map((pno) => flushPageSave(pno)));
  }

  async function flushPageSave(pageNum) {
    if (state.saveTimers[pageNum]) {
      clearTimeout(state.saveTimers[pageNum]);
      delete state.saveTimers[pageNum];
    }
    const page = getPage(pageNum);
    if (!state.job || !page) return;
    setSaveState("saving", `保存第${pageNum}页...`);
    try {
      const res = await api(`/api/jobs/${state.job.job_id}/pages/${pageNum}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          columns: page.columns,
          rows: page.rows,
          page_header_lines: page.page_header_lines,
          page_header_lines_zh: page.page_header_lines_zh,
          page_footer_lines: page.page_footer_lines,
          page_footer_lines_zh: page.page_footer_lines_zh,
        }),
      });
      const updated = await res.json();
      const idx = state.job.pages.findIndex((p) => p.page_num === updated.page_num);
      if (idx >= 0) state.job.pages[idx] = updated;
      setSaveState("saved", "已自动保存");
      renderDocMetricsAndAudit();
      const block = document.querySelector(`.pdf-page-block[data-page-num="${pageNum}"]`);
      if (block) renderPageBoxes(updated, block);
    } catch (err) {
      setSaveState("error", "保存失败");
      toast(`自动保存失败：${err.message}`, "error");
    }
  }

  async function reparsePage(pageNum, customDividers = null) {
    if (!state.job) return;
    setLoading(true, `正在重析第 ${pageNum} 页...`);
    try {
      const mode = customDividers ? "borderless" : $("modeSelect").value;
      const res = await api(`/api/jobs/${state.job.job_id}/pages/${pageNum}/reparse`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode,
          custom_dividers: customDividers,
          auto_translate: false,
        }),
      });
      const updated = await res.json();
      const idx = state.job.pages.findIndex((p) => p.page_num === updated.page_num);
      if (idx >= 0) state.job.pages[idx] = updated;
      delete state.draftDividersByPage[pageNum];
      renderAll();
      toast(`第 ${pageNum} 页重析完成（${updated.rows.length} 行）`, "success");
    } catch (err) {
      toast(`重析失败：${err.message}`, "error");
    } finally {
      setLoading(false);
    }
  }

  async function translateCurrentJob(force = true, cfgOverride = null) {
    if (!state.job) return;
    await flushAllSaves();
    const cfg = cfgOverride || state.transConfig;
    const label = PROVIDER_LABELS[cfg.provider] || cfg.provider;
    setLoading(true, `正在使用「${label}」翻译全部 ${state.job.pages.length} 页为中文...`);
    try {
      const res = await api(`/api/jobs/${state.job.job_id}/translate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          force,
          config: buildRequestTransConfig(cfg),
        }),
      });
      const updatedJob = await res.json();
      state.job = updatedJob;
      state.showParallelZh = true;
      $("chkParallelZh").checked = true;
      renderAll();
      toast(`已完成中文翻译（引擎：${label}），右侧已并列对照清单`, "success");
    } catch (err) {
      toast(`翻译失败：${err.message}`, "error");
    } finally {
      setLoading(false);
    }
  }

  async function exportExcel() {
    if (!state.job) return;
    await flushAllSaves();
    const layout = $("exportLayout").value;
    const params = new URLSearchParams({
      layout,
      split_sheets: layout === "per_page" ? "1" : "0",
      bilingual: $("chkParallelZh").checked ? "1" : "0",
      number_mode: $("exportNumMode").value,
      include_meta: $("chkIncludeMeta").checked ? "1" : "0",
      include_images: $("exportImages").checked ? "1" : "0",
      filename: $("exportName").value.trim(),
    });
    const url = `/api/jobs/${state.job.job_id}/export?${params.toString()}`;
    const a = document.createElement("a");
    a.href = url;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast("已发起 Excel 导出下载", "success");
  }

  // ---------------- Wire Events ----------------
  $("btnUpload").addEventListener("click", () => $("pdfInput").click());
  $("btnEmptyUpload").addEventListener("click", () => $("pdfInput").click());
  $("pdfInput").addEventListener("change", (ev) => {
    if (ev.target.files && ev.target.files[0]) {
      uploadFile(ev.target.files[0]);
      ev.target.value = "";
    }
  });

  const loadRecommendedSample = () => {
    const rec = state.samples.find((s) => s.recommended) || state.samples[0];
    if (rec) loadFromPath(rec.path); else $("btnEmptySample").title = "Please upload a PDF";
  };
  $("btnLoadSample").addEventListener("click", loadRecommendedSample);
  $("btnEmptySample").addEventListener("click", loadRecommendedSample);

  $("btnHistory").addEventListener("click", () => {
    refreshHistory();
    $("historyDrawer").classList.toggle("hidden");
  });
  $("btnCloseHistory").addEventListener("click", () => $("historyDrawer").classList.add("hidden"));

  $("btnReparse").addEventListener("click", () => reparsePage(state.activePageNum, null));
  $("btnExport").addEventListener("click", exportExcel);

  // Translation controls & modal
  $("btnTranslate").addEventListener("click", () => translateCurrentJob(true));
  $("btnTranslateSettings").addEventListener("click", openTranslateModal);
  $("btnCloseTransModal").addEventListener("click", () => $("translateModal").classList.add("hidden"));
  $("translateModal").addEventListener("click", (ev) => {
    if (ev.target === $("translateModal")) $("translateModal").classList.add("hidden");
  });
  document.querySelectorAll('input[name="transProvider"]').forEach((r) => {
    r.addEventListener("change", () => {
      syncModalProviderBoxes();
      $("transTestResult").classList.add("hidden");
    });
  });
  document.querySelectorAll(".preset-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const preset = API_PRESETS[btn.dataset.preset];
      if (!preset) return;
      $("apiBaseUrl").value = preset.base_url;
      $("apiModel").value = preset.model;
    });
  });
  document.querySelectorAll("[data-toggle-pwd]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const inp = $(btn.dataset.togglePwd);
      if (!inp) return;
      const isPwd = inp.type === "password";
      inp.type = isPwd ? "text" : "password";
      btn.textContent = isPwd ? "隐藏" : "显示";
    });
  });
  $("btnTestTrans").addEventListener("click", testModalConnection);

  // Glossary UI events
  $("btnImportGlossary").addEventListener("click", () => $("glossaryFileInput").click());
  $("glossaryFileInput").addEventListener("change", (ev) => {
    const f = ev.target.files && ev.target.files[0];
    if (!f) return;
    state.pendingImportFile = f;
    $("impFileName").textContent = f.name;
    $("impGlossaryName").value = f.name.replace(/\.[^.]+$/, "");
    $("impGlossaryDomain").value = "自定义";
    $("glossaryImportBar").classList.remove("hidden");
    ev.target.value = "";
  });
  $("btnConfirmImport").addEventListener("click", confirmGlossaryImport);
  $("btnCancelImport").addEventListener("click", () => {
    state.pendingImportFile = null;
    $("glossaryImportBar").classList.add("hidden");
  });
  $("btnNewGlossary").addEventListener("click", openNewGlossaryEditor);
  $("btnClearGlossaries").addEventListener("click", () => {
    state.draftGlossaryIds = [];
    renderGlossaryGrid();
  });
  $("btnCloseGlossaryEditor").addEventListener("click", () => {
    state.editingGlossary = null;
    renderGlossaryEditor();
  });
  $("btnCloneGlossary").addEventListener("click", () => {
    if (!state.editingGlossary) return;
    state.editingGlossary = {
      id: null,
      name: `${state.editingGlossary.name}（副本）`,
      domain: state.editingGlossary.domain,
      description: state.editingGlossary.description || "",
      builtin: false,
      terms: state.editingGlossary.terms.map((t) => ({ source: t.source, target: t.target, note: t.note || "" })),
    };
    renderGlossaryEditor();
  });
  $("btnAddTerm").addEventListener("click", () => {
    if (!state.editingGlossary || state.editingGlossary.builtin) return;
    const src = $("geNewSrc").value.trim();
    const tgt = $("geNewTgt").value.trim();
    if (!src || !tgt) {
      toast("请填写原文术语和中文专业译文", "info");
      return;
    }
    state.editingGlossary.terms.push({ source: src, target: tgt, note: "" });
    $("geNewSrc").value = "";
    $("geNewTgt").value = "";
    renderGlossaryEditor();
  });
  $("btnSaveGlossary").addEventListener("click", saveEditingGlossary);
  $("btnSaveTransOnly").addEventListener("click", () => {
    state.transConfig = readModalTransConfig();
    saveTransConfig();
    $("translateModal").classList.add("hidden");
    toast(`已切换翻译引擎为「${PROVIDER_LABELS[state.transConfig.provider]}」`, "success");
  });
  $("btnSaveAndTranslate").addEventListener("click", async () => {
    state.transConfig = readModalTransConfig();
    saveTransConfig();
    $("translateModal").classList.add("hidden");
    if (state.job) {
      await translateCurrentJob(true, state.transConfig);
    } else {
      toast(`已保存「${PROVIDER_LABELS[state.transConfig.provider]}」设置，上传 PDF 后可点击翻译`, "info");
    }
  });

  // Page jump
  $("pageJumpInput").addEventListener("change", () => jumpToPage($("pageJumpInput").value, true));
  $("pageJumpInput").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") jumpToPage($("pageJumpInput").value, true);
  });

  // Thumbnail sidebar controls
  $("btnCloseThumbs").addEventListener("click", () => $("thumbSidebar").classList.add("hidden"));
  $("btnToggleThumbs").addEventListener("click", () => $("thumbSidebar").classList.toggle("hidden"));
  $("thumbZoomSlider").addEventListener("input", () => {
    state.thumbWidth = Number($("thumbZoomSlider").value);
    applyThumbZoom();
  });
  $("btnThumbZoomOut").addEventListener("click", () => {
    state.thumbWidth = Math.max(88, state.thumbWidth - 12);
    $("thumbZoomSlider").value = String(state.thumbWidth);
    applyThumbZoom();
  });
  $("btnThumbZoomIn").addEventListener("click", () => {
    state.thumbWidth = Math.min(156, state.thumbWidth + 12);
    $("thumbZoomSlider").value = String(state.thumbWidth);
    applyThumbZoom();
  });

  // PDF zoom & toggles
  $("btnZoomIn").addEventListener("click", () => {
    state.zoom = Math.min(2.6, state.zoom + 0.15);
    applyZoomToAllPages();
  });
  $("btnZoomOut").addEventListener("click", () => {
    state.zoom = Math.max(0.4, state.zoom - 0.15);
    applyZoomToAllPages();
  });
  $("btnZoomFit").addEventListener("click", fitZoomToWidth);
  $("chkBoxes").addEventListener("change", (ev) => {
    state.showBoxes = ev.target.checked;
    applyZoomToAllPages();
  });
  $("chkDividers").addEventListener("change", (ev) => {
    state.showDividers = ev.target.checked;
    applyZoomToAllPages();
  });
  $("chkSyncScroll").addEventListener("change", (ev) => {
    state.syncScroll = ev.target.checked;
  });

  // Seamless continuous scroll sync (PDF -> Thumbnail red box + Right table)
  $("pdfViewport").addEventListener("scroll", () => {
    if (state.scrollRaf) cancelAnimationFrame(state.scrollRaf);
    state.scrollRaf = requestAnimationFrame(() => {
      updateThumbViewportIndicator();
      if (state.syncScroll && !state.isSyncingScroll) {
        const block = document.querySelector(`.pdf-page-block[data-page-num="${state.activePageNum}"]`);
        const sec = document.querySelector(`.page-table-section[data-page-num="${state.activePageNum}"]`);
        if (block && sec) {
          const vp = $("pdfViewport");
          const gvp = $("gridViewport");
          const frame = block.querySelector(".page-frame");
          const rel = Math.max(0, Math.min(1, (vp.scrollTop - (frame.offsetTop - vp.offsetTop)) / Math.max(1, frame.offsetHeight)));
          gvp.scrollTop = Math.max(0, (sec.offsetTop - gvp.offsetTop) + rel * Math.max(0, sec.offsetHeight - gvp.clientHeight * 0.4));
        }
      }
    });
  });

  $("btnAuditToggle").addEventListener("click", () => {
    state.auditOpen = !state.auditOpen;
    renderDocMetricsAndAudit();
  });
  $("btnFilterIssues").addEventListener("click", () => {
    state.filterIssues = !state.filterIssues;
    renderTableStack();
    renderDocMetricsAndAudit();
  });

  // Row mutations
  $("btnAddAbove").addEventListener("click", () => {
    const page = getPage(state.selectedPageNum);
    if (!page || !state.selectedRowId) return;
    const idx = page.rows.findIndex((r) => r.id === state.selectedRowId);
    if (idx < 0) return;
    page.rows.splice(idx, 0, makeEmptyRow(page.columns.length));
    replacePageSection(page);
    renderDocMetricsAndAudit();
    scheduleSave(page.page_num);
  });
  $("btnAddBelow").addEventListener("click", () => {
    const page = getPage(state.selectedPageNum);
    if (!page || !state.selectedRowId) return;
    const idx = page.rows.findIndex((r) => r.id === state.selectedRowId);
    if (idx < 0) return;
    page.rows.splice(idx + 1, 0, makeEmptyRow(page.columns.length));
    replacePageSection(page);
    renderDocMetricsAndAudit();
    scheduleSave(page.page_num);
  });
  $("btnMergeUp").addEventListener("click", () => {
    const page = getPage(state.selectedPageNum);
    if (!page || !state.selectedRowId) return;
    const idx = page.rows.findIndex((r) => r.id === state.selectedRowId);
    if (idx <= 0) return;
    const prev = page.rows[idx - 1];
    const curr = page.rows[idx];
    for (let ci = 0; ci < page.columns.length; ci++) {
      const a = prev.cells[ci]?.text || "";
      const b = curr.cells[ci]?.text || "";
      if (b) {
        prev.cells[ci].text = a ? `${a} ${b}` : b;
        prev.cells[ci].source = "manual";
      }
      const az = prev.cells[ci]?.text_zh || "";
      const bz = curr.cells[ci]?.text_zh || "";
      if (bz) prev.cells[ci].text_zh = az ? `${az} ${bz}` : bz;
    }
    page.rows.splice(idx, 1);
    state.selectedRowId = prev.id;
    replacePageSection(page);
    renderDocMetricsAndAudit();
    scheduleSave(page.page_num);
  });
  $("btnConfirmRow").addEventListener("click", () => {
    const page = getPage(state.selectedPageNum);
    if (!page || !state.selectedRowId) return;
    const row = page.rows.find((r) => r.id === state.selectedRowId);
    if (!row) return;
    row.cells.forEach((c) => {
      if (c.text) c.confirmed = true;
    });
    replacePageSection(page);
    scheduleSave(page.page_num);
  });
  $("btnDeleteRow").addEventListener("click", () => {
    const page = getPage(state.selectedPageNum);
    if (!page || !state.selectedRowId) return;
    const idx = page.rows.findIndex((r) => r.id === state.selectedRowId);
    if (idx < 0) return;
    page.rows.splice(idx, 1);
    state.selectedRowId = null;
    replacePageSection(page);
    const block = document.querySelector(`.pdf-page-block[data-page-num="${page.page_num}"]`);
    if (block) renderPageBoxes(page, block);
    renderDocMetricsAndAudit();
    updateRowActionButtons();
    scheduleSave(page.page_num);
  });

  // Drag & drop PDF upload
  const dropZone = $("dropZone");
  ["dragenter", "dragover"].forEach((evName) => {
    dropZone.addEventListener(evName, (ev) => {
      ev.preventDefault();
      dropZone.classList.add("dragover");
    });
  });
  ["dragleave", "drop"].forEach((evName) => {
    dropZone.addEventListener(evName, (ev) => {
      ev.preventDefault();
      dropZone.classList.remove("dragover");
    });
  });
  dropZone.addEventListener("drop", (ev) => {
    const f = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
    if (f) uploadFile(f);
  });

  // Split resizer
  (() => {
    const resizer = $("splitResizer");
    const leftPane = $("paneLeft");
    const container = $("splitContainer");
    let dragging = false;
    resizer.addEventListener("mousedown", (ev) => {
      ev.preventDefault();
      dragging = true;
      document.body.style.cursor = "col-resize";
    });
    window.addEventListener("mousemove", (ev) => {
      if (!dragging) return;
      const thumbW = $("thumbSidebar").classList.contains("hidden") ? 0 : $("thumbSidebar").offsetWidth;
      const rect = container.getBoundingClientRect();
      const avail = rect.width - thumbW;
      const leftPx = Math.max(260, Math.min(avail - 320, ev.clientX - rect.left - thumbW));
      leftPane.style.width = `${leftPx}px`;
    });
    window.addEventListener("mouseup", () => {
      if (!dragging) return;
      dragging = false;
      document.body.style.cursor = "";
      updateThumbViewportIndicator();
    });
  })();

  // Preferences init
  (() => {
    const sel = $("exportLayout");
    const saved = (() => {
      try { return localStorage.getItem("px_export_layout"); } catch (_) { return null; }
    })();
    sel.value = saved === "per_page" || saved === "merged" ? saved : "merged";
    sel.addEventListener("change", () => {
      try { localStorage.setItem("px_export_layout", sel.value); } catch (_) {}
    });

    const chkPar = $("chkParallelZh");
    const savedPar = (() => {
      try { return localStorage.getItem("px_parallel_zh"); } catch (_) { return null; }
    })();
    chkPar.checked = savedPar !== "0";
    state.showParallelZh = chkPar.checked;
    chkPar.addEventListener("change", () => {
      state.showParallelZh = chkPar.checked;
      try { localStorage.setItem("px_parallel_zh", chkPar.checked ? "1" : "0"); } catch (_) {}
      renderTableStack();
    });

    const chkMeta = $("chkIncludeMeta");
    const savedMeta = (() => {
      try { return localStorage.getItem("px_include_meta"); } catch (_) { return null; }
    })();
    chkMeta.checked = savedMeta !== "0";
    chkMeta.addEventListener("change", () => {
      try { localStorage.setItem("px_include_meta", chkMeta.checked ? "1" : "0"); } catch (_) {}
    });
  })();

  // Init
  loadTransConfig();
  loadGlossaries();
  loadSamples();
  refreshHistory();
})();
