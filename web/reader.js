import {
  buildUnits,
  unitIndexForPage,
  visualPages,
  singleSide,
} from "./spread.mjs";

const $ = (id) => document.getElementById(id);
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const ZOOM_LEVELS = [1, 1.25, 1.5, 2, 3];
const prefersReducedMotion = () =>
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export const Reader = {
  app: null,
  els: {},
  ctx: null,
  photo: null,
  units: [],
  ui: 0,
  page: 0,
  mode: "double",
  direction: "ltr",
  nativeFullscreen: false,
  fullscreenBusy: false,
  coverAlone: true,
  swap: false,
  zoom: 1,
  panX: 0,
  panY: 0,
  isOpen: false,
  helpOpen: false,
  jumpOpen: false,
  chromeTimer: 0,
  downloadTimer: 0,
  scrollSaveAt: 0,
  loadToken: 0,
  preloads: new Set(),
  scrollHandler: null,
  drag: null,
  keyHandler: null,
  wheelAt: 0,
  moveAt: 0,
  serverStartPage: 1,
  scrollBuiltFor: null,

  init(app) {
    this.app = app;
    this.els = {
      root: $("reader"),
      stage: $("reader-stage"),
      spread: $("spread"),
      scroll: $("reader-scroll"),
      slots: {
        left: document.querySelector('.page-slot[data-slot="left"]'),
        right: document.querySelector('.page-slot[data-slot="right"]'),
      },
      album: $("reader-album"),
      title: $("reader-title"),
      back: $("reader-back"),
      close: $("reader-close"),
      helpBtn: $("reader-help-btn"),
      help: $("reader-help"),
      helpClose: $("reader-help-close"),
      fullBtn: $("reader-full-btn"),
      prev: $("reader-prev"),
      next: $("reader-next"),
      slider: $("reader-slider"),
      pages: $("reader-pages"),
      percent: $("reader-percent"),
      mode: $("reader-mode"),
      dir: $("reader-dir"),
      cover: $("reader-cover"),
      swap: $("reader-swap"),
      zoom: $("reader-zoom"),
      download: $("reader-download"),
      zoneLeft: $("reader-zone-left"),
      zoneRight: $("reader-zone-right"),
      end: $("reader-end"),
      endTitle: $("reader-end-title"),
      nextChapter: $("reader-next-chapter"),
      endBack: $("reader-end-back"),
      error: $("reader-error"),
      errorTitle: $("reader-error-title"),
      errorMessage: $("reader-error-message"),
      errorRetry: $("reader-error-retry"),
      errorSettings: $("reader-error-settings"),
      errorBack: $("reader-error-back"),
      jump: $("reader-jump"),
      jumpForm: $("reader-jump-form"),
      jumpInput: $("reader-jump-input"),
      jumpCancel: $("reader-jump-cancel"),
    };
    this.bind();
  },

  bind() {
    const e = this.els;
    e.back.addEventListener("click", () => this.close(false, true));
    e.close.addEventListener("click", () => this.close());
    e.endBack.addEventListener("click", () => this.close(false, true));
    e.errorBack.addEventListener("click", () => this.close(false, true));
    e.helpBtn.addEventListener("click", () => this.toggleHelp());
    e.helpClose.addEventListener("click", () => this.closeHelp());
    e.fullBtn.addEventListener("click", () => this.toggleFullscreen());
    e.prev.addEventListener("click", () => this.prev());
    e.next.addEventListener("click", () => this.next());
    e.mode.addEventListener("click", () => this.cycleMode());
    e.dir.addEventListener("click", () => this.toggleDirection());
    e.cover.addEventListener("click", () => this.toggleCoverAlone());
    e.swap.addEventListener("click", () => this.toggleSwap());
    e.zoom.addEventListener("click", () => this.cycleZoom());
    e.download.addEventListener("click", () => this.startDownload());
    e.errorRetry.addEventListener("click", () => this.load());
    e.errorSettings.addEventListener("click", () => this.app.openSettings());
    e.jumpCancel.addEventListener("click", () => this.closeJump());
    e.jumpForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const value = Number(e.jumpInput.value || 1);
      this.closeJump();
      this.seekToPage(value);
    });
    e.nextChapter.addEventListener("click", () => this.goNextChapter());

    e.slider.addEventListener("input", () => {
      const value = Number(e.slider.value || 1);
      this.updatePageLabel(this.pageFromValue(value));
    });
    e.slider.addEventListener("change", () => {
      this.seekToPage(Number(e.slider.value || 1));
    });

    e.zoneLeft.addEventListener("click", () => {
      if (this.helpOpen || this.jumpOpen) return;
      this.showChrome();
      if (this.direction === "rtl" && !this.swap) this.next();
      else if (this.direction === "rtl" && this.swap) this.prev();
      else if (this.direction === "ltr" && !this.swap) this.prev();
      else this.next();
    });
    e.zoneRight.addEventListener("click", () => {
      if (this.helpOpen || this.jumpOpen) return;
      this.showChrome();
      if (this.direction === "rtl" && !this.swap) this.prev();
      else if (this.direction === "rtl" && this.swap) this.next();
      else if (this.direction === "ltr" && !this.swap) this.next();
      else this.prev();
    });

    e.stage.addEventListener(
      "wheel",
      (event) => {
        if (!this.isOpen || this.helpOpen || this.jumpOpen) return;
        if (event.ctrlKey) {
          event.preventDefault();
          this.adjustZoom(event.deltaY < 0 ? 0.15 : -0.15);
          return;
        }
        if (this.mode === "scroll") return;
        event.preventDefault();
        const now = performance.now();
        if (now - this.wheelAt < 170) return;
        this.wheelAt = now;
        if (event.deltaY > 0) this.next();
        else if (event.deltaY < 0) this.prev();
      },
      { passive: false }
    );

    e.stage.addEventListener("pointerdown", (event) => {
      if (this.zoom <= 1 || this.mode === "scroll") return;
      if (event.button !== 0) return;
      this.drag = {
        x: event.clientX,
        y: event.clientY,
        panX: this.panX,
        panY: this.panY,
        moved: false,
        id: event.pointerId,
      };
      try {
        e.stage.setPointerCapture(event.pointerId);
      } catch (_) {}
    });
    e.stage.addEventListener("pointermove", (event) => {
      if (!this.drag) return;
      const dx = event.clientX - this.drag.x;
      const dy = event.clientY - this.drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) this.drag.moved = true;
      this.panX = this.drag.panX + dx;
      this.panY = this.drag.panY + dy;
      this.applyZoom();
    });
    e.stage.addEventListener("pointerup", (event) => {
      if (!this.drag) return;
      const moved = this.drag.moved;
      this.drag = null;
      try {
        e.stage.releasePointerCapture(event.pointerId);
      } catch (_) {}
      if (!moved && this.zoom > 1) this.toggleChrome();
    });
    e.stage.addEventListener("dblclick", () => {
      if (this.zoom > 1) this.setZoom(1);
    });

    let lastMove = 0;
    e.stage.addEventListener("mousemove", () => {
      const now = performance.now();
      if (now - lastMove < 120) return;
      lastMove = now;
      this.showChrome();
    });

    document.querySelectorAll(".reader-top, .reader-bottom").forEach((node) => {
      node.addEventListener("mouseenter", () => {
        clearTimeout(this.chromeTimer);
        this.els.root.classList.remove("chrome-hidden");
      });
      node.addEventListener("mouseleave", () => this.scheduleChromeHide());
    });

    document.addEventListener("fullscreenchange", () => {
      this.els.fullBtn.textContent = document.fullscreenElement ? "退出全屏" : "全屏";
    });
  },

  // ---- lifecycle ------------------------------------------------------------

  async open(ctx) {
    this.ctx = ctx;
    this.isOpen = true;
    this.photo = null;
    this.units = [];
    this.ui = 0;
    this.page = 0;
    this.preloads.clear();
    this.scrollBuiltFor = null;
    clearInterval(this.downloadTimer);
    this.downloadTimer = 0;
    this.loadToken += 1;
    this.zoom = 1;
    this.panX = 0;
    this.panY = 0;
    this.applyZoom();

    const state = this.app.getState() || { settings: {}, perAlbum: {} };
    const prefs = {
      ...(state.settings || {}),
      ...((state.perAlbum && state.perAlbum[ctx.albumId]) || {}),
    };
    this.mode = ["double", "single", "scroll"].includes(prefs.mode) ? prefs.mode : "double";
    this.direction = prefs.direction === "rtl" ? "rtl" : "ltr";
    this.coverAlone = prefs.coverAlone !== false;
    this.swap = Boolean(prefs.swap);

    const e = this.els;
    e.root.hidden = false;
    e.root.setAttribute("aria-hidden", "false");
    e.root.classList.remove("chrome-hidden", "is-zoomed", "mode-scroll", "mode-single");
    e.root.classList.toggle("mode-scroll", this.mode === "scroll");
    e.root.classList.toggle("mode-single", this.mode === "single");
    document.body.classList.add("reading");
    e.album.textContent = ctx.albumTitle || "";
    e.title.textContent = ctx.photoName || "正在载入";
    this.closeHelp();
    this.closeJump();
    this.hideEnd();
    this.hideError();
    this.showLoading();
    this.updateModeLabels();
    this.showChrome();
    this.bindKeys();
    await this.load();
    e.stage.focus?.();
  },

  async load() {
    if (!this.ctx || !this.isOpen) return;
    const token = ++this.loadToken;
    this.hideError();
    this.showLoading();
    try {
      const photo = await this.app.api(`/api/photo/${this.ctx.photoId}`);
      if (token !== this.loadToken || !this.isOpen) return;
      if (!photo || !photo.total) throw new Error("这一话没有可读的图片。");
      this.photo = photo;
      this.ctx.photo = photo;
      this.ctx.albumId = photo.albumId || this.ctx.albumId;
      if (photo.name) {
        this.ctx.photoName = photo.name;
        this.els.title.textContent = photo.name;
      }
      const state = this.app.getState() || {};
      const explicitMode = state.perAlbum && state.perAlbum[this.ctx.albumId] && state.perAlbum[this.ctx.albumId].mode;
      if (!explicitMode && photo.longStrip && this.mode !== "scroll") {
        this.mode = "scroll";
        this.els.root.classList.add("mode-scroll");
        this.els.root.classList.remove("mode-single");
        this.updateModeLabels();
        this.app.toast("这章是长条漫，已切到纵向滚动。");
      }
      const saved = (state.progress && state.progress[photo.photoId]) || 1;
      const requested = Number(this.ctx.startPage || saved || 1);
      this.serverStartPage = clamp(requested, 1, photo.total);
      this.rebuildUnits(this.serverStartPage - 1);
      this.els.slider.max = String(photo.total);
      this.updateDownload(false);
      this.render();
    } catch (error) {
      if (token !== this.loadToken) return;
      this.showError(error);
    }
  },

  close(silent = false, toDetail = false) {
    if (!this.isOpen) return;
    this.isOpen = false;
    this.loadToken += 1;
    clearTimeout(this.chromeTimer);
    clearInterval(this.downloadTimer);
    this.unbindKeys();
    this.closeHelp();
    this.closeJump();
    this.hideEnd();
    if (this.els.scroll && this.scrollHandler) {
      this.els.scroll.removeEventListener("scroll", this.scrollHandler);
      this.scrollHandler = null;
    }
    if (this.nativeFullscreen || document.fullscreenElement) this.setFullscreen(false);
    this.els.root.hidden = true;
    this.els.root.setAttribute("aria-hidden", "true");
    document.body.classList.remove("reading");
    if (!silent) this.app.onReaderClose(this.ctx, toDetail);
  },

  // ---- rendering ------------------------------------------------------------

  showLoading() {
    this.els.spread.hidden = false;
    this.els.scroll.hidden = true;
    this.els.end.hidden = true;
    for (const side of ["left", "right"]) {
      const slot = this.els.slots[side];
      slot.querySelector(".page-frame").innerHTML = "";
      slot.querySelector(".page-state").textContent = "正在打开";
      slot.classList.remove("empty", "single");
    }
    this.els.pages.textContent = "正在打开";
    this.els.percent.textContent = "";
    this.els.slider.disabled = true;
  },

  rebuildUnits(anchorPage = this.page) {
    if (!this.photo) return;
    const total = this.photo.total;
    const page = clamp(Number(anchorPage) || 0, 0, Math.max(0, total - 1));
    this.units =
      this.mode === "single"
        ? Array.from({ length: total }, (_, index) => [index])
        : buildUnits(total, this.coverAlone);
    this.ui = unitIndexForPage(this.units, page);
    this.page = this.units[this.ui] ? this.units[this.ui][0] : page;
  },

  render() {
    if (!this.photo || !this.units.length) return;
    this.els.slider.disabled = false;
    this.els.root.classList.toggle("mode-scroll", this.mode === "scroll");
    this.els.root.classList.toggle("mode-single", this.mode === "single");
    if (this.mode === "scroll") this.renderScroll();
    else this.renderSpread();
    this.recordProgress();
  },

  renderSpread() {
    this.els.spread.hidden = false;
    this.els.scroll.hidden = true;
    this.els.end.hidden = true;
    this.ui = clamp(this.ui, 0, this.units.length - 1);
    const unit = this.units[this.ui];
    if (!unit) return;
    this.page = unit[0];
    this.els.spread.classList.toggle("single", unit.length === 1);

    const sides = ["left", "right"];
    for (const side of sides) this.clearSlot(this.els.slots[side]);

    if (this.mode === "single") {
      this.mountPage(this.els.slots.left, unit[0]);
      this.els.slots.right.classList.add("empty");
    } else if (unit.length === 2) {
      const visual = visualPages(unit, this.direction, this.swap);
      this.mountPage(this.els.slots.left, visual[0]);
      this.mountPage(this.els.slots.right, visual[1]);
    } else {
      const side = singleSide(this.direction, this.swap);
      this.mountPage(this.els.slots[side], unit[0]);
      this.els.slots[side === "left" ? "right" : "left"].classList.add("empty");
    }
    this.els.spread.classList.toggle("zoomed", this.zoom > 1);
    this.els.root.classList.toggle("is-zoomed", this.zoom > 1);
    this.applyZoom();
    this.updateProgressUI(unit);
    this.updateModeLabels();
    this.prefetchAround();
  },

  clearSlot(slot) {
    slot.classList.remove("empty", "single");
    slot.querySelector(".page-frame").innerHTML = "";
    const state = slot.querySelector(".page-state");
    state.textContent = "";
    state.classList.remove("has-error");
  },

  imageUrl(index) {
    return `/api/image/${this.photo.photoId}/${index + 1}`;
  },

  mountPage(slot, index, bust = false) {
    const frame = slot.querySelector(".page-frame");
    const state = slot.querySelector(".page-state");
    frame.innerHTML = "";
    state.classList.remove("has-error");
    state.textContent = `${index + 1}`;
    slot.classList.remove("empty");
    const img = document.createElement("img");
    img.className = "page-img";
    img.alt = `第 ${index + 1} 页`;
    img.decoding = "async";
    img.draggable = false;
    img.fetchPriority = "high";
    img.src = this.imageUrl(index) + (bust ? `?r=${Date.now()}` : "");
    img.addEventListener("load", () => {
      img.classList.add("loaded");
      state.textContent = "";
    });
    img.addEventListener("error", () => {
      img.remove();
      state.textContent = "";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "page-retry";
      button.textContent = "载入失败，重试";
      button.addEventListener("click", () => this.mountPage(slot, index, true));
      state.classList.add("has-error");
      state.appendChild(button);
    });
    frame.appendChild(img);
  },

  updatePageLabel(pageIndex) {
    if (!this.photo) return;
    const total = this.photo.total;
    const unit = this.units.find((candidate) => candidate.includes(pageIndex));
    if (unit && unit.length === 2) {
      this.els.pages.textContent = `第 ${unit[0] + 1}–${unit[1] + 1} 页 / 共 ${total} 页`;
      this.els.percent.textContent = `${Math.round(((unit[1] + 1) / total) * 100)}%`;
    } else {
      this.els.pages.textContent = `第 ${pageIndex + 1} 页 / 共 ${total} 页`;
      this.els.percent.textContent = `${Math.round(((pageIndex + 1) / total) * 100)}%`;
    }
    this.els.slider.value = String(this.pageFromValue(pageIndex + 1));
  },

  pageFromValue(value) {
    const total = this.photo ? this.photo.total : 1;
    return clamp(Number(value), 1, total) - 1;
  },

  updateProgressUI(unit = null) {
    if (!this.photo) return;
    const total = this.photo.total;
    if (this.mode === "scroll" || !unit) {
      this.els.pages.textContent = `第 ${this.page + 1} 页 / 共 ${total} 页`;
      this.els.percent.textContent = `${Math.round(((this.page + 1) / total) * 100)}%`;
      this.els.slider.value = String(this.page + 1);
      return;
    }
    if (unit.length === 2) {
      this.els.pages.textContent = `第 ${unit[0] + 1}–${unit[1] + 1} 页 / 共 ${total} 页`;
      this.els.percent.textContent = `${Math.round(((unit[1] + 1) / total) * 100)}%`;
      this.els.slider.value = String(unit[0] + 1);
    } else {
      this.els.pages.textContent = `第 ${unit[0] + 1} 页 / 共 ${total} 页`;
      this.els.percent.textContent = `${Math.round(((unit[0] + 1) / total) * 100)}%`;
      this.els.slider.value = String(unit[0] + 1);
    }
  },

  updateModeLabels() {
    const e = this.els;
    const leftAdvances = (this.direction === "rtl") !== this.swap;
    e.zoneLeft.setAttribute("aria-label", leftAdvances ? "下一页" : "上一页");
    e.zoneRight.setAttribute("aria-label", leftAdvances ? "上一页" : "下一页");
    e.mode.textContent = this.mode === "double" ? "双页" : this.mode === "single" ? "单页" : "滚动";
    e.dir.textContent = this.direction === "rtl" ? "右→左" : "左→右";
    e.cover.textContent = this.coverAlone ? "首页单页" : "连续拼页";
    e.cover.classList.toggle("is-on", this.coverAlone);
    e.swap.classList.toggle("is-on", this.swap);
    e.zoom.textContent = this.zoom === 1 ? "适应高度" : `${Math.round(this.zoom * 100)}%`;
  },

  prefetchAround() {
    if (!this.photo) return;
    const total = this.photo.total;
    const targets = [this.ui, this.ui + 1, this.ui + 2, this.ui - 1];
    for (const index of targets) {
      const unit = this.units[index];
      if (!unit) continue;
      for (const page of unit) {
        if (page < 0 || page >= total) continue;
        const url = this.imageUrl(page);
        if (this.preloads.has(url)) continue;
        this.preloads.add(url);
        const img = new Image();
        img.src = url;
        if (img.decode) img.decode().catch(() => {});
      }
    }
    if (this.preloads.size > 48) {
      const first = this.preloads.values().next().value;
      if (first) this.preloads.delete(first);
    }
  },

  // ---- navigation -----------------------------------------------------------

  next() {
    if (!this.photo) return;
    if (this.mode === "scroll") {
      const scroll = this.els.scroll;
      if (scroll.scrollTop + scroll.clientHeight >= scroll.scrollHeight - 48) {
        this.showEnd();
        return;
      }
      scroll.scrollBy({
        top: scroll.clientHeight * 0.88,
        behavior: prefersReducedMotion() ? "auto" : "smooth",
      });
      return;
    }
    if (this.ui + 1 < this.units.length) {
      this.ui += 1;
      this.resetPan();
      this.render();
    } else {
      this.showEnd();
    }
  },

  prev() {
    if (!this.photo) return;
    if (this.mode === "scroll") {
      this.els.scroll.scrollBy({
        top: -this.els.scroll.clientHeight * 0.88,
        behavior: prefersReducedMotion() ? "auto" : "smooth",
      });
      return;
    }
    if (this.ui > 0) {
      this.ui -= 1;
      this.resetPan();
      this.render();
    }
  },

  seekToPage(page1) {
    if (!this.photo) return;
    const page = clamp(Number(page1) || 1, 1, this.photo.total) - 1;
    this.page = page;
    if (this.mode === "scroll") {
      this.scrollToPage(page);
      this.updateProgressUI();
      this.recordProgress();
      return;
    }
    this.ui = unitIndexForPage(this.units, page);
    this.resetPan();
    this.render();
  },

  scrollToPage(page) {
    const el = this.els.scroll.querySelector(`[data-index="${page}"]`);
    if (el) {
      this.els.scroll.scrollTop = Math.max(0, el.offsetTop - 12);
    }
  },

  showEnd() {
    if (!this.photo) return;
    const e = this.els;
    e.end.hidden = false;
    e.endTitle.textContent = this.ctx.photoName || "本话读完了";
    const chapters = (this.ctx.chapters || []).filter((item) => item.photoId);
    const index = chapters.findIndex((item) => String(item.photoId) === String(this.photo.photoId));
    const hasNext = index >= 0 && index + 1 < chapters.length;
    e.nextChapter.hidden = !hasNext;
    clearTimeout(this.chromeTimer);
  },

  hideEnd() {
    this.els.end.hidden = true;
    this.scheduleChromeHide();
  },

  goNextChapter() {
    const chapters = (this.ctx.chapters || []).filter((item) => item.photoId);
    const index = chapters.findIndex((item) => String(item.photoId) === String(this.photo?.photoId));
    if (index < 0 || index + 1 >= chapters.length) return;
    const next = chapters[index + 1];
    this.app.openChapter(this.ctx.albumId, next.photoId);
  },

  // ---- modes and preferences ------------------------------------------------

  cycleMode() {
    if (!this.photo) return;
    const anchor = this.page;
    this.mode = this.mode === "double" ? "single" : this.mode === "single" ? "scroll" : "double";
    this.savePref({ mode: this.mode });
    this.setZoom(1);
    this.page = anchor;
    if (this.mode !== "scroll") this.rebuildUnits(anchor);
    this.render();
    this.updateModeLabels();
  },

  toggleDirection() {
    this.direction = this.direction === "rtl" ? "ltr" : "rtl";
    this.savePref({ direction: this.direction });
    this.updateModeLabels();
    if (this.mode !== "scroll") this.renderSpread();
    this.showChrome();
  },

  toggleCoverAlone() {
    const anchor = this.page;
    this.coverAlone = !this.coverAlone;
    this.savePref({ coverAlone: this.coverAlone });
    this.updateModeLabels();
    if (this.photo) {
      if (this.mode === "scroll") {
        this.renderScroll(true);
      } else {
        this.rebuildUnits(anchor);
        this.render();
      }
    }
    this.showChrome();
  },

  toggleSwap() {
    this.swap = !this.swap;
    this.savePref({ swap: this.swap });
    this.updateModeLabels();
    if (this.mode !== "scroll") this.renderSpread();
    this.showChrome();
  },

  savePref(patch) {
    if (this.ctx && this.ctx.albumId) {
      this.app.setReaderPref(this.ctx.albumId, patch);
    }
  },

  // ---- zoom and pan ---------------------------------------------------------

  applyZoom() {
    this.els.spread.style.transform = `translate(${this.panX}px, ${this.panY}px) scale(${this.zoom})`;
    this.els.spread.classList.toggle("zoomed", this.zoom > 1);
    this.els.root.classList.toggle("is-zoomed", this.zoom > 1);
  },

  setZoom(value) {
    this.zoom = clamp(Number(value) || 1, 1, 3);
    if (this.zoom === 1) {
      this.panX = 0;
      this.panY = 0;
    }
    this.applyZoom();
    if (this.els.zoom) this.updateModeLabels();
  },

  resetPan() {
    this.panX = 0;
    this.panY = 0;
    this.applyZoom();
  },

  cycleZoom() {
    const index = ZOOM_LEVELS.findIndex((level) => level > this.zoom + 0.01);
    this.setZoom(index >= 0 ? ZOOM_LEVELS[index] : 1);
    this.showChrome();
  },

  adjustZoom(delta) {
    this.setZoom(clamp(this.zoom + delta, 1, 3));
    this.showChrome();
  },

  // ---- chrome ---------------------------------------------------------------

  showChrome() {
    this.els.root.classList.remove("chrome-hidden");
    this.scheduleChromeHide();
  },

  scheduleChromeHide() {
    clearTimeout(this.chromeTimer);
    if (!this.isOpen) return;
    if (this.helpOpen || this.jumpOpen || !this.els.end.hidden || !this.els.error.hidden) return;
    this.chromeTimer = window.setTimeout(() => {
      if (!this.helpOpen && !this.jumpOpen && this.els.end.hidden && this.els.error.hidden) {
        this.els.root.classList.add("chrome-hidden");
      }
    }, 2600);
  },

  toggleChrome() {
    if (this.els.root.classList.contains("chrome-hidden")) this.showChrome();
    else this.els.root.classList.add("chrome-hidden");
  },

  toggleHelp(force) {
    const next = typeof force === "boolean" ? force : !this.helpOpen;
    this.helpOpen = next;
    this.els.help.hidden = !next;
    if (next) {
      clearTimeout(this.chromeTimer);
      this.els.root.classList.remove("chrome-hidden");
    } else {
      this.scheduleChromeHide();
    }
  },

  closeHelp() {
    this.helpOpen = false;
    this.els.help.hidden = true;
  },

  openJump() {
    if (!this.photo) return;
    this.jumpOpen = true;
    this.els.jump.hidden = false;
    this.els.jumpInput.max = String(this.photo.total);
    this.els.jumpInput.value = String(this.page + 1);
    clearTimeout(this.chromeTimer);
    this.els.root.classList.remove("chrome-hidden");
    window.setTimeout(() => {
      this.els.jumpInput.focus();
      this.els.jumpInput.select();
    }, 20);
  },

  closeJump() {
    this.jumpOpen = false;
    this.els.jump.hidden = true;
    this.scheduleChromeHide();
  },

  toggleFullscreen() {
    this.setFullscreen(!(this.nativeFullscreen || document.fullscreenElement));
  },

  async setFullscreen(enabled) {
    if (this.fullscreenBusy) return;
    this.fullscreenBusy = true;
    this.els.fullBtn.disabled = true;
    try {
      const native = window.pywebview?.api;
      if (native?.set_reader_fullscreen) {
        this.nativeFullscreen = await native.set_reader_fullscreen(enabled);
        if (this.nativeFullscreen !== enabled) throw new Error("窗口未切换");
      } else if (enabled) {
        await document.documentElement.requestFullscreen();
      } else if (document.fullscreenElement) {
        await document.exitFullscreen();
      }
    } catch {
      this.app.toast(enabled ? "无法进入全屏，请重试。" : "无法退出全屏，请重试。", "error");
    } finally {
      this.fullscreenBusy = false;
      this.els.fullBtn.disabled = false;
      this.els.fullBtn.textContent = this.nativeFullscreen || document.fullscreenElement ? "退出全屏" : "全屏";
    }
    if (enabled && !this.isOpen && (this.nativeFullscreen || document.fullscreenElement)) await this.setFullscreen(false);
  },

  // ---- keys -----------------------------------------------------------------

  bindKeys() {
    if (this.keyHandler) return;
    this.keyHandler = (event) => this.onKey(event);
    window.addEventListener("keydown", this.keyHandler);
  },

  unbindKeys() {
    if (this.keyHandler) {
      window.removeEventListener("keydown", this.keyHandler);
      this.keyHandler = null;
    }
  },

  onKey(event) {
    if (!this.isOpen) return;
    const sheet = document.getElementById("sheet");
    if (sheet && !sheet.hidden && event.key !== "Escape") return;
    const target = event.target;
    const typing =
      target &&
      (target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT" ||
        target.isContentEditable);
    if (typing && event.key !== "Escape") return;

    if (this.jumpOpen) {
      if (event.key === "Escape") {
        event.preventDefault();
        this.closeJump();
      }
      return;
    }

    if (event.key === "Escape") {
      event.preventDefault();
      if (this.helpOpen) {
        this.closeHelp();
      } else if (this.nativeFullscreen || document.fullscreenElement) {
        this.setFullscreen(false);
      } else {
        this.close();
      }
      return;
    }

    if (this.helpOpen) {
      if (event.key === "?" || (event.key === "/" && event.shiftKey)) {
        event.preventDefault();
        this.closeHelp();
      }
      return;
    }

    if (event.key === "?" || (event.key === "/" && event.shiftKey)) {
      event.preventDefault();
      this.toggleHelp(true);
      return;
    }

    const forward =
      event.key === " " && !event.shiftKey
        ? true
        : event.key === " " && event.shiftKey
        ? false
        : event.key === "PageDown"
        ? true
        : event.key === "PageUp"
        ? false
        : event.key === "ArrowLeft"
        ? this.direction === "rtl"
        : event.key === "ArrowRight"
        ? this.direction === "ltr"
        : null;

    if (forward === true) {
      event.preventDefault();
      this.next();
      return;
    }
    if (forward === false && event.key !== "ArrowLeft" && event.key !== "ArrowRight") {
      event.preventDefault();
      this.prev();
      return;
    }
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      if ((event.key === "ArrowLeft") === (this.direction === "rtl")) this.next();
      else this.prev();
      return;
    }

    switch (event.key) {
      case "d":
      case "D":
        event.preventDefault();
        this.cycleMode();
        break;
      case "r":
      case "R":
        event.preventDefault();
        this.toggleDirection();
        break;
      case "c":
      case "C":
        event.preventDefault();
        this.toggleCoverAlone();
        break;
      case "x":
      case "X":
        event.preventDefault();
        this.toggleSwap();
        break;
      case "g":
      case "G":
        event.preventDefault();
        this.openJump();
        break;
      case "f":
      case "F":
        event.preventDefault();
        this.toggleFullscreen();
        break;
      case "+":
      case "=":
        event.preventDefault();
        this.cycleZoom();
        break;
      case "-":
        event.preventDefault();
        this.setZoom(clamp(this.zoom - 0.25, 1, 3));
        break;
      case "0":
        event.preventDefault();
        this.setZoom(1);
        break;
      case "Home":
        event.preventDefault();
        this.seekToPage(1);
        break;
      case "End":
        event.preventDefault();
        this.seekToPage(this.photo.total);
        break;
      default:
        break;
    }
  },

  // ---- scroll mode ----------------------------------------------------------

  renderScroll(rebuild = false) {
    this.els.spread.hidden = true;
    this.els.scroll.hidden = false;
    const scroll = this.els.scroll;
    if (!scroll) return;
    if (rebuild || this.scrollBuiltFor !== this.photo.photoId) {
      scroll.innerHTML = "";
      this.scrollBuiltFor = this.photo.photoId;
      const fragment = document.createDocumentFragment();
      for (let index = 0; index < this.photo.total; index += 1) {
        const holder = document.createElement("div");
        holder.className = "scroll-page";
        holder.dataset.index = String(index);
        const photoId = this.photo.photoId;
        const img = document.createElement("img");
        img.alt = `第 ${index + 1} 页`;
        img.loading = index < 3 ? "eager" : "lazy";
        img.decoding = "async";
        img.draggable = false;
        img.src = this.imageUrl(index);
        img.addEventListener("load", () => {
          if (img.naturalHeight <= 12000 || holder.dataset.tiled) {
            holder.classList.add("loaded");
            return;
          }
          holder.dataset.tiled = "true";
          const tiles = [];
          for (let top = 0; top < img.naturalHeight; top += 4096) {
            const tile = document.createElement("img");
            tile.alt = "";
            tile.loading = "lazy";
            tile.decoding = "async";
            tile.draggable = false;
            tile.src = `/api/image/${photoId}/${index + 1}/tile?top=${top}&height=4096`;
            tiles.push(tile);
          }
          holder.replaceChildren(...tiles);
          holder.classList.add("loaded");
        });
        holder.appendChild(img);
        fragment.appendChild(holder);
      }
      scroll.appendChild(fragment);
      if (this.scrollHandler) scroll.removeEventListener("scroll", this.scrollHandler);
      let ticking = false;
      this.scrollHandler = () => {
        if (ticking) return;
        ticking = true;
        window.requestAnimationFrame(() => {
          ticking = false;
          this.onScroll();
        });
      };
      scroll.addEventListener("scroll", this.scrollHandler, { passive: true });
    }
    window.requestAnimationFrame(() => this.scrollToPage(this.page));
    this.updateProgressUI();
    this.updateModeLabels();
  },

  onScroll() {
    if (!this.photo || this.mode !== "scroll") return;
    const scroll = this.els.scroll;
    const top = scroll.getBoundingClientRect().top;
    const nodes = scroll.querySelectorAll(".scroll-page");
    let current = this.page;
    for (const node of nodes) {
      const rect = node.getBoundingClientRect();
      if (rect.bottom > top + 4) {
        current = Number(node.dataset.index) || 0;
        break;
      }
    }
    if (current !== this.page) {
      this.page = current;
      this.updateProgressUI();
      const now = performance.now();
      if (now - this.scrollSaveAt > 350) {
        this.scrollSaveAt = now;
        this.recordProgress();
      }
    }
  },

  // ---- progress and downloads ----------------------------------------------

  recordProgress() {
    if (!this.photo || !this.ctx) return;
    const page = clamp(this.page + 1, 1, this.photo.total);
    this.app.onProgress(this.ctx, page, this.photo.total, this.photo.name);
  },

  updateDownload(forcePoll = true) {
    const button = this.els.download;
    const task = this.photo && this.photo.download;
    if (task && (task.state === "running" || task.state === "cancelling")) {
      button.textContent = `缓存中 ${task.done || 0}/${task.total || "…"}`;
      button.disabled = false;
      return;
    }
    if (task && task.state === "done" && (!task.failed || task.failed === 0)) {
      button.textContent = "保存为 CBZ";
      button.disabled = false;
      return;
    }
    if (this.photo && this.photo.cachedPages === this.photo.total) {
      button.textContent = "保存为 CBZ";
      button.disabled = false;
      return;
    }
    button.textContent = "下载本话";
    button.disabled = false;
    if (forcePoll && this.downloadTimer) {
      clearInterval(this.downloadTimer);
      this.downloadTimer = 0;
    }
  },

  async startDownload() {
    if (!this.photo) return;
    const photoId = this.photo.photoId;
    const current = this.photo.download || {};
    if ((current.state === "done" && !current.failed) || this.photo.cachedPages === this.photo.total) {
      this.downloadChapter();
      return;
    }
    if (current.state === "running" || current.state === "cancelling") {
      this.app.toast("正在缓存，稍等。");
      return;
    }
    try {
      const task = await this.app.api(`/api/download/${photoId}`, { method: "POST" });
      this.photo.download = task;
      this.updateDownload(false);
      clearInterval(this.downloadTimer);
      this.downloadTimer = window.setInterval(async () => {
        try {
          const latest = await this.app.api(`/api/download/${photoId}`);
          if (!this.isOpen || !this.photo || this.photo.photoId !== photoId) {
            clearInterval(this.downloadTimer);
            return;
          }
          this.photo.download = latest;
          this.updateDownload(false);
          if (["done", "error", "cancelled", "idle"].includes(latest.state)) {
            clearInterval(this.downloadTimer);
            this.downloadTimer = 0;
            if (latest.state === "done") {
              this.photo.cachedPages = latest.total - latest.failed;
              this.updateDownload(false);
              this.app.toast(latest.failed ? `缓存完成，${latest.failed} 页失败。` : "本话已缓存到本机。");
            } else if (latest.state === "error") {
              this.app.toast(latest.message || "缓存失败。", "error");
            }
          }
        } catch (_) {
          clearInterval(this.downloadTimer);
        }
      }, 1000);
    } catch (error) {
      this.app.toast(error.message || "缓存失败。", "error");
    }
  },

  downloadChapter() {
    if (!this.photo) return;
    const link = document.createElement("a");
    const query = new URLSearchParams({ total: String(this.photo.total), title: this.photo.name || "" });
    link.href = `/api/download/${this.photo.photoId}/cbz?${query}`;
    link.download = `${this.photo.name || this.photo.photoId}.cbz`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    this.app.toast("正在保存本话 CBZ 文件。");
  },

  // ---- errors ---------------------------------------------------------------

  showError(error) {
    const e = this.els;
    this.els.spread.hidden = true;
    this.els.scroll.hidden = true;
    e.error.hidden = false;
    e.end.hidden = true;
    e.errorTitle.textContent =
      error.kind === "cloudflare"
        ? "域名被拦截"
        : error.kind === "proxy" || error.kind === "network"
        ? "连不上站点"
        : "读取失败";
    e.errorMessage.textContent =
      error.message || error.response?.error || "这一话暂时无法打开。";
    e.errorSettings.hidden = !["cloudflare", "proxy", "network", "forbidden"].includes(error.kind);
    clearTimeout(this.chromeTimer);
    e.root.classList.remove("chrome-hidden");
  },

  hideError() {
    this.els.error.hidden = true;
  },
};
