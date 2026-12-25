/* ==========================================================================
   GalVault · Dual-End Poster Wall Frontend (Vanilla ES6, Zero Dependencies)
   ========================================================================== */

(() => {
  "use strict";

  const STORAGE_KEYS = {
    AGENT_URL: "galvault_agent_url",
    SFW_BLUR: "galvault_sfw_blur",
    VIEW_MODE: "galvault_view_mode",
    AUTH_TOKEN: "galvault_auth_token",
  };

  const DEFAULT_AGENT_URL = "http://127.0.0.1:18765";

  const TYPE_LABELS = {
    single: "单作游戏",
    series: "系列归档",
    collection: "多作大合集",
    tgz_subitem: ".tgz 子项",
    tool: "工具/媒体",
  };

  const STATUS_LABELS = {
    unplayed: "未玩",
    wish: "想玩",
    playing: "游玩中",
    finished: "已通关",
  };

  const LOCATION_META = {
    local: { text: "本机", cls: "badge-local" },
    nas: { text: "NAS", cls: "badge-nas" },
    both: { text: "双端", cls: "badge-both" },
  };

  const state = {
    items: [],
    allPacks: new Map(), // parent_pack -> count
    stats: null,
    loading: false,
    filters: {
      q: "",
      location: "all", // all | local | nas | both
      item_type: "all", // all | single | series | collection | tgz_subitem | tool
      statusMode: "all", // all | favorite | wish | playing | finished | unscraped
      parent_pack: "",
      sort: "title", // title | rating | released | size_desc
    },
    viewMode: localStorage.getItem(STORAGE_KEYS.VIEW_MODE) || "grid",
    sfwBlur: localStorage.getItem(STORAGE_KEYS.SFW_BLUR) === "1",
    agentUrl: (localStorage.getItem(STORAGE_KEYS.AGENT_URL) || DEFAULT_AGENT_URL).replace(/\/+$/, ""),
    agent: {
      online: false,
      version: "",
      local_root: "",
      nas_smb_root: "",
      free_gb: null,
      tasks: [],
    },
    scrape: {
      running: false,
      done: 0,
      total: 0,
      current_title: "",
      succeeded: 0,
      failed: 0,
    },
    activeModalItem: null,
    modalPeekCover: false,
    modalArchiveExpanded: false,
    modalSavesCache: new Map(), // item.id -> { ts, saves }
    auth: {
      pin_enabled: false,
      authenticated: true,
      token: localStorage.getItem(STORAGE_KEYS.AUTH_TOKEN) || "",
    },
    dedup: {
      loading: false,
      data: null,
      activeTab: "clusters",
    },
    dataLoadedOnce: false,
    coverBust: new Map(), // item.id -> timestamp
    knownRunningTaskIds: new Set(),
    dismissedTaskIds: new Set(),
    searchTimer: null,
    scrapePollTimer: null,
    taskPollTimer: null,
    agentPingTimer: null,
    fetchSeq: 0,
  };

  // DOM Cache
  const dom = {};

  function cacheDom() {
    const ids = [
      "brandHome",
      "statTotal", "statLocal", "statNas", "statTgz", "statScraped",
      "searchInput", "searchClearBtn", "searchKbd",
      "sfwToggleBtn", "lockBtn", "lockBtnText",
      "viewGridBtn", "viewTableBtn",
      "agentPillBtn", "agentDot", "agentPillText",
      "agentPopover", "agentPopoverDot", "agentPopoverState", "agentPopoverVer",
      "agentLocalRoot", "agentNasRoot", "agentFreeGb",
      "agentUrlInput", "agentSaveBtn", "agentSyncBtn",
      "agentRefreshTasksBtn", "agentPopoverTasks",
      "scanNasBtn", "dedupBtn", "batchScrapeToggleBtn",
      "batchScrapeBar", "batchScrapeConfig", "batchOnlyUnscraped", "batchIncludeTgz",
      "batchStartBtn", "batchCloseBtn", "batchScrapeProgress",
      "batchStatusText", "batchCounters", "batchProgressFill", "batchStopBtn",
      "locationFilterGroup", "typeFilterGroup", "statusFilterGroup",
      "packSelect", "sortSelect", "resultCount", "resetFiltersBtn",
      "posterGrid", "tableWrap", "tableBody",
      "emptyState", "emptyTitle", "emptyDesc", "emptyResetBtn",
      "detailModalBackdrop", "detailModalDialog", "modalCloseBtn", "modalBody",
      "dedupModalBackdrop", "dedupModalDialog", "dedupModalCloseBtn", "dedupModalBody",
      "lockModalBackdrop", "lockModalDialog", "lockModalCloseBtn", "lockModalBody",
      "lockScreenOverlay", "lockUnlockForm", "lockPinInput", "lockErrorMsg", "lockUnlockBtn",
      "tasksDock", "tasksDockSpinner", "tasksDockCloseBtn", "tasksDockList",
      "toastStack",
    ];
    for (const id of ids) {
      dom[id] = document.getElementById(id);
    }
  }

  /* ========================================================================
     Utilities
     ======================================================================== */

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function hashString(str) {
    let h = 2166136261;
    const s = String(str || "galvault");
    for (let i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function getGradientClass(item) {
    const key = item.romaji_key || item.title_jp || item.title_cn || String(item.id || 0);
    return `pg-${hashString(key) % 8}`;
  }

  function parseTags(raw) {
    if (Array.isArray(raw)) return raw.filter(Boolean).map(String);
    if (typeof raw === "string" && raw.trim()) {
      try {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) return parsed.filter(Boolean).map(String);
      } catch (_) {
        return raw.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      }
    }
    return [];
  }

  function parseExes(raw) {
    if (Array.isArray(raw)) return raw.filter(Boolean).map(String);
    if (typeof raw === "string" && raw.trim()) {
      try {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) return parsed.filter(Boolean).map(String);
      } catch (_) {
        return [raw.trim()];
      }
    }
    return [];
  }

  function formatSize(gb) {
    const n = Number(gb);
    if (!Number.isFinite(n) || n <= 0) return "";
    if (n >= 1024) return `${(n / 1024).toFixed(2)} TB`;
    if (n < 0.1) return `${Math.max(1, Math.round(n * 1024))} MB`;
    return `${n.toFixed(2)} GB`;
  }

  function getDisplaySize(item) {
    const localGb = Number(item.local_size_gb) || 0;
    const nasGb = Number(item.nas_size_gb) || 0;
    if (localGb > 0) return formatSize(localGb);
    if (nasGb > 0) return formatSize(nasGb);
    return "";
  }

  function getPosterPrimaryTitle(item) {
    return (item.title_cn || "").trim()
      || (item.title_jp || "").trim()
      || (item.title_en || "").trim()
      || (item.romaji_key || "").trim()
      || `#${item.id}`;
  }

  function getPosterSecondaryTitle(item) {
    const primary = getPosterPrimaryTitle(item);
    const candidates = [item.title_jp, item.title_en, item.romaji_key];
    for (const c of candidates) {
      const t = (c || "").trim();
      if (t && t !== primary) return t;
    }
    return "";
  }

  function getRawIdentifier(item) {
    const localRel = (item.local_rel_path || "").trim();
    if (localRel) return localRel;
    const nasRel = (item.nas_rel_path || "").trim();
    if (item.item_type === "tgz_subitem" && nasRel) {
      return nasRel;
    }
    if (nasRel) {
      const parts = nasRel.split(/[\\/]/).filter(Boolean);
      return parts.length > 0 ? parts[parts.length - 1] : nasRel;
    }
    return (item.romaji_key || "").trim() || `#${item.id}`;
  }

  function getRawSubtitle(item) {
    const primary = getRawIdentifier(item);
    const parts = [];
    const inner = (item.inner_archive_name || "").trim();
    const nasRel = (item.nas_rel_path || "").trim();
    const titleJp = (item.title_jp || "").trim();
    const romaji = (item.romaji_key || "").trim();
    if (inner && inner !== primary) parts.push(inner);
    if (nasRel && nasRel !== primary) parts.push(nasRel);
    if (titleJp && titleJp !== primary && !parts.includes(titleJp)) parts.push(titleJp);
    if (parts.length === 0 && romaji && romaji !== primary) parts.push(romaji);
    return parts.join(" · ");
  }

  function extractTgzBadge(item) {
    if (item.item_type !== "tgz_subitem") return "";
    const src = item.inner_archive_name || item.romaji_key || "";
    const numMatch = src.match(/(?:^|[\s_[-])(\d{6}|\d{2,4})(?:[\s_\].-]|$)/);
    if (numMatch) {
      const num = numMatch[1];
      return num.length === 6 ? `[${num}]` : `#${num}`;
    }
    return ".tgz";
  }

  function getCoverSrc(item) {
    const url = (item.cover_url || "").trim();
    if (!url) return "";
    const bust = state.coverBust.get(item.id);
    if (!bust) return url;
    return url + (url.includes("?") ? "&" : "?") + "t=" + bust;
  }

  function suggestAsciiFolder(item) {
    const raw = (item.romaji_key || item.title_en || "").trim();
    let cleaned = raw
      .replace(/\.[^.]{1,6}$/, "")
      .replace(/\s+/g, "_")
      .replace(/[^A-Za-z0-9_.-]/g, "_")
      .replace(/_+/g, "_")
      .replace(/^[._-]+|[._-]+$/g, "");
    if (!cleaned || cleaned === "." || cleaned === "..") {
      cleaned = `Gal_${item.id || "Item"}`;
    }
    return cleaned.slice(0, 80);
  }

  function isValidAsciiFolder(name) {
    if (!name || name === "." || name === "..") return false;
    return /^[A-Za-z0-9_.-]+$/.test(name);
  }

  function isValidZipFilename(name) {
    if (!name || name.startsWith(".") || name.includes("..")) return false;
    return /^[A-Za-z0-9_.-]+\.zip$/i.test(name);
  }

  function formatPlaytime(minutes) {
    const m = Number(minutes);
    if (!Number.isFinite(m) || m <= 0) return "";
    if (m < 60) return `${Math.round(m)}m`;
    return `${(m / 60).toFixed(1)}h`;
  }

  function formatTimestamp(ts) {
    if (!ts) return "";
    let d;
    if (typeof ts === "number" || /^\d+(\.\d+)?$/.test(String(ts))) {
      const num = Number(ts);
      if (!Number.isFinite(num) || num <= 0) return "";
      d = new Date(num > 1e12 ? num : num * 1000);
    } else {
      d = new Date(ts);
    }
    if (Number.isNaN(d.getTime())) return String(ts);
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function parseArchiveSubitems(raw) {
    if (Array.isArray(raw)) return raw;
    if (typeof raw === "string" && raw.trim()) {
      try {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) return parsed;
      } catch (_) {
        return [];
      }
    }
    return [];
  }

  function hasArchiveExtension(path) {
    return /\.(rar|zip|7z|tgz|tar\.gz|tar|iso)$/i.test(String(path || "").trim());
  }

  function syncBodyModalOpen() {
    const anyModalOpen =
      (dom.detailModalBackdrop && !dom.detailModalBackdrop.classList.contains("hidden")) ||
      (dom.dedupModalBackdrop && !dom.dedupModalBackdrop.classList.contains("hidden")) ||
      (dom.lockModalBackdrop && !dom.lockModalBackdrop.classList.contains("hidden"));
    document.body.classList.toggle("modal-open", anyModalOpen);
  }

  function getAuthToken() {
    return state.auth.token || localStorage.getItem(STORAGE_KEYS.AUTH_TOKEN) || "";
  }

  function setAuthToken(token) {
    const clean = String(token || "").trim();
    state.auth.token = clean;
    if (clean) {
      localStorage.setItem(STORAGE_KEYS.AUTH_TOKEN, clean);
    } else {
      localStorage.removeItem(STORAGE_KEYS.AUTH_TOKEN);
    }
  }

  function getAuthHeaders() {
    const token = getAuthToken();
    return token ? { "X-GalVault-Token": token } : {};
  }

  function isUnscraped(item) {
    return !item.cover_url && !item.vndb_id && !item.bgm_id;
  }

  async function copyText(text) {
    const value = String(text || "");
    if (!value) return false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(value);
        return true;
      }
    } catch (_) {
      // Fall through to legacy textarea copy
    }
    try {
      const ta = document.createElement("textarea");
      ta.value = value;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      ta.setSelectionRange(0, value.length);
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch (_) {
      return false;
    }
  }

  function showToast(message, type = "info", duration = 3600) {
    const el = document.createElement("div");
    el.className = `toast toast-${type}`;
    el.textContent = message;
    el.addEventListener("click", () => el.remove());
    dom.toastStack.appendChild(el);
    setTimeout(() => {
      if (el.parentNode) {
        el.style.opacity = "0";
        el.style.transform = "translateY(-6px)";
        el.style.transition = "all 0.2s ease";
        setTimeout(() => el.remove(), 220);
      }
    }, duration);
  }

  async function apiJson(url, options = {}) {
    const resp = await fetch(url, {
      credentials: "same-origin",
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
        ...(options.headers || {}),
      },
    });
    let data = null;
    try {
      data = await resp.json();
    } catch (_) {
      data = null;
    }
    if (resp.status === 401 && data && data.auth_required) {
      setAuthToken("");
      state.auth.pin_enabled = true;
      state.auth.authenticated = false;
      renderLockBtn();
      showLockOverlay();
      const authErr = new Error(data.error || "需要输入访问口令解锁");
      authErr.httpStatus = 401;
      authErr.authRequired = true;
      throw authErr;
    }
    if (!resp.ok) {
      const msg = (data && (data.error || data.detail || data.message)) || `HTTP ${resp.status}`;
      const err = new Error(msg);
      err.httpStatus = resp.status;
      throw err;
    }
    return data;
  }

  async function agentJson(path, options = {}, timeoutMs = 6000) {
    const fetchWithTimeout = async (url, ms, isRelay = false) => {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), ms);
      try {
        const resp = await fetch(url, {
          ...(isRelay ? { credentials: "same-origin" } : {}),
          ...options,
          signal: controller.signal,
          headers: {
            ...(options.body ? { "Content-Type": "application/json" } : {}),
            ...(isRelay ? getAuthHeaders() : {}),
            ...(options.headers || {}),
          },
        });
        let data = null;
        try {
          data = await resp.json();
        } catch (_) {
          data = null;
        }
        if (isRelay && resp.status === 401 && data && data.auth_required) {
          setAuthToken("");
          state.auth.pin_enabled = true;
          state.auth.authenticated = false;
          renderLockBtn();
          showLockOverlay();
          const authErr = new Error(data.error || "需要输入访问口令解锁");
          authErr.httpStatus = 401;
          authErr.authRequired = true;
          throw authErr;
        }
        if (!resp.ok) {
          const err = new Error((data && (data.error || data.detail || data.message)) || `Agent HTTP ${resp.status}`);
          err.httpStatus = resp.status;
          throw err;
        }
        return data;
      } finally {
        clearTimeout(timer);
      }
    };

    // On non-HTTPS LAN origins (e.g. http://<YOUR_NAS_IP>:8899), Chromium Private Network Access
    // blocks fetch() to http://127.0.0.1:18765, and mobile/tablet browsers cannot use 127.0.0.1.
    // Try direct loopback first when on localhost/secure context; transparently fall back to
    // same-origin /api/agent_relay when PNA blocks or direct connection fails.
    const isLocalPage = window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost";
    if (isLocalPage || window.isSecureContext) {
      try {
        return await fetchWithTimeout(`${state.agentUrl}${path}`, timeoutMs, false);
      } catch (directErr) {
        if (directErr && directErr.httpStatus) throw directErr;
      }
    }
    return await fetchWithTimeout(`/api/agent_relay${path}`, Math.max(timeoutMs, 15000), true);
  }

  /* ========================================================================
     Server API Operations
     ======================================================================== */

  async function loadStats() {
    try {
      const stats = await apiJson("/api/stats");
      state.stats = stats;
      renderStats(stats);
    } catch (err) {
      console.error("loadStats failed:", err);
    }
  }

  function renderStats(stats) {
    if (!stats) return;
    dom.statTotal.textContent = `${stats.total ?? 0}`;
    const localGb = Number(stats.local_total_gb) || 0;
    const nasGb = Number(stats.nas_total_gb) || 0;
    dom.statLocal.textContent = `${stats.local_count ?? 0} (${localGb.toFixed(1)} GB)`;
    dom.statNas.textContent = `${stats.nas_count ?? 0} (${nasGb.toFixed(1)} GB)`;
    dom.statTgz.textContent = `${stats.tgz_count ?? 0}`;
    dom.statScraped.textContent = `${stats.scraped_count ?? 0} / ${stats.total ?? 0}`;
  }

  function renderSkeletons(count = 14) {
    if (state.viewMode !== "grid") return;
    const frag = document.createDocumentFragment();
    for (let i = 0; i < count; i++) {
      const card = document.createElement("div");
      card.className = "skeleton-card";
      card.innerHTML = `
        <div class="skeleton-media"></div>
        <div class="skeleton-lines">
          <div class="skeleton-line"></div>
          <div class="skeleton-line short"></div>
        </div>
      `;
      frag.appendChild(card);
    }
    dom.posterGrid.innerHTML = "";
    dom.posterGrid.appendChild(frag);
    dom.emptyState.classList.add("hidden");
  }

  async function loadItems({ showSkeleton = false } = {}) {
    const seq = ++state.fetchSeq;
    state.loading = true;
    if (showSkeleton) renderSkeletons();

    const params = new URLSearchParams();
    if (state.filters.q.trim()) params.set("q", state.filters.q.trim());

    // Pass location=both directly; for local/nas fetch location=all and include "both" reliably
    if (state.filters.location === "both") {
      params.set("location", "both");
    } else {
      params.set("location", "all");
    }

    params.set("item_type", state.filters.item_type);

    let playStatus = "all";
    let favorite = "0";
    if (state.filters.statusMode === "favorite") {
      favorite = "1";
    } else if (["wish", "playing", "finished"].includes(state.filters.statusMode)) {
      playStatus = state.filters.statusMode;
    }
    params.set("play_status", playStatus);
    params.set("favorite", favorite);
    params.set("scraped", "all");
    if (state.filters.parent_pack) {
      params.set("parent_pack", state.filters.parent_pack);
    }
    params.set("sort", state.filters.sort);

    try {
      const data = await apiJson(`/api/items?${params.toString()}`);
      if (seq !== state.fetchSeq) return;

      let list = Array.isArray(data && data.items) ? data.items : [];

      // Collect parent_pack options whenever querying broadly
      const isBroad =
        !state.filters.q.trim() &&
        state.filters.location === "all" &&
        state.filters.item_type === "all" &&
        state.filters.statusMode === "all" &&
        !state.filters.parent_pack;
      if (isBroad || state.allPacks.size === 0) {
        updatePackOptions(list, isBroad);
      }

      // Inclusive location filtering so "本机已装" includes both local & both, and "NAS 归档" includes nas & both
      if (state.filters.location === "local") {
        list = list.filter((it) => it.location === "local" || it.location === "both");
      } else if (state.filters.location === "nas") {
        list = list.filter((it) => it.location === "nas" || it.location === "both");
      }

      // Unscraped filter (immune to backend query value conventions)
      if (state.filters.statusMode === "unscraped") {
        list = list.filter(isUnscraped);
      }

      state.items = list;
      state.loading = false;
      renderItems();
      updateResetVisibility();
    } catch (err) {
      if (seq !== state.fetchSeq) return;
      state.loading = false;
      if (!err || !err.authRequired) {
        showToast(`加载作品列表失败：${err.message}`, "error");
        dom.resultCount.textContent = "加载失败";
      }
    }
  }

  function updatePackOptions(items, replaceAll) {
    const counts = replaceAll ? new Map() : new Map(state.allPacks);
    for (const item of items) {
      const pack = (item.parent_pack || "").trim();
      if (pack) {
        counts.set(pack, (counts.get(pack) || 0) + (replaceAll ? 1 : 0));
        if (!replaceAll && !state.allPacks.has(pack)) {
          counts.set(pack, 1);
        }
      }
    }
    state.allPacks = counts;

    const currentVal = state.filters.parent_pack;
    const sortedPacks = Array.from(counts.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));

    dom.packSelect.innerHTML = `<option value="">全部合集 / 来源</option>`;
    for (const [pack, cnt] of sortedPacks) {
      const opt = document.createElement("option");
      opt.value = pack;
      const pretty = pack.replace(/_/g, " ");
      opt.textContent = cnt > 1 ? `${pretty} (${cnt})` : pretty;
      if (pack === currentVal) opt.selected = true;
      dom.packSelect.appendChild(opt);
    }
  }

  function hasActiveFilters() {
    return Boolean(
      state.filters.q.trim() ||
      state.filters.location !== "all" ||
      state.filters.item_type !== "all" ||
      state.filters.statusMode !== "all" ||
      state.filters.parent_pack
    );
  }

  function updateResetVisibility() {
    dom.resetFiltersBtn.classList.toggle("hidden", !hasActiveFilters());
  }

  function resetAllFilters() {
    state.filters.q = "";
    state.filters.location = "all";
    state.filters.item_type = "all";
    state.filters.statusMode = "all";
    state.filters.parent_pack = "";
    dom.searchInput.value = "";
    updateSearchClearUi();
    dom.packSelect.value = "";
    syncFilterButtonsUi();
    loadItems();
  }

  function syncFilterButtonsUi() {
    dom.locationFilterGroup.querySelectorAll(".pill").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.location === state.filters.location);
    });
    dom.typeFilterGroup.querySelectorAll(".pill").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.type === state.filters.item_type);
    });
    dom.statusFilterGroup.querySelectorAll(".pill").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.status === state.filters.statusMode);
    });
    dom.packSelect.value = state.filters.parent_pack;
    dom.sortSelect.value = state.filters.sort;
  }

  /* ========================================================================
     Rendering: Poster Grid & Compact Table
     ======================================================================== */

  function renderPlaceholderHtml(item) {
    const title = getPosterPrimaryTitle(item);
    const sub = getPosterSecondaryTitle(item) || item.romaji_key || "";
    const chip = (item.developer || item.parent_pack || TYPE_LABELS[item.item_type] || "GalVault")
      .replace(/_/g, " ");
    return `
      <div class="poster-placeholder ${getGradientClass(item)}">
        <div class="ph-top">
          <span class="ph-pack-chip">${escapeHtml(chip)}</span>
        </div>
        <div class="ph-center">
          <div class="ph-title">${escapeHtml(title)}</div>
          ${sub ? `<div class="ph-sub">${escapeHtml(sub)}</div>` : ""}
        </div>
        <div class="ph-bottom"></div>
      </div>
    `;
  }

  function renderItems() {
    const items = state.items;
    const totalAll = state.stats ? state.stats.total : items.length;
    dom.resultCount.textContent = hasActiveFilters()
      ? `匹配 ${items.length} / ${totalAll} 项`
      : `共 ${items.length} 项`;

    if (items.length === 0) {
      dom.posterGrid.classList.add("hidden");
      dom.tableWrap.classList.add("hidden");
      dom.emptyState.classList.remove("hidden");
      return;
    }

    dom.emptyState.classList.add("hidden");

    if (state.viewMode === "grid") {
      dom.tableWrap.classList.add("hidden");
      dom.posterGrid.classList.remove("hidden");
      renderPosterGrid(items);
    } else {
      dom.posterGrid.classList.add("hidden");
      dom.tableWrap.classList.remove("hidden");
      renderCompactTable(items);
    }
  }

  function renderPosterGrid(items) {
    const frag = document.createDocumentFragment();
    for (const item of items) {
      const card = document.createElement("article");
      card.className = "poster-card";
      card.dataset.id = String(item.id);

      const primary = getPosterPrimaryTitle(item);
      const secondary = getPosterSecondaryTitle(item);
      const locInfo = LOCATION_META[item.location] || LOCATION_META.nas;
      const coverSrc = getCoverSrc(item);
      const rating = Number(item.rating) || 0;
      const sizeStr = getDisplaySize(item);
      const devStr = (item.developer || "").trim() || (item.parent_pack ? item.parent_pack.replace(/_/g, " ") : "未知社团");
      const tgzBadge = extractTgzBadge(item);
      const typeBadge = item.item_type !== "single" && item.item_type !== "tgz_subitem"
        ? (TYPE_LABELS[item.item_type] || "")
        : "";
      const isFav = Number(item.favorite) === 1;
      const playStatus = item.play_status || "unplayed";
      const playtimeStr = formatPlaytime(item.play_time_minutes);
      const saveCount = Number(item.save_backup_count) || 0;

      card.innerHTML = `
        <div class="poster-media">
          ${coverSrc
            ? `<img class="poster-img" src="${escapeHtml(coverSrc)}" alt="${escapeHtml(primary)}" loading="lazy" decoding="async" />`
            : renderPlaceholderHtml(item)
          }
          <div class="card-badges-tl">
            <span class="badge ${locInfo.cls}">${locInfo.text}</span>
            ${tgzBadge ? `<span class="badge badge-tgz">${escapeHtml(tgzBadge)}</span>` : ""}
            ${typeBadge ? `<span class="badge badge-type">${escapeHtml(typeBadge)}</span>` : ""}
            ${item.password ? `<span class="badge badge-pwd" title="包含解压密码">🔑</span>` : ""}
          </div>
          <div class="card-badges-tr">
            ${rating > 0 ? `<span class="badge badge-rating">★ ${rating.toFixed(1)}</span>` : ""}
            <button type="button" class="fav-btn-card ${isFav ? "active" : ""}" data-action="toggle-fav" data-id="${item.id}" title="${isFav ? "取消收藏" : "加入收藏"}" aria-label="${isFav ? "取消收藏" : "加入收藏"}">
              <svg viewBox="0 0 24 24" fill="${isFav ? "currentColor" : "none"}" stroke="currentColor" stroke-width="2">
                <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z" />
              </svg>
            </button>
          </div>
        </div>
        <div class="poster-footer">
          <h3 class="poster-title" title="${escapeHtml(primary)}">${escapeHtml(primary)}</h3>
          <div class="poster-subtitle" title="${escapeHtml(secondary || item.romaji_key || "")}">${escapeHtml(secondary || "\u00a0")}</div>
          <div class="poster-meta">
            <span class="poster-dev" title="${escapeHtml(devStr)}">${escapeHtml(devStr)}</span>
            <span class="poster-meta-right">
              ${playtimeStr ? `<span class="meta-playtime" title="累计游玩时长">⏱ ${escapeHtml(playtimeStr)}</span>` : ""}
              ${saveCount > 0 ? `<span class="meta-save-dot" title="NAS 已备份 ${saveCount} 份存档">💾</span>` : ""}
              <span class="poster-size">
                ${playStatus !== "unplayed" ? `<span class="status-chip status-${escapeHtml(playStatus)}">${escapeHtml(STATUS_LABELS[playStatus] || "")}</span> ` : ""}
                ${escapeHtml(sizeStr)}
              </span>
            </span>
          </div>
        </div>
      `;

      // Smooth image fade-in + error fallback to gradient poster
      const img = card.querySelector(".poster-img");
      if (img) {
        if (img.complete && img.naturalWidth > 0) {
          img.classList.add("loaded");
        } else {
          img.addEventListener("load", () => img.classList.add("loaded"));
          img.addEventListener("error", () => {
            const media = card.querySelector(".poster-media");
            if (media && img.parentNode === media) {
              img.remove();
              media.insertAdjacentHTML("afterbegin", renderPlaceholderHtml(item));
            }
          });
        }
      }

      frag.appendChild(card);
    }
    dom.posterGrid.innerHTML = "";
    dom.posterGrid.appendChild(frag);
  }

  function renderCompactTable(items) {
    const frag = document.createDocumentFragment();
    for (const item of items) {
      const tr = document.createElement("tr");
      tr.dataset.id = String(item.id);

      const rawName = getRawIdentifier(item);
      const sub = getRawSubtitle(item);
      const locInfo = LOCATION_META[item.location] || LOCATION_META.nas;
      const rating = Number(item.rating) || 0;
      const sizeStr = getDisplaySize(item) || "--";
      const playStatus = item.play_status || "unplayed";
      const isFav = Number(item.favorite) === 1;
      const isLocal = item.location === "local" || item.location === "both";
      const exes = parseExes(item.local_exes);
      const tgzBadge = extractTgzBadge(item);
      const packName = (item.parent_pack || "").replace(/_/g, " ");
      const playtimeStr = formatPlaytime(item.play_time_minutes);
      const saveCount = Number(item.save_backup_count) || 0;

      tr.innerHTML = `
        <td>
          <div class="table-title-main" title="${escapeHtml(rawName)}">
            ${isFav ? `<span style="color:#f43f5e" title="已收藏">♥</span>` : ""}
            <span>${escapeHtml(rawName)}</span>
            ${item.password ? `<span class="badge badge-pwd" title="解压密码：${escapeHtml(item.password)}">🔑</span>` : ""}
          </div>
          ${sub ? `<div class="table-title-sub" title="${escapeHtml(sub)}">${escapeHtml(sub)}</div>` : ""}
        </td>
        <td>
          <div style="display:flex;flex-direction:column;gap:3px;align-items:flex-start;">
            <span class="badge ${item.item_type === "tgz_subitem" ? "badge-tgz" : "badge-type"}">
              ${escapeHtml(tgzBadge || TYPE_LABELS[item.item_type] || item.item_type || "未知")}
            </span>
            ${packName ? `<span style="font-size:11px;color:var(--text-muted)">${escapeHtml(packName)}</span>` : ""}
          </div>
        </td>
        <td><span class="badge ${locInfo.cls}">${locInfo.text}</span></td>
        <td style="font-family:var(--font-mono);font-size:12px;color:var(--text-secondary);white-space:nowrap;">${escapeHtml(sizeStr)}</td>
        <td style="white-space:nowrap;">
          ${rating > 0 ? `<span class="badge badge-rating">★ ${rating.toFixed(1)}</span>` : `<span style="color:var(--text-muted)">--</span>`}
        </td>
        <td>
          <div class="table-status-cell">
            <span class="status-chip status-${escapeHtml(playStatus)}">${escapeHtml(STATUS_LABELS[playStatus] || "未玩")}</span>
            ${playtimeStr ? `<span class="meta-playtime" title="累计游玩时长">⏱ ${escapeHtml(playtimeStr)}</span>` : ""}
            ${saveCount > 0 ? `<span class="meta-save-dot" title="NAS 已备份 ${saveCount} 份存档">💾</span>` : ""}
          </div>
        </td>
        <td>
          <div class="table-actions-cell">
            ${isLocal && exes.length > 0
              ? `<button type="button" class="btn btn-xs btn-emerald" data-action="quick-launch" data-id="${item.id}" title="一键启动 ${escapeHtml(exes[0])}">▶ 启动</button>`
              : ""
            }
            ${item.password
              ? `<button type="button" class="btn btn-xs btn-amber" data-action="quick-copy-pwd" data-id="${item.id}" title="复制解压密码">🔑 密码</button>`
              : ""
            }
            <button type="button" class="btn btn-xs btn-glass" data-action="open-detail" data-id="${item.id}">详情</button>
          </div>
        </td>
      `;

      frag.appendChild(tr);
    }
    dom.tableBody.innerHTML = "";
    dom.tableBody.appendChild(frag);
  }

  /* ========================================================================
     Item Mutations (Favorite, Status, Edit, Scrape)
     ======================================================================== */

  function syncItemInState(updatedItem) {
    if (!updatedItem || updatedItem.id === undefined) return;
    const idx = state.items.findIndex((x) => x.id === updatedItem.id);
    if (idx !== -1) {
      state.items[idx] = updatedItem;
    }
    if (state.activeModalItem && state.activeModalItem.id === updatedItem.id) {
      state.activeModalItem = updatedItem;
    }
  }

  async function patchItem(id, payload, { silent = false } = {}) {
    const res = await apiJson(`/api/items/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
    const updated = (res && res.item) || null;
    if (updated) {
      syncItemInState(updated);
      renderItems();
      if (state.activeModalItem && state.activeModalItem.id === id) {
        renderDetailModal(updated);
      }
    }
    if (!silent) showToast("已保存更改", "success");
    return updated;
  }

  async function toggleFavoriteById(id) {
    const item = state.items.find((x) => x.id === id)
      || (state.activeModalItem && state.activeModalItem.id === id ? state.activeModalItem : null);
    if (!item) return;
    const nextFav = Number(item.favorite) === 1 ? 0 : 1;
    try {
      await patchItem(id, { favorite: nextFav }, { silent: true });
      const isPosterMode = state.viewMode === "grid";
      const displayName = isPosterMode ? getPosterPrimaryTitle(item) : getRawIdentifier(item);
      showToast(nextFav ? `已收藏《${displayName}》` : "已取消收藏", "info", 2200);
      if (state.filters.statusMode === "favorite" && nextFav === 0) {
        loadItems();
      }
    } catch (err) {
      showToast(`收藏操作失败：${err.message}`, "error");
    }
  }

  /* ========================================================================
     Rich Detail Modal
     ======================================================================== */

  async function openDetailModal(id) {
    const localItem = state.items.find((x) => x.id === id);
    state.modalPeekCover = false;
    state.modalArchiveExpanded = false;
    dom.detailModalBackdrop.classList.remove("hidden");
    syncBodyModalOpen();

    if (localItem) {
      state.activeModalItem = localItem;
      renderDetailModal(localItem);
    } else {
      dom.modalBody.innerHTML = `<div style="padding:48px;text-align:center;color:var(--text-secondary)">正在加载作品详情...</div>`;
    }

    // Fetch freshest record from server
    try {
      const fresh = await apiJson(`/api/items/${id}`);
      if (fresh && fresh.id === id) {
        syncItemInState(fresh);
        if (state.activeModalItem && state.activeModalItem.id === id) {
          renderDetailModal(fresh);
        }
      }
    } catch (err) {
      if (!localItem) {
        if (!err || !err.authRequired) {
          showToast(`获取详情失败：${err.message}`, "error");
        }
        closeDetailModal();
      }
    }
  }

  function closeDetailModal() {
    dom.detailModalBackdrop.classList.add("hidden");
    state.activeModalItem = null;
    state.modalPeekCover = false;
    state.modalArchiveExpanded = false;
    syncBodyModalOpen();
  }

  function findActiveTaskForItem(item) {
    if (!item || !Array.isArray(state.agent.tasks)) return null;
    const isTaskActive = (t) => t.status === "running" || t.status === "queued";
    return state.agent.tasks.find((t) => {
      if (!isTaskActive(t)) return false;
      if (t.task_type === "archive") {
        if (item.local_rel_path && (t.local_rel_path === item.local_rel_path || t.target_folder === item.local_rel_path)) {
          return true;
        }
        if (t.item_id !== undefined && Number(t.item_id) === Number(item.id)) return true;
        return false;
      }
      return Boolean(item.nas_rel_path && t.nas_rel_path === item.nas_rel_path);
    }) || null;
  }

  function findActiveInstallTaskForItem(item) {
    if (!item || !item.nas_rel_path || !Array.isArray(state.agent.tasks)) return null;
    return state.agent.tasks.find(
      (t) => t.task_type !== "archive" && (t.status === "running" || t.status === "queued") && t.nas_rel_path === item.nas_rel_path
    ) || null;
  }

  function findActiveArchiveTaskForItem(item) {
    if (!item || !Array.isArray(state.agent.tasks)) return null;
    return state.agent.tasks.find((t) => {
      if (t.task_type !== "archive") return false;
      if (t.status !== "running" && t.status !== "queued") return false;
      if (item.local_rel_path && (t.local_rel_path === item.local_rel_path || t.target_folder === item.local_rel_path)) {
        return true;
      }
      if (t.item_id !== undefined && Number(t.item_id) === Number(item.id)) return true;
      return false;
    }) || null;
  }

  function renderDetailModal(item) {
    const isPosterMode = state.viewMode === "grid";
    const primary = isPosterMode ? getPosterPrimaryTitle(item) : getRawIdentifier(item);
    const secondary = isPosterMode
      ? getPosterSecondaryTitle(item)
      : ((item.title_jp || "").trim() && (item.title_jp || "").trim() !== primary ? (item.title_jp || "").trim() : "");
    const locInfo = LOCATION_META[item.location] || LOCATION_META.nas;
    const coverSrc = isPosterMode ? getCoverSrc(item) : "";
    const tags = parseTags(item.tags);
    const exes = parseExes(item.local_exes);
    const rating = Number(item.rating) || 0;
    const votes = Number(item.votecount) || 0;
    const isFav = Number(item.favorite) === 1;
    const playStatus = item.play_status || "unplayed";
    const isLocal = item.location === "local" || item.location === "both";
    const hasNas = Boolean((item.nas_rel_path || "").trim());
    const localBase = (state.agent.local_root || "").replace(/[\\/]+$/, "");
    const nasBase = (state.agent.nas_smb_root || "").replace(/[\\/]+$/, "");
    const localFullPath = item.local_rel_path
      ? (localBase ? `${localBase}\\${item.local_rel_path.replace(/\//g, "\\")}` : item.local_rel_path)
      : "";
    const nasFullPath = item.nas_rel_path
      ? (nasBase ? `${nasBase}\\${item.nas_rel_path.replace(/\//g, "\\")}` : item.nas_rel_path)
      : "";
    const defaultFolder = suggestAsciiFolder(item);
    const activeInstallTask = findActiveInstallTaskForItem(item);
    const activeArchiveTask = findActiveArchiveTaskForItem(item);
    const localSizeStr = formatSize(item.local_size_gb);
    const nasSizeStr = formatSize(item.nas_size_gb);
    const sizeSummary = [
      localSizeStr ? `本机 ${localSizeStr}` : "",
      nasSizeStr ? `NAS ${nasSizeStr}` : "",
    ].filter(Boolean).join(" / ") || "未知";
    const playtimeStr = formatPlaytime(item.play_time_minutes);
    const lastPlayedStr = Number(item.last_played_at) > 0 ? formatTimestamp(item.last_played_at) : "";
    const saveCount = Number(item.save_backup_count) || 0;
    const defaultArchiveCategory = item.parent_pack ? "02_Series" : "03_Single_Games";
    const defaultSeriesName = suggestAsciiFolder({ romaji_key: item.parent_pack || item.romaji_key, id: item.id });
    const defaultArchiveZip = `${defaultFolder}.zip`;
    const subitems = parseArchiveSubitems(item.archive_subitems);
    const isLocalArchivePackCandidate =
      isLocal && !hasNas && exes.length === 0 && item.item_type !== "tool";
    const showCollectionPanel =
      item.item_type === "collection" || subitems.length > 0 || isLocalArchivePackCandidate;
    const isTgzFolderCollection =
      item.item_type === "collection" && hasNas && !hasArchiveExtension(item.nas_rel_path);
    const showSubitemExplorer =
      !isTgzFolderCollection || subitems.length > 0 || isLocalArchivePackCandidate;
    const searchSeed = isPosterMode
      ? (item.title_jp || item.title_cn || item.romaji_key || "").trim()
      : (item.title_jp || item.romaji_key || "").trim();
    const descText = (item.description || "").trim();
    const descLong = descText.length > 220;

    dom.modalBody.innerHTML = `
      <!-- Hero Section -->
      <div class="modal-hero ${isPosterMode ? "" : "modal-hero-no-cover"}">
        ${isPosterMode ? `
        <div class="modal-cover-col">
          <div class="modal-cover-wrap">
            ${coverSrc
              ? `<img class="modal-cover-img ${state.modalPeekCover ? "unblurred" : ""}" id="modalCoverImg" src="${escapeHtml(coverSrc)}" alt="${escapeHtml(primary)}" />`
              : renderPlaceholderHtml(item)
            }
            ${coverSrc && state.sfwBlur
              ? `<button type="button" class="modal-peek-btn" id="modalPeekBtn">${state.modalPeekCover ? "恢复模糊" : "临时预览封面"}</button>`
              : ""
            }
          </div>
          <div class="modal-ext-ids">
            ${item.vndb_id ? `<span class="ext-chip">VNDB · ${escapeHtml(item.vndb_id)}</span>` : ""}
            ${item.bgm_id ? `<span class="ext-chip">BGM · ${escapeHtml(item.bgm_id)}</span>` : ""}
            ${!item.vndb_id && !item.bgm_id ? `<span class="ext-chip">尚未关联外部词条</span>` : ""}
          </div>
        </div>
        ` : ""}

        <div class="modal-info-col">
          <div class="modal-badges-row">
            <span class="badge ${locInfo.cls}">${locInfo.text}</span>
            <span class="badge ${item.item_type === "tgz_subitem" ? "badge-tgz" : "badge-type"}">
              ${escapeHtml(TYPE_LABELS[item.item_type] || item.item_type || "作品")}
            </span>
            ${item.parent_pack ? `<span class="badge badge-type">合集：${escapeHtml(item.parent_pack.replace(/_/g, " "))}</span>` : ""}
            ${!isPosterMode && item.vndb_id ? `<span class="ext-chip">VNDB · ${escapeHtml(item.vndb_id)}</span>` : ""}
            ${!isPosterMode && item.bgm_id ? `<span class="ext-chip">BGM · ${escapeHtml(item.bgm_id)}</span>` : ""}
          </div>

          <h2 class="modal-title" id="modalPrimaryTitle">${escapeHtml(primary)}</h2>

          <div class="modal-subtitles">
            ${secondary ? `<span>${escapeHtml(secondary)}</span>` : ""}
            ${item.romaji_key ? `<span class="modal-romaji">标识键：${escapeHtml(item.romaji_key)}</span>` : ""}
          </div>

          <div class="meta-grid">
            <div class="meta-box">
              <div class="meta-box-label">开发社团</div>
              <div class="meta-box-value" title="${escapeHtml(item.developer || "未知")}">${escapeHtml(item.developer || "未知")}</div>
            </div>
            <div class="meta-box">
              <div class="meta-box-label">发售日期</div>
              <div class="meta-box-value">${escapeHtml(item.released || "未知")}</div>
            </div>
            <div class="meta-box">
              <div class="meta-box-label">VNDB / 评分</div>
              <div class="meta-box-value meta-rating">
                ${rating > 0 ? `★ ${rating.toFixed(2)}${votes > 0 ? `<small>(${votes} 票)</small>` : ""}` : `<span style="color:var(--text-muted)">暂无评分</span>`}
              </div>
            </div>
            <div class="meta-box">
              <div class="meta-box-label">存储体积</div>
              <div class="meta-box-value" title="${escapeHtml(sizeSummary)}">${escapeHtml(sizeSummary)}</div>
            </div>
            <div class="meta-box">
              <div class="meta-box-label">累计游玩时长</div>
              <div class="meta-box-value">${escapeHtml(playtimeStr || "尚未记录")}</div>
              ${lastPlayedStr ? `<div class="meta-box-sub" title="最近游玩：${escapeHtml(lastPlayedStr)}">最近游玩：${escapeHtml(lastPlayedStr)}</div>` : ""}
            </div>
            <div class="meta-box">
              <div class="meta-box-label">云端存档</div>
              <div class="meta-box-value">${saveCount} 份快照</div>
            </div>
          </div>

          <!-- Play Status & Favorite -->
          <div class="status-fav-row">
            <div class="status-segment" id="modalStatusSegment" role="group" aria-label="游玩状态">
              ${["unplayed", "wish", "playing", "finished"].map((st) => `
                <button type="button" class="seg-btn ${playStatus === st ? "active" : ""}" data-play-status="${st}">
                  ${STATUS_LABELS[st]}
                </button>
              `).join("")}
            </div>

            <button type="button" class="fav-toggle-btn ${isFav ? "active" : ""}" id="modalFavBtn">
              <svg viewBox="0 0 24 24" fill="${isFav ? "currentColor" : "none"}" stroke="currentColor" stroke-width="2">
                <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z" />
              </svg>
              <span>${isFav ? "已收藏" : "收藏此作品"}</span>
            </button>
          </div>

          ${tags.length > 0 ? `
            <div class="tag-list" id="modalTagList">
              ${tags.slice(0, 18).map((tag) => `<button type="button" class="tag-chip" data-tag="${escapeHtml(tag)}">${escapeHtml(tag)}</button>`).join("")}
            </div>
          ` : ""}

          ${descText ? `
            <div>
              <div class="desc-box ${descLong ? "clamped" : ""}" id="modalDescBox">${escapeHtml(descText)}</div>
              ${descLong ? `<button type="button" class="link-btn" id="modalDescToggle" style="margin-top:4px;">展开全文</button>` : ""}
            </div>
          ` : ""}
        </div>
      </div>

      <!-- Section 1: Storage Paths & Password -->
      <div class="modal-section">
        <div class="modal-section-title">
          <span class="modal-section-title-left">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <ellipse cx="12" cy="5" rx="9" ry="3" />
              <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3" />
              <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
            </svg>
            存储路径与密码信息
          </span>
        </div>

        ${localFullPath ? `
          <div class="path-row">
            <div class="path-row-left">
              <span class="path-label">💻 本机安装路径</span>
              <code class="path-code">${escapeHtml(localFullPath)}</code>
            </div>
            <button type="button" class="btn btn-xs btn-glass" data-copy="${escapeHtml(localFullPath)}">复制路径</button>
          </div>
        ` : ""}

        ${nasFullPath ? `
          <div class="path-row">
            <div class="path-row-left">
              <span class="path-label">🗄️ NAS 归档路径${item.inner_archive_name ? "（所属 .tgz 包）" : ""}</span>
              <code class="path-code">${escapeHtml(nasFullPath)}</code>
              ${item.inner_archive_name ? `
                <span class="path-label" style="margin-top:4px;">📦 包内归档文件</span>
                <code class="path-code" style="color:#d8b4fe">${escapeHtml(item.inner_archive_name)}</code>
              ` : ""}
            </div>
            <button type="button" class="btn btn-xs btn-glass" data-copy="${escapeHtml(nasFullPath)}">复制路径</button>
          </div>
        ` : ""}

        ${item.password ? `
          <div class="password-callout">
            <div class="password-left">
              <span>🔑 解压密码：</span>
              <code class="password-code">${escapeHtml(item.password)}</code>
            </div>
            <button type="button" class="btn btn-sm btn-amber" id="modalCopyPwdBtn" data-copy="${escapeHtml(item.password)}">一键复制密码</button>
          </div>
        ` : ""}
      </div>

      <!-- Section 2: Local Windows Agent Actions -->
      <div class="modal-section">
        <div class="modal-section-title">
          <span class="modal-section-title-left">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <rect x="2" y="3" width="20" height="14" rx="2" ry="2" />
              <line x1="8" y1="21" x2="16" y2="21" />
              <line x1="12" y1="17" x2="12" y2="21" />
            </svg>
            本机助手联动操作
          </span>
          <span style="font-size:12px;color:${state.agent.online ? "#6ee7b7" : "var(--text-muted)"}">
            ${state.agent.online ? `● 助手在线 (剩余 ${Number(state.agent.free_gb || 0).toFixed(1)} GB)` : "○ 本机助手未连接"}
          </span>
        </div>

        ${!state.agent.online ? `
          <div class="agent-offline-notice">
            <span>未检测到 Windows 本机助手 (${escapeHtml(state.agentUrl)})，启动游戏与一键拉取解压需要运行本机助手。</span>
            <button type="button" class="btn btn-xs btn-glass" id="modalPingAgentBtn">重新检测</button>
          </div>
        ` : ""}

        ${isLocal ? `
          <div class="launch-bar">
            <select class="exe-select" id="modalExeSelect" ${exes.length === 0 ? "disabled" : ""}>
              ${exes.length > 0
                ? exes.map((exe) => `<option value="${escapeHtml(exe)}">${escapeHtml(exe)}</option>`).join("")
                : `<option value="">未检测到可执行程序 (.exe)</option>`
              }
            </select>
            <label class="check-label" title="使用 Locale Emulator 日区转区启动">
              <input type="checkbox" id="modalUseLeCheck" />
              <span>转区启动 (LE)</span>
            </label>
            <button type="button" class="btn btn-emerald" id="modalLaunchBtn" ${!state.agent.online || exes.length === 0 ? "disabled" : ""}>
              ▶ 一键启动游戏
            </button>
            <button type="button" class="btn btn-glass" id="modalOpenDirBtn" ${!state.agent.online ? "disabled" : ""}>
              📂 打开本地文件夹
            </button>
            <button type="button" class="btn btn-glass" id="modalToggleArchiveBtn">
              📦 压缩归档至 NAS
            </button>
          </div>

          <!-- Collapsible Cold Archive Panel (Local -> NAS) -->
          <div class="archive-panel ${state.modalArchiveExpanded || activeArchiveTask ? "" : "hidden"}" id="modalArchivePanel">
            <div class="archive-panel-head">
              <strong style="font-size:13px;color:#e9d5ff;">📦 压缩归档至 NAS（释放本机空间）</strong>
              <span style="font-size:11.5px;color:var(--text-secondary);font-family:var(--font-mono);">
                源目录：${escapeHtml(item.local_rel_path || "")}${localSizeStr ? ` · ${escapeHtml(localSizeStr)}` : ""}
              </span>
            </div>
            ${activeArchiveTask ? `
              <div class="task-card">
                <div class="task-card-top">
                  <span class="task-folder"><span class="task-type-pill task-type-archive">归档</span>${escapeHtml(activeArchiveTask.target_folder || activeArchiveTask.local_rel_path || item.local_rel_path)}</span>
                  <span style="color:#d8b4fe;font-variant-numeric:tabular-nums;">${Math.round(Number(activeArchiveTask.progress) || 0)}%</span>
                </div>
                <div class="progress-track">
                  <div class="progress-fill" style="width:${Math.min(100, Math.max(4, Number(activeArchiveTask.progress) || 0))}%"></div>
                </div>
                <div class="task-msg">${escapeHtml([activeArchiveTask.stage, activeArchiveTask.message].filter(Boolean).join(" · ") || "正在压缩归档...")}</div>
              </div>
            ` : `
              <div class="archive-form-grid">
                <div class="form-field">
                  <label for="archiveCategorySelect">目标 NAS 分类目录</label>
                  <select id="archiveCategorySelect" class="form-input">
                    <option value="03_Single_Games" ${defaultArchiveCategory === "03_Single_Games" ? "selected" : ""}>03_Single_Games · 单作归档</option>
                    <option value="02_Series" ${defaultArchiveCategory === "02_Series" ? "selected" : ""}>02_Series · 系列归档</option>
                    <option value="01_Mega_Collections" ${defaultArchiveCategory === "01_Mega_Collections" ? "selected" : ""}>01_Mega_Collections · 多作大合集</option>
                  </select>
                </div>
                <div class="form-field">
                  <label for="archiveNameInput">目标归档文件名（纯英文 .zip）</label>
                  <input type="text" id="archiveNameInput" class="form-input mono" value="${escapeHtml(defaultArchiveZip)}" placeholder="Example_Game.zip" />
                  <span class="form-hint valid" id="archiveNameHint">✓ 合法纯 ASCII .zip 文件名</span>
                </div>
                <div class="form-field ${defaultArchiveCategory === "02_Series" ? "" : "hidden"}" id="archiveSeriesWrap" style="grid-column:1/-1;">
                  <label for="archiveSeriesInput">系列目录名（位于 02_Series/ 下）</label>
                  <input type="text" id="archiveSeriesInput" class="form-input mono" value="${escapeHtml(defaultSeriesName)}" placeholder="仅限英文/数字/下划线/点" />
                  <span class="form-hint valid" id="archiveSeriesHint">✓ 合法纯 ASCII 系列目录名</span>
                </div>
              </div>
              <div class="archive-checks">
                <label class="check-label">
                  <input type="checkbox" id="archiveBackupSavesCheck" checked />
                  <span>归档前自动备份游戏存档至 NAS</span>
                </label>
                <label class="check-label">
                  <input type="checkbox" id="archiveDeleteLocalCheck" checked />
                  <span>校验完整性 (bz t) 通过后自动删除本机目录释放空间</span>
                </label>
              </div>
              <div class="archive-footer">
                <span class="form-hint">压缩并校验通过后将自动同步双端目录索引</span>
                <button type="button" class="btn btn-sm btn-primary" id="modalArchiveSubmitBtn" ${!state.agent.online ? "disabled" : ""}>
                  📦 开始压缩并归档至 NAS
                </button>
              </div>
            `}
          </div>
        ` : ""}

        ${hasNas ? `
          <div class="install-panel">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
              <strong style="font-size:13px;color:#bae6fd;">⬇ 从 NAS 拉取并解压到本机</strong>
              ${isLocal ? `<span style="font-size:11.5px;color:#6ee7b7;">本机已存在副本，仍可重新解压到新目录</span>` : ""}
            </div>

            ${activeInstallTask ? `
              <div class="task-card">
                <div class="task-card-top">
                  <span class="task-folder">${escapeHtml(activeInstallTask.target_folder)}</span>
                  <span style="color:var(--accent-sky);font-variant-numeric:tabular-nums;">${Math.round(Number(activeInstallTask.progress) || 0)}%</span>
                </div>
                <div class="progress-track">
                  <div class="progress-fill" style="width:${Math.min(100, Math.max(4, Number(activeInstallTask.progress) || 0))}%"></div>
                </div>
                <div class="task-msg">${escapeHtml(activeInstallTask.stage || "")} ${escapeHtml(activeInstallTask.message || "")}</div>
              </div>
            ` : `
              <div class="install-form-grid">
                <div class="form-field">
                  <label for="installTargetInput">目标纯英文目录名（${localBase ? `位于 ${escapeHtml(localBase)}\\ 下` : "位于本机游戏库目录下"}）</label>
                  <input type="text" id="installTargetInput" class="form-input mono" value="${escapeHtml(defaultFolder)}" placeholder="仅限英文/数字/下划线/点" />
                  <span class="form-hint valid" id="installTargetHint">✓ 合法纯 ASCII 路径，杜绝 Galgame 中文路径乱码与闪退</span>
                </div>
                <div class="form-field">
                  <label for="installPwdInput">解压密码（可选）</label>
                  <input type="text" id="installPwdInput" class="form-input mono" value="${escapeHtml(item.password || "")}" placeholder="无密码留空" />
                </div>
                <button type="button" class="btn btn-sky" id="modalInstallBtn" ${!state.agent.online ? "disabled" : ""}>
                  ⬇ 拉取并解压
                </button>
              </div>
            `}
          </div>
        ` : ""}
      </div>

      ${showCollectionPanel ? `
      <!-- Section 2b: Multi-Game Collection Sub-Item Explorer & Selective Extract -->
      <div class="modal-section" id="modalCollectionSection">
        <div class="modal-section-title">
          <span class="modal-section-title-left">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
            </svg>
            ${isTgzFolderCollection ? "🗂️ 社团合集子作品浏览" : "🗂️ 包内子作品透视与单部定向解压"}
          </span>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            ${isTgzFolderCollection ? `
              <button type="button" class="btn btn-sm btn-primary" id="modalFilterPackBtn">
                🔎 在海报墙筛选本合集全部子作品
              </button>
            ` : ""}
            ${showSubitemExplorer ? `
              <button type="button" class="btn btn-sm btn-glass" id="modalScanSubitemsBtn">
                🔍 扫描包内子作品目录
              </button>
            ` : ""}
          </div>
        </div>
        ${isTgzFolderCollection ? `
          <div class="saves-note">此合集由多个独立 .tgz 归档组成，可直接点击上方按钮在海报墙筛选浏览并逐部刮削、单独拉取。</div>
        ` : ""}
        ${showSubitemExplorer ? `
          <div id="modalSubitemsList" class="subitem-list">
            ${subitems.length > 0 ? "" : `<div class="mini-empty">尚未缓存包内子作品目录，点击右上角「🔍 扫描包内子作品目录」即可透视并单部定向解压。</div>`}
          </div>
        ` : ""}
      </div>
      ` : ""}

      <!-- Section 2c: Cloud Save Backup & 1-Click Restore (NAS) -->
      <div class="modal-section" id="modalSavesSection">
        <div class="modal-section-title">
          <span class="modal-section-title-left">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z" />
              <polyline points="17 21 17 13 7 13 7 21" />
              <polyline points="7 3 7 8 15 8" />
            </svg>
            💾 云端存档备份与还原 (NAS)
          </span>
          <div class="saves-actions">
            ${isLocal ? `
              <button type="button" class="btn btn-xs btn-emerald" id="modalBackupSavesBtn" ${!state.agent.online ? "disabled" : ""}>
                ⬆ 立即备份本机存档
              </button>
            ` : ""}
            <button type="button" class="btn btn-xs btn-glass" id="modalRefreshSavesBtn">
              🔄 刷新快照列表
            </button>
          </div>
        </div>
        <div class="saves-note">通过 GalVault 启动并退出游戏时将自动累计时长并增量同步存档。</div>
        <div id="modalSavesList" class="saves-list">
          <div class="mini-empty">${saveCount > 0 || isLocal ? "正在加载云端存档快照..." : "暂无云端存档快照，可点击「刷新快照列表」检查。"}</div>
        </div>
      </div>

      <!-- Section 3: Metadata Scraping & Inline Editing -->
      <div class="modal-section">
        <div class="modal-section-title">
          <span class="modal-section-title-left">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
            </svg>
            元数据编辑与 VNDB / Bangumi 刮削纠错
          </span>
        </div>

        <div class="scrape-actions-row">
          <button type="button" class="btn btn-sm btn-primary" id="modalAutoScrapeBtn">⚡ 自动刮削此项</button>
          <button type="button" class="btn btn-sm btn-glass" id="modalToggleSearchBtn">🔎 手动搜索词条</button>
          <button type="button" class="btn btn-sm btn-glass" id="modalToggleEditBtn">✏️ 编辑信息</button>
        </div>

        ${item.notes ? `<div class="notes-preview" id="modalNotesPreview"><strong>个人备注：</strong>${escapeHtml(item.notes)}</div>` : ""}

        <!-- Expandable Candidate Search Panel -->
        <div class="candidate-panel hidden" id="modalCandidatePanel">
          <div class="candidate-search-row">
            <input type="text" id="candidateSearchInput" class="form-input" value="${escapeHtml(searchSeed)}" placeholder="输入日文原名、中文名或英文名搜索 VNDB / Bangumi..." />
            <button type="button" class="btn btn-sm btn-primary" id="candidateSearchBtn">搜索词条</button>
          </div>
          <div id="candidateResults" class="candidate-list">
            <div style="grid-column:1/-1;color:var(--text-muted);font-size:12.5px;padding:8px 0;">
              输入关键词并点击“搜索词条”，即可从 VNDB 与 Bangumi 手动挑选并覆盖元数据与封面。
            </div>
          </div>
        </div>

        <!-- Expandable Inline Edit Panel -->
        <div class="inline-edit-panel hidden" id="modalEditPanel">
          <div class="edit-grid">
            <div class="form-field">
              <label for="editTitleCn">中文标题</label>
              <input type="text" id="editTitleCn" class="form-input" value="${escapeHtml(item.title_cn || "")}" />
            </div>
            <div class="form-field">
              <label for="editTitleJp">日文原名</label>
              <input type="text" id="editTitleJp" class="form-input" value="${escapeHtml(item.title_jp || "")}" />
            </div>
            <div class="form-field">
              <label for="editDeveloper">开发社团</label>
              <input type="text" id="editDeveloper" class="form-input" value="${escapeHtml(item.developer || "")}" />
            </div>
            <div class="form-field">
              <label for="editPassword">解压密码</label>
              <input type="text" id="editPassword" class="form-input mono" value="${escapeHtml(item.password || "")}" />
            </div>
            <div class="form-field span-2">
              <label for="editNotes">个人备注 / 补丁说明</label>
              <textarea id="editNotes" class="form-textarea" rows="3" placeholder="记录汉化补丁版本、攻略链接、通关感想等...">${escapeHtml(item.notes || "")}</textarea>
            </div>
          </div>
          <div style="display:flex;justify-content:flex-end;gap:8px;">
            <button type="button" class="btn btn-sm btn-glass" id="editCancelBtn">取消</button>
            <button type="button" class="btn btn-sm btn-primary" id="editSaveBtn">保存修改</button>
          </div>
        </div>
      </div>
    `;

    bindModalEvents(item);
  }

  function bindModalEvents(item) {
    // Cover fallback on error
    const coverImg = document.getElementById("modalCoverImg");
    if (coverImg) {
      coverImg.addEventListener("error", () => {
        const wrap = coverImg.parentNode;
        if (wrap) {
          wrap.innerHTML = renderPlaceholderHtml(item);
        }
      });
    }

    // SFW single-modal peek toggle
    const peekBtn = document.getElementById("modalPeekBtn");
    if (peekBtn && coverImg) {
      peekBtn.addEventListener("click", () => {
        state.modalPeekCover = !state.modalPeekCover;
        coverImg.classList.toggle("unblurred", state.modalPeekCover);
        peekBtn.textContent = state.modalPeekCover ? "恢复模糊" : "临时预览封面";
      });
    }

    // Play status segmented buttons
    const statusSeg = document.getElementById("modalStatusSegment");
    if (statusSeg) {
      statusSeg.addEventListener("click", async (e) => {
        const btn = e.target.closest("[data-play-status]");
        if (!btn) return;
        const nextStatus = btn.dataset.playStatus;
        if (nextStatus === item.play_status) return;
        try {
          await patchItem(item.id, { play_status: nextStatus }, { silent: true });
          showToast(`已更新状态为「${STATUS_LABELS[nextStatus]}」`, "success", 2000);
        } catch (err) {
          showToast(`更新状态失败：${err.message}`, "error");
        }
      });
    }

    // Favorite toggle button
    const favBtn = document.getElementById("modalFavBtn");
    if (favBtn) {
      favBtn.addEventListener("click", () => toggleFavoriteById(item.id));
    }

    // Tag chips -> filter by tag
    const tagList = document.getElementById("modalTagList");
    if (tagList) {
      tagList.addEventListener("click", (e) => {
        const chip = e.target.closest("[data-tag]");
        if (!chip) return;
        const tag = chip.dataset.tag;
        state.filters.q = tag;
        dom.searchInput.value = tag;
        updateSearchClearUi();
        closeDetailModal();
        loadItems();
      });
    }

    // Description expand/collapse
    const descToggle = document.getElementById("modalDescToggle");
    const descBox = document.getElementById("modalDescBox");
    if (descToggle && descBox) {
      descToggle.addEventListener("click", () => {
        const clamped = descBox.classList.toggle("clamped");
        descToggle.textContent = clamped ? "展开全文" : "收起简介";
      });
    }

    // Copy buttons (paths & password)
    dom.modalBody.querySelectorAll("[data-copy]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const ok = await copyText(btn.dataset.copy);
        showToast(ok ? "已复制到剪贴板" : "复制失败，请手动选中复制", ok ? "success" : "warning", 2200);
      });
    });

    // Re-ping agent
    const pingBtn = document.getElementById("modalPingAgentBtn");
    if (pingBtn) {
      pingBtn.addEventListener("click", async () => {
        pingBtn.disabled = true;
        pingBtn.textContent = "检测中...";
        const ok = await pingAgent(true);
        if (state.activeModalItem && state.activeModalItem.id === item.id) {
          renderDetailModal(state.activeModalItem);
        }
        if (ok) showToast("本机助手已连接！", "success");
      });
    }

    // Launch Game
    const launchBtn = document.getElementById("modalLaunchBtn");
    if (launchBtn) {
      launchBtn.addEventListener("click", async () => {
        const exeSelect = document.getElementById("modalExeSelect");
        const useLeCheck = document.getElementById("modalUseLeCheck");
        const exe = exeSelect ? exeSelect.value : "";
        if (!exe) {
          showToast("请先选择可执行文件", "warning");
          return;
        }
        launchBtn.disabled = true;
        const origText = launchBtn.textContent;
        launchBtn.textContent = "正在启动...";
        try {
          await agentJson("/api/launch", {
            method: "POST",
            body: JSON.stringify({
              item_id: item.id,
              romaji_key: item.romaji_key,
              local_rel_path: item.local_rel_path,
              exe,
              use_le: Boolean(useLeCheck && useLeCheck.checked),
              server_url: window.location.origin,
            }),
          });
          showToast(`已启动 ${exe}`, "success");
        } catch (err) {
          showToast(`启动游戏失败：${err.message}`, "error");
        } finally {
          launchBtn.disabled = !state.agent.online;
          launchBtn.textContent = origText;
        }
      });
    }

    // Open Local Directory
    const openDirBtn = document.getElementById("modalOpenDirBtn");
    if (openDirBtn) {
      openDirBtn.addEventListener("click", async () => {
        try {
          await agentJson("/api/open_dir", {
            method: "POST",
            body: JSON.stringify({ local_rel_path: item.local_rel_path }),
          });
          showToast("已在本机资源管理器中打开目录", "info", 2200);
        } catch (err) {
          showToast(`打开文件夹失败：${err.message}`, "error");
        }
      });
    }

    // Cold Archive (Local -> NAS) Toggle & Submit
    const toggleArchiveBtn = document.getElementById("modalToggleArchiveBtn");
    const archivePanel = document.getElementById("modalArchivePanel");
    if (toggleArchiveBtn && archivePanel) {
      toggleArchiveBtn.addEventListener("click", () => {
        const willOpen = archivePanel.classList.contains("hidden");
        state.modalArchiveExpanded = willOpen;
        archivePanel.classList.toggle("hidden", !willOpen);
      });
    }

    const archiveCatSelect = document.getElementById("archiveCategorySelect");
    const archiveSeriesWrap = document.getElementById("archiveSeriesWrap");
    const archiveSeriesInput = document.getElementById("archiveSeriesInput");
    const archiveSeriesHint = document.getElementById("archiveSeriesHint");
    const archiveNameInput = document.getElementById("archiveNameInput");
    const archiveNameHint = document.getElementById("archiveNameHint");
    const archiveSubmitBtn = document.getElementById("modalArchiveSubmitBtn");
    if (archiveCatSelect && archiveNameInput && archiveSubmitBtn) {
      const validateArchiveForm = () => {
        const cat = archiveCatSelect.value;
        const needSeries = cat === "02_Series";
        if (archiveSeriesWrap) {
          archiveSeriesWrap.classList.toggle("hidden", !needSeries);
        }

        const zipName = archiveNameInput.value.trim();
        const zipValid = isValidZipFilename(zipName);
        archiveNameInput.classList.toggle("invalid", !zipValid);
        if (archiveNameHint) {
          archiveNameHint.classList.toggle("valid", zipValid);
          archiveNameHint.classList.toggle("invalid", !zipValid);
          archiveNameHint.textContent = zipValid
            ? `✓ 将归档为 ${zipName}`
            : "✕ 仅允许纯 ASCII 字母/数字/下划线/点/连字符且以 .zip 结尾！";
        }

        let seriesValid = true;
        if (needSeries && archiveSeriesInput) {
          const sVal = archiveSeriesInput.value.trim();
          seriesValid = isValidAsciiFolder(sVal);
          archiveSeriesInput.classList.toggle("invalid", !seriesValid);
          if (archiveSeriesHint) {
            archiveSeriesHint.classList.toggle("valid", seriesValid);
            archiveSeriesHint.classList.toggle("invalid", !seriesValid);
            archiveSeriesHint.textContent = seriesValid
              ? `✓ 归档路径：02_Series/${sVal}/${zipName}`
              : "✕ 系列目录名仅允许纯 ASCII 字母/数字/下划线/连字符/点！";
          }
        }

        const allValid = zipValid && seriesValid;
        archiveSubmitBtn.disabled = !allValid || !state.agent.online;
        return allValid;
      };

      validateArchiveForm();
      archiveCatSelect.addEventListener("change", validateArchiveForm);
      archiveNameInput.addEventListener("input", validateArchiveForm);
      if (archiveSeriesInput) archiveSeriesInput.addEventListener("input", validateArchiveForm);

      archiveSubmitBtn.addEventListener("click", async () => {
        if (!validateArchiveForm()) return;
        const category = archiveCatSelect.value;
        const seriesName = category === "02_Series" && archiveSeriesInput ? archiveSeriesInput.value.trim() : "";
        const archiveName = archiveNameInput.value.trim();
        const backupSavesFirst = Boolean(document.getElementById("archiveBackupSavesCheck")?.checked);
        const deleteLocal = Boolean(document.getElementById("archiveDeleteLocalCheck")?.checked);

        if (deleteLocal) {
          const ok = window.confirm(
            `确定要将本机目录 ${((state.agent.local_root || "").replace(/[\\/]+$/, "") ? `${(state.agent.local_root || "").replace(/[\\/]+$/, "")}\\${item.local_rel_path}` : item.local_rel_path)} 压缩归档到 NAS (${category}${seriesName ? "/" + seriesName : ""}/${archiveName}) 吗？\n\n开启了“校验通过后删除本机目录”：仅当压缩包三重完整性校验完全通过后才会删除本机副本。`
          );
          if (!ok) return;
        }

        archiveSubmitBtn.disabled = true;
        archiveSubmitBtn.textContent = "提交归档任务中...";
        try {
          const res = await agentJson("/api/archive_to_nas", {
            method: "POST",
            body: JSON.stringify({
              item_id: item.id,
              romaji_key: item.romaji_key,
              local_rel_path: item.local_rel_path,
              category,
              series_name: seriesName,
              archive_name: archiveName,
              delete_local: deleteLocal,
              backup_saves_first: backupSavesFirst,
              server_url: window.location.origin,
            }),
          }, 20000);
          if (res && res.task_id) {
            state.knownRunningTaskIds.add(res.task_id);
          }
          showToast(`已提交归档任务：${archiveName}`, "success");
          await pollAgentTasks();
          if (state.activeModalItem && state.activeModalItem.id === item.id) {
            renderDetailModal(state.activeModalItem);
          }
        } catch (err) {
          showToast(`提交压缩归档失败：${err.message}`, "error");
          archiveSubmitBtn.disabled = !state.agent.online;
          archiveSubmitBtn.textContent = "📦 开始压缩并归档至 NAS";
        }
      });
    }

    // Collection Pack Filter & Sub-Item Explorer
    const filterPackBtn = document.getElementById("modalFilterPackBtn");
    if (filterPackBtn) {
      filterPackBtn.addEventListener("click", () => {
        state.filters.parent_pack = item.romaji_key;
        syncFilterButtonsUi();
        closeDetailModal();
        loadItems();
      });
    }

    const subitemsContainer = document.getElementById("modalSubitemsList");
    const scanSubitemsBtn = document.getElementById("modalScanSubitemsBtn");
    const cachedSubitems = parseArchiveSubitems(item.archive_subitems);
    if (subitemsContainer && cachedSubitems.length > 0) {
      renderSubitemsList(item, cachedSubitems, subitemsContainer);
    }
    if (scanSubitemsBtn && subitemsContainer) {
      scanSubitemsBtn.addEventListener("click", async () => {
        scanSubitemsBtn.disabled = true;
        const origText = scanSubitemsBtn.textContent;
        scanSubitemsBtn.textContent = "⏳ 扫描中...";
        subitemsContainer.innerHTML = `<div style="display:flex;align-items:center;gap:8px;color:var(--text-secondary);padding:10px 4px;"><span class="spinner-xs"></span>正在解析压缩包内子作品结构...</div>`;
        try {
          const data = await apiJson(`/api/items/${item.id}/subitems?refresh=1`);
          const list = Array.isArray(data && data.subitems)
            ? data.subitems
            : (Array.isArray(data && data.archive_subitems) ? data.archive_subitems : []);
          const updatedItem = (data && data.item) ? data.item : { ...item, archive_subitems: list };
          syncItemInState(updatedItem);
          renderSubitemsList(updatedItem, list, subitemsContainer);
          showToast(list.length > 0 ? `共发现 ${list.length} 个子作品` : "未检测到独立子作品目录", list.length > 0 ? "success" : "info");
        } catch (err) {
          if (!err || !err.authRequired) {
            subitemsContainer.innerHTML = `<div style="color:#fca5a5;font-size:12.5px;padding:8px 4px;">扫描失败：${escapeHtml(err.message)}</div>`;
            showToast(`扫描子作品失败：${err.message}`, "error");
          }
        } finally {
          scanSubitemsBtn.disabled = false;
          scanSubitemsBtn.textContent = origText;
        }
      });
    }

    // Cloud Save Backup & Restore
    const savesListEl = document.getElementById("modalSavesList");
    const refreshSavesBtn = document.getElementById("modalRefreshSavesBtn");
    const backupSavesBtn = document.getElementById("modalBackupSavesBtn");
    const isLocalItem = item.location === "local" || item.location === "both";
    const saveCount = Number(item.save_backup_count) || 0;

    if (savesListEl && (saveCount > 0 || isLocalItem)) {
      loadItemSaves(item, savesListEl, false, false);
    }
    if (refreshSavesBtn && savesListEl) {
      refreshSavesBtn.addEventListener("click", () => loadItemSaves(item, savesListEl, true, true));
    }
    if (backupSavesBtn && savesListEl) {
      backupSavesBtn.addEventListener("click", async () => {
        if (!state.agent.online) {
          showToast("本机助手未连接，无法备份存档", "warning");
          return;
        }
        backupSavesBtn.disabled = true;
        const origText = backupSavesBtn.textContent;
        backupSavesBtn.textContent = "⏳ 正在备份...";
        try {
          const res = await agentJson("/api/saves/backup", {
            method: "POST",
            body: JSON.stringify({
              item_id: item.id,
              romaji_key: item.romaji_key,
              local_rel_path: item.local_rel_path,
              server_url: window.location.origin,
            }),
          }, 30000);
          showToast((res && res.message) || "本机存档已成功备份至 NAS！", "success");
          state.modalSavesCache.delete(item.id);
          await loadItemSaves(item, savesListEl, false, true);
          try {
            const fresh = await apiJson(`/api/items/${item.id}`);
            if (fresh && fresh.id === item.id) {
              syncItemInState(fresh);
              renderItems();
              if (state.activeModalItem && state.activeModalItem.id === item.id) {
                renderDetailModal(fresh);
              }
            }
          } catch (_) {
            // Keep existing modal state on refresh failure
          }
        } catch (err) {
          showToast(`备份存档失败：${err.message}`, "error");
        } finally {
          backupSavesBtn.disabled = !state.agent.online;
          backupSavesBtn.textContent = origText;
        }
      });
    }

    // Install from NAS -> Local library
    const targetInput = document.getElementById("installTargetInput");
    const targetHint = document.getElementById("installTargetHint");
    const installBtn = document.getElementById("modalInstallBtn");
    if (targetInput && targetHint && installBtn) {
      const validateTarget = () => {
        const val = targetInput.value.trim();
        const valid = isValidAsciiFolder(val);
        targetInput.classList.toggle("invalid", !valid);
        targetHint.classList.toggle("valid", valid);
        targetHint.classList.toggle("invalid", !valid);
        targetHint.textContent = valid
          ? `✓ 将解压至 ${((state.agent.local_root || "").replace(/[\\/]+$/, "") ? `${(state.agent.local_root || "").replace(/[\\/]+$/, "")}\\${val}` : val)}（纯 ASCII 路径安全）`
          : "✕ 仅允许英文字母、数字、下划线(_)、连字符(-)和点(.)，禁止中文与空格！";
        installBtn.disabled = !valid || !state.agent.online;
        return valid;
      };
      validateTarget();
      targetInput.addEventListener("input", validateTarget);

      installBtn.addEventListener("click", async () => {
        if (!validateTarget()) return;
        const targetFolder = targetInput.value.trim();
        const pwdInput = document.getElementById("installPwdInput");
        const password = pwdInput ? pwdInput.value.trim() : "";

        installBtn.disabled = true;
        installBtn.textContent = "提交任务中...";
        try {
          const payload = {
            nas_rel_path: item.nas_rel_path,
            target_folder: targetFolder,
            password,
            server_url: window.location.origin,
          };
          if (item.inner_archive_name) {
            payload.inner_archive_name = item.inner_archive_name;
          }
          const res = await agentJson("/api/install", {
            method: "POST",
            body: JSON.stringify(payload),
          }, 15000);
          if (res && res.task_id) {
            state.knownRunningTaskIds.add(res.task_id);
          }
          const _lb = (state.agent.local_root || "").replace(/[\\/]+$/, "");
          showToast(`已开始拉取并解压至 ${_lb ? `${_lb}\\${targetFolder}` : targetFolder}`, "success");
          await pollAgentTasks();
          if (state.activeModalItem && state.activeModalItem.id === item.id) {
            renderDetailModal(state.activeModalItem);
          }
        } catch (err) {
          showToast(`提交拉取任务失败：${err.message}`, "error");
          installBtn.disabled = false;
          installBtn.textContent = "⬇ 拉取并解压";
        }
      });
    }

    // Auto Scrape single item
    const autoScrapeBtn = document.getElementById("modalAutoScrapeBtn");
    if (autoScrapeBtn) {
      autoScrapeBtn.addEventListener("click", async () => {
        autoScrapeBtn.disabled = true;
        autoScrapeBtn.textContent = "⏳ 正在刮削...";
        try {
          const res = await apiJson(`/api/items/${item.id}/scrape`, { method: "POST" });
          if (res && res.item) {
            state.coverBust.set(item.id, Date.now());
            syncItemInState(res.item);
            renderItems();
            loadStats();
            if (state.activeModalItem && state.activeModalItem.id === item.id) {
              renderDetailModal(res.item);
            }
          }
          if (res && res.matched) {
            showToast("自动刮削匹配成功！", "success");
          } else {
            showToast("自动刮削未命中，请点击「手动搜索词条」指定作品", "warning", 4500);
          }
        } catch (err) {
          showToast(`自动刮削失败：${err.message}`, "error");
          autoScrapeBtn.disabled = false;
          autoScrapeBtn.textContent = "⚡ 自动刮削此项";
        }
      });
    }

    // Toggle Manual Candidate Search Panel
    const toggleSearchBtn = document.getElementById("modalToggleSearchBtn");
    const candidatePanel = document.getElementById("modalCandidatePanel");
    const candInput = document.getElementById("candidateSearchInput");
    const candBtn = document.getElementById("candidateSearchBtn");
    const candResults = document.getElementById("candidateResults");
    const editPanel = document.getElementById("modalEditPanel");

    const runCandidateSearch = async () => {
      const q = (candInput.value || "").trim();
      if (!q) {
        showToast("请输入搜索关键词", "warning");
        return;
      }
      candBtn.disabled = true;
      candBtn.textContent = "搜索中...";
      candResults.innerHTML = `<div style="grid-column:1/-1;display:flex;align-items:center;gap:8px;color:var(--text-secondary);padding:12px 0;"><span class="spinner-xs"></span>正在查询 VNDB 与 Bangumi 候选词条...</div>`;
      try {
        const data = await apiJson(`/api/scrape/candidates?q=${encodeURIComponent(q)}`);
        const candidates = Array.isArray(data && data.candidates) ? data.candidates : [];
        if (candidates.length === 0) {
          candResults.innerHTML = `<div style="grid-column:1/-1;color:var(--text-muted);padding:12px 0;">未找到相关词条，建议尝试日文原名或简短关键词。</div>`;
        } else {
          renderCandidateCards(item.id, candidates, candResults);
        }
      } catch (err) {
        candResults.innerHTML = `<div style="grid-column:1/-1;color:#fca5a5;padding:10px 0;">查询失败：${escapeHtml(err.message)}</div>`;
      } finally {
        candBtn.disabled = false;
        candBtn.textContent = "搜索词条";
      }
    };

    if (toggleSearchBtn && candidatePanel) {
      toggleSearchBtn.addEventListener("click", () => {
        const willOpen = candidatePanel.classList.contains("hidden");
        candidatePanel.classList.toggle("hidden", !willOpen);
        if (willOpen) {
          if (editPanel) editPanel.classList.add("hidden");
          candInput.focus();
          candInput.select();
        }
      });
    }
    if (candBtn) candBtn.addEventListener("click", runCandidateSearch);
    if (candInput) {
      candInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          runCandidateSearch();
        }
      });
    }

    // Toggle Inline Edit Panel
    const toggleEditBtn = document.getElementById("modalToggleEditBtn");
    const editCancelBtn = document.getElementById("editCancelBtn");
    const editSaveBtn = document.getElementById("editSaveBtn");

    if (toggleEditBtn && editPanel) {
      toggleEditBtn.addEventListener("click", () => {
        const willOpen = editPanel.classList.contains("hidden");
        editPanel.classList.toggle("hidden", !willOpen);
        if (willOpen && candidatePanel) {
          candidatePanel.classList.add("hidden");
        }
      });
    }
    if (editCancelBtn && editPanel) {
      editCancelBtn.addEventListener("click", () => editPanel.classList.add("hidden"));
    }
    if (editSaveBtn) {
      editSaveBtn.addEventListener("click", async () => {
        editSaveBtn.disabled = true;
        editSaveBtn.textContent = "保存中...";
        try {
          await patchItem(item.id, {
            title_cn: document.getElementById("editTitleCn").value.trim(),
            title_jp: document.getElementById("editTitleJp").value.trim(),
            developer: document.getElementById("editDeveloper").value.trim(),
            password: document.getElementById("editPassword").value.trim(),
            notes: document.getElementById("editNotes").value.trim(),
          });
        } catch (err) {
          showToast(`保存失败：${err.message}`, "error");
          editSaveBtn.disabled = false;
          editSaveBtn.textContent = "保存修改";
        }
      });
    }
  }

  function renderCandidateCards(itemId, candidates, container) {
    container.innerHTML = "";
    candidates.forEach((cand, idx) => {
      const card = document.createElement("div");
      card.className = "candidate-card";
      const src = (cand.source || "vndb").toLowerCase();
      const rating = Number(cand.rating) || 0;
      const mainTitle = cand.title_cn || cand.title || cand.title_jp || "未命名词条";
      const subTitle = cand.title_jp && cand.title_jp !== mainTitle ? cand.title_jp : (cand.title || "");

      card.innerHTML = `
        <div class="cand-thumb">
          ${cand.cover_remote_url
            ? `<img class="cand-thumb-img" src="${escapeHtml(cand.cover_remote_url)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
            : `<span>无图</span>`
          }
        </div>
        <div class="cand-info">
          <div class="cand-top">
            <span class="source-badge ${src === "bangumi" ? "source-bangumi" : "source-vndb"}">${escapeHtml(src)}</span>
            ${rating > 0 ? `<span style="color:#fbbf24;font-size:11.5px;font-weight:600;">★ ${rating.toFixed(1)}</span>` : ""}
          </div>
          <div class="cand-title" title="${escapeHtml(mainTitle)}">${escapeHtml(mainTitle)}</div>
          ${subTitle ? `<div class="cand-sub" title="${escapeHtml(subTitle)}">${escapeHtml(subTitle)}</div>` : ""}
          <div class="cand-meta">
            ${cand.developer ? `<span>${escapeHtml(cand.developer)}</span>` : ""}
            ${cand.released ? `<span>${escapeHtml(cand.released)}</span>` : ""}
          </div>
          <div class="cand-actions">
            <button type="button" class="btn btn-xs btn-primary" data-apply-idx="${idx}">选用此词条</button>
          </div>
        </div>
      `;

      const applyBtn = card.querySelector("[data-apply-idx]");
      applyBtn.addEventListener("click", async () => {
        applyBtn.disabled = true;
        applyBtn.textContent = "应用中...";
        try {
          const res = await apiJson(`/api/items/${itemId}/apply_candidate`, {
            method: "POST",
            body: JSON.stringify({ candidate: cand }),
          });
          if (res && res.item) {
            state.coverBust.set(itemId, Date.now());
            syncItemInState(res.item);
            renderItems();
            loadStats();
            if (state.activeModalItem && state.activeModalItem.id === itemId) {
              renderDetailModal(res.item);
            }
          }
          showToast("已应用所选词条并下载封面！", "success");
        } catch (err) {
          showToast(`应用词条失败：${err.message}`, "error");
          applyBtn.disabled = false;
          applyBtn.textContent = "选用此词条";
        }
      });

      container.appendChild(card);
    });
  }

  function renderSubitemsList(item, subitems, container) {
    if (!Array.isArray(subitems) || subitems.length === 0) {
      container.innerHTML = `<div class="mini-empty">未在归档中发现可独立拆分的子作品目录。</div>`;
      return;
    }
    container.innerHTML = "";
    subitems.forEach((sub, idx) => {
      const name = String(sub.name || sub.sub_path || `SubItem_${idx + 1}`);
      const subPath = String(sub.sub_path || name);
      const sizeStr = Number(sub.size_gb) > 0 ? formatSize(sub.size_gb) : "";
      const suggested = suggestAsciiFolder({ romaji_key: name, id: `${item.id}_${idx + 1}` });

      const row = document.createElement("div");
      row.className = "subitem-row";
      row.innerHTML = `
        <div class="subitem-meta">
          <div class="subitem-name" title="${escapeHtml(name)}">${escapeHtml(name)}</div>
          <div class="subitem-sub">
            ${sizeStr ? `<span>${escapeHtml(sizeStr)}</span>` : ""}
            ${sub.is_inner_archive ? `<span class="badge badge-tgz">内层归档</span>` : ""}
            ${subPath !== name ? `<span title="${escapeHtml(subPath)}">${escapeHtml(subPath)}</span>` : ""}
          </div>
        </div>
        <input type="text" class="form-input mono subitem-target-input" value="${escapeHtml(suggested)}" placeholder="目标纯英文目录名" title="解压目标目录名（本机游戏库目录下，纯 ASCII）" />
        <button type="button" class="btn btn-xs btn-sky subitem-extract-btn" ${!state.agent.online ? "disabled" : ""}>
          ⬇ 仅解压此作
        </button>
      `;

      const targetInput = row.querySelector(".subitem-target-input");
      const extractBtn = row.querySelector(".subitem-extract-btn");

      const validateRow = () => {
        const val = targetInput.value.trim();
        const valid = isValidAsciiFolder(val);
        targetInput.classList.toggle("invalid", !valid);
        extractBtn.disabled = !valid || !state.agent.online;
        return valid;
      };
      validateRow();
      targetInput.addEventListener("input", validateRow);

      extractBtn.addEventListener("click", async () => {
        if (!validateRow()) return;
        const targetVal = targetInput.value.trim();
        extractBtn.disabled = true;
        const origText = extractBtn.textContent;
        extractBtn.textContent = "提交中...";
        try {
          const hasNasPath = Boolean((item.nas_rel_path || "").trim());
          const localRel = (item.local_rel_path || "").replace(/\/+$/, "");
          const cleanSub = subPath.replace(/^\/+/, "");
          const payload = {
            nas_rel_path: hasNasPath ? item.nas_rel_path : "",
            local_archive_rel_path: (!hasNasPath && localRel) ? `${localRel}/${cleanSub}` : "",
            sub_path: hasNasPath ? subPath : "",
            expected_size_gb: Number(sub.size_gb) || 0,
            target_folder: targetVal,
            password: item.password || "",
            server_url: window.location.origin,
          };
          const res = await agentJson("/api/install", {
            method: "POST",
            body: JSON.stringify(payload),
          }, 20000);
          if (res && res.task_id) {
            state.knownRunningTaskIds.add(res.task_id);
          }
          const _lbSub = (state.agent.local_root || "").replace(/[\\/]+$/, "");
          showToast(`已提交定向解压任务：${name} -> ${_lbSub ? `${_lbSub}\\${targetVal}` : targetVal}`, "success");
          await pollAgentTasks();
        } catch (err) {
          showToast(`提交定向解压失败：${err.message}`, "error");
        } finally {
          extractBtn.disabled = !isValidAsciiFolder(targetInput.value.trim()) || !state.agent.online;
          extractBtn.textContent = origText;
        }
      });

      container.appendChild(row);
    });
  }

  async function loadItemSaves(item, container, showFeedback = false, forceRefresh = false) {
    if (!container) return;
    const cached = state.modalSavesCache.get(item.id);
    if (!forceRefresh && cached && (Date.now() - cached.ts) < 15000) {
      renderItemSavesList(item, cached.saves, container);
      return;
    }
    container.innerHTML = `<div style="display:flex;align-items:center;gap:8px;color:var(--text-secondary);padding:8px 2px;"><span class="spinner-xs"></span>正在加载云端存档快照...</div>`;
    try {
      const data = await apiJson(`/api/items/${item.id}/saves`);
      if (!state.activeModalItem || state.activeModalItem.id !== item.id) return;
      const saves = Array.isArray(data && data.saves)
        ? data.saves
        : (Array.isArray(data && data.backups) ? data.backups : []);
      state.modalSavesCache.set(item.id, { ts: Date.now(), saves });
      renderItemSavesList(item, saves, container);
      if (showFeedback) {
        showToast(`已刷新存档快照（共 ${saves.length} 份）`, "info", 2000);
      }
    } catch (err) {
      if (!err || !err.authRequired) {
        container.innerHTML = `<div style="color:#fca5a5;font-size:12px;padding:6px 2px;">加载云端存档失败：${escapeHtml(err.message)}</div>`;
      }
    }
  }

  function renderItemSavesList(item, saves, container) {
    if (!Array.isArray(saves) || saves.length === 0) {
      container.innerHTML = `<div class="mini-empty">NAS 上尚无该作品的云端存档快照。</div>`;
      return;
    }
    const isLocal = item.location === "local" || item.location === "both";
    container.innerHTML = "";
    saves.forEach((bk) => {
      const created = bk.created_iso || formatTimestamp(bk.created_at) || "";
      const filename = bk.filename || bk.name || bk.nas_rel_path || "backup.zip";
      const sizeKb = bk.size_kb !== undefined
        ? `${Number(bk.size_kb).toFixed(1)} KB`
        : (bk.size_bytes ? `${(Number(bk.size_bytes) / 1024).toFixed(1)} KB` : "");

      const row = document.createElement("div");
      row.className = "save-row";
      row.innerHTML = `
        <div class="save-row-info">
          <span class="save-row-name" title="${escapeHtml(filename)}">${escapeHtml(filename)}</span>
          <span class="save-row-meta">
            ${created ? `<span>🕒 ${escapeHtml(created)}</span>` : ""}
            ${sizeKb ? `<span>📦 ${escapeHtml(sizeKb)}</span>` : ""}
          </span>
        </div>
        ${isLocal ? `
          <button type="button" class="btn btn-xs btn-amber save-restore-btn" ${!state.agent.online ? "disabled" : ""}>
            ⬇ 还原此存档
          </button>
        ` : ""}
      `;

      const restoreBtn = row.querySelector(".save-restore-btn");
      if (restoreBtn) {
        restoreBtn.addEventListener("click", async () => {
          const ok = window.confirm(
            `确定要将 NAS 存档快照「${filename}」还原到本机游戏目录吗？\n\n此操作将覆盖当前本机存档文件，建议还原前先点击“立即备份本机存档”。`
          );
          if (!ok) return;
          restoreBtn.disabled = true;
          const origText = restoreBtn.textContent;
          restoreBtn.textContent = "还原中...";
          try {
            const res = await agentJson("/api/saves/restore", {
              method: "POST",
              body: JSON.stringify({
                item_id: item.id,
                romaji_key: item.romaji_key,
                local_rel_path: item.local_rel_path,
                nas_rel_path: bk.nas_rel_path,
              }),
            }, 30000);
            showToast((res && res.message) || "云端存档已成功还原至本机！", "success");
          } catch (err) {
            showToast(`还原存档失败：${err.message}`, "error");
          } finally {
            restoreBtn.disabled = !state.agent.online;
            restoreBtn.textContent = origText;
          }
        });
      }

      container.appendChild(row);
    });
  }

  /* ========================================================================
     Feature 4: Duplicate & Storage Space Optimization Advisor Modal
     ======================================================================== */

  async function openDedupModal() {
    dom.dedupModalBackdrop.classList.remove("hidden");
    syncBodyModalOpen();
    state.dedup.loading = true;
    dom.dedupModalBody.innerHTML = `
      <div class="dedup-header">
        <h2 id="dedupModalTitle">🧹 空间查重与存储优化顾问</h2>
      </div>
      <div style="display:flex;align-items:center;justify-content:center;gap:10px;padding:48px 16px;color:var(--text-secondary);">
        <span class="spinner-xs"></span>正在分析 VNDB 词条聚类、双端占用与合集重叠情况...
      </div>
    `;

    try {
      const data = await apiJson("/api/duplicates");
      state.dedup.data = data || {};
      state.dedup.loading = false;
      const clusters = Array.isArray(data && data.vndb_clusters) ? data.vndb_clusters : [];
      const bothItems = Array.isArray(data && data.both_items) ? data.both_items : [];
      const overlaps = Array.isArray(data && data.pack_overlaps) ? data.pack_overlaps : [];
      if (clusters.length > 0) {
        state.dedup.activeTab = "clusters";
      } else if (bothItems.length > 0) {
        state.dedup.activeTab = "both";
      } else if (overlaps.length > 0) {
        state.dedup.activeTab = "overlaps";
      } else {
        state.dedup.activeTab = "clusters";
      }
      renderDedupModal();
    } catch (err) {
      state.dedup.loading = false;
      if (err && err.authRequired) return;
      dom.dedupModalBody.innerHTML = `
        <div class="dedup-header">
          <h2 id="dedupModalTitle">🧹 空间查重与存储优化顾问</h2>
        </div>
        <div class="dedup-empty" style="color:#fca5a5;">分析失败：${escapeHtml(err.message)}</div>
      `;
    }
  }

  function closeDedupModal() {
    dom.dedupModalBackdrop.classList.add("hidden");
    syncBodyModalOpen();
  }

  function getDedupItemTitle(it, isPosterMode) {
    if (!it) return "未知作品";
    return isPosterMode ? getPosterPrimaryTitle(it) : getRawIdentifier(it);
  }

  function renderDedupModal() {
    const data = state.dedup.data || {};
    const summary = data.summary || {};
    const vndbClusters = Array.isArray(data.vndb_clusters) ? data.vndb_clusters : [];
    const bothItems = Array.isArray(data.both_items) ? data.both_items : [];
    const packOverlaps = Array.isArray(data.pack_overlaps) ? data.pack_overlaps : [];
    const isPosterMode = state.viewMode === "grid";

    const bothCount = summary.both_count !== undefined ? summary.both_count : bothItems.length;
    const localReclaimGb = Number(summary.local_reclaimable_gb) || 0;
    const clustersCount = summary.duplicate_clusters_count !== undefined ? summary.duplicate_clusters_count : vndbClusters.length;
    const nasReclaimGb = Number(summary.nas_duplicate_reclaimable_gb) || 0;
    const overlapsCount = summary.pack_overlaps_count !== undefined ? summary.pack_overlaps_count : packOverlaps.length;
    const activeTab = state.dedup.activeTab || "clusters";

    let tabContentHtml = "";
    if (activeTab === "clusters") {
      if (vndbClusters.length === 0) {
        tabContentHtml = `<div class="dedup-empty">未发现跨合集或多版本重复词条，曲库非常整洁！</div>`;
      } else {
        tabContentHtml = vndbClusters.map((cluster) => {
          const copies = Array.isArray(cluster.copies)
            ? cluster.copies
            : (Array.isArray(cluster.items) ? cluster.items : []);
          const firstCopy = copies[0] || null;
          const clusterHeading = firstCopy
            ? getDedupItemTitle(firstCopy, isPosterMode)
            : (isPosterMode ? (cluster.title_cn || cluster.title || cluster.vndb_id || "重复词条组") : (cluster.vndb_id || "重复词条组"));
          const reclaimGb = Number(cluster.reclaimable_gb ?? cluster.redundant_gb ?? 0);
          const reclaimText = reclaimGb > 0 ? `冗余约 ${formatSize(reclaimGb) || `${reclaimGb.toFixed(2)} GB`}` : "";

          return `
            <div class="dedup-cluster-card">
              <div class="dedup-cluster-head">
                <div class="dedup-cluster-title">
                  ${cluster.vndb_id ? `<span class="ext-chip">VNDB · ${escapeHtml(cluster.vndb_id)}</span>` : ""}
                  <span>${escapeHtml(clusterHeading)}</span>
                  <span class="badge badge-type">${copies.length} 份副本</span>
                </div>
                ${reclaimText ? `<span class="badge badge-pwd">${escapeHtml(reclaimText)}</span>` : ""}
              </div>
              <div class="dedup-copy-list">
                ${copies.map((copy) => {
                  const locInfo = LOCATION_META[copy.location] || LOCATION_META.nas;
                  const copyTitle = getDedupItemTitle(copy, isPosterMode);
                  const copyPath = copy.local_rel_path || copy.nas_rel_path || "";
                  const copySize = formatSize(copy.size_gb || copy.local_size_gb || copy.nas_size_gb) || "--";
                  const pack = (copy.parent_pack || "").replace(/_/g, " ");
                  return `
                    <div class="dedup-copy-row">
                      <div class="dedup-copy-main">
                        <div class="dedup-copy-top">
                          <span class="badge ${locInfo.cls}">${locInfo.text}</span>
                          <span class="dedup-copy-name">${escapeHtml(copyTitle)}</span>
                          ${pack ? `<span class="badge badge-tgz">${escapeHtml(pack)}</span>` : ""}
                        </div>
                        ${copyPath ? `<div class="dedup-copy-path">${escapeHtml(copyPath)}</div>` : ""}
                        ${copy.notes ? `<div class="dedup-copy-note">备注：${escapeHtml(copy.notes)}</div>` : ""}
                      </div>
                      <div class="dedup-copy-right">
                        <span class="dedup-size-tag">${escapeHtml(copySize)}</span>
                        ${copy.id !== undefined ? `<button type="button" class="btn btn-xs btn-glass" data-dedup-open-id="${copy.id}">查看详情</button>` : ""}
                      </div>
                    </div>
                  `;
                }).join("")}
              </div>
            </div>
          `;
        }).join("");
      }
    } else if (activeTab === "both") {
      if (bothItems.length === 0) {
        tabContentHtml = `<div class="dedup-empty">当前没有同时存在于本机与 NAS 的双端重复项。</div>`;
      } else {
        tabContentHtml = `<div class="dedup-copy-list">${bothItems.map((it) => {
          const title = getDedupItemTitle(it, isPosterMode);
          const localSize = formatSize(it.local_size_gb) || "--";
          const nasSize = formatSize(it.nas_size_gb) || "--";
          return `
            <div class="dedup-copy-row">
              <div class="dedup-copy-main">
                <div class="dedup-copy-top">
                  <span class="badge badge-both">双端</span>
                  <span class="dedup-copy-name">${escapeHtml(title)}</span>
                </div>
                ${it.local_rel_path ? `<div class="dedup-copy-path">💻 ${escapeHtml((state.agent.local_root || "").replace(/[\\/]+$/, "") ? `${(state.agent.local_root || "").replace(/[\\/]+$/, "")}\\${it.local_rel_path}` : it.local_rel_path)}</div>` : ""}
                ${it.nas_rel_path ? `<div class="dedup-copy-path">🗄️ ${escapeHtml(it.nas_rel_path)}</div>` : ""}
              </div>
              <div class="dedup-copy-right">
                <span class="badge badge-local">本机 ${escapeHtml(localSize)}</span>
                <span class="badge badge-nas">NAS ${escapeHtml(nasSize)}</span>
                ${it.id !== undefined ? `<button type="button" class="btn btn-xs btn-primary" data-dedup-open-id="${it.id}">查看 / 管理</button>` : ""}
              </div>
            </div>
          `;
        }).join("")}</div>`;
      }
    } else {
      if (packOverlaps.length === 0) {
        tabContentHtml = `<div class="dedup-empty">未检测到存在包含重叠关系的大合集。</div>`;
      } else {
        tabContentHtml = packOverlaps.map((ov) => {
          const itemsArr = Array.isArray(ov.items)
            ? ov.items
            : (Array.isArray(ov.copies) ? ov.copies : []);
          const ovTitle = ov.title || ov.label || ov.name || (ov.pack_a && ov.pack_b ? `${ov.pack_a} ⇄ ${ov.pack_b}` : "合集重叠提示");
          const sizeStr = formatSize(ov.reclaimable_gb || ov.size_gb || ov.total_size_gb);
          const noteText = ov.notes || ov.reason || ov.description || ov.message || "";
          return `
            <div class="dedup-cluster-card">
              <div class="dedup-cluster-head">
                <div class="dedup-cluster-title">
                  <span class="badge badge-tgz">合集重叠</span>
                  <span>${escapeHtml(ovTitle)}</span>
                </div>
                ${sizeStr ? `<span class="badge badge-pwd">${escapeHtml(sizeStr)}</span>` : ""}
              </div>
              ${noteText ? `<div class="dedup-copy-note" style="color:var(--text-secondary);">${escapeHtml(noteText)}</div>` : ""}
              ${itemsArr.length > 0 ? `
                <div class="dedup-copy-list">
                  ${itemsArr.map((it) => {
                    const locInfo = LOCATION_META[it.location] || LOCATION_META.nas;
                    const t = getDedupItemTitle(it, isPosterMode);
                    const p = it.local_rel_path || it.nas_rel_path || "";
                    const sz = formatSize(it.size_gb || it.nas_size_gb || it.local_size_gb) || "--";
                    return `
                      <div class="dedup-copy-row">
                        <div class="dedup-copy-main">
                          <div class="dedup-copy-top">
                            <span class="badge ${locInfo.cls}">${locInfo.text}</span>
                            <span class="dedup-copy-name">${escapeHtml(t)}</span>
                          </div>
                          ${p ? `<div class="dedup-copy-path">${escapeHtml(p)}</div>` : ""}
                        </div>
                        <div class="dedup-copy-right">
                          <span class="dedup-size-tag">${escapeHtml(sz)}</span>
                          ${it.id !== undefined ? `<button type="button" class="btn btn-xs btn-glass" data-dedup-open-id="${it.id}">查看详情</button>` : ""}
                        </div>
                      </div>
                    `;
                  }).join("")}
                </div>
              ` : ""}
            </div>
          `;
        }).join("");
      }
    }

    dom.dedupModalBody.innerHTML = `
      <div class="dedup-header">
        <h2 id="dedupModalTitle">🧹 空间查重与存储优化顾问</h2>
        <button type="button" class="btn btn-xs btn-glass" id="dedupRefreshBtn">🔄 重新分析</button>
      </div>

      <div class="dedup-banner">
        只读空间顾问：以下分析基于 VNDB 词条与双端路径自动聚类，绝不会自动删除任何文件，仅供您对比版本与释放空间参考。
      </div>

      <div class="dedup-kpi-grid">
        <div class="dedup-kpi-card kpi-emerald">
          <span class="dedup-kpi-label">本机双端重复占用</span>
          <span class="dedup-kpi-value">${bothCount} 项</span>
          <span class="dedup-kpi-sub">可随时释放本机 ${localReclaimGb.toFixed(2)} GB</span>
        </div>
        <div class="dedup-kpi-card kpi-amber">
          <span class="dedup-kpi-label">跨合集/多版本重复词条</span>
          <span class="dedup-kpi-value">${clustersCount} 组</span>
          <span class="dedup-kpi-sub">冗余约 ${nasReclaimGb.toFixed(2)} GB</span>
        </div>
        <div class="dedup-kpi-card kpi-violet">
          <span class="dedup-kpi-label">大合集包含重叠</span>
          <span class="dedup-kpi-value">${overlapsCount} 组</span>
          <span class="dedup-kpi-sub">建议对照版本后手动整理</span>
        </div>
      </div>

      <div class="dedup-tabs" id="dedupTabs" role="tablist">
        <button type="button" class="dedup-tab-btn ${activeTab === "clusters" ? "active" : ""}" data-dedup-tab="clusters">
          <span>跨包/多版本重复</span>
          <span class="dedup-tab-count">${vndbClusters.length}</span>
        </button>
        <button type="button" class="dedup-tab-btn ${activeTab === "both" ? "active" : ""}" data-dedup-tab="both">
          <span>双端皆有</span>
          <span class="dedup-tab-count">${bothItems.length}</span>
        </button>
        <button type="button" class="dedup-tab-btn ${activeTab === "overlaps" ? "active" : ""}" data-dedup-tab="overlaps">
          <span>合集重叠提示</span>
          <span class="dedup-tab-count">${packOverlaps.length}</span>
        </button>
      </div>

      <div class="dedup-list" id="dedupTabContent">
        ${tabContentHtml}
      </div>
    `;

    const refreshBtn = document.getElementById("dedupRefreshBtn");
    if (refreshBtn) refreshBtn.addEventListener("click", openDedupModal);

    const tabsEl = document.getElementById("dedupTabs");
    if (tabsEl) {
      tabsEl.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-dedup-tab]");
        if (!btn) return;
        state.dedup.activeTab = btn.dataset.dedupTab;
        renderDedupModal();
      });
    }

    const contentEl = document.getElementById("dedupTabContent");
    if (contentEl) {
      contentEl.addEventListener("click", (e) => {
        const openBtn = e.target.closest("[data-dedup-open-id]");
        if (!openBtn) return;
        const targetId = Number(openBtn.dataset.dedupOpenId);
        if (Number.isFinite(targetId)) {
          closeDedupModal();
          openDetailModal(targetId);
        }
      });
    }
  }

  /* ========================================================================
     Feature 5b: Optional Access PIN Lock UI
     ======================================================================== */

  function renderLockBtn() {
    if (!dom.lockBtn) return;
    const openIcon = dom.lockBtn.querySelector(".icon-lock-open");
    const closedIcon = dom.lockBtn.querySelector(".icon-lock-closed");
    const enabled = Boolean(state.auth.pin_enabled);
    const authed = Boolean(state.auth.authenticated);

    if (openIcon) openIcon.classList.toggle("hidden", enabled);
    if (closedIcon) closedIcon.classList.toggle("hidden", !enabled);

    if (!enabled) {
      dom.lockBtn.classList.remove("lock-active");
      if (dom.lockBtnText) dom.lockBtnText.textContent = "访问锁";
      dom.lockBtn.title = "设置局域网访问口令锁";
    } else if (authed) {
      dom.lockBtn.classList.add("lock-active");
      if (dom.lockBtnText) dom.lockBtnText.textContent = "已解锁";
      dom.lockBtn.title = "访问口令锁已开启（点击立即锁定或修改口令）";
    } else {
      dom.lockBtn.classList.add("lock-active");
      if (dom.lockBtnText) dom.lockBtnText.textContent = "已锁定";
      dom.lockBtn.title = "当前已锁定，请输入口令解锁";
    }
  }

  function showLockOverlay() {
    document.body.classList.add("app-locked");
    if (dom.posterGrid) {
      dom.posterGrid.classList.add("hidden");
      dom.posterGrid.innerHTML = "";
    }
    if (dom.tableWrap) dom.tableWrap.classList.add("hidden");
    if (dom.tableBody) dom.tableBody.innerHTML = "";
    if (dom.emptyState) dom.emptyState.classList.add("hidden");
    if (dom.agentPopover) dom.agentPopover.classList.add("hidden");
    if (dom.detailModalBackdrop && !dom.detailModalBackdrop.classList.contains("hidden")) {
      closeDetailModal();
    }
    if (dom.dedupModalBackdrop && !dom.dedupModalBackdrop.classList.contains("hidden")) {
      closeDedupModal();
    }
    if (dom.lockModalBackdrop && !dom.lockModalBackdrop.classList.contains("hidden")) {
      closeLockModal();
    }
    if (dom.lockErrorMsg) {
      dom.lockErrorMsg.textContent = "";
      dom.lockErrorMsg.classList.add("hidden");
    }
    if (dom.lockPinInput) dom.lockPinInput.value = "";
    if (dom.lockScreenOverlay) {
      dom.lockScreenOverlay.classList.remove("hidden");
      setTimeout(() => {
        if (dom.lockPinInput) dom.lockPinInput.focus();
      }, 60);
    }
  }

  function hideLockOverlay() {
    document.body.classList.remove("app-locked");
    if (dom.lockScreenOverlay) dom.lockScreenOverlay.classList.add("hidden");
    if (dom.lockErrorMsg) {
      dom.lockErrorMsg.textContent = "";
      dom.lockErrorMsg.classList.add("hidden");
    }
  }

  async function handleUnlockSubmit(e) {
    e.preventDefault();
    const pin = dom.lockPinInput ? dom.lockPinInput.value : "";
    if (!pin) {
      if (dom.lockErrorMsg) {
        dom.lockErrorMsg.textContent = "请输入访问口令";
        dom.lockErrorMsg.classList.remove("hidden");
      }
      return;
    }

    if (dom.lockUnlockBtn) {
      dom.lockUnlockBtn.disabled = true;
      dom.lockUnlockBtn.textContent = "正在验证...";
    }
    if (dom.lockErrorMsg) dom.lockErrorMsg.classList.add("hidden");

    try {
      const resp = await fetch("/api/auth/unlock", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin }),
      });
      let data = null;
      try {
        data = await resp.json();
      } catch (_) {
        data = null;
      }
      if (!resp.ok || (data && data.ok === false)) {
        const msg = (data && (data.error || data.message)) || "访问口令错误，请重试";
        throw new Error(msg);
      }
      if (data && data.token) {
        setAuthToken(data.token);
      }
      state.auth.pin_enabled = true;
      state.auth.authenticated = true;
      renderLockBtn();
      hideLockOverlay();
      showToast("验证成功，欢迎回到 GalVault", "success", 2400);
      await runInitialDataLoad();
    } catch (err) {
      if (dom.lockErrorMsg) {
        dom.lockErrorMsg.textContent = err.message || "解锁失败";
        dom.lockErrorMsg.classList.remove("hidden");
      }
      if (dom.lockPinInput) {
        dom.lockPinInput.focus();
        dom.lockPinInput.select();
      }
    } finally {
      if (dom.lockUnlockBtn) {
        dom.lockUnlockBtn.disabled = false;
        dom.lockUnlockBtn.textContent = "解锁进入";
      }
    }
  }

  function openLockModal() {
    dom.lockModalBackdrop.classList.remove("hidden");
    syncBodyModalOpen();
    renderLockModal();
  }

  function closeLockModal() {
    dom.lockModalBackdrop.classList.add("hidden");
    syncBodyModalOpen();
  }

  function renderLockModal() {
    const enabled = Boolean(state.auth.pin_enabled);

    if (!enabled) {
      dom.lockModalBody.innerHTML = `
        <h2 class="lock-modal-heading" id="lockModalTitle">🔒 访问口令锁设置</h2>
        <div class="saves-note">开启后，局域网设备打开 GalVault 前必须输入访问口令，防止他人误入或窥屏。</div>
        <div class="lock-modal-section">
          <div class="form-field">
            <label for="lockSetNewPin">设置访问口令（4~32 位字符）</label>
            <input type="password" id="lockSetNewPin" class="form-input" minlength="4" maxlength="32" placeholder="输入 4~32 位新口令" autocomplete="new-password" />
          </div>
          <div class="form-field">
            <label for="lockSetConfirmPin">确认访问口令</label>
            <input type="password" id="lockSetConfirmPin" class="form-input" minlength="4" maxlength="32" placeholder="再次输入确认" autocomplete="new-password" />
          </div>
          <div id="lockModalFeedback" class="hidden"></div>
          <button type="button" class="btn btn-primary full-width" id="lockEnableBtn">🔒 启用访问口令锁</button>
        </div>
      `;

      const enableBtn = document.getElementById("lockEnableBtn");
      const newPinEl = document.getElementById("lockSetNewPin");
      const confirmEl = document.getElementById("lockSetConfirmPin");
      const fbEl = document.getElementById("lockModalFeedback");

      const showFb = (msg, isErr = true) => {
        if (!fbEl) return;
        fbEl.className = isErr ? "lock-error" : "lock-success";
        fbEl.textContent = msg;
      };

      const submitEnable = async () => {
        const np = (newPinEl.value || "").trim();
        const cp = (confirmEl.value || "").trim();
        if (np.length < 4 || np.length > 32) {
          showFb("口令长度必须为 4~32 位字符");
          return;
        }
        if (np !== cp) {
          showFb("两次输入的口令不一致");
          return;
        }
        enableBtn.disabled = true;
        enableBtn.textContent = "保存中...";
        try {
          const res = await apiJson("/api/auth/set_pin", {
            method: "POST",
            body: JSON.stringify({ current_pin: "", new_pin: np }),
          });
          if (res && res.token) setAuthToken(res.token);
          state.auth.pin_enabled = true;
          state.auth.authenticated = true;
          renderLockBtn();
          closeLockModal();
          showToast("访问口令锁已启用！", "success");
        } catch (err) {
          showFb(err.message || "设置失败");
          enableBtn.disabled = false;
          enableBtn.textContent = "🔒 启用访问口令锁";
        }
      };

      if (enableBtn) enableBtn.addEventListener("click", submitEnable);
      if (confirmEl) {
        confirmEl.addEventListener("keydown", (e) => {
          if (e.key === "Enter") submitEnable();
        });
      }
      return;
    }

    dom.lockModalBody.innerHTML = `
      <h2 class="lock-modal-heading" id="lockModalTitle">🔒 访问口令锁管理</h2>
      <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
        <span class="badge badge-local">● 口令保护已开启</span>
        <button type="button" class="btn btn-sm btn-primary" id="lockNowBtn">🔒 立即锁定当前浏览器</button>
      </div>

      <div class="lock-modal-section">
        <div class="lock-modal-subtitle">🔑 修改访问口令</div>
        <div class="form-field">
          <label for="lockChangeCurPin">当前口令</label>
          <input type="password" id="lockChangeCurPin" class="form-input" placeholder="输入当前访问口令" autocomplete="current-password" />
        </div>
        <div class="form-field">
          <label for="lockChangeNewPin">新口令（4~32 位字符）</label>
          <input type="password" id="lockChangeNewPin" class="form-input" minlength="4" maxlength="32" placeholder="输入新口令" autocomplete="new-password" />
        </div>
        <div id="lockChangeFeedback" class="hidden"></div>
        <button type="button" class="btn btn-sm btn-glass full-width" id="lockChangeBtn">确认修改口令</button>
      </div>

      <div class="lock-modal-section">
        <div class="lock-modal-subtitle">🔓 关闭访问口令锁</div>
        <div class="form-field">
          <label for="lockDisableCurPin">验证当前口令后关闭</label>
          <input type="password" id="lockDisableCurPin" class="form-input" placeholder="输入当前口令以关闭保护" autocomplete="current-password" />
        </div>
        <div id="lockDisableFeedback" class="hidden"></div>
        <button type="button" class="btn btn-sm btn-danger full-width" id="lockDisableBtn">🔓 关闭访问口令锁</button>
      </div>
    `;

    const lockNowBtn = document.getElementById("lockNowBtn");
    if (lockNowBtn) {
      lockNowBtn.addEventListener("click", async () => {
        lockNowBtn.disabled = true;
        try {
          await apiJson("/api/auth/logout", { method: "POST" });
        } catch (_) {
          // Proceed with local lock even if server already expired session
        }
        setAuthToken("");
        state.auth.authenticated = false;
        state.items = [];
        renderLockBtn();
        closeLockModal();
        showLockOverlay();
      });
    }

    const changeBtn = document.getElementById("lockChangeBtn");
    if (changeBtn) {
      changeBtn.addEventListener("click", async () => {
        const cur = (document.getElementById("lockChangeCurPin").value || "").trim();
        const next = (document.getElementById("lockChangeNewPin").value || "").trim();
        const fb = document.getElementById("lockChangeFeedback");
        if (!cur) {
          fb.className = "lock-error";
          fb.textContent = "请输入当前口令";
          return;
        }
        if (next.length < 4 || next.length > 32) {
          fb.className = "lock-error";
          fb.textContent = "新口令长度必须为 4~32 位字符";
          return;
        }
        changeBtn.disabled = true;
        changeBtn.textContent = "修改中...";
        try {
          const res = await apiJson("/api/auth/set_pin", {
            method: "POST",
            body: JSON.stringify({ current_pin: cur, new_pin: next }),
          });
          if (res && res.token) setAuthToken(res.token);
          state.auth.pin_enabled = true;
          state.auth.authenticated = true;
          renderLockBtn();
          closeLockModal();
          showToast("访问口令已更新！", "success");
        } catch (err) {
          fb.className = "lock-error";
          fb.textContent = err.message || "修改失败";
          changeBtn.disabled = false;
          changeBtn.textContent = "确认修改口令";
        }
      });
    }

    const disableBtn = document.getElementById("lockDisableBtn");
    if (disableBtn) {
      disableBtn.addEventListener("click", async () => {
        const cur = (document.getElementById("lockDisableCurPin").value || "").trim();
        const fb = document.getElementById("lockDisableFeedback");
        if (!cur) {
          fb.className = "lock-error";
          fb.textContent = "请输入当前口令";
          return;
        }
        disableBtn.disabled = true;
        disableBtn.textContent = "正在关闭...";
        try {
          await apiJson("/api/auth/set_pin", {
            method: "POST",
            body: JSON.stringify({ current_pin: cur, new_pin: "" }),
          });
          setAuthToken("");
          state.auth.pin_enabled = false;
          state.auth.authenticated = true;
          renderLockBtn();
          closeLockModal();
          showToast("已关闭访问口令锁", "info");
        } catch (err) {
          fb.className = "lock-error";
          fb.textContent = err.message || "关闭失败";
          disableBtn.disabled = false;
          disableBtn.textContent = "🔓 关闭访问口令锁";
        }
      });
    }
  }

  /* ========================================================================
     Scan NAS & Batch Scrape Polling
     ======================================================================== */

  async function triggerScanNas() {
    dom.scanNasBtn.disabled = true;
    const icon = dom.scanNasBtn.querySelector("svg");
    if (icon) icon.classList.add("spinning");
    try {
      const res = await apiJson("/api/scan", { method: "POST" });
      if (res && res.stats) {
        state.stats = res.stats;
        renderStats(res.stats);
      } else {
        await loadStats();
      }
      await loadItems();
      showToast(`NAS 归档扫描完成，共发现 ${res && res.scanned !== undefined ? res.scanned : state.items.length} 条记录`, "success");
    } catch (err) {
      showToast(`扫描 NAS 失败：${err.message}`, "error");
    } finally {
      dom.scanNasBtn.disabled = false;
      if (icon) icon.classList.remove("spinning");
    }
  }

  async function pollScrapeStatus(initialCheck = false) {
    try {
      const st = await apiJson("/api/scrape/status");
      const wasRunning = state.scrape.running;
      state.scrape = {
        running: Boolean(st.running),
        done: Number(st.done) || 0,
        total: Number(st.total) || 0,
        current_title: st.current_title || "",
        succeeded: Number(st.succeeded) || 0,
        failed: Number(st.failed) || 0,
      };
      renderScrapeBar();

      if (state.scrape.running) {
        dom.batchScrapeBar.classList.remove("hidden");
        if (!state.scrapePollTimer) {
          state.scrapePollTimer = setInterval(() => pollScrapeStatus(false), 1500);
        }
      } else {
        if (state.scrapePollTimer) {
          clearInterval(state.scrapePollTimer);
          state.scrapePollTimer = null;
        }
        if (wasRunning && !initialCheck) {
          // Bust covers & refresh view when batch completes
          const now = Date.now();
          state.items.forEach((it) => state.coverBust.set(it.id, now));
          showToast(
            `批量刮削已结束：成功 ${state.scrape.succeeded} 项，未命中 ${state.scrape.failed} 项`,
            "success",
            5000
          );
          await loadStats();
          await loadItems();
        }
      }
    } catch (err) {
      if (!initialCheck) console.error("pollScrapeStatus failed:", err);
    }
  }

  function renderScrapeBar() {
    const s = state.scrape;
    if (s.running) {
      dom.batchScrapeConfig.classList.add("hidden");
      dom.batchScrapeProgress.classList.remove("hidden");
      const pct = s.total > 0 ? Math.min(100, Math.round((s.done / s.total) * 100)) : 5;
      dom.batchProgressFill.style.width = `${pct}%`;
      dom.batchStatusText.textContent = s.current_title
        ? `正在刮削：${s.current_title} (${s.done}/${s.total})`
        : `正在刮削 (${s.done}/${s.total})`;
      dom.batchCounters.textContent = `成功 ${s.succeeded} · 未命中 ${s.failed}`;
    } else {
      dom.batchScrapeProgress.classList.add("hidden");
      dom.batchScrapeConfig.classList.remove("hidden");
    }
  }

  async function startBatchScrape() {
    dom.batchStartBtn.disabled = true;
    try {
      await apiJson("/api/scrape/batch", {
        method: "POST",
        body: JSON.stringify({
          only_unscraped: Boolean(dom.batchOnlyUnscraped.checked),
          include_tgz: Boolean(dom.batchIncludeTgz.checked),
        }),
      });
      showToast("已启动后台批量刮削任务", "info");
      await pollScrapeStatus(false);
    } catch (err) {
      showToast(`启动批量刮削失败：${err.message}`, "error");
    } finally {
      dom.batchStartBtn.disabled = false;
    }
  }

  async function stopBatchScrape() {
    dom.batchStopBtn.disabled = true;
    try {
      await apiJson("/api/scrape/stop", { method: "POST" });
      showToast("已发送停止刮削指令", "warning");
    } catch (err) {
      showToast(`停止刮削失败：${err.message}`, "error");
    } finally {
      dom.batchStopBtn.disabled = false;
    }
  }

  /* ========================================================================
     Windows Local Helper Agent Integration
     ======================================================================== */

  async function pingAgent(manual = false) {
    try {
      const data = await agentJson("/api/ping", {}, 3000);
      const ok = Boolean(data && data.ok);
      state.agent.online = ok;
      state.agent.version = data.version || "";
      state.agent.local_root = data.local_root || "";
      state.agent.nas_smb_root = data.nas_smb_root || "";
      state.agent.free_gb = data.free_gb !== undefined ? Number(data.free_gb) : null;
      renderAgentStatus();
      if (ok) {
        pollAgentTasks();
      }
      return ok;
    } catch (_) {
      state.agent.online = false;
      renderAgentStatus();
      if (manual) {
        showToast(`无法连接本机助手 (${state.agentUrl})，请确认 Windows 端 Agent 已运行`, "warning");
      }
      return false;
    }
  }

  function renderAgentStatus() {
    const a = state.agent;
    dom.agentPillBtn.classList.toggle("online", a.online);
    dom.agentPillBtn.classList.toggle("offline", !a.online);
    dom.agentPopoverDot.classList.toggle("online", a.online);
    dom.agentSyncBtn.disabled = !a.online;

    if (a.online) {
      const freeText = Number.isFinite(a.free_gb) ? `剩余 ${Math.round(a.free_gb)}GB` : "在线";
      dom.agentPillText.textContent = `本机助手在线 (${freeText})`;
      dom.agentPopoverState.textContent = "本机助手在线";
      dom.agentPopoverVer.textContent = a.version ? `v${a.version}` : "";
      dom.agentLocalRoot.textContent = a.local_root || "未配置";
      dom.agentNasRoot.textContent = a.nas_smb_root || "未配置";
      dom.agentFreeGb.textContent = Number.isFinite(a.free_gb) ? `${a.free_gb.toFixed(1)} GB` : "--";
    } else {
      dom.agentPillText.textContent = "本机助手未连接";
      dom.agentPopoverState.textContent = "本机助手未连接";
      dom.agentPopoverVer.textContent = "";
      dom.agentLocalRoot.textContent = "未连接";
      dom.agentNasRoot.textContent = "--";
      dom.agentFreeGb.textContent = "--";
    }
  }

  async function syncLocalToServer({ silent = false } = {}) {
    if (!state.agent.online) {
      if (!silent) showToast("本机助手未连接", "warning");
      return;
    }
    dom.agentSyncBtn.disabled = true;
    const labelSpan = dom.agentSyncBtn.querySelector("span");
    const origLabel = labelSpan ? labelSpan.textContent : "";
    if (labelSpan) labelSpan.textContent = "正在扫描并同步...";

    try {
      const res = await agentJson("/api/sync", {
        method: "POST",
        body: JSON.stringify({ server_url: window.location.origin }),
      }, 30000);
      await loadStats();
      await loadItems();
      if (!silent) {
        showToast(`已同步本机 D:\\gal 清单（共 ${res && res.count !== undefined ? res.count : "?"} 项）`, "success");
      }
    } catch (err) {
      if (!silent) showToast(`同步本机清单失败：${err.message}`, "error");
    } finally {
      dom.agentSyncBtn.disabled = !state.agent.online;
      if (labelSpan) labelSpan.textContent = origLabel;
    }
  }

  async function pollAgentTasks() {
    if (!state.agent.online) return;
    try {
      const data = await agentJson("/api/tasks", {}, 4000);
      const tasks = Array.isArray(data && data.tasks) ? data.tasks : [];
      state.agent.tasks = tasks;

      let hasRunning = false;
      let newlyFinishedInstall = false;
      let newlyFinishedArchive = false;

      for (const t of tasks) {
        const isActive = t.status === "running" || t.status === "queued";
        const isArchive = t.task_type === "archive";
        const label = t.target_folder || t.local_rel_path || t.archive_name || "任务";
        if (isActive) {
          hasRunning = true;
          state.knownRunningTaskIds.add(t.task_id);
          state.dismissedTaskIds.delete(t.task_id);
        } else if (state.knownRunningTaskIds.has(t.task_id)) {
          state.knownRunningTaskIds.delete(t.task_id);
          if (t.status === "done") {
            if (isArchive) {
              newlyFinishedArchive = true;
              showToast(`《${label}》已成功压缩归档至 NAS！`, "success", 5000);
            } else {
              newlyFinishedInstall = true;
              showToast(`《${label}》拉取并解压完成，正在同步清单...`, "success", 4500);
            }
          } else if (t.status === "error") {
            showToast(`《${label}》${isArchive ? "归档失败" : "解压失败"}：${t.message || "未知错误"}`, "error", 6000);
          }
        }
      }

      renderAgentTasksUi(tasks, hasRunning);

      if (hasRunning && !state.taskPollTimer) {
        state.taskPollTimer = setInterval(pollAgentTasks, 1500);
      } else if (!hasRunning && state.taskPollTimer) {
        clearInterval(state.taskPollTimer);
        state.taskPollTimer = null;
      }

      if (newlyFinishedInstall || newlyFinishedArchive) {
        if (newlyFinishedInstall) {
          await syncLocalToServer({ silent: true });
        } else {
          await Promise.all([loadStats(), loadItems()]);
        }
        if (state.activeModalItem) {
          openDetailModal(state.activeModalItem.id);
        }
      } else if (state.activeModalItem && hasRunning) {
        // Refresh inline modal progress if this item is being installed or archived
        const active = findActiveTaskForItem(state.activeModalItem);
        if (active) {
          renderDetailModal(state.activeModalItem);
        }
      }
    } catch (_) {
      // Silently ignore transient agent poll failures
    }
  }

  function renderAgentTasksUi(tasks, hasRunning) {
    // 1. Popover mini list
    if (tasks.length === 0) {
      dom.agentPopoverTasks.innerHTML = `<div class="mini-empty">暂无进行中的本机任务</div>`;
    } else {
      dom.agentPopoverTasks.innerHTML = tasks.slice(0, 6).map((t) => {
        const pct = Math.min(100, Math.max(0, Math.round(Number(t.progress) || 0)));
        const statusColor = t.status === "done" ? "#6ee7b7" : t.status === "error" ? "#fca5a5" : "#38bdf8";
        const statusText = t.status === "done" ? "已完成" : t.status === "error" ? "失败" : `${pct}%`;
        const isArchive = t.task_type === "archive";
        const taskLabel = t.target_folder || t.local_rel_path || t.archive_name || "任务";
        return `
          <div class="mini-task-item">
            <div class="mini-task-top">
              <span class="mini-task-name" title="${escapeHtml(taskLabel)}">
                <span class="task-type-pill ${isArchive ? "task-type-archive" : "task-type-install"}">${isArchive ? "归档" : "拉取"}</span>${escapeHtml(taskLabel)}
              </span>
              <span style="color:${statusColor};font-weight:600;">${statusText}</span>
            </div>
            <div class="progress-track" style="height:5px;">
              <div class="progress-fill ${t.status === "error" ? "error" : ""}" style="width:${t.status === "done" ? 100 : Math.max(4, pct)}%"></div>
            </div>
          </div>
        `;
      }).join("");
    }

    // 2. Floating Dock (show active or undismissed recent tasks)
    const visibleDockTasks = tasks.filter(
      (t) => t.status === "running" || t.status === "queued" || !state.dismissedTaskIds.has(t.task_id)
    );
    if (visibleDockTasks.length === 0) {
      dom.tasksDock.classList.add("hidden");
      return;
    }

    dom.tasksDock.classList.remove("hidden");
    dom.tasksDockSpinner.classList.toggle("hidden", !hasRunning);
    dom.tasksDockList.innerHTML = visibleDockTasks.slice(0, 5).map((t) => {
      const pct = Math.min(100, Math.max(0, Math.round(Number(t.progress) || 0)));
      const isArchive = t.task_type === "archive";
      const taskLabel = t.target_folder || t.local_rel_path || t.archive_name || "任务";
      const badge = t.status === "done"
        ? `<span class="badge badge-local">已完成</span>`
        : t.status === "error"
          ? `<span class="badge" style="background:rgba(239,68,68,0.22);color:#fca5a5;">失败</span>`
          : `<span style="color:var(--accent-sky);font-family:var(--font-mono);font-size:12px;">${pct}%</span>`;
      return `
        <div class="task-card">
          <div class="task-card-top">
            <span class="task-folder" title="${escapeHtml(taskLabel)}">
              <span class="task-type-pill ${isArchive ? "task-type-archive" : "task-type-install"}">${isArchive ? "归档" : "拉取"}</span>${escapeHtml(taskLabel)}
            </span>
            ${badge}
          </div>
          <div class="progress-track">
            <div class="progress-fill ${t.status === "error" ? "error" : ""}" style="width:${t.status === "done" ? 100 : Math.max(4, pct)}%"></div>
          </div>
          <div class="task-msg">${escapeHtml([t.stage, t.message].filter(Boolean).join(" · ") || "处理中...")}</div>
        </div>
      `;
    }).join("");
  }

  /* ========================================================================
     UI State Toggles (SFW Blur, View Mode, Search)
     ======================================================================== */

  function applySfwState() {
    document.body.classList.toggle("sfw-blur", state.sfwBlur);
    dom.sfwToggleBtn.classList.toggle("active", state.sfwBlur);
    dom.sfwToggleBtn.setAttribute("aria-pressed", String(state.sfwBlur));
    dom.sfwToggleBtn.querySelector(".icon-eye-open").classList.toggle("hidden", state.sfwBlur);
    dom.sfwToggleBtn.querySelector(".icon-eye-off").classList.toggle("hidden", !state.sfwBlur);
  }

  function applyViewModeState() {
    const isGrid = state.viewMode === "grid";
    dom.viewGridBtn.classList.toggle("active", isGrid);
    dom.viewGridBtn.setAttribute("aria-pressed", String(isGrid));
    dom.viewTableBtn.classList.toggle("active", !isGrid);
    dom.viewTableBtn.setAttribute("aria-pressed", String(!isGrid));
  }

  function updateSearchClearUi() {
    const hasVal = dom.searchInput.value.length > 0;
    dom.searchClearBtn.classList.toggle("hidden", !hasVal);
    dom.searchKbd.classList.toggle("hidden", hasVal);
  }

  /* ========================================================================
     Event Listeners
     ======================================================================== */

  function bindGlobalEvents() {
    // Brand click resets filters
    dom.brandHome.addEventListener("click", (e) => {
      e.preventDefault();
      resetAllFilters();
    });

    // Global Search (debounced 200ms)
    dom.searchInput.addEventListener("input", () => {
      updateSearchClearUi();
      clearTimeout(state.searchTimer);
      state.searchTimer = setTimeout(() => {
        state.filters.q = dom.searchInput.value;
        loadItems();
      }, 200);
    });

    dom.searchClearBtn.addEventListener("click", () => {
      dom.searchInput.value = "";
      state.filters.q = "";
      updateSearchClearUi();
      loadItems();
      dom.searchInput.focus();
    });

    // SFW Toggle
    dom.sfwToggleBtn.addEventListener("click", () => {
      state.sfwBlur = !state.sfwBlur;
      localStorage.setItem(STORAGE_KEYS.SFW_BLUR, state.sfwBlur ? "1" : "0");
      applySfwState();
      if (state.activeModalItem) {
        state.modalPeekCover = false;
        renderDetailModal(state.activeModalItem);
      }
      showToast(
        state.sfwBlur ? "已开启封面防社死模糊（按住 Alt 悬停可临时预览）" : "已关闭封面模糊",
        "info",
        2400
      );
    });

    // Alt key press for temporary peek in SFW mode
    window.addEventListener("keydown", (e) => {
      if (e.key === "Alt") document.body.classList.add("alt-pressed");

      const isLocked = dom.lockScreenOverlay && !dom.lockScreenOverlay.classList.contains("hidden");
      if (isLocked) return;

      // Ctrl + K global search shortcut
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        dom.searchInput.focus();
        dom.searchInput.select();
        return;
      }

      // ESC closes modal or popovers
      if (e.key === "Escape") {
        if (dom.lockModalBackdrop && !dom.lockModalBackdrop.classList.contains("hidden")) {
          closeLockModal();
        } else if (dom.dedupModalBackdrop && !dom.dedupModalBackdrop.classList.contains("hidden")) {
          closeDedupModal();
        } else if (!dom.detailModalBackdrop.classList.contains("hidden")) {
          closeDetailModal();
        } else if (!dom.agentPopover.classList.contains("hidden")) {
          dom.agentPopover.classList.add("hidden");
        } else if (document.activeElement === dom.searchInput) {
          dom.searchInput.blur();
        }
      }
    });

    window.addEventListener("keyup", (e) => {
      if (e.key === "Alt") document.body.classList.remove("alt-pressed");
    });
    window.addEventListener("blur", () => {
      document.body.classList.remove("alt-pressed");
    });

    // View Switcher
    dom.viewGridBtn.addEventListener("click", () => {
      if (state.viewMode === "grid") return;
      state.viewMode = "grid";
      localStorage.setItem(STORAGE_KEYS.VIEW_MODE, "grid");
      applyViewModeState();
      renderItems();
    });

    dom.viewTableBtn.addEventListener("click", () => {
      if (state.viewMode === "table") return;
      state.viewMode = "table";
      localStorage.setItem(STORAGE_KEYS.VIEW_MODE, "table");
      applyViewModeState();
      renderItems();
    });

    // Agent Popover Toggle
    dom.agentPillBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = dom.agentPopover.classList.contains("hidden");
      dom.agentPopover.classList.toggle("hidden", !willOpen);
      if (willOpen) {
        dom.agentUrlInput.value = state.agentUrl;
        pingAgent(false);
      }
    });

    document.addEventListener("click", (e) => {
      if (!dom.agentPopover.classList.contains("hidden")) {
        if (!dom.agentPopover.contains(e.target) && !dom.agentPillBtn.contains(e.target)) {
          dom.agentPopover.classList.add("hidden");
        }
      }
    });

    dom.agentSaveBtn.addEventListener("click", async () => {
      const val = dom.agentUrlInput.value.trim().replace(/\/+$/, "");
      if (!val) {
        showToast("请输入有效的本机助手 URL", "warning");
        return;
      }
      state.agentUrl = val;
      localStorage.setItem(STORAGE_KEYS.AGENT_URL, val);
      const ok = await pingAgent(true);
      if (ok) showToast("已连接到本机助手！", "success");
    });

    dom.agentSyncBtn.addEventListener("click", () => syncLocalToServer({ silent: false }));
    dom.agentRefreshTasksBtn.addEventListener("click", () => pollAgentTasks());

    // Scan NAS
    dom.scanNasBtn.addEventListener("click", triggerScanNas);

    // Duplicate & Storage Advisor
    if (dom.dedupBtn) {
      dom.dedupBtn.addEventListener("click", openDedupModal);
    }
    if (dom.dedupModalCloseBtn) {
      dom.dedupModalCloseBtn.addEventListener("click", closeDedupModal);
    }
    if (dom.dedupModalBackdrop) {
      dom.dedupModalBackdrop.addEventListener("click", (e) => {
        if (e.target === dom.dedupModalBackdrop) closeDedupModal();
      });
    }

    // Access PIN Lock Controls
    if (dom.lockBtn) {
      dom.lockBtn.addEventListener("click", openLockModal);
    }
    if (dom.lockModalCloseBtn) {
      dom.lockModalCloseBtn.addEventListener("click", closeLockModal);
    }
    if (dom.lockModalBackdrop) {
      dom.lockModalBackdrop.addEventListener("click", (e) => {
        if (e.target === dom.lockModalBackdrop) closeLockModal();
      });
    }
    if (dom.lockUnlockForm) {
      dom.lockUnlockForm.addEventListener("submit", handleUnlockSubmit);
    }

    // Batch Scrape Bar
    dom.batchScrapeToggleBtn.addEventListener("click", () => {
      dom.batchScrapeBar.classList.toggle("hidden");
      if (!dom.batchScrapeBar.classList.contains("hidden")) {
        pollScrapeStatus(false);
      }
    });
    dom.batchCloseBtn.addEventListener("click", () => dom.batchScrapeBar.classList.add("hidden"));
    dom.batchStartBtn.addEventListener("click", startBatchScrape);
    dom.batchStopBtn.addEventListener("click", stopBatchScrape);

    // Filter Groups
    dom.locationFilterGroup.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-location]");
      if (!btn) return;
      state.filters.location = btn.dataset.location;
      syncFilterButtonsUi();
      loadItems();
    });

    dom.typeFilterGroup.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-type]");
      if (!btn) return;
      state.filters.item_type = btn.dataset.type;
      syncFilterButtonsUi();
      loadItems();
    });

    dom.statusFilterGroup.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-status]");
      if (!btn) return;
      state.filters.statusMode = btn.dataset.status;
      syncFilterButtonsUi();
      loadItems();
    });

    dom.packSelect.addEventListener("change", () => {
      state.filters.parent_pack = dom.packSelect.value;
      loadItems();
    });

    dom.sortSelect.addEventListener("change", () => {
      state.filters.sort = dom.sortSelect.value;
      loadItems();
    });

    dom.resetFiltersBtn.addEventListener("click", resetAllFilters);
    dom.emptyResetBtn.addEventListener("click", resetAllFilters);

    // Poster Grid Delegated Clicks
    dom.posterGrid.addEventListener("click", (e) => {
      const favBtn = e.target.closest("[data-action='toggle-fav']");
      if (favBtn) {
        e.stopPropagation();
        toggleFavoriteById(Number(favBtn.dataset.id));
        return;
      }
      const card = e.target.closest(".poster-card");
      if (card) {
        openDetailModal(Number(card.dataset.id));
      }
    });

    // Compact Table Delegated Clicks
    dom.tableBody.addEventListener("click", async (e) => {
      const actionBtn = e.target.closest("[data-action]");
      if (actionBtn) {
        e.stopPropagation();
        const id = Number(actionBtn.dataset.id);
        const action = actionBtn.dataset.action;
        const item = state.items.find((x) => x.id === id);
        if (!item) return;

        if (action === "open-detail") {
          openDetailModal(id);
        } else if (action === "quick-copy-pwd") {
          const ok = await copyText(item.password);
          showToast(ok ? `已复制密码：${item.password}` : "复制密码失败", ok ? "success" : "warning", 2400);
        } else if (action === "quick-launch") {
          if (!state.agent.online) {
            showToast("本机助手未连接，无法直接启动", "warning");
            return;
          }
          const exes = parseExes(item.local_exes);
          if (exes.length === 0) return;
          try {
            await agentJson("/api/launch", {
              method: "POST",
              body: JSON.stringify({
                item_id: item.id,
                romaji_key: item.romaji_key,
                local_rel_path: item.local_rel_path,
                exe: exes[0],
                use_le: false,
                server_url: window.location.origin,
              }),
            });
            showToast(`已启动 ${exes[0]}`, "success");
          } catch (err) {
            showToast(`启动失败：${err.message}`, "error");
          }
        }
        return;
      }

      const row = e.target.closest("tr[data-id]");
      if (row) {
        openDetailModal(Number(row.dataset.id));
      }
    });

    // Modal Backdrop & Close Button
    dom.modalCloseBtn.addEventListener("click", closeDetailModal);
    dom.detailModalBackdrop.addEventListener("click", (e) => {
      if (e.target === dom.detailModalBackdrop) {
        closeDetailModal();
      }
    });

    // Floating Tasks Dock Dismiss
    dom.tasksDockCloseBtn.addEventListener("click", () => {
      for (const t of state.agent.tasks) {
        if (t.status !== "running" && t.status !== "queued") {
          state.dismissedTaskIds.add(t.task_id);
        }
      }
      const anyRunning = state.agent.tasks.some((t) => t.status === "running" || t.status === "queued");
      renderAgentTasksUi(state.agent.tasks, anyRunning);
    });
  }

  /* ========================================================================
     Bootstrap
     ======================================================================== */

  async function runInitialDataLoad() {
    await Promise.all([
      loadStats(),
      loadItems({ showSkeleton: true }),
      pollScrapeStatus(true),
      pingAgent(false),
    ]);
    state.dataLoadedOnce = true;

    // Periodic passive health check for Windows Local Helper Agent every 20s
    if (!state.agentPingTimer) {
      state.agentPingTimer = setInterval(() => {
        if (!document.hidden && (!state.auth.pin_enabled || state.auth.authenticated)) {
          pingAgent(false);
        }
      }, 20000);
    }
  }

  async function checkAuthStatus() {
    try {
      const resp = await fetch("/api/auth/status", {
        credentials: "same-origin",
        headers: {
          ...getAuthHeaders(),
        },
      });
      if (!resp.ok) {
        // Older backend without auth endpoint: default unlocked
        state.auth.pin_enabled = false;
        state.auth.authenticated = true;
        renderLockBtn();
        return true;
      }
      const data = await resp.json();
      state.auth.pin_enabled = Boolean(data && data.pin_enabled);
      state.auth.authenticated = data && data.authenticated !== undefined ? Boolean(data.authenticated) : !state.auth.pin_enabled;
      renderLockBtn();
      return !state.auth.pin_enabled || state.auth.authenticated;
    } catch (_) {
      state.auth.pin_enabled = false;
      state.auth.authenticated = true;
      renderLockBtn();
      return true;
    }
  }

  async function init() {
    cacheDom();
    dom.agentUrlInput.value = state.agentUrl;
    applySfwState();
    applyViewModeState();
    syncFilterButtonsUi();
    updateSearchClearUi();
    bindGlobalEvents();

    const canAccess = await checkAuthStatus();
    if (!canAccess) {
      showLockOverlay();
      return;
    }

    hideLockOverlay();
    await runInitialDataLoad();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
