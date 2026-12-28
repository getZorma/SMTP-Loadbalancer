/* smtp-relay Dashboard – Vanilla JS, keine Abhängigkeiten.
 * Alle Texte aus der API (Hostnamen, Domains, SMTP-Antworten, Benutzernamen …) gelten als
 * nicht vertrauenswürdig und werden ausschließlich per textContent / DOM-Knoten eingesetzt. */
"use strict";

(() => {
  // ====================================================================================
  // Hilfsfunktionen: DOM
  // ====================================================================================
  const $ = (sel, root = document) => root.querySelector(sel);
  const PROPS = new Set(["value", "checked", "disabled", "hidden", "selected", "open", "indeterminate"]);

  function append(el, kids) {
    for (const k of kids) {
      if (k == null || k === false) continue;
      if (Array.isArray(k)) append(el, k);
      else if (k instanceof Node) el.appendChild(k);
      else el.appendChild(document.createTextNode(String(k)));
    }
    return el;
  }

  /** wie replaceChildren, überspringt aber null/false (statt "null" als Text einzufügen) */
  function setKids(el, ...kids) {
    el.replaceChildren();
    return append(el, kids);
  }

  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v == null || v === false) continue;
        if (k === "class") el.className = v;
        else if (k === "text") el.textContent = v;
        else if (k === "dataset") Object.assign(el.dataset, v);
        else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
        else if (PROPS.has(k)) el[k] = v;
        else el.setAttribute(k, v === true ? "" : String(v));
      }
    }
    return append(el, kids);
  }

  const SVGNS = "http://www.w3.org/2000/svg";
  function s(tag, attrs, ...kids) {
    const el = document.createElementNS(SVGNS, tag);
    if (attrs) for (const [k, v] of Object.entries(attrs)) if (v != null) el.setAttribute(k, String(v));
    return append(el, kids);
  }

  // Icons (24er-Raster, Strich in currentColor) – nur konstante Pfade
  const ICONS = {
    ok: ["c:12,12,9", "m8 12.5 2.8 2.8L16.5 9.5"],
    pause: ["c:12,12,9", "M10 9v6M14 9v6"],
    lock: ["r:5,11,14,9.5,2", "M8 11V8a4 4 0 0 1 8 0v3"],
    unlock: ["r:5,11,14,9.5,2", "M8 11V8a4 4 0 0 1 7.6-1.7"],
    warn: ["M12 3.5 2.5 20h19L12 3.5z", "M12 10v4.5", "M12 17.4v.1"],
    xc: ["c:12,12,9", "m9 9 6 6m0-6-6 6"],
    ban: ["c:12,12,9", "m5.7 5.7 12.6 12.6"],
    clock: ["c:12,12,9", "M12 7.5V12l3 2"],
    grid: ["r:3.5,3.5,7,7,1.5", "r:13.5,3.5,7,7,1.5", "r:3.5,13.5,7,7,1.5", "r:13.5,13.5,7,7,1.5"],
    chart: ["M3 20.5h18", "M6 17v-5", "M11 17V6", "M16 17v-8", "M20.5 17v-3"],
    list: ["M9 6h12M9 12h12M9 18h12", "M4 6h.1M4 12h.1M4 18h.1"],
    inbox: ["M3 13.5h5l1.5 2.5h5l1.5-2.5h5", "M5.5 5h13l2.5 8.5V19H3v-5.5z"],
    sliders: ["M4 7h9M17 7h3M4 17h3M11 17h9", "c:15,7,2", "c:9,17,2"],
    refresh: ["M20 12a8 8 0 1 1-2.4-5.7", "M20 4.5v5h-5"],
    search: ["c:11,11,6.5", "m20 20-4.2-4.2"],
    shield: ["M12 3 19.5 6v5.5c0 4.6-3.2 8.1-7.5 9.5-4.3-1.4-7.5-4.9-7.5-9.5V6z", "m9 12 2 2 4-4"],
    send: ["M21 3 10.5 13.5", "M21 3l-6.5 18-4-7.5L3 9.5z"],
    plus: ["M12 5v14M5 12h14"],
    edit: ["M4 20h4L19 9l-4-4L4 16z", "m13.5 6.5 4 4"],
    trash: ["M4 7h16", "M10 11v6M14 11v6", "M6 7l1 13h10l1-13", "M9 7V4h6v3"],
    key: ["c:8,15,4", "m11 12 9-9", "m16.5 6.5 2.5 2.5"],
    info: ["c:12,12,9", "M12 11v5.5", "M12 7.8v.1"],
    copy: ["r:9,9,11,11,2", "M5 15V6a2 2 0 0 1 2-2h8"],
    wand: ["M4 20 14 10", "M16 3v3M16 12v3M11.5 7.5h-3M23.5 7.5h-3M19.2 4.3l-1.5 1.5M19.2 10.7l-1.5-1.5"],
    table: ["r:3,4,18,16,2", "M3 10h18M3 15h18M9 10v10"],
    mail: ["r:3,5,18,14,2", "m3.5 6.5 8.5 6.5 8.5-6.5"],
    logout: ["M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3", "M10 16l-4-4 4-4", "M6 12h10"],
    eye: ["M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z", "c:12,12,3"],
  };

  function icon(name, extraClass) {
    const svg = s("svg", { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "1.9",
      "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true", focusable: "false",
      class: extraClass || null });
    for (const p of ICONS[name] || []) {
      if (p.startsWith("c:")) {
        const [cx, cy, r] = p.slice(2).split(",");
        svg.appendChild(s("circle", { cx, cy, r }));
      } else if (p.startsWith("r:")) {
        const [x, y, w, hh, rx] = p.slice(2).split(",");
        svg.appendChild(s("rect", { x, y, width: w, height: hh, rx }));
      } else svg.appendChild(s("path", { d: p }));
    }
    return svg;
  }

  // ====================================================================================
  // Formatierung (de-DE)
  // ====================================================================================
  const NF = new Intl.NumberFormat("de-DE");
  const NF1 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 });
  const num = (n) => NF.format(Number(n) || 0);
  const pad2 = (n) => String(n).padStart(2, "0");
  const WD = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
  const WDL = ["Sonntag", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag"];
  const nowSec = () => Math.floor(Date.now() / 1000);
  const scrollBehavior = () => (window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");
  const isId = (v) => /^\d{1,18}$/.test(v || "");

  function sameDay(a, b) {
    return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  }
  function fmtDate(ts, withYear) {
    const d = new Date(ts * 1000);
    return `${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}.${withYear ? d.getFullYear() : ""}`;
  }
  function fmtClock(ts, sec) {
    const d = new Date(ts * 1000);
    return `${pad2(d.getHours())}:${pad2(d.getMinutes())}${sec ? ":" + pad2(d.getSeconds()) : ""}`;
  }
  /** kompakt: heute nur Uhrzeit, sonst Datum + Uhrzeit */
  function fmtWhen(ts, sec) {
    if (!ts) return "–";
    const d = new Date(ts * 1000), n = new Date();
    if (sameDay(d, n)) return fmtClock(ts, sec);
    return `${fmtDate(ts, d.getFullYear() !== n.getFullYear())} ${fmtClock(ts, sec)}`;
  }
  function fmtFull(ts) {
    if (!ts) return "–";
    return `${fmtDate(ts, true)} ${fmtClock(ts, true)}`;
  }
  function rel(ts) {
    if (!ts) return "";
    const d = ts - nowSec(), a = Math.abs(d);
    let t;
    if (a < 10) return "gerade eben";
    if (a < 60) t = `${a} s`;
    else if (a < 3600) t = `${Math.floor(a / 60)} Min.`;
    else if (a < 86400) t = `${Math.floor(a / 3600)} Std.`;
    else { const days = Math.floor(a / 86400); t = days === 1 ? "1 Tag" : `${days} Tagen`; }
    return (d > 0 ? "in " : "vor ") + t;
  }
  function fmtBytes(b) {
    b = Number(b) || 0;
    const u = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (b >= 1024 && i < u.length - 1) { b /= 1024; i++; }
    return `${i ? NF1.format(b) : NF.format(b)} ${u[i]}`;
  }
  function fmtDelay(sec) {
    sec = Number(sec) || 0;
    if (sec < 10) return `${NF1.format(sec)} s`;
    if (sec < 60) return `${Math.round(sec)} s`;
    sec = Math.round(sec);
    if (sec < 3600) return `${Math.floor(sec / 60)} min ${pad2(Math.round(sec % 60))} s`;
    if (sec < 86400) return `${Math.floor(sec / 3600)} h ${pad2(Math.round((sec % 3600) / 60))} min`;
    return `${NF1.format(sec / 86400)} ${sec / 86400 < 1.05 ? "Tag" : "Tage"}`;
  }
  function fmtPct(share) {
    const p = (Number(share) || 0) * 100;
    if (p > 0 && p < 1) return "< 1 %";
    return `${Math.round(p)} %`;
  }
  function compact(n) {
    if (n >= 1e6) return `${NF1.format(n / 1e6)} Mio.`;
    if (n >= 1e4) return `${NF1.format(n / 1e3)} Tsd.`;
    return NF.format(n);
  }
  function toLocalInput(d) {
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }

  // ====================================================================================
  // API
  // ====================================================================================
  class ApiError extends Error {
    constructor(status, message) { super(message); this.status = status; }
  }

  function errDetail(data) {
    if (!data) return "";
    const d = data.detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) {
      // FastAPI-Validierungsfehler (422): [{loc: ["query", "limit"], msg: "…"}]
      return d.map((x) => {
        if (typeof x === "string") return x;
        if (!x || typeof x !== "object") return "";
        const field = Array.isArray(x.loc) ? x.loc.filter((p) => p !== "body" && p !== "query" && p !== "path").join(".") : "";
        const msg = typeof x.msg === "string" ? x.msg : "";
        return field && msg ? `${field}: ${msg}` : msg;
      }).filter(Boolean).join("; ");
    }
    return "";
  }

  async function api(method, path, body) {
    const opts = { method, credentials: "same-origin", headers: { Accept: "application/json" } };
    if (method !== "GET") {
      opts.headers["X-Requested-With"] = "smtplb";
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body || {});
    }
    let res;
    try {
      res = await fetch(path, opts);
    } catch (e) {
      throw new ApiError(0, "Server nicht erreichbar – Netzwerkverbindung prüfen.");
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* kein JSON */ }
    if (res.status === 401 && path !== "/api/login") {
      onUnauthorized();
      throw new ApiError(401, errDetail(data) || "Nicht angemeldet");
    }
    if (!res.ok) throw new ApiError(res.status, errDetail(data) || `Fehler ${res.status} (${res.statusText || "Server"})`);
    if (data === null) throw new ApiError(res.status, "Unerwartete Antwort vom Server (kein JSON) – läuft ein Proxy davor?");
    return data;
  }

  // ====================================================================================
  // Toasts, Tooltip, Dialoge
  // ====================================================================================
  function toast(kind, title, text) {
    const box = $("#toasts");
    const el = h("div", { class: `toast ${kind}`, role: kind === "err" ? "alert" : "status" },
      icon(kind === "ok" ? "ok" : kind === "err" ? "warn" : "info"),
      h("div", { class: "t-body" }, h("strong", { text: title }), text ? h("span", { text }) : null),
      h("button", { type: "button", "aria-label": "Schließen", text: "×", onclick: () => el.remove() }));
    box.appendChild(el);
    while (box.children.length > 4) box.firstChild.remove();
    setTimeout(() => el.remove(), kind === "err" ? 9000 : 5000);
  }
  const toastErr = (title, e) => { if (!(e instanceof ApiError && e.status === 401)) toast("err", title, e.message); };

  const tip = {
    el: null,
    show(content, x, y) {
      const el = this.el || (this.el = $("#tooltip"));
      el.replaceChildren(...content);
      el.hidden = false;
      const r = el.getBoundingClientRect();
      const vw = window.innerWidth, vh = window.innerHeight;
      let left = x + 14, top = y + 14;
      if (left + r.width > vw - 8) left = x - r.width - 14;
      if (left < 8) left = 8;
      if (top + r.height > vh - 8) top = y - r.height - 14;
      if (top < 8) top = 8;
      el.style.left = `${left}px`;
      el.style.top = `${top}px`;
    },
    hide() { if (this.el) this.el.hidden = true; },
  };

  function ttRows(title, rows, total) {
    return [
      h("div", { class: "tt-title", text: title }),
      ...rows.map((r) => {
        const key = h("i", { class: `tt-line key-${r.key}` });
        return h("div", { class: "tt-row" }, key, h("b", { text: num(r.value) }), h("span", { text: r.label }));
      }),
      total != null ? h("div", { class: "tt-total" }, "Gesamt ", h("b", { text: num(total) })) : null,
    ].filter(Boolean);
  }

  /** Modaler Dialog. onSubmit: async () => false hält offen, throw zeigt Fehler. */
  function openDialog({ title, sub, body = [], submitLabel = "Speichern", submitClass = "btn-primary",
                        cancelLabel = "Abbrechen", onSubmit, noCancel = false, wide = false, focusCancel = false }) {
    return new Promise((resolve) => {
      const err = h("p", { class: "form-error", role: "alert", hidden: true });
      const submit = h("button", { type: "submit", class: `btn ${submitClass}`, text: submitLabel });
      const cancel = noCancel ? null : h("button", { type: "button", class: "btn", text: cancelLabel });
      const form = h("form", { class: "dlg", novalidate: true },
        h("h2", { text: title }), sub ? h("p", { class: "dlg-sub", text: sub }) : null,
        ...body, err, h("div", { class: "form-actions" }, cancel, submit));
      const dlg = h("dialog", { "aria-label": title }, form);
      if (wide) dlg.classList.add("wide");
      let result = false;
      const close = (v) => { result = v; dlg.close(); };
      if (cancel) cancel.addEventListener("click", () => close(false));
      dlg.addEventListener("close", () => { dlg.remove(); resolve(result); });
      dlg.addEventListener("cancel", (e) => { if (noCancel) e.preventDefault(); });
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        err.hidden = true;
        const label = submit.textContent;
        submit.disabled = true;
        submit.replaceChildren(h("span", { class: "spinner" }), label);
        try {
          const r = onSubmit ? await onSubmit(form) : true;
          if (r !== false) close(r === undefined ? true : r);
        } catch (ex) {
          if (ex instanceof ApiError && ex.status === 401) { close(false); return; }
          err.textContent = ex.message || String(ex);
          err.hidden = false;
        } finally {
          submit.disabled = false;
          submit.textContent = label;
        }
      });
      document.body.appendChild(dlg);
      dlg.showModal();
      const first = form.querySelector("input:not([type=hidden]):not([readonly]), textarea, select");
      // bei destruktiven Rückfragen steht der Fokus auf „Abbrechen“, damit Enter nichts Unumkehrbares auslöst
      (first || (focusCancel && cancel) || submit).focus();
    });
  }

  function confirmDialog({ title, text, confirmLabel = "Bestätigen", danger = false, extra }) {
    return openDialog({
      title, submitLabel: confirmLabel, submitClass: danger ? "btn-danger-solid" : "btn-primary", focusCancel: danger,
      body: [h("p", { text }), extra || null],
    });
  }

  // ====================================================================================
  // Status-Darstellung (immer Icon + Text, nie nur Farbe)
  // ====================================================================================
  const STATE = {
    active: { label: "aktiv", cls: "good", icon: "ok", desc: "verteilt Mails" },
    standby: { label: "Standby", cls: "neutral", icon: "pause", desc: "Reserve" },
    blocked: { label: "gesperrt", cls: "crit", icon: "lock", desc: "wird nicht benutzt" },
    down: { label: "nicht erreichbar", cls: "serious", icon: "warn", desc: "SMTP-Prüfung schlägt fehl" },
  };
  const DSTATUS = {
    sent: { label: "zugestellt", cls: "good", icon: "ok" },
    deferred: { label: "zurückgestellt", cls: "warn", icon: "clock" },
    bounced: { label: "unzustellbar", cls: "crit", icon: "xc" },
    rejected: { label: "abgelehnt", cls: "serious", icon: "ban" },
  };
  // Datenreihen für Diagramme – Reihenfolge = Stapelreihenfolge (validierte Palette)
  const SERIES = [
    { key: "sent", label: "zugestellt" },
    { key: "deferred", label: "zurückgestellt" },
    { key: "bounced", label: "unzustellbar" },
    { key: "rejected", label: "abgelehnt" },
  ];

  function badge(map, key, small) {
    const st = map[key] || { label: key || "?", cls: "neutral", icon: "info" };
    return h("span", { class: `badge ${st.cls}${small ? " badge-sm" : ""}` }, icon(st.icon), st.label);
  }

  function legend() {
    return h("div", { class: "legend", role: "group", "aria-label": "Legende" },
      SERIES.map((sr) => h("span", null, h("i", { class: `key key-${sr.key}` }), sr.label)));
  }

  function empty(iconName, title, text, action) {
    return h("div", { class: "empty" }, icon(iconName), h("strong", { text: title }),
      text ? h("p", { text }) : null, action || null);
  }

  function errorBox(e, retry) {
    return h("div", { class: "notice notice-error notice-row inline-error", role: "alert" }, icon("warn"),
      h("div", null, h("strong", { text: "Daten konnten nicht geladen werden. " }), h("span", { text: e.message }),
        retry ? [" ", h("button", { type: "button", class: "link-btn", text: "Erneut versuchen", onclick: retry })] : null));
  }

  function loading(text = "Lade …") {
    return h("div", { class: "loading" }, h("span", { class: "spinner" }), text);
  }

  /** Text, der gekürzt angezeigt und per Klick/Enter aufgeklappt wird */
  function expandable(text, cls = "") {
    const el = h("span", { class: `clamp expandable ${cls}`, title: text, tabindex: "0", role: "button",
      "aria-expanded": "false", text });
    const toggle = () => {
      const open = el.classList.toggle("open");
      el.setAttribute("aria-expanded", String(open));
    };
    el.addEventListener("click", toggle);
    el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
    return el;
  }

  function busyButton(btn, fn) {
    return async (...args) => {
      if (btn.disabled) return;
      const kids = [...btn.childNodes];
      btn.disabled = true;
      btn.replaceChildren(h("span", { class: "spinner" }), ...kids.filter((n) => n.nodeType === 3));
      try { await fn(...args); } finally { btn.disabled = false; btn.replaceChildren(...kids); }
    };
  }

  function pageHead(title, sub, actions) {
    return h("div", { class: "page-head" },
      h("div", null, h("h1", { text: title }), sub ? h("p", { class: "sub" }, sub) : null),
      actions ? h("div", { class: "page-actions" }, actions) : null);
  }

  function segmented(options, value, onChange, label) {
    const wrap = h("div", { class: "seg", role: "group", "aria-label": label });
    for (const [v, text] of options) {
      wrap.appendChild(h("button", { type: "button", "aria-pressed": String(v === value), dataset: { v },
        text, onclick: () => {
          for (const b of wrap.children) b.setAttribute("aria-pressed", String(b.dataset.v === v));
          onChange(v);
        } }));
    }
    return wrap;
  }

  function selectEl(options, value, onChange, label) {
    const sel = h("select", { "aria-label": label, onchange: () => onChange(sel.value) },
      options.map(([v, t]) => h("option", { value: String(v), text: t, selected: String(v) === String(value) })));
    return sel;
  }

  /** Optionen für die Relay-Auswahl; ein per URL vorgegebenes, unbekanntes Relay bleibt sichtbar statt still auf „Alle“ zu springen */
  function relayOptions(relays, current) {
    const opts = [["", "Alle Relays"], ...relays.map((r) => [String(r.id), r.label])];
    if (current && !opts.some((o) => o[0] === String(current))) opts.push([String(current), `Relay ${current} (unbekannt)`]);
    return opts;
  }
  function fillSelect(sel, opts, value) {
    sel.replaceChildren(...opts.map(([v, t]) => h("option", { value: String(v), text: t, selected: String(v) === String(value) })));
  }

  function tableEl(headers, rows) {
    return h("div", { class: "table-wrap" }, h("table", { class: "tbl" },
      h("thead", null, h("tr", null, headers.map((x) => typeof x === "string"
        ? h("th", { scope: "col", text: x }) : h("th", { scope: "col", class: x.cls, text: x.t })))),
      h("tbody", null, rows)));
  }

  // ====================================================================================
  // App-Zustand, Routing
  // ====================================================================================
  const app = { me: null, view: null, ctx: null, statusTimer: null, relays: [] };

  const VIEWS = {};
  const VIEW_TITLES = {
    uebersicht: "Übersicht", statistik: "Statistik", zustellungen: "Zustellungen",
    warteschlange: "Warteschlange", einstellungen: "Einstellungen", protokoll: "Protokoll",
  };

  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [name, qs] = raw.split("?");
    return { name: VIEWS[name] ? name : "uebersicht", params: new URLSearchParams(qs || "") };
  }

  function setParams(params) {
    const qs = params.toString();
    history.replaceState(null, "", `#/${app.view}${qs ? "?" + qs : ""}`);
  }

  /** Kontext pro geöffneter Ansicht: Timer werden beim Wechsel aufgeräumt, späte Antworten verworfen */
  function newCtx() {
    const ctx = { alive: true, timers: [], cleanups: [] };
    ctx.every = (ms, fn) => {
      const id = setInterval(() => { if (ctx.alive && document.visibilityState === "visible") fn(); }, ms);
      ctx.timers.push(id);
    };
    ctx.later = (ms, fn) => { const id = setTimeout(() => { if (ctx.alive) fn(); }, ms); ctx.timers.push(id); };
    ctx.onCleanup = (fn) => ctx.cleanups.push(fn);
    ctx.destroy = () => {
      ctx.alive = false;
      ctx.timers.forEach((id) => { clearInterval(id); clearTimeout(id); });
      ctx.cleanups.forEach((fn) => { try { fn(); } catch (e) { /* egal */ } });
    };
    return ctx;
  }

  function route(moveFocus) {
    if (!app.me || !app.me.authenticated) return;
    const { name, params } = parseHash();
    if (app.ctx) app.ctx.destroy();
    tip.hide();
    app.view = name;
    app.ctx = newCtx();
    for (const a of document.querySelectorAll("#nav a")) {
      if (a.dataset.view === name) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    }
    document.title = `${VIEW_TITLES[name]} · smtp-relay`;
    const main = $("#main");
    main.replaceChildren();
    window.scrollTo(0, 0);
    VIEWS[name](main, params, app.ctx);
    // Tastatur-/Screenreader-Nutzer landen nach dem Ansichtswechsel am Anfang des Inhalts
    if (moveFocus === true) main.focus({ preventScroll: true });
  }

  // Navigationsmarker (Problem-Flag an „Übersicht“, Anzahl an „Warteschlange“)
  function updateNav(ov) {
    const flag = $("#nav-flag");
    const bad = ov.relays.filter((r) => r.state === "blocked" || r.state === "down" || (r.dnsbl_listed || []).length);
    const activeN = ov.relays.filter((r) => r.state === "active" || r.in_use).length;
    flag.replaceChildren();
    if (activeN === 0 && ov.relays.length) {
      flag.appendChild(h("span", { class: "badge crit badge-sm", title: "Kein Relay aktiv" }, icon("warn"), h("span", { class: "sr-only", text: "Kein Relay aktiv" })));
      flag.hidden = false;
    } else if (bad.length) {
      flag.appendChild(h("span", { class: "badge warn badge-sm", title: `${bad.length} Relay(s) mit Problem` }, icon("warn"), String(bad.length), h("span", { class: "sr-only", text: " Relays mit Problem" })));
      flag.hidden = false;
    } else flag.hidden = true;
    const q = $("#nav-queue");
    q.textContent = ov.queue == null ? "?" : num(ov.queue);
    q.hidden = ov.queue === 0;
    q.title = ov.queue == null ? "Warteschlange nicht lesbar" : `${num(ov.queue)} Mails in der Warteschlange`;
  }

  function startStatusPoll() {
    clearInterval(app.statusTimer);
    let busy = false;
    app.statusTimer = setInterval(async () => {
      if (busy || document.visibilityState !== "visible" || app.view === "uebersicht" || !app.me?.authenticated) return;
      busy = true;
      try {
        const ov = await api("GET", "/api/overview");
        if (app.view === "uebersicht" || !app.me?.authenticated) return;
        app.relays = ov.relays;
        updateNav(ov);
      } catch (e) { /* still – die Ansicht zeigt eigene Fehler */ } finally { busy = false; }
    }, 30000);
  }

  // ====================================================================================
  // Anmeldung
  // ====================================================================================
  function showLogin(message) {
    if (app.ctx) { app.ctx.destroy(); app.ctx = null; }
    clearInterval(app.statusTimer);
    document.querySelectorAll("dialog").forEach((d) => d.close());
    tip.hide();
    $("#boot").hidden = true;
    $("#app-view").hidden = true;
    $("#login-view").hidden = false;
    document.title = "Anmelden · smtp-relay";
    const me = app.me || {};
    $("#login-host").textContent = me.hostname || "";
    $("#login-version").textContent = me.version ? `Version ${me.version}` : "";
    $("#login-nopw").hidden = me.password_set !== false;
    const err = $("#login-error");
    err.hidden = !message;
    err.textContent = message || "";
    const user = $("#login-user");
    (user.value ? $("#login-pass") : user).focus();
  }

  function onUnauthorized() {
    if (!app.me) return;
    const wasIn = app.me.authenticated;
    app.me.authenticated = false;
    if (wasIn) showLogin("Die Sitzung ist abgelaufen. Bitte erneut anmelden.");
  }

  async function showApp() {
    $("#boot").hidden = true;
    $("#login-view").hidden = true;
    $("#app-view").hidden = false;
    $("#side-host").textContent = app.me.hostname || "";
    $("#side-host").title = app.me.hostname || "";
    $("#side-user").textContent = app.me.user || "";
    $("#side-version").textContent = app.me.version ? `Version ${app.me.version}` : "";
    route();
    startStatusPoll();
    if (app.view !== "uebersicht") {
      try { const ov = await api("GET", "/api/overview"); app.relays = ov.relays; updateNav(ov); } catch (e) { /* egal */ }
    }
  }

  async function loadMe() {
    app.me = await api("GET", "/api/me");
    return app.me;
  }

  function initLogin() {
    const form = $("#login-form");
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = $("#login-error");
      const btn = $("#login-submit");
      const username = $("#login-user").value.trim();
      const password = $("#login-pass").value;
      if (!username || !password) {
        err.textContent = "Bitte Benutzername und Passwort eingeben.";
        err.hidden = false;
        return;
      }
      err.hidden = true;
      btn.disabled = true;
      btn.replaceChildren(h("span", { class: "spinner" }), "Anmelden");
      try {
        await api("POST", "/api/login", { username, password });
        $("#login-pass").value = "";
        await loadMe();
        if (!app.me.authenticated) throw new ApiError(0, "Anmeldung nicht übernommen – erlaubt der Browser Cookies für diese Seite?");
        showApp();
      } catch (ex) {
        err.textContent = ex.message;
        err.hidden = false;
        $("#login-pass").select();
      } finally {
        btn.disabled = false;
        btn.textContent = "Anmelden";
      }
    });

    $("#logout").addEventListener("click", async () => {
      try { await api("POST", "/api/logout"); } catch (e) { /* trotzdem abmelden */ }
      if (app.me) app.me.authenticated = false;
      showLogin();
    });

    for (const el of document.querySelectorAll("[data-icon]")) el.appendChild(icon(el.dataset.icon));
    window.addEventListener("hashchange", () => route(true));
    $("#nav").addEventListener("click", (e) => {
      const a = e.target.closest("a");
      if (a && location.hash === a.getAttribute("href")) { e.preventDefault(); route(true); }
    });
    // Touch: Tooltip bleibt nach dem Loslassen stehen und verschwindet beim nächsten Tippen daneben
    document.addEventListener("pointerdown", (e) => {
      if (!(e.target instanceof Element) || !e.target.closest(".chart, .rank li")) tip.hide();
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") tip.hide(); });
  }

  // ====================================================================================
  // Ansicht: Übersicht
  // ====================================================================================
  VIEWS.uebersicht = (main, params, ctx) => {
    const status = h("span", { class: "refresh-note" });
    const checkBtn = h("button", { type: "button", class: "btn", title: "Erreichbarkeit und Blacklists aller Relays sofort prüfen" },
      icon("shield"), "Jetzt prüfen");
    const body = h("div", null, loading());
    main.append(pageHead("Übersicht", status, [checkBtn]), body);

    const expanded = new Set();   // aufgeklappte Fehlertexte über Refresh hinweg
    let data = null, seq = 0;

    /** true, wenn der Nutzer gerade Text in den Karten markiert hat (z. B. zum Kopieren) – dann nicht neu zeichnen */
    function selectionInBody() {
      const sel = window.getSelection && window.getSelection();
      return !!(sel && !sel.isCollapsed && sel.anchorNode && body.contains(sel.anchorNode));
    }

    async function refresh() {
      const my = ++seq;   // nur die jüngste Antwort zählt (langsame alte Antworten überschreiben nichts)
      try {
        const ov = await api("GET", "/api/overview");
        if (!ctx.alive || my !== seq) return;
        data = ov;
        app.relays = ov.relays;
        updateNav(ov);
        if (!selectionInBody()) render();
        setKids(status, `Stand ${fmtClock(ov.now, true)} · aktualisiert alle 10 s`);
      } catch (e) {
        if (!ctx.alive || my !== seq || e.status === 401) return;
        if (!data) setKids(body, errorBox(e, refresh));
        setKids(status, h("span", { class: "badge warn badge-sm", role: "status" }, icon("warn"), "Aktualisierung fehlgeschlagen"), " ", e.message);
      }
    }

    checkBtn.addEventListener("click", busyButton(checkBtn, async () => {
      try {
        await api("POST", "/api/check");
        toast("ok", "Erreichbarkeit geprüft", "Die Blacklist-Abfrage läuft im Hintergrund, das Ergebnis erscheint in Kürze.");
        await refresh();
        ctx.later(6000, refresh);
        ctx.later(20000, refresh);
      } catch (e) { toastErr("Prüfung fehlgeschlagen", e); }
    }));

    function render() {
      // Fokus über das Neuzeichnen retten
      const fk = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.fk : null;
      setKids(body, summary(data), tiles(data),
        h("div", { class: "section-title" }, h("h2", { text: "Relays" }),
          h("span", { class: "muted section-meta" }, `${data.active_percent} % aktiv, Rest als Reserve`, autoBlockBadge(data))),
        data.relays.length
          ? h("div", { class: "relays" }, data.relays.map(relayCard))
          : h("div", { class: "card" }, empty("mail", "Noch keine Relays eingerichtet",
            "Lege unter Einstellungen mindestens ein Relay an, damit Mails zugestellt werden können.",
            h("a", { class: "btn btn-primary", href: "#/einstellungen", text: "Zu den Einstellungen" }))));
      if (fk) { const el = body.querySelector(`[data-fk="${CSS.escape(fk)}"]`); if (el) el.focus(); }
    }

    function summary(ov) {
      const rs = ov.relays;
      const by = (st) => rs.filter((r) => r.state === st);
      const active = by("active"), blocked = by("blocked"), down = by("down"), standby = by("standby");
      const fallback = rs.filter((r) => r.in_use && r.state !== "active");   // Notbetrieb
      const listedOpen = rs.filter((r) => r.state !== "blocked" && (r.dnsbl_listed || []).length);
      let cls = "good", ic = "ok", title, details = [];
      if (!rs.length) { cls = "warn"; ic = "warn"; title = "Keine Relays konfiguriert."; }
      else if (!active.length && fallback.some((r) => r.state === "blocked")) {
        // Gelistet, aber erreichbar ist besser als gar nicht zustellbar
        cls = "crit"; ic = "warn";
        title = "Notbetrieb: Kein freies Relay erreichbar – Mails gehen über automatisch gesperrte (gelistete), aber erreichbare Relays.";
      } else if (!active.length && (fallback.length || (down.length && !standby.length))) {
        // Postfix benutzt nicht gesperrte Relays auch dann, wenn sie als „nicht erreichbar“ gelten, und versucht es weiter
        cls = "crit"; ic = "warn";
        title = "Alle nicht gesperrten Relays sind nicht erreichbar – Mails bleiben in der Warteschlange, bis eines wieder antwortet.";
      } else if (!active.length) {
        cls = "crit"; ic = "warn";
        title = "Kein Relay aktiv – ausgehende Mails bleiben in der Warteschlange.";
      } else if (active.length < ov.target_active) {
        cls = "warn"; ic = "warn";
        title = `Nur ${active.length} von ${ov.target_active} gewünschten Relays aktiv – keine Reserve mehr verfügbar.`;
      } else if (listedOpen.length) {
        cls = "warn"; ic = "warn";
        title = "Versand läuft, aber ein nicht gesperrtes Relay steht auf einer Blacklist.";
      } else if (!standby.length && (blocked.length || down.length)) {
        cls = "warn"; ic = "warn";
        title = `Versand läuft über ${active.length} ${active.length === 1 ? "Relay" : "Relays"} – aber keine Reserve mehr.`;
      } else {
        title = `Versand läuft über ${active.length} ${active.length === 1 ? "Relay" : "Relays"}.`;
      }
      if (blocked.length) details.push(`${blocked.length} gesperrt`);
      if (down.length) details.push(`${down.length} nicht erreichbar`);
      if (listedOpen.length) details.push(`gelistet: ${listedOpen.map((r) => r.label).join(", ")}`);
      if (rs.length) details.push(`${standby.length} in Reserve`);
      if (ov.message_size_limit && ov.message_size_limit_config && ov.message_size_limit < ov.message_size_limit_config) {
        details.push(`Mailgröße auf ${fmtBytes(ov.message_size_limit)} begrenzt (kleinstes SIZE-Limit der Relays)`);
      }
      if (!ov.dnsbl_enabled) details.push("Blacklist-Prüfung ist ausgeschaltet");
      else if (ov.dnsbl_auto_block === false) details.push("automatische Sperre ist ausgeschaltet");
      return h("div", { class: `summary ${cls}`, role: "status" }, h("span", { class: "s-ico" }, icon(ic)),
        h("div", null, h("strong", { text: title }), details.length ? h("div", { class: "muted", text: details.join(" · ") }) : null));
    }

    function tile(label, value, sub, extra) {
      return h("div", { class: "tile" }, h("div", { class: "tile-label" }, label),
        h("div", { class: "tile-value" }, value, extra || null), sub ? h("div", { class: "tile-sub" }, sub) : null);
    }

    function tiles(ov) {
      const active = ov.relays.filter((r) => r.state === "active" || r.in_use).length;
      const emergency = ov.relays.filter((r) => r.in_use && r.state !== "active").length;
      const sum = (k, st) => ov.relays.reduce((a, r) => a + ((r[k] || {})[st] || 0), 0);
      const def24 = sum("h24", "deferred"), bou24 = sum("h24", "bounced");
      return h("div", { class: "tiles" },
        tile("Aktive Relays", String(active), emergency
          ? `davon ${emergency} im Notbetrieb (gesperrt oder nicht erreichbar)`
          : `${ov.relays.length} konfiguriert, Soll ${ov.active_percent} %`,
          h("small", { text: ` von ${ov.target_active} Soll` })),
        tile("Warteschlange", ov.queue == null ? "?" : num(ov.queue),
          h("a", { href: "#/warteschlange", text: ov.queue == null ? "nicht lesbar" : ov.queue ? "Mails warten auf Zustellung" : "alles zugestellt" })),
        tile("Gesendet · 1 h", num(ov.total_h1), `${num(sum("h1", "deferred"))} zurückgestellte Zustellversuche, ${num(sum("h1", "bounced"))} unzustellbar`),
        tile("Gesendet · 24 h", num(ov.total_h24), `${num(def24)} zurückgestellte Zustellversuche, ${num(bou24)} unzustellbar`),
        tile("Abgelehnt · 24 h", num(ov.rejected_h24),
          h("a", { href: "#/zustellungen?status=rejected", text: "Einlieferungen abgewiesen" })));
    }

    function shareRow(label, share, sent) {
      const fill = h("i");
      fill.style.width = `${Math.min(100, Math.max(0, share * 100))}%`;
      return h("div", { class: "share" },
        h("span", { class: "lbl", text: label }),
        h("div", { class: "meter", role: "img", "aria-label": `${label}: ${fmtPct(share)} Anteil, ${num(sent)} gesendet` }, fill),
        h("span", { class: "val" }, h("b", { text: fmtPct(share) }), h("span", { text: ` · ${num(sent)} gesendet` })));
    }

    function relayCard(r) {
      const st = STATE[r.state] || STATE.standby;
      const listed = r.dnsbl_listed || [];
      const actions = h("div", { class: "relay-actions" });
      if (r.state === "blocked") {
        const b = h("button", { type: "button", class: "btn btn-sm", dataset: { fk: `act-${r.id}` } }, icon("unlock"), "Freigeben");
        b.addEventListener("click", () => unblockRelay(r, data, refresh));
        actions.appendChild(b);
      } else {
        const b = h("button", { type: "button", class: "btn btn-sm btn-danger", dataset: { fk: `act-${r.id}` } }, icon("lock"), "Sperren");
        b.addEventListener("click", () => blockDialog(r, data.relays, refresh));
        actions.appendChild(b);
      }

      const meta = [];
      if (r.state === "active" && r.active_since) meta.push(h("span", { title: fmtFull(r.active_since), text: `aktiv seit ${fmtWhen(r.active_since)}` }));
      else if (r.in_use && r.active_since) meta.push(h("span", { title: fmtFull(r.active_since), text: `benutzt seit ${fmtWhen(r.active_since)}` }));
      if (r.state === "standby") meta.push(h("span", { text: "bereit, übernimmt bei Ausfall" }));
      if (r.public_ip) meta.push(h("span", null, "Versand-IP ", h("span", { class: "mono", text: r.public_ip })));
      if (r.size_limit) meta.push(h("span", { title: "Vom Relay per EHLO (SIZE) angekündigte Höchstgröße", text: `max. ${fmtBytes(r.size_limit)} je Mail` }));

      const parts = [
        h("div", { class: "relay-head" },
          badge(STATE, r.state),
          h("div", { class: "relay-title" }, h("h3", { text: r.label }), meta.length ? h("div", { class: "relay-meta" }, meta) : null),
          actions),
      ];

      if (r.state === "blocked") {
        const m = [];
        if (r.block_ts) m.push(`seit ${fmtWhen(r.block_ts)} (${rel(r.block_ts)})`);
        m.push(r.block_until ? `bis ${fmtWhen(r.block_until)} (${rel(r.block_until)})` : "unbefristet");
        parts.push(h("div", { class: "block-info" },
          h("div", null, r.block_auto ? h("span", { class: "tag", text: "automatisch" }) : null, r.block_auto ? " " : null,
            h("span", { class: "reason", text: r.block_reason || "gesperrt" })),
          h("div", { class: "meta", text: m.join(" · ") })));
      } else if (r.state === "down") {
        parts.push(h("div", { class: "block-info down-info" },
          h("div", { class: "reason" }, "SMTP-Prüfung fehlgeschlagen: ", h("span", { class: "mono", text: r.health_msg || "keine Antwort" })),
          h("div", { class: "meta", text: r.health_ts ? `zuletzt geprüft ${rel(r.health_ts)}` : "noch nicht geprüft" })));
      }
      if (r.in_use && r.notice) {
        parts.push(h("div", { class: "block-info inuse-info", role: "status" },
          h("div", { class: "reason" }, icon("warn"), " ", r.notice),
          h("div", { class: "meta", text: r.state === "blocked"
            ? "Postfix stellt über dieses Relay zu, bis wieder ein nicht gesperrtes Relay erreichbar ist."
            : "Postfix versucht es weiter über dieses Relay, bis ein anderes erreichbar ist." })));
      }

      // Blacklist-Zelle
      const bl = [h("h4", { text: "Blacklists" })];
      if (!data.dnsbl_enabled) {
        bl.push(h("span", { class: "badge neutral badge-sm" }, icon("pause"), "Prüfung ausgeschaltet"));
      } else if (!r.dnsbl_ts) {
        bl.push(h("span", { class: "badge neutral badge-sm" }, icon("clock"), "noch nicht geprüft"));
      } else if (listed.length) {
        bl.push(h("div", { class: "chips" },
          h("span", { class: "badge crit badge-sm" }, icon("warn"), `gelistet (${listed.length})`),
          listed.map((z) => h("span", { class: "chip", text: z }))));
      } else {
        bl.push(h("span", { class: "badge good badge-sm" }, icon("ok"), "nicht gelistet"));
      }
      if (data.dnsbl_enabled && r.dnsbl_ts && listed.length && r.state !== "blocked") {
        const rb = reblockInfo(data, r);
        if (rb) bl.push(h("p", { class: `note ${rb.auto ? "note-warn" : ""}`, text: rb.sentence }));
      }
      const ign = r.dnsbl_ignore || [];
      if (ign.length && listed.length) {
        bl.push(h("p", { class: "note", text: `Vom Admin trotz Listung freigegeben (${ign.join(", ")}) – automatische Sperre erst wieder bei einer weiteren Liste oder nach dem Ende der Listung.` }));
      }
      const notes = [];
      if (r.dnsbl_note) notes.push(r.dnsbl_note);
      if (r.dnsbl_ts) notes.push(`geprüft ${rel(r.dnsbl_ts)}`);
      if (notes.length) bl.push(h("p", { class: "note", title: r.dnsbl_ts ? fmtFull(r.dnsbl_ts) : null, text: notes.join(" · ") }));

      const h1 = r.h1 || {}, h24 = r.h24 || {};
      parts.push(h("div", { class: "relay-grid" },
        h("div", { class: "relay-cell" }, h("h4", { text: "Lastanteil" }),
          shareRow("1 h", r.share_h1, h1.sent || 0), shareRow("24 h", r.share_h24, h24.sent || 0),
          h("div", { class: "counts" },
            h("span", { title: "Jeder erneute Versuch derselben Mail zählt mit" }, h("b", { text: num(h24.deferred || 0) }), " zurückgestellte Zustellversuche · 24 h"),
            h("span", null, h("b", { text: num(h24.bounced || 0) }), " unzustellbar · 24 h"))),
        h("div", { class: "relay-cell" }, bl)));

      // Fußzeile: Erreichbarkeit + letzter Fehler
      const foot = [];
      if (r.state !== "down") {
        foot.push(h("span", { title: r.health_ts ? fmtFull(r.health_ts) : null },
          "SMTP-Prüfung: ", r.healthy ? "ok" : (r.health_msg || "fehlgeschlagen"), r.health_ts ? ` · ${rel(r.health_ts)}` : ""));
      }
      if (r.last_error) {
        const ex = expandable(r.last_error.detail || "(kein Text)", "err-text");
        if (expanded.has(r.id)) { ex.classList.add("open"); ex.setAttribute("aria-expanded", "true"); }
        ex.addEventListener("click", () => { if (ex.classList.contains("open")) expanded.add(r.id); else expanded.delete(r.id); });
        ex.dataset.fk = `err-${r.id}`;
        foot.push(h("span", { class: "err" }, `Letzter Fehler ${fmtWhen(r.last_error.ts)}: `, ex));
      } else {
        foot.push(h("span", { class: "err faint", text: "Keine Fehler in den gespeicherten Zustellungen" }));
      }
      parts.push(h("div", { class: "relay-foot" }, foot));

      return h("article", { class: `card relay is-${r.state}`, "aria-label": `${r.label}, ${st.label}` }, parts);
    }

    refresh();
    ctx.every(10000, refresh);
    const onVis = () => { if (document.visibilityState === "visible" && ctx.alive) refresh(); };
    document.addEventListener("visibilitychange", onVis);
    ctx.onCleanup(() => document.removeEventListener("visibilitychange", onVis));
  };

  /** Würde die automatische Sperre dieses gelistete Relay beim nächsten Blacklist-Lauf (wieder) sperren?
   *  Spiegelt Core.check_dnsbl: Prüfung an, Auto-Sperre an, Anzahl Listen >= Schwelle, und es gibt noch ein
   *  anderes nicht gesperrtes, erreichbares Relay (das letzte wird nie automatisch gesperrt). */
  function reblockInfo(ov, r) {
    if (typeof ov.dnsbl_auto_block !== "boolean") return null;   // Backend ohne diese Felder
    const n = (r.dnsbl_listed || []).length;
    const thr = Math.max(1, Number(ov.dnsbl_threshold) || 1);
    if (!ov.dnsbl_enabled) return { kind: "off", n, thr, auto: false, sentence: "Blacklist-Prüfung ist ausgeschaltet – keine automatische Sperre." };
    if (!ov.dnsbl_auto_block) return { kind: "manual", n, thr, auto: false, sentence: "Automatische Sperre ist ausgeschaltet – Listung wird nur angezeigt." };
    if (n < thr) return { kind: "below", n, thr, auto: false, sentence: `Unter der Sperrschwelle (${n} von ${thr} Listen) – keine automatische Sperre.` };
    const ign = r.dnsbl_ignore || [];
    if (ign.length && (r.dnsbl_listed || []).every((z) => ign.includes(z))) {
      return { kind: "override", n, thr, auto: false, sentence: "Vom Admin trotz Listung freigegeben – keine automatische Sperre, solange keine weitere Liste dazukommt." };
    }
    const others = ov.relays.some((o) => o.id !== r.id && (o.state === "active" || o.state === "standby"));
    if (!others) return { kind: "last", n, thr, auto: false, sentence: "Einziges verfügbares Relay – wird deshalb nicht automatisch gesperrt." };
    return { kind: "yes", n, thr, auto: true, sentence: `Sperrschwelle erreicht (${n} von ${thr} Listen) – wird bei der nächsten Prüfung automatisch gesperrt.` };
  }

  function autoBlockBadge(ov) {
    if (typeof ov.dnsbl_auto_block !== "boolean") return null;
    if (!ov.dnsbl_enabled) return h("span", { class: "badge neutral badge-sm" }, icon("pause"), "Blacklist-Prüfung aus");
    if (!ov.dnsbl_auto_block) return h("span", { class: "badge warn badge-sm" }, icon("warn"), "Automatische Sperre: aus");
    const thr = Math.max(1, Number(ov.dnsbl_threshold) || 1);
    return h("span", { class: "badge good badge-sm" }, icon("shield"),
      `Automatische Sperre: an (ab ${thr} ${thr === 1 ? "Liste" : "Listen"})`);
  }

  /** Fokus zurück auf den Sperren-/Freigeben-Knopf, falls die Karte inzwischen neu gezeichnet wurde */
  function refocusAct(id) {
    if (document.activeElement && document.activeElement !== document.body) return;
    const el = document.querySelector(`[data-fk="act-${CSS.escape(String(id))}"]`);
    if (el) el.focus();
  }

  function blockDialog(relay, relays, done) {
    const others = relays.filter((r) => r.id !== relay.id && r.state !== "blocked");
    const usable = others.filter((r) => r.state !== "down");
    const reason = h("input", { name: "reason", maxlength: "300", autocomplete: "off",
      placeholder: "z. B. Wartung beim Provider, Beschwerde, Test" });
    const until = h("input", { type: "datetime-local", name: "until", min: toLocalInput(new Date()) });
    const preset = (label, hours) => h("button", { type: "button", class: "btn btn-sm", text: label,
      onclick: () => { until.value = hours ? toLocalInput(new Date(Date.now() + hours * 3600e3)) : ""; } });
    const body = [
      h("label", { class: "field" }, h("span", { text: "Grund" }), reason,
        h("span", { class: "hint", text: "Erscheint in der Übersicht und im Protokoll. Leer = „manuell gesperrt“." })),
      h("div", { class: "field" }, h("label", { class: "field-label", for: "block-until", text: "Gesperrt bis (optional)" }),
        until,
        h("div", { class: "presets" }, preset("1 Stunde", 1), preset("4 Stunden", 4), preset("1 Tag", 24),
          preset("1 Woche", 168), preset("unbefristet", 0)),
        h("span", { class: "hint", text: "Ohne Datum bleibt die Sperre bestehen, bis das Relay freigegeben wird." })),
    ];
    until.id = "block-until";
    if (!others.length) {
      body.push(h("div", { class: "notice notice-error notice-row" }, icon("warn"),
        h("div", null, h("strong", { text: "Das ist das letzte nicht gesperrte Relay." }),
          h("div", { text: "Danach wird keine Mail mehr zugestellt – alles bleibt in der Warteschlange, bis ein Relay freigegeben wird." }))));
    } else if (!usable.length) {
      body.push(h("div", { class: "notice notice-warn notice-row" }, icon("warn"),
        h("div", { text: "Alle anderen nicht gesperrten Relays sind derzeit nicht erreichbar. Zustellungen können sich verzögern." })));
    } else if (relay.state === "active") {
      body.push(h("p", { class: "muted", text: "Ein Standby-Relay übernimmt automatisch." }));
    }
    openDialog({
      title: "Relay sperren", sub: relay.label, body, submitLabel: "Sperren", submitClass: "btn-danger-solid",
      onSubmit: async () => {
        let untilTs = null;
        if (until.value) {
          const d = new Date(until.value);
          if (isNaN(d.getTime())) throw new Error("Das Datum ist ungültig.");
          untilTs = Math.floor(d.getTime() / 1000);
          if (untilTs <= nowSec()) throw new Error("Der Zeitpunkt liegt in der Vergangenheit.");
        }
        if (!others.length) {
          const ok = await confirmDialog({ title: "Wirklich das letzte Relay sperren?", danger: true,
            text: `Nach dem Sperren von ${relay.label} steht kein Relay mehr zur Verfügung. Ausgehende Mails werden nicht mehr zugestellt.`,
            confirmLabel: "Trotzdem sperren" });
          if (!ok) return false;
        }
        await api("POST", `/api/relays/${relay.id}/block`, { reason: reason.value.trim(), until: untilTs });
        toast("ok", `${relay.label} gesperrt`, untilTs ? `bis ${fmtFull(untilTs)}` : "unbefristet");
        if (done) await done();
      },
    }).then(() => refocusAct(relay.id));
  }

  async function unblockRelay(relay, ov, done) {
    const listed = relay.dnsbl_listed || [];
    if (listed.length) {
      const rb = reblockInfo(ov, relay);
      const zones = `${listed.length === 1 ? "einer Blacklist" : listed.length + " Blacklists"} (${listed.join(", ")})`;
      const stand = relay.dnsbl_ts ? ` (Stand der letzten Prüfung: ${rel(relay.dnsbl_ts)})` : "";
      let extra, label = "Freigeben";
      if (!rb) {
        extra = h("p", { class: "muted", text: "Ist die automatische Sperre eingeschaltet, wird es bei der nächsten Blacklist-Prüfung wieder gesperrt." });
      } else if (rb.auto || rb.kind === "override" || rb.kind === "last") {
        // Manuelle Freigabe übersteuert die Automatik für genau diese Listen (Core.unblock manual=True)
        label = "Trotzdem freigeben";
        extra = h("div", { class: "notice notice-warn notice-row" }, icon("warn"), h("div", null,
          h("strong", { text: "Die automatische Sperre wird für diese Listen übersteuert. " }),
          `Das Relay bleibt freigegeben, solange es auf keiner weiteren Liste auftaucht (Sperrschwelle: ${rb.thr} ${rb.thr === 1 ? "Liste" : "Listen"}). `,
          "Endet die Listung, gilt die Automatik wieder wie gewohnt. Solange die Listung besteht, können Empfänger Mails über dieses Relay ablehnen."));
      } else {
        const why = {
          off: "Die Blacklist-Prüfung ist ausgeschaltet, das Relay wird nicht automatisch gesperrt.",
          manual: "Die automatische Sperre ist ausgeschaltet, das Relay bleibt nach der Freigabe in Betrieb.",
          below: `Mit ${rb.n} von ${rb.thr} nötigen Listen liegt es unter der Sperrschwelle und bleibt nach der Freigabe in Betrieb.`,
        }[rb.kind];
        extra = h("p", { class: "muted", text: `${why} Mails über dieses Relay können von Empfängern abgelehnt werden, solange die Listung besteht.` });
      }
      const ok = await confirmDialog({ title: "Relay freigeben?", confirmLabel: label,
        text: `${relay.label} steht noch auf ${zones}${stand}.`, extra });
      if (!ok) { refocusAct(relay.id); return; }
    }
    try {
      await api("POST", `/api/relays/${relay.id}/unblock`);
      toast("ok", `${relay.label} freigegeben`);
      if (done) await done();
    } catch (e) { toastErr("Freigeben fehlgeschlagen", e); }
    refocusAct(relay.id);
  }

  // ====================================================================================
  // Ansicht: Statistik
  // ====================================================================================
  const RANGES = [["24h", "24 Stunden"], ["7d", "7 Tage"], ["30d", "30 Tage"], ["90d", "90 Tage"]];

  VIEWS.statistik = (main, params, ctx) => {
    const state = {
      range: RANGES.some((r) => r[0] === params.get("range")) ? params.get("range") : "24h",
      relay: isId(params.get("relay")) ? params.get("relay") : "",
      table: params.get("view") === "table",
    };
    const sync = () => {
      const p = new URLSearchParams();
      if (state.range !== "24h") p.set("range", state.range);
      if (state.relay) p.set("relay", state.relay);
      if (state.table) p.set("view", "table");
      setParams(p);
    };

    const relaySel = selectEl(relayOptions(app.relays, state.relay), state.relay,
      (v) => { state.relay = v; sync(); load(); }, "Relay");
    const tblBtn = h("button", { type: "button", class: "btn", "aria-pressed": String(state.table) });
    const setTblBtn = () => {
      tblBtn.setAttribute("aria-pressed", String(state.table));
      tblBtn.replaceChildren(icon(state.table ? "chart" : "table"), state.table ? "Diagramme" : "Tabelle");
    };
    setTblBtn();
    tblBtn.addEventListener("click", () => { state.table = !state.table; setTblBtn(); sync(); if (data) render(); });

    const content = h("div", null, loading());
    main.append(pageHead("Statistik", "Zustellungen und Einlieferungen im Zeitverlauf"),
      h("div", { class: "toolbar" },
        segmented(RANGES, state.range, (v) => { state.range = v; sync(); load(); }, "Zeitraum"),
        relaySel, h("span", { class: "spacer" }), tblBtn),
      content);

    // Relay-Liste nachladen, falls noch nicht bekannt (Direktaufruf der Seite)
    if (!app.relays.length) {
      api("GET", "/api/overview").then((ov) => {
        app.relays = ov.relays;
        if (!ctx.alive) return;
        fillSelect(relaySel, relayOptions(ov.relays, state.relay), state.relay);
      }).catch(() => {});
    }

    let data = null, seq = 0;
    async function load() {
      const my = ++seq;
      if (data) content.classList.add("is-refreshing");
      try {
        const q = new URLSearchParams({ range: state.range });
        if (state.relay) q.set("relay", state.relay);
        const d = await api("GET", `/api/stats?${q}`);
        if (!ctx.alive || my !== seq) return;
        data = d;
        render();
      } catch (e) {
        if (!ctx.alive || my !== seq || e.status === 401) return;
        setKids(content, errorBox(e, load));
      } finally {
        if (my === seq) content.classList.remove("is-refreshing");
      }
    }

    let disposeChart = null;
    ctx.onCleanup(() => { if (disposeChart) disposeChart(); });

    function render() {
      if (disposeChart) { disposeChart(); disposeChart = null; }
      tip.hide();
      const t = data.totals;
      const all = t.sent + t.deferred + t.bounced + t.rejected;
      const share = (v) => (all ? ` · ${NF1.format((v / all) * 100)} %` : "");
      const keyTile = (key, label, value, sub) => h("div", { class: "tile" },
        h("div", { class: "tile-label" }, key ? h("i", { class: `tile-key key-${key}` }) : null, label),
        h("div", { class: "tile-value", text: value }), h("div", { class: "tile-sub", text: sub }));
      const rangeLabel = RANGES.find((r) => r[0] === data.range)[1];
      const relayName = state.relay ? (app.relays.find((r) => String(r.id) === state.relay) || {}).label || `Relay ${state.relay}` : "";

      const parts = [
        h("div", { class: "tiles" },
          keyTile("sent", "Zugestellt", num(t.sent), all ? `${share(t.sent).slice(3)} aller Vorgänge` : "noch keine Vorgänge"),
          keyTile("deferred", "Zurückgestellt", num(t.deferred), `zurückgestellte Zustellversuche (jede Wiederholung zählt)${share(t.deferred)}`),
          keyTile("bounced", "Unzustellbar", num(t.bounced), `zurückgewiesen${share(t.bounced)}`),
          keyTile("rejected", "Abgelehnt", num(t.rejected), `bei Einlieferung${share(t.rejected)}`),
          keyTile(null, "Volumen", fmtBytes(t.bytes), "zugestellte Datenmenge")),
      ];

      const bucketLabel = data.bucket === "hour" ? "je Stunde" : "je Tag";
      const timelineCard = h("section", { class: "card", "aria-label": "Verlauf" },
        h("div", { class: "card-head" },
          h("div", null, h("h2", { text: "Verlauf" }),
            h("span", { class: "muted", text: `${rangeLabel}, ${bucketLabel}${relayName ? " · " + relayName : ""}` })),
          legend()));
      const tlBody = h("div", { class: "card-body" });
      timelineCard.appendChild(tlBody);
      parts.push(h("div", { class: "section-title" }), timelineCard);

      if (!all) {
        tlBody.appendChild(empty("chart", "Keine Daten im gewählten Zeitraum",
          "In diesem Zeitraum wurden keine Mails verarbeitet. Die Statistik füllt sich, sobald Mails über den Relay laufen."));
      } else if (state.table) {
        tlBody.classList.remove("card-body");
        tlBody.appendChild(h("div", { class: "table-scroll" }, timelineTable(data)));
      } else {
        const chartBox = h("div", { class: "chart" });
        tlBody.appendChild(chartBox);
        disposeChart = mountTimeline(chartBox, data);
      }

      const lists = [
        ["Absenderdomains", data.senders, "sender"],
        ["Empfängerdomains", data.recipients, "rcpt"],
      ];
      const grid = h("div", { class: "stats-grid" });
      for (const [title, items, kind] of lists) grid.appendChild(rankCard(title, items, kind));
      grid.appendChild(state.relay
        ? rankCard("Einliefernde Clients", [], "client", "Für ein einzelnes Relay nicht verfügbar – Clients werden nur gesamt gezählt.")
        : rankCard("Einliefernde Clients", data.clients, "client"));
      if (!state.relay) grid.appendChild(rankCard("Verteilung auf Relays", data.relays, "relay"));
      parts.push(grid);
      setKids(content, ...parts);
    }

    function rankCard(title, items, kind, unavailable) {
      const card = h("section", { class: "card", "aria-label": title },
        h("div", { class: "card-head" }, h("h3", { text: title }),
          h("span", { class: "muted", text: items.length ? `Top ${items.length} nach Anzahl` : "" })));
      if (unavailable) { card.appendChild(empty("info", "Nicht verfügbar", unavailable)); return card; }
      if (!items.length) { card.appendChild(empty("chart", "Keine Daten", "Im gewählten Zeitraum gibt es hier nichts anzuzeigen.")); return card; }
      const nameOf = (it) => (it.name === "" || it.name == null ? "(leer)" : String(it.name));
      if (state.table) {
        card.appendChild(tableEl(
          [kind === "client" ? "Client" : kind === "relay" ? "Relay" : "Domain",
            { t: "zugestellt", cls: "r" }, { t: "zurückgestellt", cls: "r" }, { t: "unzustellbar", cls: "r" },
            { t: "abgelehnt", cls: "r" }, { t: "gesamt", cls: "r" }],
          items.map((it) => h("tr", null,
            h("td", { class: "wrap" }, h("span", { class: kind === "relay" ? "host" : "", text: nameOf(it) }),
              kind === "client" && it.sasl_user ? h("span", { class: "sub", text: `Login: ${it.sasl_user}` }) : null),
            ...SERIES.map((sr) => h("td", { class: "r", text: num(it[sr.key]) })),
            h("td", { class: "r", text: num(it.total) })))));
        return card;
      }
      const max = Math.max(...items.map((i) => i.total), 1);
      const ul = h("ul", { class: "rank" });
      for (const it of items) {
        const bar = h("div", { class: "bar", "aria-hidden": "true" });
        bar.style.width = `${(it.total / max) * 100}%`;
        for (const sr of SERIES) {
          if (!it[sr.key]) continue;
          const seg = h("i", { class: `seg-${sr.key}` });
          seg.style.flex = `${it[sr.key]} 1 0`;
          seg.style.minWidth = "2px";
          bar.appendChild(seg);
        }
        const name = nameOf(it);
        const label = kind === "client" && it.sasl_user ? `${name} (Login ${it.sasl_user})` : name;
        const aria = `${label}: ${num(it.total)} gesamt, ` + SERIES.map((sr) => `${num(it[sr.key])} ${sr.label}`).join(", ");
        const li = h("li", { tabindex: "0", "aria-label": aria },
          h("span", { class: "name", title: label }, h("span", { class: kind === "relay" ? "mono" : "", text: name }),
            kind === "client" && it.sasl_user ? h("span", { class: "sub", text: `· ${it.sasl_user}` }) : null),
          h("span", { class: "total", text: num(it.total) }), bar);
        const show = (x, y) => tip.show(ttRows(label, SERIES.map((sr) => ({ key: sr.key, label: sr.label, value: it[sr.key] })), it.total), x, y);
        li.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
        li.addEventListener("pointerdown", (e) => show(e.clientX, e.clientY));
        li.addEventListener("pointerleave", (e) => { if (e.pointerType !== "touch") tip.hide(); });
        li.addEventListener("focus", () => { const r = li.getBoundingClientRect(); show(r.left + r.width * 0.5, r.bottom - 6); });
        li.addEventListener("blur", () => tip.hide());
        ul.appendChild(li);
      }
      card.appendChild(ul);
      return card;
    }

    load();
  };

  function bucketTitle(t, bucket, long) {
    const d = new Date(t * 1000);
    if (bucket === "hour") {
      const e = new Date((t + 3600) * 1000);
      return `${WD[d.getDay()]} ${fmtDate(t)}, ${pad2(d.getHours())}–${pad2(e.getHours())} Uhr`;
    }
    return long ? `${WDL[d.getDay()]}, ${fmtDate(t, true)}` : `${WD[d.getDay()]} ${fmtDate(t)}`;
  }

  function timelineTable(data) {
    const rows = data.timeline.slice().reverse().map((b) => {
      const total = b.sent + b.deferred + b.bounced + b.rejected;
      return h("tr", null, h("td", { class: "nowrap", text: bucketTitle(b.t, data.bucket, true) }),
        ...SERIES.map((sr) => h("td", { class: "r", text: num(b[sr.key]) })), h("td", { class: "r", text: num(total) }));
    });
    return tableEl([data.bucket === "hour" ? "Stunde" : "Tag", { t: "zugestellt", cls: "r" }, { t: "zurückgestellt", cls: "r" },
      { t: "unzustellbar", cls: "r" }, { t: "abgelehnt", cls: "r" }, { t: "gesamt", cls: "r" }], rows);
  }

  function niceTicks(max, count = 4) {
    if (max <= 0) return [0, 1];
    const raw = max / count;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = (mag >= 10 ? [1, 2, 2.5, 5, 10] : [1, 2, 5, 10]).map((m) => m * mag).find((x) => x >= raw) || mag * 10;
    const st = Math.max(1, Math.round(step));
    const ticks = [];
    for (let v = 0; v < max + st; v += st) { ticks.push(v); if (v >= max) break; }
    return ticks;
  }

  /** Gestapeltes Säulendiagramm (SVG). Zeichnet bei Größenänderung neu. */
  function mountTimeline(box, data) {
    let lastW = 0, ro = null;
    const draw = () => {
      const W = Math.max(280, Math.floor(box.clientWidth));
      if (W === lastW) return;
      lastW = W;
      setKids(box, buildTimeline(W, data));
    };
    draw();
    if (window.ResizeObserver) {
      ro = new ResizeObserver(() => draw());
      ro.observe(box);
    }
    return () => { if (ro) ro.disconnect(); };
  }

  function buildTimeline(W, data) {
    const tl = data.timeline;
    const n = tl.length;
    const totals = tl.map((b) => b.sent + b.deferred + b.bounced + b.rejected);
    const ticks = niceTicks(Math.max(...totals, 1));
    const top = ticks[ticks.length - 1];
    const tickLabels = ticks.map((v) => compact(v));
    const ML = Math.max(28, Math.max(...tickLabels.map((t) => t.length)) * 6.6 + 10);
    const MR = 6, MT = 8, PH = W < 520 ? 170 : 220, XB = 26;
    const H = MT + PH + XB;
    const PW = W - ML - MR;
    const band = PW / n;
    let barW = Math.min(24, band * 0.7);
    if (band - barW < 2) barW = Math.max(1, band - 2);
    const scale = PH / top;
    const y0 = MT + PH;
    const GAP = 2;

    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", tabindex: "0",
      "aria-label": `Gestapeltes Säulendiagramm, ${n} ${data.bucket === "hour" ? "Stunden" : "Tage"}. Pfeiltasten wählen einen Zeitpunkt; Werte auch über „Tabelle“.` });

    // Raster + Y-Achse
    const grid = s("g");
    ticks.forEach((v, i) => {
      const y = Math.round(y0 - v * scale) + 0.5;
      if (i > 0) grid.appendChild(s("line", { class: "gridline", x1: ML, x2: W - MR, y1: y, y2: y }));
      grid.appendChild(s("text", { class: "tick", x: ML - 8, y: y + 4, "text-anchor": "end" }, tickLabels[i]));
    });
    svg.appendChild(grid);

    // X-Beschriftung
    const minSpacing = 64;
    const xg = s("g");
    const labelAt = [];
    if (data.bucket === "hour") {
      const steps = [1, 2, 3, 4, 6, 12, 24, 48];
      const step = steps.find((st) => st * band >= minSpacing) || 48;
      tl.forEach((b, i) => {
        const d = new Date(b.t * 1000);
        const hr = d.getHours();
        if (step >= 24 ? hr === 0 && (step === 24 || d.getDate() % 2 === 0) : hr % step === 0) {
          labelAt.push([i, hr === 0 && step > 1 ? `${WD[d.getDay()]} ${fmtDate(b.t)}` : `${pad2(hr)}:00`]);
        }
      });
    } else {
      const steps = [1, 2, 7, 14, 28];
      const step = steps.find((st) => st * band >= minSpacing) || 28;
      tl.forEach((b, i) => {
        const d = new Date(b.t * 1000);
        let ok;
        if (step === 1) ok = true;
        else if (step === 2) ok = (n - 1 - i) % 2 === 0;
        else if (step === 7) ok = d.getDay() === 1;
        else if (step === 14) ok = d.getDay() === 1 && Math.floor(b.t / (7 * 86400)) % 2 === 0;
        else ok = d.getDate() === 1;
        if (ok) labelAt.push([i, fmtDate(b.t)]);
      });
    }
    let lastRight = -Infinity;
    for (const [i, text] of labelAt) {
      const cx = ML + band * (i + 0.5);
      const w = text.length * 6.2;
      let anchor = "middle", x = cx;
      if (cx - w / 2 < ML - 10) { anchor = "start"; x = Math.max(cx - band / 2, 2); }
      if (cx + w / 2 > W) { anchor = "end"; x = W - 2; }
      const left = anchor === "start" ? x : anchor === "end" ? x - w : x - w / 2;
      if (left < lastRight + 8) continue;
      lastRight = left + w;
      xg.appendChild(s("line", { class: "gridline", x1: Math.round(cx) + 0.5, x2: Math.round(cx) + 0.5, y1: y0, y2: y0 + 4 }));
      xg.appendChild(s("text", { class: "tick", x, y: y0 + 18, "text-anchor": anchor }, text));
    }
    svg.appendChild(xg);

    // Säulen
    const cols = [];
    const bars = s("g");
    tl.forEach((b, i) => {
      const g = s("g", { class: "col" });
      const xBand = ML + band * i;
      g.appendChild(s("rect", { class: "hover-band", x: xBand, y: MT, width: band, height: PH }));
      const x = xBand + (band - barW) / 2;
      const segs = SERIES.map((sr) => ({ key: sr.key, v: b[sr.key] })).filter((sg) => sg.v > 0);
      let y = y0;
      segs.forEach((sg, k) => {
        const hFull = sg.v * scale;
        const isTop = k === segs.length - 1;
        const hDraw = Math.max(1, isTop ? hFull : hFull - GAP);
        const yTop = y - hFull;
        if (isTop) {
          const r = Math.min(4, barW / 2, hDraw);
          const yt = y - hDraw;
          const d = `M${x},${y}V${yt + r}Q${x},${yt} ${x + r},${yt}H${x + barW - r}Q${x + barW},${yt} ${x + barW},${yt + r}V${y}Z`;
          g.appendChild(s("path", { class: `fill-${sg.key}`, d }));
        } else {
          g.appendChild(s("rect", { class: `fill-${sg.key}`, x, y: y - hFull + GAP, width: barW, height: hDraw }));
        }
        y = yTop;
      });
      bars.appendChild(g);
      cols.push(g);
    });
    svg.appendChild(bars);
    svg.appendChild(s("line", { class: "baseline", x1: ML, x2: W - MR, y1: y0 + 0.5, y2: y0 + 0.5 }));

    // Interaktion: Hover pro Säule, Tastatur per Pfeiltasten
    let hot = -1;
    const content = (i) => {
      const b = tl[i];
      return ttRows(bucketTitle(b.t, data.bucket, true),
        SERIES.map((sr) => ({ key: sr.key, label: sr.label, value: b[sr.key] })), totals[i]);
    };
    const setHot = (i) => {
      if (hot >= 0 && cols[hot]) cols[hot].classList.remove("hot");
      hot = i;
      if (i >= 0) cols[i].classList.add("hot");
    };
    cols.forEach((g, i) => {
      g.addEventListener("pointermove", (e) => { setHot(i); tip.show(content(i), e.clientX, e.clientY); });
      g.addEventListener("pointerdown", (e) => { setHot(i); tip.show(content(i), e.clientX, e.clientY); });
      g.addEventListener("pointerleave", (e) => { if (e.pointerType === "touch") return; setHot(-1); tip.hide(); });
    });
    const showAt = (i) => {
      setHot(i);
      const r = cols[i].firstChild.getBoundingClientRect();
      tip.show(content(i), r.left + r.width / 2, r.top + 20);
    };
    svg.addEventListener("keydown", (e) => {
      let i = hot;
      if (e.key === "ArrowRight") i = Math.min(n - 1, hot < 0 ? n - 1 : hot + 1);
      else if (e.key === "ArrowLeft") i = Math.max(0, hot < 0 ? n - 1 : hot - 1);
      else if (e.key === "Home") i = 0;
      else if (e.key === "End") i = n - 1;
      else if (e.key === "Escape") { setHot(-1); tip.hide(); return; }
      else return;
      e.preventDefault();
      showAt(i);
    });
    svg.addEventListener("blur", () => { setHot(-1); tip.hide(); });
    return svg;
  }

  // ====================================================================================
  // Ansicht: Zustellungen
  // ====================================================================================
  const DFILTER = [["", "Alle"], ["problems", "Nur Probleme"], ["sent", "Zugestellt"], ["deferred", "Zurückgestellt"],
    ["bounced", "Unzustellbar"], ["rejected", "Abgelehnt"]];

  VIEWS.zustellungen = (main, params, ctx) => {
    const state = {
      status: DFILTER.some((f) => f[0] === params.get("status")) ? params.get("status") : "",
      q: params.get("q") || "",
      relay: isId(params.get("relay")) ? params.get("relay") : "",
      limit: ["100", "200", "500", "1000"].includes(params.get("limit")) ? params.get("limit") : "200",
    };
    const sync = () => {
      const p = new URLSearchParams();
      for (const k of ["status", "q", "relay"]) if (state[k]) p.set(k, state[k]);
      if (state.limit !== "200") p.set("limit", state.limit);
      setParams(p);
    };
    const search = h("input", { type: "search", value: state.q, placeholder: "Domain, IP, Login, Queue-ID, Antwort",
      "aria-label": "Suche in Domains, Client-IP, Login, Queue-ID und SMTP-Antwort", "aria-describedby": "deliv-search-help",
      autocomplete: "off", spellcheck: "false" });
    let deb;
    search.addEventListener("input", () => { clearTimeout(deb); deb = setTimeout(() => { state.q = search.value.trim(); sync(); load(); }, 300); });
    ctx.onCleanup(() => clearTimeout(deb));
    const relaySel = selectEl(relayOptions(app.relays, state.relay), state.relay,
      (v) => { state.relay = v; sync(); load(); }, "Relay");
    const limitSel = selectEl([["100", "100 Einträge"], ["200", "200 Einträge"], ["500", "500 Einträge"], ["1000", "1000 Einträge"]],
      state.limit, (v) => { state.limit = v; sync(); load(); }, "Anzahl");
    const refreshBtn = h("button", { type: "button", class: "btn" }, icon("refresh"), "Aktualisieren");
    refreshBtn.addEventListener("click", busyButton(refreshBtn, () => load()));
    const content = h("div", { class: "card" }, loading());
    main.append(pageHead("Zustellungen", "Einzelne Zustellversuche und abgelehnte Einlieferungen, neueste zuerst", [refreshBtn]),
      h("div", { class: "toolbar" },
        segmented(DFILTER, state.status, (v) => { state.status = v; sync(); load(); }, "Status"),
        h("div", { class: "search grow" }, icon("search"), search), relaySel, limitSel),
      h("p", { class: "hint toolbar-help", id: "deliv-search-help",
        text: "Die Suche findet Teile von Absender- und Empfängerdomain, Client-IP, Login, Queue-ID und dem Text der SMTP-Antwort (z. B. „Greylisting“, „5.7.1“ oder einen Blacklist-Namen)." }),
      content);

    if (!app.relays.length) {
      api("GET", "/api/overview").then((ov) => {
        app.relays = ov.relays;
        if (!ctx.alive) return;
        fillSelect(relaySel, relayOptions(ov.relays, state.relay), state.relay);
      }).catch(() => {});
    }

    let seq = 0, has = false;
    async function load() {
      const my = ++seq;
      if (has) content.classList.add("is-refreshing");
      try {
        const q = new URLSearchParams({ limit: state.limit });
        if (state.status) q.set("status", state.status);
        if (state.q) q.set("q", state.q);
        if (state.relay) q.set("relay", state.relay);
        const d = await api("GET", `/api/deliveries?${q}`);
        if (!ctx.alive || my !== seq) return;
        has = true;
        render(d);
      } catch (e) {
        if (!ctx.alive || my !== seq || e.status === 401) return;
        setKids(content, errorBox(e, load));
      } finally {
        if (my === seq) content.classList.remove("is-refreshing");
      }
    }

    function render(d) {
      const items = d.items || [];
      const filtered = state.status || state.q || state.relay;
      const foot = h("div", { class: "table-foot" },
        h("span", { text: items.length >= Number(state.limit)
          ? `Die neuesten ${num(items.length)} Einträge – für ältere Einträge Filter oder Suche verwenden.`
          : `${num(items.length)} ${items.length === 1 ? "Eintrag" : "Einträge"}` }),
        h("span", { text: `Einzelne Zustellungen werden ${d.detail_retention_days} Tage aufbewahrt, Summen länger in der Statistik.` }));
      if (!items.length) {
        setKids(content, filtered
          ? empty("search", "Keine Treffer", "Für diesen Filter gibt es keine gespeicherten Zustellungen. Die Suche berücksichtigt auch den Text der SMTP-Antwort.",
            h("button", { type: "button", class: "btn", text: "Filter zurücksetzen", onclick: () => {
              state.status = ""; state.q = ""; state.relay = ""; search.value = ""; relaySel.value = "";
              main.querySelectorAll(".seg button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === "")));
              sync(); load();
            } }))
          : empty("mail", "Noch keine Zustellungen", "Sobald Mails über den Relay laufen, erscheinen sie hier."), foot);
        return;
      }
      const rows = items.map((it) => h("tr", null,
        h("td", { class: "nowrap num", title: fmtFull(it.ts), text: fmtWhen(it.ts, true) }),
        h("td", { class: "nowrap" }, badge(DSTATUS, it.status, true), it.dsn ? h("span", { class: "sub mono", text: it.dsn }) : null),
        h("td", { class: "wrap", text: it.sender_domain }),
        h("td", { class: "wrap", text: it.rcpt_domain }),
        h("td", { class: "host" }, it.relay ? it.relay : h("span", { class: "faint", text: it.status === "rejected" ? "–" : "unbekannt" })),
        h("td", { class: "wrap" }, h("span", { class: "mono", text: it.client || "–" }), it.sasl_user ? h("span", { class: "sub", text: `Login: ${it.sasl_user}` }) : null),
        h("td", { class: "r nowrap", text: it.status === "rejected" ? "–" : fmtDelay(it.delay) }),
        h("td", { class: "reply" }, it.detail ? expandable(it.detail, "err-text") : h("span", { class: "faint", text: "–" }))));
      const tbl = tableEl(["Zeit", "Status", "Absender", "Empfänger", "Relay", "Client", { t: "Verzögerung", cls: "r" }, "Antwort"], rows);
      tbl.firstChild.classList.add("tbl-deliv");
      setKids(content, h("div", { class: "table-scroll" }, tbl), foot);
    }

    load();
  };

  // ====================================================================================
  // Ansicht: Warteschlange
  // ====================================================================================
  const QNAMES = { active: "in Zustellung", deferred: "zurückgestellt", hold: "angehalten", incoming: "eingehend", maildrop: "eingehend" };

  VIEWS.warteschlange = (main, params, ctx) => {
    const flushBtn = h("button", { type: "button", class: "btn btn-primary" }, icon("send"), "Jetzt zustellen");
    const refreshBtn = h("button", { type: "button", class: "btn" }, icon("refresh"), "Aktualisieren");
    const sub = h("span", null, "Mails, die noch nicht an ein Relay übergeben werden konnten");
    const head = h("div");
    const content = h("div", { class: "card" }, loading());
    main.append(pageHead("Warteschlange", sub, [refreshBtn, flushBtn]), head, content);

    let has = false, inflight = null, failing = false;
    function load() {
      // postqueue kann bis zu 30 s brauchen: keine zweite Abfrage starten, solange eine läuft
      if (inflight) return inflight;
      if (has) content.classList.add("is-refreshing");
      inflight = (async () => {
        try {
          const d = await api("GET", "/api/queue");
          if (!ctx.alive) return;
          has = true; failing = false;
          render(d);
        } catch (e) {
          if (!ctx.alive || e.status === 401) return;
          if (!has) setKids(content, errorBox(e, load));
          else if (!failing) toast("err", "Warteschlange konnte nicht aktualisiert werden", e.message);
          failing = true;
        } finally { content.classList.remove("is-refreshing"); inflight = null; }
      })();
      return inflight;
    }

    refreshBtn.addEventListener("click", busyButton(refreshBtn, () => load()));
    flushBtn.addEventListener("click", busyButton(flushBtn, async () => {
      try {
        await api("POST", "/api/queue/flush");
        toast("ok", "Zustellung angestoßen", "Postfix versucht jetzt, alle wartenden Mails zuzustellen.");
        ctx.later(2500, load);
      } catch (e) { toastErr("Anstoßen fehlgeschlagen", e); }
    }));

    function render(d) {
      const items = d.items || [];
      const oldest = items.reduce((m, it) => (it.arrival && (!m || it.arrival < m) ? it.arrival : m), 0);
      const sizeSum = items.reduce((a, it) => a + (Number(it.size) || 0), 0);
      setKids(head, 
        d.error ? h("div", { class: "notice notice-warn notice-row inline-error" }, icon("warn"),
          h("div", null, h("strong", { text: "Warteschlange konnte nicht vollständig gelesen werden: " }), h("span", { text: d.error }))) : null,
        h("div", { class: "tiles" },
          h("div", { class: "tile" }, h("div", { class: "tile-label", text: "Mails in der Warteschlange" }),
            h("div", { class: "tile-value", text: d.error && !d.count ? "?" : num(d.count) })),
          h("div", { class: "tile" }, h("div", { class: "tile-label", text: "Älteste Mail" }),
            h("div", { class: "tile-value", text: oldest ? rel(oldest).replace(/^vor /, "") : "–" }),
            h("div", { class: "tile-sub", text: oldest ? `seit ${fmtWhen(oldest)}` : "" })),
          h("div", { class: "tile" }, h("div", { class: "tile-label", text: "Größe (angezeigt)" }),
            h("div", { class: "tile-value", text: fmtBytes(sizeSum) }))),
        h("div", { class: "section-title" }));
      if (!items.length) {
        setKids(content, d.error
          ? empty("warn", "Warteschlange nicht lesbar", "Der Inhalt konnte nicht ermittelt werden – die Warteschlange ist nicht unbedingt leer.")
          : empty("ok", "Die Warteschlange ist leer", "Alle Mails wurden an die Relays übergeben."));
        return;
      }
      const rows = items.map((it) => h("tr", null,
        h("td", { class: "nowrap num", title: it.arrival ? fmtFull(it.arrival) : null },
          it.arrival ? fmtWhen(it.arrival) : "–", it.arrival ? h("span", { class: "sub", text: rel(it.arrival) }) : null),
        h("td", { class: "nowrap" }, QNAMES[it.queue] || it.queue || "–", h("span", { class: "sub mono", text: it.qid || "" })),
        h("td", { class: "wrap", text: it.sender_domain || "–" }),
        h("td", { class: "wrap" }, h("div", { class: "chips" }, (it.rcpt_domains || []).map((dm) => h("span", { class: "chip chip-neutral", text: dm || "(leer)" })))),
        h("td", { class: "r nowrap", text: it.size != null ? fmtBytes(it.size) : "–" }),
        h("td", { class: "reply" }, it.reason ? expandable(it.reason, "err-text") : h("span", { class: "faint", text: "wartet auf nächsten Versuch" }))));
      setKids(content, h("div", { class: "table-scroll" }, tableEl(
        ["Eingang", "Status", "Absenderdomain", "Empfängerdomains", { t: "Größe", cls: "r" }, "Grund"], rows)),
        d.count > items.length ? h("div", { class: "table-foot", text: `Angezeigt werden ${num(items.length)} von ${num(d.count)} Mails.` }) : null);
    }

    load();
    ctx.every(15000, load);
  };

  // ====================================================================================
  // Ansicht: Einstellungen
  // ====================================================================================
  const targetCount = (total, pct) => (total <= 0 ? 0 : Math.max(1, Math.ceil(total * Math.min(100, Math.max(1, pct)) / 100)));

  VIEWS.einstellungen = (main, params, ctx) => {
    const jump = (id, text) => h("a", { class: "btn btn-sm btn-ghost", href: `#/einstellungen?s=${id}`, text,
      onclick: (e) => { e.preventDefault(); const t = document.getElementById(`set-${id}`); if (t) t.scrollIntoView({ behavior: scrollBehavior(), block: "start" }); } });
    const secRelays = h("section", { class: "card", id: "set-relays" }, loading());
    const secSettings = h("section", { class: "card", id: "set-pruefung" }, loading());
    const secUsers = h("section", { class: "card", id: "set-benutzer" }, loading());
    const secPw = h("section", { class: "card", id: "set-passwort" });
    main.append(pageHead("Einstellungen", "Änderungen werden sofort übernommen und im Protokoll vermerkt"),
      h("nav", { class: "settings-nav", "aria-label": "Abschnitte" }, jump("relays", "Relays"), jump("pruefung", "Verteilung & Prüfungen"),
        jump("benutzer", "SMTP-Benutzer"), jump("passwort", "Admin-Passwort")),
      h("div", { class: "settings" }, secRelays, secSettings, secUsers, secPw));

    let settings = null;
    let relays = [];
    let refreshCalc = null;   // aktualisiert nur den Hinweis „Bei n Relays …“, ohne das Formular neu zu zeichnen

    // ---------- (a) Relays ----------
    async function loadRelays() {
      try {
        const ov = await api("GET", "/api/overview");
        if (!ctx.alive) return;
        relays = ov.relays;
        app.relays = relays;
        renderRelays();
        if (refreshCalc) refreshCalc();   // ungespeicherte Eingaben im Einstellungsformular bleiben erhalten
      } catch (e) {
        if (ctx.alive && e.status !== 401) setKids(secRelays, errorBox(e, loadRelays));
      }
    }

    function relayDialog(r) {
      const host = h("input", { name: "host", value: r ? r.host : "", required: true, autocomplete: "off", spellcheck: "false",
        placeholder: "relay1.provider.example", autocapitalize: "off" });
      const port = h("input", { name: "port", type: "number", min: "1", max: "65535", value: String(r ? r.port : 25), required: true });
      const ip = h("input", { name: "public_ip", value: r ? r.public_ip || "" : "", autocomplete: "off", spellcheck: "false",
        placeholder: "leer = Adresse des Hostnamens" });
      return openDialog({
        title: r ? "Relay bearbeiten" : "Relay hinzufügen", sub: r ? r.label : "Ein öffentlicher SMTP-Relay, über den ausgehende Mails versendet werden.",
        submitLabel: r ? "Speichern" : "Hinzufügen",
        body: [
          h("div", { class: "form-grid" },
            h("label", { class: "field span-all" }, h("span", { text: "Hostname" }), host),
            h("label", { class: "field" }, h("span", { text: "Port" }), port, h("span", { class: "hint", text: "Meist 25, bei Submission 587." })),
            h("label", { class: "field span-all" }, h("span", { text: "Öffentliche Versand-IP (optional)" }), ip,
              h("span", { class: "hint", text: "Für die Blacklist-Prüfung. Nur nötig, wenn der Relay Mails über eine andere IP verschickt als die, auf die sein Hostname zeigt." }))),
        ],
        onSubmit: async () => {
          const body = { host: host.value.trim(), port: Number(port.value), public_ip: ip.value.trim() };
          if (!body.host) throw new Error("Bitte einen Hostnamen angeben.");
          if (!Number.isInteger(body.port) || body.port < 1 || body.port > 65535) throw new Error("Port muss zwischen 1 und 65535 liegen.");
          if (r) await api("PUT", `/api/relays/${r.id}`, body);
          else await api("POST", "/api/relays", body);
          toast("ok", r ? "Relay gespeichert" : "Relay hinzugefügt", body.host);
          loadRelays();
        },
      });
    }

    async function deleteRelay(r) {
      const rest = relays.filter((x) => x.id !== r.id && x.state !== "blocked");
      const ok = await confirmDialog({
        title: "Relay löschen?", danger: true, confirmLabel: "Löschen",
        text: `${r.label} wird entfernt und nicht mehr für den Versand benutzt. Die Statistik behält die bisherigen Zahlen.`,
        extra: !rest.length ? h("div", { class: "notice notice-error notice-row" }, icon("warn"),
          h("div", { text: "Danach ist kein nutzbares Relay mehr vorhanden – ausgehende Mails bleiben in der Warteschlange." })) : null,
      });
      if (!ok) return;
      try {
        await api("DELETE", `/api/relays/${r.id}`);
        toast("ok", "Relay gelöscht", r.label);
        loadRelays();
      } catch (e) { toastErr("Löschen fehlgeschlagen", e); }
    }

    function renderRelays() {
      const add = h("button", { type: "button", class: "btn btn-primary btn-sm", onclick: () => relayDialog(null) }, icon("plus"), "Relay hinzufügen");
      const head = h("div", { class: "card-head" },
        h("div", null, h("h2", { text: "Relays verwalten" }),
          h("p", { class: "muted", text: "Die SMTP-Relays, auf die ausgehende Mails verteilt werden." })), add);
      if (!relays.length) {
        setKids(secRelays, head, empty("mail", "Noch keine Relays", "Lege das erste Relay an. Ohne Relay kann keine Mail zugestellt werden."));
        return;
      }
      const rows = relays.map((r) => h("tr", null,
        h("td", { class: "host" }, r.host),
        h("td", { class: "r num", text: String(r.port) }),
        h("td", null, r.public_ip ? h("span", { class: "mono", text: r.public_ip }) : h("span", { class: "faint", text: "aus Hostname" })),
        h("td", { class: "r nowrap", title: "Vom Relay per EHLO (SIZE) angekündigt" },
          r.size_limit ? fmtBytes(r.size_limit) : h("span", { class: "faint", text: "–" })),
        h("td", null, badge(STATE, r.state, true)),
        h("td", { class: "r nowrap" },
          h("button", { type: "button", class: "btn btn-sm btn-ghost", "aria-label": `${r.label} bearbeiten`, onclick: () => relayDialog(r) }, icon("edit"), "Bearbeiten"),
          h("button", { type: "button", class: "btn btn-sm btn-ghost", "aria-label": `${r.label} löschen`, onclick: () => deleteRelay(r) }, icon("trash"), "Löschen"))));
      setKids(secRelays, head, tableEl(["Hostname", { t: "Port", cls: "r" }, "Versand-IP", { t: "Max. Größe", cls: "r" }, "Zustand", { t: "", cls: "r" }], rows));
    }

    // ---------- (b) Verteilung & Prüfungen ----------
    async function loadSettings() {
      try {
        const st = await api("GET", "/api/settings");
        if (!ctx.alive) return;
        settings = st;
        renderSettings();
      } catch (e) {
        if (ctx.alive && e.status !== 401) setKids(secSettings, errorBox(e, loadSettings));
      }
    }

    function renderSettings() {
      const st = settings;
      const numField = (key, label, unit, min, max, hint) => {
        const inp = h("input", { type: "number", name: key, min: String(min), max: String(max), value: String(st[key] ?? ""), required: true });
        return { inp, el: h("label", { class: "field" }, h("span", { text: label }),
          h("span", { class: "suffix-input" }, inp, unit ? h("span", { text: unit }) : null),
          hint ? h("span", { class: "hint" }, hint) : null) };
      };
      const checkField = (key, label, hint) => {
        const inp = h("input", { type: "checkbox", name: key, checked: !!st[key] });
        return { inp, el: h("label", { class: "check" }, inp, h("span", null, h("strong", { text: label }), hint ? h("span", { class: "hint", text: hint }) : null)) };
      };

      const calc = h("span");
      const ap = numField("active_percent", "Anteil aktiver Relays", "%", 1, 100, calc);
      const updCalc = () => {
        const n = relays.length, t = targetCount(n, Number(ap.inp.value) || 0);
        calc.textContent = n ? `Bei ${n} Relays: ${t} aktiv, ${n - t} in Reserve.` : "Noch keine Relays angelegt.";
      };
      ap.inp.addEventListener("input", updCalc);
      updCalc();
      refreshCalc = updCalc;
      const hi = numField("health_interval", "Erreichbarkeit prüfen alle", "Sekunden", 10, 3600,
        "SMTP-Verbindung mit Banner und EHLO. Nach 2 Fehlschlägen in Folge gilt ein Relay als nicht erreichbar, nach 2 Erfolgen wieder als erreichbar.");
      const en = checkField("dnsbl_enabled", "Blacklist-Prüfung einschalten", "Die öffentlichen IPs der Relays werden regelmäßig bei DNS-Blacklists abgefragt.");
      const ab = checkField("dnsbl_auto_block", "Gelistete Relays automatisch sperren",
        "Und automatisch wieder freigeben, sobald sie nicht mehr gelistet sind. Das letzte verfügbare Relay wird nie automatisch gesperrt.");
      const th = numField("dnsbl_threshold", "Sperren ab", "Listen", 1, 20, "Auf wie vielen Blacklists ein Relay stehen muss, bevor es automatisch gesperrt wird.");
      const iv = numField("dnsbl_interval_min", "Blacklists prüfen alle", "Minuten", 5, 1440, null);
      const zones = h("textarea", { name: "dnsbl_zones", rows: "8", spellcheck: "false", autocapitalize: "off" });
      zones.value = String(st.dnsbl_zones || "").split(/[\s,]+/).filter(Boolean).join("\n");
      const key = h("input", { type: "password", name: "spamhaus_dqs_key", autocomplete: "off", spellcheck: "false",
        placeholder: st.spamhaus_dqs_key_set ? "•••••••• (hinterlegt – leer lassen zum Beibehalten)" : "nicht hinterlegt" });
      const keyRemove = h("input", { type: "checkbox", name: "remove_key" });
      const TLS = [
        ["may", "Opportunistisch (Standard)", "TLS, wenn das Relay es anbietet, sonst unverschlüsselt – ein Angreifer im Netz kann die Verschlüsselung unterdrücken."],
        ["encrypt", "TLS erzwingen", "Nur verschlüsselt zustellen; das Zertifikat des Relays wird nicht geprüft (schützt vor Mitlesen, nicht vor einem untergeschobenen Relay)."],
        ["verify", "TLS mit Zertifikatsprüfung", "Nur verschlüsselt und nur mit gültigem Zertifikat, das zum Hostnamen des Relays passt (Relays, die per IP-Adresse eingetragen sind oder ein selbstsigniertes Zertifikat haben, scheitern)."],
      ];
      const tlsNow = TLS.some((t) => t[0] === st.relay_tls) ? st.relay_tls : "may";
      const tlsInputs = TLS.map(([v]) => h("input", { type: "radio", name: "relay_tls", value: v, checked: v === tlsNow }));
      const tlsWarn = h("div", { class: "notice notice-warn notice-row span-all", hidden: tlsNow === "may" }, icon("warn"),
        h("div", { text: "Kann ein Relay das nicht (kein STARTTLS bzw. kein passendes Zertifikat), werden alle Mails an dieses Relay zurückgestellt und bleiben in der Warteschlange – nicht zurückgewiesen. Vorher prüfen, ob alle Relays es unterstützen." }));
      const tlsValue = () => (tlsInputs.find((i) => i.checked) || {}).value || "may";
      tlsInputs.forEach((i) => i.addEventListener("change", () => { tlsWarn.hidden = tlsValue() === "may"; }));
      const rd = numField("retention_days", "Statistik aufbewahren", "Tage", 1, 3650, "Stündliche Summen für Diagramme und Ranglisten.");
      const dd = numField("detail_retention_days", "Einzelne Zustellungen aufbewahren", "Tage", 1, 365, "Detailzeilen unter „Zustellungen“ inkl. SMTP-Antwort.");
      const syncDis = () => { for (const f of [ab.inp, th.inp, iv.inp, zones, key]) f.disabled = !en.inp.checked; };
      en.inp.addEventListener("change", syncDis);
      syncDis();

      const saveBtn = h("button", { type: "submit", class: "btn btn-primary", text: "Einstellungen speichern" });
      const msg = h("p", { class: "form-error", role: "alert", hidden: true });

      const nets = Array.isArray(st.mynetworks) ? st.mynetworks : String(st.mynetworks || "").split(/[\s,]+/).filter(Boolean);
      const form = h("form", { class: "card-body", novalidate: true },
        h("div", { class: "fieldset", role: "group", "aria-label": "Verteilung" }, h("h3", { class: "legend-title", text: "Verteilung" }),
          h("div", { class: "form-grid" }, ap.el, hi.el)),
        h("div", { class: "fieldset", role: "group", "aria-label": "Blacklist-Prüfung (DNSBL)" }, h("h3", { class: "legend-title", text: "Blacklist-Prüfung (DNSBL)" }),
          h("div", { class: "form-grid" },
            h("div", { class: "span-all" }, en.el), h("div", { class: "span-all" }, ab.el), th.el, iv.el,
            h("label", { class: "field span-all" }, h("span", { text: "Blacklist-Zonen" }), zones,
              h("span", { class: "hint", text: "Eine Zone pro Zeile (oder durch Leerzeichen getrennt). Spamhaus-Zonen wie zen.spamhaus.org werden direkt abgefragt – mit DQS-Key automatisch über den Data Query Service." })),
            h("div", { class: "field span-all" },
              h("label", { class: "field-label", for: "dqs-key", text: "Spamhaus-DQS-Key (optional)" }),
              key,
              h("span", { class: "hint", text: "Nur nötig, wenn Spamhaus die direkten Anfragen dieses Servers nicht beantwortet (Spamhaus antwortet z. B. nicht über große öffentliche DNS-Resolver oder bei hohem Volumen). Gilt nur für eingetragene Spamhaus-Zonen. Den kostenlosen Key gibt es nach Registrierung beim Spamhaus Data Query Service. Ein gespeicherter Key wird nicht wieder angezeigt." }),
              st.spamhaus_dqs_key_set ? h("label", { class: "check" }, keyRemove, h("span", null, h("strong", { text: "Hinterlegten Key entfernen" }))) : null))),
        h("div", { class: "fieldset", role: "radiogroup", "aria-label": "Verschlüsselung zu den Relays" }, h("h3", { class: "legend-title", text: "Verschlüsselung zu den Relays (TLS)" }),
          h("div", { class: "form-grid" },
            TLS.map(([v, label, hint], i) => h("label", { class: "check span-all" }, tlsInputs[i],
              h("span", null, h("strong", { text: label }), h("span", { class: "hint", text: hint })))),
            tlsWarn)),
        h("div", { class: "fieldset", role: "group", "aria-label": "Aufbewahrung" }, h("h3", { class: "legend-title", text: "Aufbewahrung" }),
          h("div", { class: "form-grid" }, rd.el, dd.el)),
        h("div", { class: "fieldset", role: "group", "aria-label": "Server (nur lesen)" }, h("h3", { class: "legend-title", text: "Server (nur lesen)" }),
          h("dl", { class: "kv" },
            h("dt", { text: "Erlaubte Netze (Port 25)" }), h("dd", null, h("div", { class: "chips" }, nets.map((n) => h("span", { class: "chip chip-neutral", text: n })))),
            h("dt", { text: "SMTP-Port" }), h("dd", { class: "mono", text: String(st.smtp_port ?? "–") }),
            h("dt", { text: "Submission-Port (mit Login)" }), h("dd", { class: "mono", text: String(st.submission_port ?? "–") }),
            st.message_size_limit != null ? [h("dt", { text: "Maximale Mailgröße" }), h("dd", { text:
              (st.message_size_limit ? fmtBytes(st.message_size_limit) : "unbegrenzt")
              + (st.message_size_limit_effective && st.message_size_limit_effective !== st.message_size_limit
                ? ` – wirksam ${fmtBytes(st.message_size_limit_effective)} (kleinstes SIZE-Limit der Relays)` : "") })] : null),
          h("p", { class: "hint muted", text: "Diese Werte werden in der Datei .env auf dem Server geändert; danach den Container neu starten." })),
        msg,
        h("div", { class: "form-actions" }, saveBtn));
      key.id = "dqs-key";

      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        msg.hidden = true;
        const body = {};
        for (const f of [ap, hi, th, iv, rd, dd]) {
          const k = f.inp.name, v = Number(f.inp.value);
          if (f.inp.value === "" || !Number.isInteger(v) || v < Number(f.inp.min) || v > Number(f.inp.max)) {
            msg.textContent = `${f.el.querySelector("span").textContent}: erlaubt ist ${f.inp.min} bis ${f.inp.max}.`;
            msg.hidden = false;
            f.inp.focus();
            return;
          }
          if (v !== st[k]) body[k] = v;
        }
        for (const f of [en, ab]) { const v = f.inp.checked ? 1 : 0; if (v !== st[f.inp.name]) body[f.inp.name] = v; }
        if (tlsValue() !== tlsNow) body.relay_tls = tlsValue();
        const z = zones.value.split(/[\s,]+/).filter(Boolean).join(" ").toLowerCase();
        if (z !== String(st.dnsbl_zones || "")) body.dnsbl_zones = z;
        if (keyRemove.checked) body.spamhaus_dqs_key = "";
        else if (key.value.trim()) body.spamhaus_dqs_key = key.value.trim();
        if (!Object.keys(body).length) { toast("info", "Keine Änderungen", "Es wurde nichts geändert."); return; }
        saveBtn.disabled = true;
        try {
          await api("PUT", "/api/settings", body);
          toast("ok", "Einstellungen gespeichert");
          await Promise.all([loadSettings(), loadRelays()]);
        } catch (ex) {
          if (ex.status === 401) return;
          msg.textContent = ex.message;
          msg.hidden = false;
        } finally { saveBtn.disabled = false; }
      });

      setKids(secSettings, h("div", { class: "card-head" },
        h("div", null, h("h2", { text: "Verteilung & Prüfungen" }),
          h("p", { class: "muted", text: "Wie viele Relays gleichzeitig benutzt werden und wie sie überwacht werden." }))), form);
    }

    // ---------- (c) SMTP-Benutzer ----------
    async function loadUsers(revealed) {
      try {
        const d = await api("GET", "/api/smtp-users");
        if (!ctx.alive) return;
        renderUsers(d.items || [], revealed);
      } catch (e) {
        if (ctx.alive && e.status !== 401) setKids(secUsers, errorBox(e, () => loadUsers()));
      }
    }

    function genPassword(len = 20) {
      const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789-_.";
      const out = [];
      const buf = new Uint32Array(len * 2);
      crypto.getRandomValues(buf);
      for (let i = 0; out.length < len && i < buf.length; i++) {
        const v = buf[i] % 64;
        if (v < chars.length) out.push(chars[v]);
      }
      while (out.length < len) { const b = new Uint32Array(1); crypto.getRandomValues(b); if (b[0] % 64 < chars.length) out.push(chars[b[0] % 64]); }
      return out.join("");
    }

    async function copyText(text) {
      try { await navigator.clipboard.writeText(text); toast("ok", "In die Zwischenablage kopiert"); }
      catch (e) { toast("info", "Kopieren nicht möglich", "Bitte den Text markieren und manuell kopieren."); }
    }

    function renderUsers(users, revealed) {
      const port = settings ? settings.submission_port : 587;
      const uname = h("input", { name: "username", autocomplete: "off", spellcheck: "false", autocapitalize: "off", placeholder: "z. B. scanner oder erp@firma.de", maxlength: "64" });
      const pw = h("input", { name: "password", type: "password", autocomplete: "new-password", minlength: "12", placeholder: "mindestens 12 Zeichen" });
      const showBtn = h("button", { type: "button", class: "btn", title: "Passwort anzeigen", "aria-label": "Passwort anzeigen" }, icon("eye"));
      showBtn.addEventListener("click", () => { pw.type = pw.type === "password" ? "text" : "password"; });
      const genBtn = h("button", { type: "button", class: "btn" }, icon("wand"), "Erzeugen");
      genBtn.addEventListener("click", () => { pw.value = genPassword(); pw.type = "text"; pw.focus(); pw.select(); });
      const err = h("p", { class: "form-error", role: "alert", hidden: true });
      const submit = h("button", { type: "submit", class: "btn btn-primary", text: "Benutzer speichern" });
      const form = h("form", { class: "card-body", novalidate: true },
        h("div", { class: "form-grid user-grid" },
          h("label", { class: "field" }, h("span", { text: "Benutzername" }), uname,
            h("span", { class: "hint", text: "Erlaubt: a–z, 0–9 und . _ @ + -" })),
          h("div", { class: "field" }, h("label", { class: "field-label", for: "smtp-pw", text: "Passwort" }),
            h("div", { class: "input-group" }, pw, showBtn, genBtn),
            h("span", { class: "hint", text: "Bei vorhandenem Benutzernamen wird das Passwort ersetzt." }))),
        err, h("div", { class: "form-actions" }, submit));
      pw.id = "smtp-pw";
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        err.hidden = true;
        const name = uname.value.trim().toLowerCase();
        const pass = pw.value;
        if (!/^[a-z0-9][a-z0-9._@+-]{0,63}$/.test(name)) { err.textContent = "Benutzername ungültig (erlaubt: a–z 0–9 . _ @ + -, beginnt mit Buchstabe oder Ziffer)."; err.hidden = false; uname.focus(); return; }
        if (pass.length < 12) { err.textContent = "Das Passwort muss mindestens 12 Zeichen haben."; err.hidden = false; pw.focus(); return; }
        submit.disabled = true;
        try {
          await api("POST", "/api/smtp-users", { username: name, password: pass });
          toast("ok", "SMTP-Benutzer gespeichert", name);
          loadUsers({ name, pass });
        } catch (ex) {
          if (ex.status === 401) return;
          err.textContent = ex.message; err.hidden = false;
        } finally { submit.disabled = false; }
      });

      const reveal = revealed ? h("div", { class: "card-body" },
        h("div", { class: "secret-box", role: "status" },
          icon("key"), h("span", null, "Passwort für ", h("strong", { text: revealed.name }), ":"),
          h("code", { text: revealed.pass }),
          h("button", { type: "button", class: "btn btn-sm", onclick: () => copyText(revealed.pass) }, icon("copy"), "Kopieren")),
        h("p", { class: "hint muted", text: "Das Passwort wird nur jetzt angezeigt und ist auf dem Server nur als Hash gespeichert. Jetzt notieren oder in den Client eintragen." })) : null;

      const list = users.length
        ? tableEl(["Benutzername", "Angelegt", { t: "", cls: "r" }], users.map((u) => h("tr", null,
          h("td", { class: "host", text: u.username }),
          h("td", { class: "nowrap", title: fmtFull(u.created), text: fmtDate(u.created, true) }),
          h("td", { class: "r nowrap" },
            h("button", { type: "button", class: "btn btn-sm btn-ghost", onclick: () => { uname.value = u.username; pw.value = genPassword(); pw.type = "text"; pw.focus(); form.scrollIntoView({ block: "center", behavior: scrollBehavior() }); } },
              icon("key"), "Neues Passwort"),
            h("button", { type: "button", class: "btn btn-sm btn-ghost", onclick: async () => {
              const ok = await confirmDialog({ title: "SMTP-Benutzer löschen?", danger: true, confirmLabel: "Löschen",
                text: `${u.username} kann sich danach nicht mehr auf Port ${port} anmelden. Geräte, die diesen Zugang nutzen, können keine Mails mehr einliefern.` });
              if (!ok) return;
              try { await api("DELETE", `/api/smtp-users/${encodeURIComponent(u.username)}`); toast("ok", "Benutzer gelöscht", u.username); loadUsers(); }
              catch (ex) { toastErr("Löschen fehlgeschlagen", ex); }
            } }, icon("trash"), "Löschen")))))
        : empty("key", "Noch keine SMTP-Benutzer", `Für Geräte und Programme außerhalb der erlaubten Netze: Anmeldung auf Port ${port} mit STARTTLS.`);

      setKids(secUsers, 
        h("div", { class: "card-head" }, h("div", null, h("h2", { text: `SMTP-Benutzer für Port ${port}` }),
          h("p", { class: "muted", text: `Clients liefern auf Port ${port} mit STARTTLS und Benutzername/Passwort ein (z. B. Außendienst, Scanner, Cloud-Dienste).` }))),
        reveal, list, h("div", { class: "card-head" }, h("h3", { text: "Benutzer anlegen oder Passwort ändern" })), form);
    }

    // ---------- (d) Admin-Passwort ----------
    function renderPw() {
      const cur = h("input", { type: "password", autocomplete: "current-password", name: "current" });
      const nw = h("input", { type: "password", autocomplete: "new-password", name: "new", minlength: "10" });
      const nw2 = h("input", { type: "password", autocomplete: "new-password", name: "new2", minlength: "10" });
      const err = h("p", { class: "form-error", role: "alert", hidden: true });
      const submit = h("button", { type: "submit", class: "btn btn-primary", text: "Passwort ändern" });
      const form = h("form", { class: "card-body", novalidate: true },
        h("input", { type: "text", name: "username", autocomplete: "username", value: app.me.user || "", hidden: true, readonly: true }),
        h("div", { class: "form-grid" },
          h("label", { class: "field" }, h("span", { text: "Aktuelles Passwort" }), cur),
          h("label", { class: "field" }, h("span", { text: "Neues Passwort" }), nw, h("span", { class: "hint", text: "Mindestens 10 Zeichen." })),
          h("label", { class: "field" }, h("span", { text: "Neues Passwort wiederholen" }), nw2)),
        h("p", { class: "hint muted", text: "Nach der Änderung werden alle Sitzungen beendet – auch diese. Danach mit dem neuen Passwort anmelden." }),
        err, h("div", { class: "form-actions" }, submit));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        err.hidden = true;
        const fail = (t, el) => { err.textContent = t; err.hidden = false; if (el) el.focus(); };
        if (!cur.value) return fail("Bitte das aktuelle Passwort eingeben.", cur);
        if (nw.value.length < 10) return fail("Das neue Passwort muss mindestens 10 Zeichen haben.", nw);
        if (nw.value !== nw2.value) return fail("Die beiden neuen Passwörter stimmen nicht überein.", nw2);
        submit.disabled = true;
        try {
          await api("POST", "/api/password", { current: cur.value, new: nw.value });
          app.me.authenticated = false;
          showLogin();
          toast("ok", "Admin-Passwort geändert", "Bitte mit dem neuen Passwort anmelden.");
        } catch (ex) {
          if (ex.status !== 401) fail(ex.message);
        } finally { submit.disabled = false; }
      });
      setKids(secPw, h("div", { class: "card-head" }, h("div", null, h("h2", { text: "Admin-Passwort ändern" }),
        h("p", { class: "muted" }, "Zugang zu diesem Dashboard für ", h("strong", { text: app.me.user || "admin" }), "."))), form);
    }

    renderPw();
    Promise.all([loadSettings(), loadRelays()]).then(() => loadUsers()).then(() => {
      const target = params.get("s");
      if (target) { const el = document.getElementById(`set-${target}`); if (el) el.scrollIntoView({ block: "start" }); }
    });
  };

  // ====================================================================================
  // Ansicht: Protokoll
  // ====================================================================================
  VIEWS.protokoll = (main, params, ctx) => {
    const state = { q: params.get("q") || "", limit: params.get("limit") === "1000" ? "1000" : "200" };
    const search = h("input", { type: "search", value: state.q, placeholder: "Filtern nach Akteur, Aktion oder Detail", "aria-label": "Filtern", autocomplete: "off" });
    const limitSel = selectEl([["200", "Letzte 200"], ["1000", "Letzte 1000"]], state.limit, (v) => { state.limit = v; sync(); load(); }, "Anzahl");
    const refreshBtn = h("button", { type: "button", class: "btn" }, icon("refresh"), "Aktualisieren");
    refreshBtn.addEventListener("click", busyButton(refreshBtn, () => load()));
    const content = h("div", { class: "card" }, loading());
    main.append(pageHead("Protokoll", "Anmeldungen, Sperren, Freigaben und Änderungen – automatisch und von Hand", [refreshBtn]),
      h("div", { class: "toolbar" }, h("div", { class: "search grow" }, icon("search"), search), limitSel), content);
    const sync = () => { const p = new URLSearchParams(); if (state.q) p.set("q", state.q); if (state.limit !== "200") p.set("limit", state.limit); setParams(p); };
    let items = null;
    search.addEventListener("input", () => { state.q = search.value.trim(); sync(); if (items) render(); });

    async function load() {
      if (items) content.classList.add("is-refreshing");
      try {
        const d = await api("GET", `/api/audit?limit=${state.limit}`);
        if (!ctx.alive) return;
        items = d.items || [];
        render();
      } catch (e) {
        if (ctx.alive && e.status !== 401) setKids(content, errorBox(e, load));
      } finally { content.classList.remove("is-refreshing"); }
    }

    const ACT = {
      "gesperrt": "lock", "freigegeben": "unlock", "nicht erreichbar": "warn", "wieder erreichbar": "ok",
      "Anmeldung fehlgeschlagen": "warn", "aktiviert": "ok", "deaktiviert": "pause",
    };
    function render() {
      const q = state.q.toLowerCase();
      const list = q ? items.filter((it) => `${it.actor} ${it.action} ${it.detail}`.toLowerCase().includes(q)) : items;
      if (!list.length) {
        setKids(content, q ? empty("search", "Keine Treffer", "Kein Protokolleintrag passt zum Filter.")
          : empty("clock", "Noch keine Einträge", "Hier erscheinen Anmeldungen, Sperren und Einstellungsänderungen."));
        return;
      }
      const rows = list.map((it) => h("tr", null,
        h("td", { class: "nowrap num", title: fmtFull(it.ts), text: fmtWhen(it.ts, true) }),
        h("td", { class: "nowrap" }, it.actor === "system" ? h("span", { class: "tag", text: "System" }) : h("span", { text: it.actor })),
        h("td", { class: "nowrap" }, ACT[it.action] ? h("span", { class: "badge neutral badge-sm" }, icon(ACT[it.action]), it.action) : it.action),
        h("td", { class: "wrap", text: it.detail || "" })));
      setKids(content, h("div", { class: "table-scroll" }, tableEl(["Zeit", "Akteur", "Aktion", "Details"], rows)),
        h("div", { class: "table-foot", text: `${num(list.length)} von ${num(items.length)} geladenen Einträgen · Einträge werden ein Jahr aufbewahrt.` }));
    }
    load();
  };

  // ====================================================================================
  // Start
  // ====================================================================================
  async function boot() {
    initLogin();
    try {
      await loadMe();
    } catch (e) {
      $("#boot").replaceChildren(h("div", { class: "notice notice-error notice-row" }, icon("warn"),
        h("div", null, h("strong", { text: "Dashboard nicht erreichbar. " }), h("span", { text: e.message }), " ",
          h("button", { type: "button", class: "link-btn", text: "Neu laden", onclick: () => location.reload() }))));
      return;
    }
    if (app.me.authenticated) showApp();
    else showLogin();
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
