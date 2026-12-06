import { Icons } from "./icons.js";
import { Reader } from "./reader.js";

// Some Android system WebViews support ES modules but predate replaceChildren.
if (!Element.prototype.replaceChildren) {
  Object.defineProperty(Element.prototype, "replaceChildren", { configurable: true, writable: true,
    value(...children) {
      const content = document.createDocumentFragment();
      content.append(...children);
      this.textContent = "";
      this.appendChild(content);
    },
  });
}

const $ = (id) => document.getElementById(id);
const view = $("view");

let state = null;
let appInfo = { version: "1.0.0", domain: "" };
let homeSort = "mv";
let homePage = 1;
let albumDesc = false;
let saveTimer = 0;
let flushChain = Promise.resolve();
let renderToken = 0;
let entryConfirmed = false;
let toastTimer = 0;
const homeCache = new Map();
const albumCache = new Map();
let statsObserver;
const statsQueue = new Set();
let pendingStats = 0;

// ---- small helpers ----------------------------------------------------------

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === false || value == null) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "html") node.innerHTML = value;
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function asset(url) {
  return url ? `/api/asset?u=${encodeURIComponent(url)}` : "";
}

function formatBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

function relativeTime(timestamp) {
  const ts = Number(timestamp) || 0;
  if (!ts) return "";
  const diff = Date.now() - ts;
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  if (diff < 7 * 86_400_000) return `${Math.floor(diff / 86_400_000)} 天前`;
  const date = new Date(ts);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function initialOf(title) {
  const chars = Array.from((title || "").trim());
  const first = chars.find((char) => /[\p{L}\p{N}]/u.test(char));
  return first || "书";
}

function coverNode(cover, title, { eager = false } = {}) {
  const wrap = el("div", { class: "cover" });
  if (cover) {
    const img = el("img", {
      src: asset(cover),
      alt: "",
      loading: eager ? "eager" : "lazy",
      decoding: "async",
      draggable: "false",
    });
    img.addEventListener("error", () => {
      img.remove();
      wrap.classList.add("cover-missing");
      wrap.appendChild(el("div", { class: "cover-empty" }, el("span", { text: initialOf(title) })));
    });
    wrap.appendChild(img);
  } else {
    wrap.classList.add("cover-missing");
    wrap.appendChild(el("div", { class: "cover-empty" }, el("span", { text: initialOf(title) })));
  }
  return wrap;
}

function bookCover(item, options) {
  const cover = coverNode(item.cover, item.title, options);
  const likes = el("span", { class: "book-likes" }, el("span", { text: "♥", "aria-hidden": "true" }), el("span"));
  const views = el("p", { class: "book-views" });
  cover.appendChild(likes);
  const wrapper = el("div", { class: "book-cover", "data-album-id": item.albumId }, cover, views);
  paintCounts(wrapper, item.likes, item.views);
  return wrapper;
}

function paintCounts(wrapper, likes, views) {
  const badge = wrapper.querySelector(".book-likes");
  badge.lastElementChild.textContent = likes || "—";
  badge.setAttribute("aria-label", likes ? `${likes} 人喜欢` : "喜欢数暂无数据");
  badge.title = badge.getAttribute("aria-label");
  wrapper.querySelector(".book-views").textContent = views ? `${views} 次观看` : "观看数 —";
  wrapper.dataset.likes = likes || "";
  wrapper.dataset.views = views || "";
}

function stopWatchingCounts() {
  statsObserver?.disconnect();
  statsQueue.clear();
}

function watchCounts(grid) {
  stopWatchingCounts();
  statsObserver = new IntersectionObserver(entries => {
    for (const { target, isIntersecting } of entries) {
      if (isIntersecting && target.isConnected) statsQueue.add(target);
      else statsQueue.delete(target);
    }
    drainCounts();
  });
  for (const cover of grid.querySelectorAll(".book-cover")) {
    if (!cover.dataset.views || !cover.dataset.likes) statsObserver.observe(cover);
  }
}

function drainCounts() {
  while (pendingStats < 3 && statsQueue.size) {
    const cover = statsQueue.values().next().value;
    statsQueue.delete(cover);
    statsObserver.unobserve(cover);
    if (!cover.isConnected || !state.settings.domain) continue;
    const id = cover.dataset.albumId;
    const token = renderToken;
    pendingStats++;
    (async () => {
      try {
        const album = albumCache.get(id) || await api(`/api/album/${id}`);
        if (!cover.isConnected || token !== renderToken) return;
        albumCache.set(id, album);
        paintCounts(cover, cover.dataset.likes || album.likes, cover.dataset.views || album.views);
      } catch {
        // Keep the list usable when the detail page is unavailable.
      } finally {
        pendingStats--;
        drainCounts();
      }
    })();
  }
}

function toast(message, kind = "") {
  const node = $("toast");
  node.textContent = message;
  node.className = `toast show${kind ? ` ${kind}` : ""}`;
  clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    node.className = "toast";
  }, kind === "error" ? 4200 : 2400);
}

function setPageHeading(title, count = "") {
  const heading = $("page-heading");
  heading.replaceChildren(el("h1", { text: title }));
  if (count) heading.appendChild(el("span", { class: "heading-count", text: count }));
}

function statusPage(title, message, actions = [], note = "") {
  return el(
    "section",
    { class: "status" },
    el("h2", { text: title }),
    el("p", { class: "status-message", text: message }),
    note ? el("p", { class: "status-note", text: note }) : null,
    actions.length ? el("div", { class: "status-actions" }, ...actions) : null
  );
}

function skeletonGrid(count = 12) {
  const grid = el("div", { class: "grid" });
  for (let i = 0; i < count; i += 1) {
    grid.appendChild(
      el(
        "div",
        { class: "card skeleton" },
        el("div", { class: "cover skeleton-block" }),
        el("div", { class: "skeleton-line w70" }),
        el("div", { class: "skeleton-line w45" })
      )
    );
  }
  return grid;
}

function chapterProgress(albumId, photoId) {
  const entry = (state.history || []).find(
    (item) => String(item.albumId) === String(albumId) && String(item.photoId) === String(photoId)
  );
  return entry ? entry.page : 0;
}

function progressForPhoto(photoId) {
  return (state.progress && state.progress[photoId]) || 0;
}

// ---- API and state ----------------------------------------------------------

async function api(path, options = {}) {
  const init = { ...options };
  init.headers = { Accept: "application/json", ...(options.headers || {}) };
  const response = await fetch(path, init);
  const line = response.headers.get("X-Reader-Line");
  if (line) $("foot-domain").textContent = line;
  const contentType = response.headers.get("content-type") || "";
  let data = null;
  try {
    data = contentType.includes("application/json") ? await response.json() : await response.text();
  } catch (_) {
    data = null;
  }
  if (!response.ok) {
    const error = new Error((data && data.error) || `请求失败（${response.status}）`);
    error.kind = data && data.kind;
    error.status = response.status;
    error.payload = data;
    throw error;
  }
  return data;
}

function saveState() {
  clearTimeout(saveTimer);
  saveTimer = window.setTimeout(() => flushState(), 380);
}

function flushState() {
  clearTimeout(saveTimer);
  saveTimer = 0;
  if (!state?.settings.domain) return Promise.resolve(null);
  const body = JSON.stringify(state);
  flushChain = flushChain
    .catch(() => null)
    .then(async () => {
      try {
        return await api("/api/state", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body,
        });
      } catch (error) {
        toast(`保存失败：${error.message}`, "error");
        return null;
      }
    });
  return flushChain;
}

function recordProgress(ctx, page, total, photoName) {
  if (!state || !ctx) return;
  if (ctx.downloadKey) {
    localStorage.setItem("jm.download." + ctx.downloadKey, JSON.stringify({photoId: ctx.photoId, page}));
    return;
  }
  const photoId = String(ctx.photoId);
  state.progress[photoId] = page;
  const history = state.history || (state.history = []);
  const entry = {
    albumId: String(ctx.albumId || ""),
    photoId,
    albumTitle: ctx.albumTitle || "",
    photoTitle: photoName || ctx.photoName || "",
    cover: ctx.cover || "",
    page,
    total,
    updatedAt: Date.now(),
  };
  const index = history.findIndex((item) => String(item.photoId) === photoId);
  if (index >= 0) history.splice(index, 1);
  history.unshift(entry);
  if (history.length > 50) history.length = 50;
  saveState();
}

function setReaderPref(albumId, patch) {
  if (!state || !albumId) return;
  state.perAlbum = state.perAlbum || {};
  state.perAlbum[albumId] = { ...(state.perAlbum[albumId] || {}), ...patch };
  saveState();
}

// ---- boot         -----------------------------------------------------------

function setupGlobalKeys() {
  document.addEventListener(
    "keydown",
    (event) => {
      const sheet = $("sheet");
      if (event.key === "Escape" && event.target === $("paste-menu")) return;
      if (event.key === "Escape" && !sheet.hidden) {
        event.preventDefault();
        event.stopImmediatePropagation();
        closeSettings();
        return;
      }
      if (event.key === "/" && entryConfirmed && !Reader.isOpen && sheet.hidden) {
        const target = event.target;
        const typing =
          target &&
          (target.tagName === "INPUT" ||
            target.tagName === "TEXTAREA" ||
            target.tagName === "SELECT" ||
            target.isContentEditable);
        if (!typing) {
          event.preventDefault();
          $("search-input").focus();
        }
      }
    },
    true
  );
}

async function boot() {
  try {
    const ping = await api("/api/ping");
    if (ping.apiVersion !== 6) throw new Error("当前窗口连接的是旧版服务。请通过新版启动脚本重新打开阅读器。");
    state = await api("/api/state");
    appInfo = ping;
    $("downloads-nav").hidden = !ping.downloadLibrary;
    showRecentSearches();
    updateAccountLink();
    $("about-version").textContent = ping.version || "1.0.0";
    $("foot-domain").textContent = ping.domain || state.settings.domain;
    document.querySelectorAll("[data-icon]").forEach((glyph) => {
      glyph.innerHTML = Icons[glyph.dataset.icon];
    });
    Reader.init({
      api,
      getState: () => state,
      setReaderPref,
      onProgress: recordProgress,
      onReaderClose,
      openChapter,
      openSettings,
      toast,
    });
    bindStatic();
    $("boot").hidden = true;
    $("app").hidden = false;
    window.addEventListener("hashchange", route);
    await route();
  } catch (error) {
    const boot = $("boot");
    boot.replaceChildren(
      el("div", { class: "boot-error" },
        el("h1", { text: "打不开" }),
        el("p", { text: error.message || "本地服务没有响应。" }),
        el("button", { class: "btn btn-primary", type: "button", onClick: () => location.reload() }, "重试")
      )
    );
  }
}

function bindPasteMenu() {
  const menu = $("paste-menu");
  let field = null;
  function dismiss() {
    field = null;
    menu.hidden = true;
  }
  document.addEventListener("contextmenu", event => {
    dismiss();
    const target = event.target;
    if (!window.pywebview?.api?.read_paste_text || !target.matches?.(
      'textarea,input:not([type]),input[type="text"],input[type="search"],input[type="password"],input[type="url"],input[type="number"]'
    ) || target.disabled || target.readOnly) return;
    event.preventDefault();
    field = target;
    target.focus({ preventScroll: true });
    const rect = target.getBoundingClientRect();
    menu.hidden = false;
    menu.style.left = Math.max(0, Math.min(event.clientX || rect.left, innerWidth - menu.offsetWidth)) + "px";
    menu.style.top = Math.max(0, Math.min(event.clientY || rect.bottom, innerHeight - menu.offsetHeight)) + "px";
    menu.focus({ preventScroll: true });
  });
  menu.addEventListener("click", async () => {
    const target = field;
    dismiss();
    if (!target?.isConnected || target.disabled || target.readOnly) return;
    target.focus({ preventScroll: true });
    try {
      const text = await window.pywebview.api.read_paste_text();
      if (!text || document.activeElement !== target || !target.isConnected || target.disabled || target.readOnly) return;
      // Chromium inserts at the current selection, respecting maxlength and undo.
      if (!document.execCommand("insertText", false, text)) throw new Error("paste failed");
    } catch {
      toast("未能粘贴，请按 Ctrl+V 重试。", "error");
    }
  });
  document.addEventListener("pointerdown", event => { if (event.target !== menu) dismiss(); }, true);
  menu.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      field?.focus();
      dismiss();
    } else if (event.key === "Tab") dismiss();
  });
  window.addEventListener("blur", dismiss);
  window.addEventListener("resize", dismiss);
  window.addEventListener("hashchange", dismiss);
  document.addEventListener("scroll", dismiss, true);
}

function bindStatic() {
  bindPasteMenu();
  $("search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const value = $("search-input").value.trim();
    if (!state.settings.domain) return;
    if (!value) return;
    rememberSearch(value);
    location.hash = `#/search?q=${encodeURIComponent(value)}`;
  });
  $("settings-btn").addEventListener("click", openSettings);
  $("set-line").addEventListener("change", updateLineInput);
  $("sheet-close").addEventListener("click", closeSettings);
  $("scrim").addEventListener("click", closeSettings);
  $("save-settings").addEventListener("click", saveSettings);
  $("test-conn").addEventListener("click", testConnection);
  $("clear-cache").addEventListener("click", clearCache);
  setupGlobalKeys();
}

function showRecentSearches() {
  $("recent-searches").replaceChildren(
    ...(state.searchHistory || []).map(query => el("option", { value: query }))
  );
}

function updateAccountLink() {
  const link = $("account-link");
  link.title = state.settings.cookie ? "我的账号" : "账号登录";
  link.setAttribute("aria-label", link.title);
}

function rememberSearch(value) {
  if (!state) return;
  const history = (state.searchHistory || []).filter((item) => item !== value);
  history.unshift(value);
  state.searchHistory = history.slice(0, 10);
  showRecentSearches();
  saveState();
}

// ---- routing ----------------------------------------------------------------

function updateNav(path) {
  let current = "home";
  if (path.startsWith("/shelf")) current = "shelf";
  else if (path.startsWith("/downloads")) current = "downloads";
  else if (path.startsWith("/history")) current = "history";
  else if (path === "/weekly" || path === "/types" || path === "/account") current = path.slice(1);
  document.querySelectorAll("[data-nav]").forEach((link) => {
    link.classList.toggle("active", link.dataset.nav === current);
    if (link.dataset.nav === current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}

async function route() {
  const raw = location.hash.slice(1) || "/";
  const [pathPart, queryPart = ""] = raw.split("?");
  const path = pathPart.replace(/\/+$/, "") || "/";
  const params = new URLSearchParams(queryPart);
  updateNav(path);
  const token = ++renderToken;
  stopWatchingCounts();
  document.body.classList.toggle("entry-pending", !entryConfirmed);

  if (!state.settings.onboardingComplete) {
    renderOnboarding();
    return;
  }
  if (!state.settings.domain) {
    if (Reader.isOpen) Reader.close(true);
    renderSourceSetup();
    return;
  }
  if (appInfo.downloadLibrary && (path === "/downloads" || path.startsWith("/downloads/"))) {
    document.body.classList.remove("entry-pending");
    await renderDownloads(path, token);
    return;
  }
  if (!entryConfirmed) {
    if (Reader.isOpen) Reader.close(true);
    await renderEntrySelection(token);
    return;
  }
  if (path.startsWith("/read/")) {
    await openReaderRoute(path, token);
    return;
  }

  if (Reader.isOpen) Reader.close(true);
  if (path === "/weekly" || path === "/types") {
    await renderCatalog(path, params, token);
    return;
  }
  if (path === "/account") {
    renderAccount();
    return;
  }
  if (path === "/") {
    renderHome(token);
    return;
  }
  if (path === "/shelf") {
    await renderShelf(params, token);
    return;
  }
  if (path === "/history") {
    renderHistory();
    return;
  }
  if (path === "/search") {
    renderSearch(params.get("q") || "", Number(params.get("page") || "1"), token);
    return;
  }
  const albumMatch = path.match(/^\/album\/(\d+)$/);
  if (albumMatch) {
    $("page-heading").replaceChildren(
      el("a", { class: "back-link", href: "#/" }, el("span", { html: Icons.arrowLeft }), "书库")
    );
    renderAlbum(albumMatch[1], token);
    return;
  }
  setPageHeading("书库");
  view.replaceChildren(
    statusPage("页面不存在", "地址可能拼错了，回书库看看。", [
      el("a", { class: "btn btn-primary", href: "#/" }, "回书库"),
    ])
  );
}

async function openReaderRoute(path, token) {
  const match = path.match(/^\/read\/(\d+)\/(\d+)(?:\/(\d+))?$/);
  if (!match) {
    location.hash = "#/";
    return;
  }
  const albumId = match[1];
  const photoId = match[2];
  const page = match[3] ? Number(match[3]) : null;
  if (Reader.isOpen && Reader.ctx && String(Reader.ctx.photoId) === photoId) return;

  let album = albumCache.get(albumId);
  if (!album) {
    try {
      album = await api(`/api/album/${albumId}`);
      if (token !== renderToken) return;
      albumCache.set(albumId, album);
    } catch (_) {
      album = null;
    }
  }
  const storedReturn = sessionStorage.getItem("jm.returnHash");
  if (token !== renderToken) return;
  const fallbackReturn = `#/album/${albumId}`;
  const returnHash =
    storedReturn && storedReturn.startsWith("#/") && !storedReturn.startsWith("#/read/")
      ? storedReturn
      : fallbackReturn;
  const ctx = {
    albumId,
    photoId,
    startPage: page,
    albumTitle: album ? album.title : "",
    cover: album ? album.cover : "",
    chapters: album ? album.chapters : [],
    returnHash,
  };
  document.title = `${album ? album.title : "阅读"} — JMComic 阅读器`;
  try {
    await Reader.open(ctx);
  } catch (error) {
    toast(error.message || "阅读器没有打开。", "error");
    if (!Reader.isOpen) location.hash = returnHash;
  }
}

function onReaderClose(ctx, toDetail = false) {
  if (ctx?.downloadKey) {
    location.hash = toDetail ? `#/downloads/${ctx.downloadKey}` : "#/downloads";
    return;
  }
  const fallback = ctx && ctx.albumId ? `#/album/${ctx.albumId}` : "#/";
  let target = toDetail ? fallback : (ctx && ctx.returnHash) || fallback;
  sessionStorage.removeItem("jm.returnHash");
  if (!target || target.startsWith("#/read/")) target = fallback;
  flushState();
  if (location.hash === target) route();
  else location.hash = target;
}

function goRead(albumId, photoId, page = 1, fromHash = location.hash) {
  sessionStorage.setItem("jm.returnHash", fromHash || "#/");
  const target = `#/read/${albumId}/${photoId}/${Math.max(1, Number(page) || 1)}`;
  if (location.hash === target) route();
  else location.hash = target;
}

function openChapter(albumId, photoId) {
  if (Reader.ctx?.downloadKey) {
    location.hash = `#/downloads/${Reader.ctx.downloadKey}/${photoId}`;
    return;
  }
  sessionStorage.setItem(
    "jm.returnHash",
    (Reader.ctx && Reader.ctx.returnHash) || sessionStorage.getItem("jm.returnHash") || `#/album/${albumId}`
  );
  const target = `#/read/${albumId}/${photoId}/1`;
  if (location.hash === target) route();
  else location.hash = target;
}

// ---- home -------------------------------------------------------------------

function continueBand(entry) {
  const band = el("a", {
    class: "continue",
    href: `#/read/${entry.albumId}/${entry.photoId}/${entry.page || 1}`,
    "aria-label": `继续阅读 ${entry.albumTitle || ""}`,
  });
  const chapter = entry.photoTitle && entry.photoTitle !== entry.albumTitle ? entry.photoTitle : "";
  const position = [chapter, `第 ${entry.page || 1} 页`].filter(Boolean).join(" · ");
  band.append(
    el("span", { class: "resume-mark", html: Icons.bookmark, "aria-hidden": "true" }),
    el("strong", { class: "resume-title", text: entry.albumTitle || entry.photoTitle || `JM${entry.albumId}` }),
    el("span", { class: "resume-page", text: position }),
    el("span", { class: "continue-action" }, "继续阅读", el("span", { html: Icons.chevronRight }))
  );
  band.addEventListener("click", (event) => {
    event.preventDefault();
    goRead(entry.albumId, entry.photoId, entry.page || 1, "#/");
  });
  return band;
}

async function renderHome(token) {
  document.title = "JMComic 阅读器";
  const shell = el("section", { class: "home" });
  setPageHeading("书库");

  const history = state.history && state.history[0];
  if (history) shell.appendChild(continueBand(history));

  const tabs = el("div", { class: "tabs", role: "group", "aria-label": "书库排序" });
  for (const [key, label] of [["mv", "热门"], ["mr", "最新"]]) {
    tabs.appendChild(
      el("button", {
        class: `tab${homeSort === key ? " active" : ""}`,
        type: "button",
        "aria-pressed": homeSort === key ? "true" : "false",
        text: label,
        onClick: () => {
          if (homeSort === key) return;
          homeSort = key;
          homePage = 1;
          renderHome(++renderToken);
        },
      })
    );
  }
  const gridHolder = el("div", { class: "grid-holder" });
  $("page-heading").appendChild(tabs);
  shell.appendChild(gridHolder);
  view.replaceChildren(shell);

  const key = `${homeSort}:${homePage}`;
  if (homeCache.has(key)) {
    paintHomeGrid(gridHolder, homeCache.get(key), token);
    return;
  }
  gridHolder.appendChild(skeletonGrid(12));
  try {
    const data = await api(`/api/home?sort=${homeSort}&page=${homePage}`);
    if (token !== renderToken) return;
    homeCache.set(key, data);
    paintHomeGrid(gridHolder, data, token);
  } catch (error) {
    if (token !== renderToken) return;
    gridHolder.replaceChildren(
      statusPage("书库加载失败", error.message, [
        el("button", { class: "btn btn-primary", type: "button", onClick: () => renderHome(++renderToken) }, "重试"),
        el("button", { class: "btn btn-ghost", type: "button", onClick: openSettings }, "打开设置"),
      ])
    );
  }
}

function paintHomeGrid(holder, data, token) {
  if (token !== renderToken) return;
  if (!data.items || !data.items.length) {
    holder.replaceChildren(
      statusPage("暂无漫画", "榜单暂时没有返回内容。", [
        el("button", { class: "btn btn-ghost", type: "button", onClick: () => renderHome(++renderToken) }, "重试"),
      ])
    );
    return;
  }
  holder.replaceChildren(cardsGrid(data.items));
  if (homePage > 1 || data.hasNext) {
    holder.appendChild(
      pager(homePage, data.hasNext, (page) => {
        homePage = page;
        renderHome(++renderToken);
      })
    );
  }
}

function cardsGrid(items) {
  const grid = el("div", { class: "grid" });
  for (const item of items) {
    grid.appendChild(
      el(
        "a",
        { class: "card", href: `#/album/${item.albumId}` },
        bookCover(item),
        el("h3", { class: "card-title", text: item.title || `JM${item.albumId}` }),
        item.tags && item.tags.length
          ? el("p", { class: "card-tags", text: item.tags.slice(0, 3).join("、") })
          : el("p", { class: "card-tags", text: item.category || "" })
      )
    );
  }
  watchCounts(grid);
  return grid;
}

function pager(page, hasNext, onGo) {
  return el(
    "div",
    { class: "pager" },
    el(
      "button",
      {
        class: "btn btn-ghost",
        type: "button",
        disabled: page <= 1,
        onClick: () => page > 1 && onGo(page - 1),
      },
      "上一页"
    ),
    el("span", { class: "pager-page", text: `第 ${page} 页` }),
    el(
      "button",
      {
        class: "btn btn-ghost",
        type: "button",
        disabled: !hasNext,
        onClick: () => hasNext && onGo(page + 1),
      },
      "下一页"
    )
  );
}

// ---- search -----------------------------------------------------------------

async function renderSearch(query, page, token) {
  const q = (query || "").trim();
  document.title = q ? `${q} — JMComic 阅读器` : "搜索 — JMComic 阅读器";
  $("search-input").value = q;
  const holder = el("div", { class: "grid-holder" }, skeletonGrid(10));
  setPageHeading(q ? "搜索结果" : "搜索");
  const shell = el("section", {}, holder);
  view.replaceChildren(shell);
  if (!q) {
    holder.replaceChildren(statusPage("输入关键词", "在顶部搜索框输入书名、作者或标签。"));
    return;
  }
  try {
    const data = await api(`/api/search?q=${encodeURIComponent(q)}&page=${Math.max(1, page || 1)}`);
    if (token !== renderToken) return;
    if (!data.items || !data.items.length) {
      holder.replaceChildren(
        statusPage("没有找到", "换一个关键词，或者检查一下站点域名和代理。", [
          el("button", { class: "btn btn-ghost", type: "button", onClick: openSettings }, "打开设置"),
        ])
      );
      return;
    }
    holder.replaceChildren(cardsGrid(data.items));
    holder.appendChild(
      pager(data.page || page, data.hasNext, (nextPage) => {
        location.hash = `#/search?q=${encodeURIComponent(q)}&page=${nextPage}`;
      })
    );
  } catch (error) {
    if (token !== renderToken) return;
    holder.replaceChildren(
      statusPage("搜索失败", error.message, [
        el("button", { class: "btn btn-primary", type: "button", onClick: () => renderSearch(q, page, ++renderToken) }, "重试"),
        el("button", { class: "btn btn-ghost", type: "button", onClick: openSettings }, "打开设置"),
      ])
    );
  }
}

// ---- shelf and history ------------------------------------------------------

function favoriteLoginLink() {
  return el("a", { class: "btn btn-primary", href: `#/account?login=1&back=${encodeURIComponent(location.hash)}` }, "登录账号");
}

async function writeFavorite(albumId, favorite) {
  return api(`/api/favorites/${albumId}`, { method: "PUT",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ favorite }) });
}

async function importLocalFavorites(button) {
  button.disabled = true;
  const { domain, cookie } = state.settings;
  const legacy = [...(state.bookshelf || [])];
  let done = 0;
  try {
    for (const book of legacy) {
      if (domain !== state.settings.domain || cookie !== state.settings.cookie) break;
      await writeFavorite(book.albumId, true);
      if (domain !== state.settings.domain || cookie !== state.settings.cookie) break;
      state.bookshelf = state.bookshelf.filter(item => item.albumId !== book.albumId);
      saveState();
      button.textContent = `已同步 ${++done} / ${legacy.length}`;
    }
    if (done) toast(`已同步 ${done} 本到账号收藏夹。`);
  } catch (error) {
    toast(`已同步 ${done} 本。${error.message}`, "error");
  } finally {
    if (button.isConnected) await route();
  }
}

async function renderShelf(params, token) {
  document.title = "书架 — JMComic 阅读器";
  setPageHeading("书架");
  if (!state.settings.cookie) {
    view.replaceChildren(statusPage("登录后查看账号收藏", "书架与站点账号的收藏夹同步。", [favoriteLoginLink()]));
    return;
  }
  const shell = el("section", {}, el("p", { class: "hint", text: "正在读取账号收藏夹…" }));
  view.replaceChildren(shell);
  const folder = params.get("folder") || "0";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const go = (id, n) => { location.hash = `#/shelf?folder=${encodeURIComponent(id)}&page=${n}`; };
  try {
    const result = await api(`/api/favorites?folder=${encodeURIComponent(folder)}&page=${page}`);
    if (token !== renderToken) return;
    const tools = el("div", { class: "catalog-controls" });
    if (result.folders.length) {
      const select = el("select", { "aria-label": "账号收藏夹" });
      if (!result.folders.some(item => item.id === "0")) select.appendChild(el("option", { value:"0", text:"默认收藏夹" }));
      for (const item of result.folders) select.appendChild(el("option", { value: item.id, text: item.name }));
      select.value = folder;
      select.addEventListener("change", () => go(select.value, 1));
      tools.appendChild(select);
    }
    if (state.bookshelf?.length) {
      const sync = el("button", { class: "btn btn-ghost", type:"button", text: `同步旧收藏（${state.bookshelf.length} 本）` });
      sync.addEventListener("click", () => importLocalFavorites(sync));
      tools.appendChild(sync);
    }
    shell.replaceChildren(tools);
    if (result.items.length) {
      const grid = cardsGrid(result.items);
      for (const card of [...grid.children]) {
        const id = card.querySelector(".book-cover").dataset.albumId;
        const remove = el("button", { class:"card-remove", type:"button", text:"移出", "aria-label": `取消收藏 ${card.querySelector("h3").textContent}` });
        remove.addEventListener("click", async () => {
          remove.disabled = true;
          try {
            await writeFavorite(id, false);
            if (remove.isConnected) await route();
          } catch (error) {
            toast(error.message, "error");
            remove.disabled = false;
          }
        });
        const wrap = el("div", { class:"card-wrap" });
        card.replaceWith(wrap);
        wrap.append(card, remove);
      }
      shell.appendChild(grid);
    } else shell.appendChild(statusPage("这个收藏夹还没有作品", "可以在漫画详情页收藏到账号。"));
    if (page > 1 || result.hasNext) shell.appendChild(pager(page, result.hasNext, next => go(folder, next)));
  } catch (error) {
    if (token !== renderToken) return;
    shell.replaceChildren(statusPage("无法读取账号收藏", error.message, [
      error.kind === "auth" ? favoriteLoginLink() : el("button", { class: "btn btn-ghost", onClick: route }, "重试")
    ]));
  }
}

function renderHistory() {
  document.title = "阅读记录 — JMComic 阅读器";
  const items = state.history || [];
  const clear = el("button", {
    class: "btn btn-ghost",
    type: "button",
    disabled: !items.length,
    "data-confirm": "0",
    onClick: (event) => {
      const button = event.currentTarget;
      if (button.dataset.confirm !== "1") {
        button.dataset.confirm = "1";
        button.textContent = "再点一次清空";
        window.setTimeout(() => {
          button.dataset.confirm = "0";
          button.textContent = "清空记录";
        }, 3000);
        return;
      }
      state.history = [];
      state.progress = {};
      saveState();
      renderHistory();
      toast("阅读记录已清空。");
    },
  }, "清空记录");
  const shell = el("section", {});
  setPageHeading("阅读记录", items.length ? `${items.length} 话` : "");
  if (items.length) shell.appendChild(el("div", { class: "history-tools" }, clear));
  if (!items.length) {
    shell.appendChild(statusPage("暂无阅读记录", "阅读后可以在这里接着看。", [
      el("a", { class: "btn btn-ghost", href: "#/" }, "去书库"),
    ]));
    view.replaceChildren(shell);
    return;
  }
  const list = el("div", { class: "history-list" });
  for (const item of items) {
    const row = el("a", {
      class: "history-row",
      href: `#/read/${item.albumId}/${item.photoId}/${item.page || 1}`,
    });
    row.appendChild(coverNode(item.cover, item.albumTitle));
    row.appendChild(
      el(
        "div",
        { class: "history-copy" },
        el("h3", { text: item.albumTitle || item.photoTitle || `JM${item.albumId}` }),
        el("p", { class: "history-chapter", text: item.photoTitle || "" }),
        el("p", {
          class: "history-meta",
          text: `第 ${item.page || 1} 页${item.total ? ` / 共 ${item.total} 页` : ""}　${relativeTime(item.updatedAt)}`,
        })
      )
    );
    row.appendChild(el("span", { class: "history-action", text: "继续" }));
    row.addEventListener("click", (event) => {
      event.preventDefault();
      goRead(item.albumId, item.photoId, item.page || 1, "#/history");
    });
    list.appendChild(row);
  }
  shell.appendChild(list);
  view.replaceChildren(shell);
}

// ---- album ------------------------------------------------------------------

function findResumeEntry(albumId) {
  const entries = (state.history || []).filter((item) => String(item.albumId) === String(albumId));
  if (!entries.length) return null;
  return entries.slice().sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))[0];
}

function bindAccountFavorite(button, id) {
  function login() { location.hash = favoriteLoginLink().getAttribute("href"); }
  if (!state.settings.cookie) {
    button.textContent = "登录后收藏";
    button.onclick = login;
    return;
  }
  async function load() {
    button.disabled = true;
    button.textContent = "读取收藏…";
    try {
      const result = await api(`/api/favorites/${id}`);
      paint(result.favorite);
    } catch (error) {
      button.textContent = error.kind === "auth" ? "重新登录后收藏" : "重试读取收藏";
      button.title = error.message;
      button.onclick = error.kind === "auth" ? login : load;
    } finally {
      button.disabled = false;
    }
  }
  function paint(active) {
    button.setAttribute("aria-pressed", String(active));
    button.title = active ? "从账号收藏夹移出" : "收藏到账号";
    button.replaceChildren(el("span", { class: "fav-icon", html: active ? Icons.bookmarkFilled : Icons.bookmark }), active ? "已收藏" : "收藏");
    button.onclick = async () => {
      button.disabled = true;
      try {
        const result = await writeFavorite(id, !active);
        paint(result.favorite);
        toast(result.favorite ? "已加入账号收藏夹。" : "已从账号收藏夹移出。");
      } catch (error) {
        toast(error.message, "error");
        await load();
      } finally {
        button.disabled = false;
      }
    };
  }
  load();
}

async function renderAlbum(albumId, token) {
  const cached = albumCache.get(albumId);
  if (cached) {
    paintAlbum(cached, token);
    return;
  }
  document.title = "相册 — JMComic 阅读器";
  view.replaceChildren(
    el(
      "section",
      { class: "album-skeleton" },
      el("div", { class: "album-head" },
        el("div", { class: "album-cover skeleton-block" }),
        el("div", { class: "album-info" },
          el("div", { class: "skeleton-line w40" }),
          el("div", { class: "skeleton-line w80 tall" }),
          el("div", { class: "skeleton-line w60" }),
          el("div", { class: "skeleton-line w90" })
        )
      )
    )
  );
  try {
    const album = await api(`/api/album/${albumId}`);
    if (token !== renderToken) return;
    albumCache.set(albumId, album);
    paintAlbum(album, token);
  } catch (error) {
    if (token !== renderToken) return;
    view.replaceChildren(
      statusPage("相册打不开", error.message, [
        el("button", { class: "btn btn-primary", type: "button", onClick: () => renderAlbum(albumId, ++renderToken) }, "重试"),
        el("button", { class: "btn btn-ghost", type: "button", onClick: openSettings }, "打开设置"),
        el("a", { class: "btn btn-ghost", href: "#/" }, "回书库"),
      ])
    );
  }
}

function paintAlbum(album, token) {
  if (token !== renderToken) return;
  document.title = `${album.title} — JMComic 阅读器`;
  const resume = findResumeEntry(album.albumId);
  const firstChapter = album.chapters && album.chapters[0];
  const startPhoto = resume ? resume.photoId : firstChapter ? firstChapter.photoId : album.albumId;
  const startPage = resume ? resume.page || 1 : 1;

  const readButton = el("button", {
    class: "btn btn-primary",
    type: "button",
    onClick: () => goRead(album.albumId, startPhoto, startPage, `#/album/${album.albumId}`),
  }, resume ? "继续阅读" : "开始阅读");

  const favButton = el("button", { class: "btn btn-ghost fav-btn", type: "button" });
  bindAccountFavorite(favButton, album.albumId);

  const facts = el("dl", { class: "album-facts" });
  const factPairs = [
    ["页数", album.pageCount ? String(album.pageCount) : "—"],
    ["章节", String(album.chapterCount || (album.chapters || []).length || 1)],
    ["上架", album.pubDate || "—"],
    ["更新", album.updateDate || "—"],
  ];
  for (const [label, value] of factPairs) {
    facts.append(el("div", {}, el("dt", { text: label }), el("dd", { text: value })));
  }

  const tags = el("p", { class: "album-tags" });
  for (const tag of (album.tags || []).slice(0, 10)) {
    tags.appendChild(el("a", { class: "tag-link", href: `#/types?tag=${encodeURIComponent(tag)}`, text: tag }));
  }

  const chaptersWrap = el("section", { class: "chapters" });
  const chapterHead = el(
    "div",
    { class: "section-head" },
    el("h2", { text: "章节" }),
    el("button", {
      class: "text-btn",
      type: "button",
      onClick: () => {
        albumDesc = !albumDesc;
        paintAlbum(album, token);
      },
    }, albumDesc ? "倒序" : "正序")
  );

  const list = el("div", { class: "chapter-list" });
  const chapters = (album.chapters || []).slice();
  if (albumDesc) chapters.reverse();
  for (const [index, chapter] of chapters.entries()) {
    const page = progressForPhoto(chapter.photoId);
    const row = el("a", {
      class: "chapter",
      href: `#/read/${album.albumId}/${chapter.photoId}/${page || 1}`,
    });
    row.appendChild(
      el("span", {
        class: "chapter-no",
        text: String(albumDesc ? chapters.length - index : index + 1).padStart(2, "0"),
      })
    );
    row.appendChild(el("span", { class: "chapter-title", text: chapter.title || `第 ${index + 1} 话` }));
    row.appendChild(
      el("span", {
        class: "chapter-progress",
        text: page ? `读到第 ${page} 页` : "",
      })
    );
    row.addEventListener("click", (event) => {
      event.preventDefault();
      goRead(album.albumId, chapter.photoId, page || 1, `#/album/${album.albumId}`);
    });
    list.appendChild(row);
  }

  chaptersWrap.append(chapterHead, list);

  const head = el(
    "div",
    { class: "album-head" },
    el("div", { class: "album-cover" }, bookCover(album, { eager: true })),
    el(
      "div",
      { class: "album-info" },
      el("p", { class: "album-authors", text: (album.authors || []).join("、") || "作者未知" }),
      el("h1", { class: "album-title", text: album.title }),
      tags,
      album.description ? el("p", { class: "album-desc", text: album.description }) : null,
      el("div", { class: "album-actions" }, readButton, bookDownloadButton(album.albumId), favButton),
      facts
    )
  );

  view.replaceChildren(el("section", { class: "album" }, head, chaptersWrap));
}

function bookDownloadButton(albumId) {
  const url = `/api/book-download/${albumId}`;
  const button = el("button", {class: "btn btn-ghost", type: "button"}, "下载");
  let request = 0;
  let completedKey = "";
  async function refresh(start = false) {
    const current = ++request;
    if (start) button.disabled = true;
    try {
      const status = await api(url, start ? { method: "POST", headers: {"Content-Type": "application/json"}, body: "{}" } : {});
      if (request !== current || !button.isConnected) return;
      const active = ["choosing", "running"].includes(status.state);
      button.disabled = active;
      if (active) {
        button.textContent = status.state === "choosing" ? "选择文件夹…" : status.chapter
          ? `下载中 · 第 ${status.chapter}/${status.chapters} 话 · ${status.page}/${status.total} 页` : "正在下载…";
        setTimeout(() => { if (button.isConnected) refresh(); }, 800);
      } else if (status.state === "done" && appInfo.downloadLibrary) {
        completedKey = status.key;
        button.textContent = "查看下载";
      } else {
        button.textContent = status.state === "error" ? "重新下载" : "下载";
        if (status.state === "error") toast(status.message, "error");
        if (current > 1 && status.state === "done") toast(`已保存 ${status.filename}`);
      }
    } catch (error) {
      if (current === request && button.isConnected) {
        button.disabled = false;
        button.textContent = "重新下载";
        toast(error.message, "error");
      }
    }
  }
  button.addEventListener("click", () => {
    if (completedKey) location.hash = `#/downloads/${completedKey}`;
    else refresh(true);
  });
  refresh();
  return button;
}

async function renderDownloads(path, token) {
  const [, , key, photoId] = path.split("/");
  if (Reader.isOpen) Reader.close(true);
  setPageHeading("下载");
  view.replaceChildren();
  try {
    if (!key) {
      const books = await api("/api/downloads");
      if (token !== renderToken) return;
      const list = el("div", {class: "chapter-list"});
      for (const book of books) {
        let last = {};
        try { last = JSON.parse(localStorage.getItem("jm.download." + book.key)) || {}; } catch (_) {}
        const chapter = book.chapters.find(c => c.photoId === last.photoId) || book.chapters[0];
        list.appendChild(el("a", {class: "chapter", href: `#/downloads/${book.key}/${chapter.photoId}`},
          el("span", {class: "chapter-title", text: book.title}),
          el("span", {class: "chapter-progress", text: book.chapters.length + " 话"})));
      }
      view.replaceChildren(books.length ? list : statusPage("还没有下载的漫画", "在漫画详情页点「下载」，完成后就能在这里阅读。"));
      return;
    }
    const book = await api(`/api/downloads/${key}`);
    if (token !== renderToken) return;
    if (!photoId) {
      setPageHeading(book.title);
      view.replaceChildren(el("a", {class: "back-link", href: "#/downloads"}, "返回下载"),
        el("div", {class: "chapter-list"}, ...book.chapters.map(ch => el("a", {
          class: "chapter", href: `#/downloads/${key}/${ch.photoId}`
        }, ch.title))));
      return;
    }
    const chapter = book.chapters.find(ch => ch.photoId === photoId);
    if (!chapter) throw new Error("下载文件中没有这一话。");
    let last = {};
    try { last = JSON.parse(localStorage.getItem("jm.download." + key)) || {}; } catch (_) {}
    await Reader.open({albumId: book.albumId, albumTitle: book.title, chapters: book.chapters,
      photoId, photoName: chapter.title, startPage: last.photoId === photoId ? last.page : 1,
      downloadKey: key, localPhoto: {...chapter, name: chapter.title, albumId: book.albumId}});
  } catch (error) {
    if (token === renderToken) view.replaceChildren(statusPage("无法打开下载", error.message,
      [el("a", {class: "btn btn-ghost", href: "#/downloads"}, "返回下载")]));
  }
}

function tagFilters(groups, params, applied) {
  const chosen = { type: new Set(params.getAll("type")), tag: new Set(params.getAll("tag")) };
  const form = el("form", { class: "tag-filters" });
  const summary = el("summary", { text: "筛选条件" });
  const panel = el("details", { open: !applied }, summary, form);

  function addGroup(title, name, choices) {
    const index = el("div", { class: "tag-index" });
    for (const [value, label] of choices) {
      const input = el("input", { type: "checkbox", name, value, checked: chosen[name].has(value) });
      index.appendChild(el("label", {}, input, label));
    }
    form.appendChild(el("section", { class: "tag-group" }, el("h2", { text: title }), index));
  }

  addGroup("大标签", "type", Object.entries(appInfo.categories));
  for (const group of groups) addGroup(group.name, "tag", group.tags.map(tag => [tag, tag]));
  const listed = new Set(groups.flatMap(group => group.tags));
  const extra = [...chosen.tag].filter(tag => !listed.has(tag));
  if (extra.length) addGroup("其他标签", "tag", extra.map(tag => [tag, tag]));

  const count = el("span", { class: "hint", role: "status" });
  const updateCount = () => { count.textContent = `已选 ${chosen.type.size} 个大标签、${chosen.tag.size} 个小标签`; };
  updateCount();
  form.addEventListener("change", event => {
    const { name, value, checked } = event.target;
    if (!chosen[name]) return;
    if (checked) chosen[name].add(value);
    else chosen[name].delete(value);
    for (const input of form.querySelectorAll("input")) {
      if (input.name === name && input.value === value) input.checked = checked;
    }
    updateCount();
  });
  const clear = el("button", { class: "text-btn", type: "button", onClick: () => {
    chosen.type.clear();
    chosen.tag.clear();
    for (const input of form.querySelectorAll("input")) input.checked = false;
    updateCount();
  } }, "清空");
  form.appendChild(el("div", { class: "filter-actions" }, el("button", { class: "btn btn-primary", type: "submit" }, "确认"), clear, count));
  form.addEventListener("submit", event => {
    event.preventDefault();
    const filter = new URLSearchParams({ applied: "1" });
    for (const [name, values] of Object.entries(chosen)) {
      for (const value of values) filter.append(name, value);
    }
    panel.open = false;
    location.hash = `#/types?${filter}`;
  });
  return panel;
}

function weeklyPicker(editions, issue) {
  const current = editions.find(edition => edition.id === issue) || (!issue && editions[0]);
  const selectedLabel = current?.number ? `第 ${current.number} 期` : current?.label || "当前期";
  const search = el("input", { type: "search", inputmode: "numeric", placeholder: "输入期号",
    "aria-label": "搜索期号", autocomplete: "off" });
  const list = el("div", { class: "weekly-issues" });
  function filter() {
    const query = search.value.trim().replace(/^第\s*|\s*期$/g, "").trim();
    const matches = editions.filter(edition => !query || (edition.number || edition.label).includes(query));
    if (/^\d+$/.test(query)) matches.sort((a, b) => Number(b.number === query) - Number(a.number === query));
    list.replaceChildren(...matches.map(edition => el("a", {
      href: `#/weekly?issue=${edition.id}`, "aria-current": current?.id === edition.id ? "page" : null,
      text: edition.label
    })));
    if (!matches.length) list.appendChild(el("p", { class: "hint", text: "没有找到这一期" }));
  }
  search.addEventListener("input", filter);
  const picker = el("details", { class: "weekly-picker", open: !issue },
    el("summary", { text: `选择期数 · ${selectedLabel}` }), search, list);
  list.addEventListener("click", event => {
    if (event.target.closest("a")) picker.open = false;
  });
  filter();
  return picker;
}

async function renderCatalog(path, params, token) {
  const weekly = path === "/weekly";
  const title = weekly ? "每周必看" : "类型";
  const applied = params.has("applied") || params.has("tag") || params.has("type");
  const issue = params.get("issue") || "";
  const page = Math.max(1, Math.min(params.has("tag") ? 60 : 80, Number(params.get("page")) || 1));
  setPageHeading(title);
  document.title = `${title} — JMComic 阅读器`;
  const controls = el("div", { class: "catalog-controls" });
  const holder = el("div", { class: "grid-holder" }, el("p", { class: "hint", text: "正在加载…" }));
  view.replaceChildren(controls, holder);
  try {
    if (!weekly) {
      const groups = await api("/api/tags");
      if (token !== renderToken) return;
      controls.appendChild(tagFilters(groups, params, applied));
      if (!applied) {
        holder.replaceChildren();
        return;
      }
    }
    const data = await api(weekly ? `/api/weekly?issue=${encodeURIComponent(issue)}` : `/api/filter?${params}`);
    if (token !== renderToken) return;
    if (weekly && data.issues.length) {
      controls.appendChild(weeklyPicker(data.issues, issue));
    }
    holder.replaceChildren(data.items.length ? cardsGrid(data.items) : statusPage("本页没有匹配的作品",
      data.hasNext ? "可查看下一页或调整筛选条件。" : "可以调整筛选条件。"));
    if (!weekly && (page > 1 || data.hasNext)) {
      holder.appendChild(pager(page, data.hasNext, next => {
        const nextParams = new URLSearchParams(params);
        nextParams.set("page", String(next));
        location.hash = `#/types?${nextParams}`;
      }));
    }
  } catch (error) {
    if (token !== renderToken) return;
    holder.replaceChildren(statusPage("加载失败", error.message, [
      el("button", { class: "btn btn-primary", type: "button", onClick: route }, "重试"),
      el("button", { class: "btn btn-ghost", type: "button", onClick: openSettings }, "选择线路"),
    ]));
  }
}

async function saveAccount(patch) {
  const previous = state.settings;
  state.settings = { ...previous, ...patch };
  if (!await flushState()) {
    state.settings = previous;
    return false;
  }
  homeCache.clear();
  albumCache.clear();
  $("foot-domain").textContent = state.settings.domain;
  updateAccountLink();
  return true;
}

function renderAccount() {
  setPageHeading("账号");
  document.title = "账号 — JMComic 阅读器";
  const form = el("form", { class: "account-form" });
  view.replaceChildren(form);
  const params = new URLSearchParams(location.hash.split("?")[1] || "");
  if (state.settings.cookie && !params.has("login")) {
    const logout = el("button", { class: "btn btn-ghost", type: "button" }, "退出本机账号");
    logout.addEventListener("click", async () => {
      logout.disabled = true;
      if (await saveAccount({ cookie: "", accountName: "" }) && form.isConnected) renderAccount();
      logout.disabled = false;
    });
    form.append(el("p", { text: state.settings.accountName || "已使用站点 Cookie" }),
      el("p", { class: "hint", text: state.settings.domain }), logout);
    return;
  }
  const username = el("input", { name: "username", autocomplete: "username", required: true, maxlength: 100 });
  const password = el("input", { name: "password", type: "password", autocomplete: "current-password", required: true });
  const button = el("button", { class: "btn btn-primary", type: "submit" }, "登录");
  const feedback = el("p", { class: "hint", role: "status" });
  const domain = state.settings.domain;
  form.append(el("p", { class: "hint", text: `登录站点 · ${domain}` }),
    el("label", { class: "field" }, el("span", { text: "账号" }), username),
    el("label", { class: "field" }, el("span", { text: "密码" }), password),
    button, feedback);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (button.disabled) return;
    button.disabled = true;
    feedback.textContent = "正在登录…";
    const name = username.value.trim();
    try {
      const result = await api("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: name, password: password.value, domain }) });
      password.value = "";
      if (!form.isConnected || domain !== state.settings.domain) return;
      if (await saveAccount({ cookie: result.cookie, accountName: name })) {
        const back = params.get("back") || "";
        if (/^#\/(?:shelf(?:\?|$)|album\/\d+$)/.test(back)) location.hash = back;
        else if (params.has("login")) location.hash = "#/account";
        else renderAccount();
      }
      else feedback.textContent = "无法保存登录会话，请重试。";
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

function updateLineInput() {
  const line = $("set-line").value;
  const field = $("set-domain");
  if (!["custom", "auto"].includes(line)) field.value = line;
}

function renderOnboarding() {
  setPageHeading("首次设置");
  document.title = "首次设置 — JMComic 阅读器";
  const settings = state.settings;
  const site = el("input", { required: true, value: settings.domain, placeholder: "粘贴站点首页网址",
    spellcheck: "false", autocomplete: "off" });
  function choices(name, title, selected, options) {
    return el("fieldset", { class: "setup-choices" }, el("legend", { text: title }),
      ...options.map(([value, label]) => el("label", {},
        el("input", { type: "radio", name, value, checked: value === selected }), label)));
  }
  const user = el("input", { autocomplete: "username", name: "username", maxlength: 100 });
  const password = el("input", { autocomplete: "current-password", type: "password", name: "password" });
  const login = el("button", { type: "submit", value: "login", class: "btn btn-primary" }, "登录并继续");
  const skip = el("button", { type: "submit", value: "skip", class: "btn btn-ghost" }, "跳过登录");
  const feedback = el("p", { class: "hint", role: "status" });
  const form = el("form", { class: "setup-form" },
    el("label", { class: "field" }, el("span", { text: "站点网址" }), site),
    choices("mode", "阅读模式", settings.mode || "double", [["single", "单页"], ["double", "双页"], ["scroll", "滚动"]]),
    choices("direction", "翻页方向", settings.direction || "ltr", [["ltr", "中文式 · 从左到右"], ["rtl", "日漫式 · 从右到左"]]),
    choices("downloadFormat", "下载格式", settings.downloadFormat || "jpg", [["jpg", "JPG 图片（按章节保存）"], ["cbz", "CBZ 漫画文件"]]),
    el("h2", { text: "站点账号（可选）" }),
    el("label", { class: "field" }, el("span", { text: "账号" }), user),
    el("label", { class: "field" }, el("span", { text: "密码" }), password),
    el("div", { class: "filter-actions" }, login, skip), feedback);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (login.disabled) return;
    const signIn = event.submitter?.value !== "skip";
    const username = user.value.trim();
    if (signIn && (!username || !password.value)) {
      feedback.textContent = "请输入账号和密码，或选择「跳过登录」。";
      return;
    }
    login.disabled = skip.disabled = true;
    feedback.textContent = signIn ? "正在登录…" : "正在保存…";
    try {
      await applySourceSettings({ domain: site.value.trim(), mode: form.elements.mode.value,
        direction: form.elements.direction.value, downloadFormat: form.elements.downloadFormat.value, onboardingComplete: !signIn });
      if (signIn) {
        const result = await api("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username, password: password.value, domain: state.settings.domain }) });
        await applySourceSettings({ cookie: result.cookie, accountName: username, onboardingComplete: true });
      }
      password.value = "";
      await route();
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      login.disabled = skip.disabled = false;
    }
  });
  view.replaceChildren(form);
}

function renderSourceSetup() {
  setPageHeading("连接书库");
  document.title = "连接书库 — JMComic 阅读器";
  const field = el("input", { required: true, placeholder: "粘贴站点首页网址", autocomplete: "off",
    spellcheck: "false", "aria-label": "站点网址" });
  const submit = el("button", { type: "submit", class: "btn btn-primary" }, "连接书库");
  const message = el("p", { class: "hint", role: "status", text: "填写兼容站点的网址后即可浏览。" });
  const form = el("form", { class: "account-form" }, el("label", { class: "field" }, el("span", { text: "站点网址" }), field), submit, message);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    submit.disabled = true;
    try {
      await applySourceSettings({ domain: field.value.trim() });
      await route();
    } catch (error) {
      message.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });
  view.replaceChildren(form);
}

function entryChoice(group, label, row, selected, fastest, pending) {
  const input = el("input", {
    type: "radio", name: group, value: row?.value ?? "", "aria-label": label,
    checked: !!row && row.value === selected, disabled: !row,
  });
  const reasons = { dns: "域名解析失败", timeout: "超时", tls: "TLS 失败", proxy: "代理失败", network: "连接失败",
    shunt: "切换失败", parse: "内容无效", cloudflare: "站点拦截", forbidden: "访问受限", rate: "请求受限" };
  const timing = pending ? "测速中" : !row ? "不可用" : row.ms == null ? reasons[row.kind] || "未测通"
    : `${row.value === fastest ? "最快 · " : ""}${row.ms} ms`;
  return el("label", { class: "entry-choice" + (input.checked ? " selected" : "") + (input.disabled ? " unavailable" : ""),
    title: row?.error || row?.label || label }, input,
    el("span", { class: "entry-choice-name", text: label }),
    el("small", { class: "entry-timing", text: timing }));
}

async function renderEntrySelection(token) {
  setPageHeading("选择线路和图源");
  document.title = "选择线路和图源 — JMComic 阅读器";
  const numbers = ["一", "二", "三", "四"];
  const lines = el("fieldset", { class: "entry-options" });
  const images = el("fieldset", { class: "entry-options" });
  const imageOrigins = [];
  const enter = el("button", { class: "btn entry-enter", type: "submit", disabled: true }, "确认进入");
  const feedback = el("p", { class: "hint", role: "status", text: "正在读取官网分流并测速…" });
  const retry = el("button", { class: "text-btn", type: "button", onClick: route }, "重新测速");
  const offline = appInfo.downloadLibrary ? el("a", { class: "text-btn", href: "#/downloads" }, "打开下载") : null;
  const form = el("form", { class: "entry-form" }, el("div", { class: "entry-columns" }, lines, images),
    feedback, el("div", { class: "filter-actions" }, enter, retry, offline));

  function paintLines(rows = [], pending = false) {
    const fastest = rows.find(row => row.ms != null)?.value;
    const selected = fastest ?? rows[0]?.value;
    const byId = new Map(rows.map(row => [row.value, row]));
    const choices = numbers.map((num, i) => entryChoice("shunt", "分流" + num, byId.get(String(i + 1)), selected, fastest, pending));
    for (const row of rows.filter(row => !["1", "2", "3", "4"].includes(row.value))) {
      choices.push(entryChoice("shunt", row.label, row, selected, fastest, false));
    }
    lines.replaceChildren(el("legend", { text: "官网分流" }), ...choices);
  }

  function paintImages(rows = [], pending = false) {
    const fastest = rows.find(row => row.ms != null)?.value;
    const byOrigin = new Map(rows.map(row => [row.value, row]));
    for (const origin of [...byOrigin.keys()].sort((a, b) => a.localeCompare(b, "en", { numeric: true }))) {
      if (!imageOrigins.includes(origin)) imageOrigins.push(origin);
    }
    const choices = Array.from({ length: Math.max(3, imageOrigins.length) }, (_, i) =>
      entryChoice("imageSource", "图源" + (numbers[i] || String(i + 1)),
        byOrigin.get(imageOrigins[i]), fastest, fastest, pending));
    if (!pending && fastest == null) {
      choices.push(entryChoice("imageSource", "跟随站点原图", { value: "", ms: null }, "", undefined, false));
    }
    images.replaceChildren(el("legend", { text: "图片来源" }), ...choices);
  }

  paintLines([], true);
  paintImages([], true);
  view.replaceChildren(form);

  let sequence = 0;
  async function testImages() {
    const request = ++sequence;
    enter.disabled = true;
    paintImages([], true);
    feedback.textContent = "正在测试图源…";
    try {
      const result = await api(`/api/entry/images?line=${encodeURIComponent(form.elements.shunt.value)}`);
      if (request !== sequence || token !== renderToken) return;
      paintImages(result.sources);
      feedback.textContent = result.sources.some(row => row.ms != null) ? "" : "图源测速失败，可使用站点原图或重新测速。";
    } catch (error) {
      if (request !== sequence || token !== renderToken) return;
      paintImages();
      feedback.textContent = error.message;
    }
    enter.disabled = false;
  }
  form.addEventListener("change", () => {
    for (const label of form.querySelectorAll(".entry-choice")) label.classList.toggle("selected", label.querySelector("input").checked);
  });
  lines.addEventListener("change", testImages);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (enter.disabled) return;
    const shunt = form.elements.shunt.value;
    const imageSource = form.elements.imageSource.value;
    enter.disabled = lines.disabled = images.disabled = retry.disabled = true;
    try {
      await applySourceSettings({ shunt, imageSource, autoRoute: false });
      entryConfirmed = true;
      await route();
    } catch (error) {
      feedback.textContent = error.message;
      enter.disabled = lines.disabled = images.disabled = retry.disabled = false;
    }
  });
  try {
    const rows = await api("/api/entry/lines");
    if (token !== renderToken) return;
    paintLines(rows);
    if (rows.length) await testImages();
    else {
      paintImages();
      images.disabled = true;
      feedback.textContent = "请检查站点网址后重新测速。";
    }
  } catch (error) {
    if (token === renderToken) {
      paintLines();
      paintImages();
      images.disabled = true;
      feedback.textContent = error.message;
    }
  }
}

async function applySourceSettings(patch) {
  if (saveTimer) await flushState();
  await flushChain;
  const updated = await api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) });
  if (updated.settings.domain !== state.settings.domain || updated.settings.proxy !== state.settings.proxy ||
      JSON.stringify(updated.settings.lines) !== JSON.stringify(state.settings.lines)) {
    entryConfirmed = false;
  }
  ++renderToken;
  if (Reader.isOpen && !entryConfirmed) Reader.close(true);
  state = updated;
  homeCache.clear();
  albumCache.clear();
  homePage = 1;
  if (!state.settings.domain) $("search-input").value = "";
  showRecentSearches();
  updateAccountLink();
  $("foot-domain").textContent = state.settings.domain;
}

// ---- settings sheet ---------------------------------------------------------

function fillSettings() {
  const s = state.settings;
  const lines = s.lines || [];
  $("set-line").replaceChildren(
    el("option", { value: "auto", text: "自动切换已填写的网址" }),
    ...lines.map(domain => el("option", { value: domain, text: domain })),
    el("option", { value: "custom", text: "自定义域名" })
  );
  $("set-line").value = s.autoRoute !== false ? "auto" : lines.includes(s.domain) ? s.domain : "custom";
  $("set-domain").value = s.domain || "";
  $("set-lines").value = lines.filter(line => line !== s.domain).join("\n");
  updateLineInput();
  $("set-proxy").value = s.proxy || "";
  $("set-cookie").value = s.cookie || "";
  $("set-direction").value = s.direction === "rtl" ? "rtl" : "ltr";
  $("set-download-format").value = s.downloadFormat || "jpg";
  $("set-mode").value = ["double", "single", "scroll"].includes(s.mode) ? s.mode : "double";
  $("set-cover").checked = s.coverAlone !== false;
  $("conn-status").textContent = "";
  $("conn-status").className = "conn-status";
  $("about-version").textContent = appInfo.version || "1.0.0";
}

async function openSettings() {
  fillSettings();
  $("sheet").hidden = false;
  $("scrim").hidden = false;
  document.body.classList.add("sheet-open");
  window.setTimeout(() => $(state.settings.domain ? "set-line" : "set-domain").focus(), 30);
  if (!state.settings.domain) {
    $("cache-info").textContent = "尚未连接站点";
    $("clear-cache").disabled = true;
    return;
  }
  $("clear-cache").disabled = false;
  try {
    const cache = await api("/api/cache");
    $("cache-info").textContent = `${cache.files} 个文件，占用 ${formatBytes(cache.bytes)}${cache.active ? "（有下载任务在跑）" : ""}`;
  } catch (_) {
    $("cache-info").textContent = "读不到缓存信息";
  }
}

function closeSettings() {
  $("sheet").hidden = true;
  $("scrim").hidden = true;
  document.body.classList.remove("sheet-open");
}

async function testConnection() {
  const button = $("test-conn");
  const status = $("conn-status");
  const domain = $("set-domain").value.trim();
  const proxy = $("set-proxy").value.trim();
  if (!state.settings.domain || !domain) {
    status.textContent = "请先填写并保存站点网址。";
    return;
  }
  button.disabled = true;
  status.textContent = "正在连接…";
  status.className = "conn-status";
  try {
    const data = await api(`/api/health?domain=${encodeURIComponent(domain)}&proxy=${encodeURIComponent(proxy)}`);
    if (data.ok) {
      status.textContent = `连接正常，${data.latencyMs} ms`;
      status.className = "conn-status ok";
    } else {
      status.textContent = data.message || `连接失败${data.status ? `（${data.status}）` : ""}`;
      status.className = "conn-status bad";
    }
  } catch (error) {
    status.textContent = error.message;
    status.className = "conn-status bad";
  } finally {
    button.disabled = false;
  }
}

async function saveSettings() {
  const domain = $("set-domain").value.trim();
  const cookie = $("set-cookie").value.trim();
  const next = {
    ...state.settings,
    domain,
    lines: $("set-lines").value.split(/\r?\n/).map(line => line.trim()).filter(Boolean),
    autoRoute: $("set-line").value === "auto",
    proxy: $("set-proxy").value.trim(),
    cookie,
    accountName: cookie === state.settings.cookie ? state.settings.accountName : "",
    direction: $("set-direction").value,
    mode: $("set-mode").value,
    downloadFormat: $("set-download-format").value,
    coverAlone: $("set-cover").checked,
  };
  try {
    await applySourceSettings(next);
  } catch (error) {
    toast(error.message, "error");
    return;
  }
  closeSettings();
  toast("设置已保存。");
  if (!Reader.isOpen) await route();
}

async function clearCache() {
  const button = $("clear-cache");
  button.disabled = true;
  try {
    const data = await api("/api/cache", { method: "POST" });
    toast(`已清理 ${data.removed} 个缓存文件。`);
    const cache = await api("/api/cache");
    $("cache-info").textContent = `${cache.files} 个文件，占用 ${formatBytes(cache.bytes)}`;
  } catch (error) {
    toast(error.message || "清理失败。", "error");
  } finally {
    button.disabled = false;
  }
}

// ---- boot -------------------------------------------------------------------

boot();
