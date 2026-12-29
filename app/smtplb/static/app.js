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
    chevron: ["m9 5.5 6.5 6.5L9 18.5"],
    filter: ["M4 5.5h16l-6.2 7.3v5.4l-3.6 1.8v-7.2z"],
    send: ["M21 3 10.5 13.5", "M21 3l-6.5 18-4-7.5L3 9.5z"],
    plus: ["M12 5v14M5 12h14"],
    edit: ["M4 20h4L19 9l-4-4L4 16z", "m13.5 6.5 4 4"],
    trash: ["M4 7h16", "M10 11v6M14 11v6", "M6 7l1 13h10l1-13", "M9 7V4h6v3"],
    key: ["c:8,15,4", "m11 12 9-9", "m16.5 6.5 2.5 2.5"],
    info: ["c:12,12,9", "M12 11v5.5", "M12 7.8v.1"],
    history: ["M4 12a8 8 0 1 0 2.4-5.7", "M4 4.5v5h5", "M12 8v4.2l2.8 1.8"],
    globe: ["c:12,12,9", "M3 12h18", "M12 3c2.6 2.5 4 5.6 4 9s-1.4 6.5-4 9c-2.6-2.5-4-5.6-4-9s1.4-6.5 4-9z"],
    copy: ["r:9,9,11,11,2", "M5 15V6a2 2 0 0 1 2-2h8"],
    wand: ["M4 20 14 10", "M16 3v3M16 12v3M11.5 7.5h-3M23.5 7.5h-3M19.2 4.3l-1.5 1.5M19.2 10.7l-1.5-1.5"],
    table: ["r:3,4,18,16,2", "M3 10h18M3 15h18M9 10v10"],
    mail: ["r:3,5,18,14,2", "m3.5 6.5 8.5 6.5 8.5-6.5"],
    logout: ["M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3", "M10 16l-4-4 4-4", "M6 12h10"],
    eye: ["M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z", "c:12,12,3"],
  };

  /** Eigenständiger Verweis auf eine andere Ansicht: Text mit dezentem Pfeil, der beim Umbruch am letzten Wort bleibt */
  function goLink(href, text) {
    const cut = text.lastIndexOf(" ") + 1;
    return h("a", { class: "open-btn", href }, text.slice(0, cut), h("span", { class: "nowrap" }, text.slice(cut), icon("chevron")));
  }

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

  /** Der Server wurde aktualisiert, dieser Tab läuft noch mit altem Code: neu geladen wird beim nächsten
   *  Wechsel der Ansicht (route), damit keine angefangenen Eingaben verloren gehen, oder per Klick. */
  let loadedVersion = null, outdated = false;
  function checkVersion(v) {
    if (!v || outdated) return;
    if (loadedVersion === null) { loadedVersion = v; return; }
    if (v === loadedVersion) return;
    outdated = true;
    $("#toasts").appendChild(h("div", { class: "toast info", role: "status" }, icon("info"),
      h("div", { class: "t-body" }, h("strong", { text: `Neue Version ${v}` }),
        h("a", { href: location.href, text: "Dashboard neu laden", onclick: (e) => { e.preventDefault(); location.reload(); } }))));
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
    checkVersion(res.headers.get("X-App-Version"));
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

  /** Modales Fenster nur zum Ansehen (Esc, Schließen oder Klick daneben). -> <dialog> */
  function openInfo({ title, sub, body, action }) {
    const close = h("button", { type: "button", class: "btn", text: "Schließen", onclick: () => dlg.close() });
    const dlg = h("dialog", { class: "wide", "aria-label": title },
      h("div", { class: "dlg" }, h("h2", { class: "wrap", text: title }), h("p", { class: "dlg-sub", text: sub }),
        body, h("div", { class: "form-actions" }, action || null, close)));
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
    dlg.addEventListener("close", () => dlg.remove());
    document.body.appendChild(dlg);
    dlg.showModal();
    close.focus();
    return dlg;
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

  /** Zugang „nur ansehen“: der Server lehnt Änderungen ab, die Oberfläche zeigt die Knöpfe erst gar nicht */
  const viewer = () => !!app.me && app.me.role === "viewer";
  const adm = (node) => (viewer() ? null : node);

  const VIEWS = {};
  const VIEW_TITLES = {
    uebersicht: "Übersicht", statistik: "Statistik", historie: "Relay-Historie", zustellungen: "Zustellungen", endzustellung: "Endzustellung", domains: "Domain-Prüfung", bremse: "Spam-Bremse", abgelehnt: "Abgelehnt",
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
    // Gleiche Ansicht, nur andere Parameter: Ansichten mit onParams (Tabs) reagieren selbst, statt neu aufgebaut zu werden
    if (app.ctx && app.view === name && app.ctx.onParams) { tip.hide(); app.ctx.onParams(params); return; }
    if (outdated) { location.reload(); return; }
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
    $("#login-code-field").hidden = true;
    $("#login-code").value = "";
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
    $("#side-role").hidden = !viewer();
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
      const codeField = $("#login-code-field"), codeInp = $("#login-code");
      if (!codeField.hidden && !codeInp.value.trim()) {
        err.textContent = "Bitte den Code eingeben.";
        err.hidden = false;
        codeInp.focus();
        return;
      }
      err.hidden = true;
      btn.disabled = true;
      btn.replaceChildren(h("span", { class: "spinner" }), "Anmelden");
      try {
        const r = await api("POST", "/api/login", { username, password, code: codeField.hidden ? "" : codeInp.value });
        if (r.totp) { codeField.hidden = false; codeInp.value = ""; codeInp.focus(); return; }
        codeField.hidden = true;
        codeInp.value = "";
        $("#login-pass").value = "";
        await loadMe();
        if (!app.me.authenticated) throw new ApiError(0, "Anmeldung nicht übernommen – erlaubt der Browser Cookies für diese Seite?");
        showApp();
      } catch (ex) {
        err.textContent = ex.message;
        err.hidden = false;
        if (codeField.hidden) $("#login-pass").select(); else codeInp.select();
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
    main.append(pageHead("Übersicht", status, [adm(checkBtn)]), body);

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
            h("a", { class: "btn btn-primary", href: "#/einstellungen?s=relays", text: "Relay anlegen" }))));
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
      const hints = setupHints(ov);
      if (hints.length && cls === "good") { cls = "warn"; ic = "warn"; }
      return h("div", { class: `summary ${cls}`, role: "status" }, h("span", { class: "s-ico" }, icon(ic)),
        h("div", null, h("strong", { text: title }), details.length ? h("div", { class: "muted", text: details.join(" · ") }) : null,
          hints.length ? h("ul", { class: "summary-hints" }, hints) : null));
    }

    /** Ersteinrichtung bzw. Fehlkonfiguration: was fehlt, damit überhaupt Mail fließt (mit Link zur Abhilfe) */
    function setupHints(ov) {
      const link = (s, text) => h("a", { href: `#/einstellungen?s=${s}`, text });
      const out = [];
      if (!ov.relays.length) {
        out.push(h("li", null, "Ohne Relay werden Mails angenommen, aber nicht zugestellt – sie warten in der Warteschlange. ",
          link("relays", "Relay anlegen")));
      }
      // ältere Backends liefern die Felder nicht: dann keinen falschen Hinweis zeigen
      if (Array.isArray(ov.mynetworks) && !ov.mynetworks.length && ov.smtp_users === 0) {
        out.push(h("li", null, `Außer diesem Server selbst kann niemand Mails einliefern: Es sind keine erlaubten Netze für Port ${ov.smtp_port ?? 25} eingetragen und es gibt keinen SMTP-Benutzer für Port ${ov.submission_port ?? 587}. `,
          link("server", "Erlaubte Netze eintragen"), " oder ", link("benutzer", "SMTP-Benutzer anlegen")));
      }
      return out;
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
          goLink("#/warteschlange", ov.queue == null ? "nicht lesbar" : ov.queue ? "Mails warten auf Zustellung" : "alles zugestellt")),
        tile("Gesendet · 1 h", num(ov.total_h1), `${num(sum("h1", "deferred"))} zurückgestellte Zustellversuche, ${num(sum("h1", "bounced"))} unzustellbar`),
        tile("Gesendet · 24 h", num(ov.total_h24), `${num(def24)} zurückgestellte Zustellversuche, ${num(bou24)} unzustellbar`),
        tile("Abgelehnt · 24 h", num(ov.rejected_h24),
          goLink("#/abgelehnt?range=24h", ov.rejected_h24 ? "Gründe und Clients ansehen" : "nichts abgewiesen")));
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
      if (r.warmup && r.in_use) {
        meta.push(h("span", { class: "tag", title: r.warmup.full ? `volle Last ab ${fmtFull(r.warmup.full)}` : null,
          text: `fährt hoch: ${r.warmup.percent} %` }));
      } else if (r.warmup) meta.push(h("span", { text: "fährt beim nächsten Einsatz langsam hoch" }));
      if (r.size_limit) meta.push(h("span", { title: "Vom Relay per EHLO (SIZE) angekündigte Höchstgröße", text: `max. ${fmtBytes(r.size_limit)} je Mail` }));

      const parts = [
        h("div", { class: "relay-head" },
          badge(STATE, r.state),
          h("div", { class: "relay-title" }, h("h3", { text: r.label }), meta.length ? h("div", { class: "relay-meta" }, meta) : null),
          adm(actions)),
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
          listed.map((z) => h("span", { class: "chip", text: z }))),
        h("p", { class: "note" }, goLink(`#/historie?relay=${r.id}`, "Verursacher ansehen")));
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

      if ((r.avoid || []).length) {
        parts.push(h("div", { class: "block-info inuse-info" }, h("div", { class: "reason" }, icon("warn"), " ",
          `Wird gemieden für ${r.avoid.map((a) => a.provider).join(", ")}`),
        h("div", { class: "meta" }, "Der Anbieter lehnt Mails dieses Relays ab, andere Relays übernehmen. ", goLink(`#/endzustellung?relay=${r.id}`, "Details"))));
      }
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
      if (r.agent) foot.push(h("span", null, agentQueue(r.agent)));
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

  /** Warteschlange auf dem Relay laut Agent, als Knoten */
  function agentQueue(a) {
    const q = a.queue || {};
    if (!a.seen) return "Agent: noch keine Meldung";
    if (!a.online) return h("span", { class: "warn-text" }, `Agent meldet sich nicht mehr (zuletzt ${rel(a.seen)})`);
    if (q.error) return h("span", { class: "warn-text" }, `Warteschlange auf dem Relay nicht lesbar: ${q.error}`);
    return `Warteschlange auf dem Relay: ${num(q.count)}${q.count && q.oldest ? `, älteste Mail ${rel(q.oldest)}` : ""}`;
  }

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
        h("div", { class: "tile-value", text: value }), h("div", { class: "tile-sub" }, sub));
      const rangeLabel = RANGES.find((r) => r[0] === data.range)[1];
      const relayName = state.relay ? (app.relays.find((r) => String(r.id) === state.relay) || {}).label || `Relay ${state.relay}` : "";

      const parts = [
        h("div", { class: "tiles" },
          keyTile("sent", "Zugestellt", num(t.sent), all ? `${share(t.sent).slice(3)} aller Vorgänge` : "noch keine Vorgänge"),
          keyTile("deferred", "Zurückgestellt", num(t.deferred), `zurückgestellte Zustellversuche (jede Wiederholung zählt)${share(t.deferred)}`),
          keyTile("bounced", "Unzustellbar", num(t.bounced), `zurückgewiesen${share(t.bounced)}`),
          // Ablehnungen passieren vor der Verteilung und gehören zu keinem Relay
          state.relay ? keyTile("rejected", "Abgelehnt", "–", "wird nicht je Relay gezählt")
            : keyTile("rejected", "Abgelehnt", num(t.rejected), [`bei Einlieferung${share(t.rejected)} · `,
              goLink(`#/abgelehnt?range=${data.range}`, "Gründe")]),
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

      // Ablehnungen zählt das Backend unter dem Sammelnamen „(abgelehnt)“ – das ist keine Domain
      const realDomains = (items) => items.filter((it) => !(it.name === "(abgelehnt)" && it.rejected === it.total));
      const lists = [
        ["Absenderdomains", realDomains(data.senders), "sender"],
        ["Empfängerdomains", realDomains(data.recipients), "rcpt"],
      ];
      const grid = h("div", { class: "stats-grid" });
      const nb = data.networkbox;
      const hiddenIn = { sender: nb.senders, rcpt: nb.recipients };
      for (const [title, items, kind] of lists) grid.appendChild(rankCard(title, items, kind, null, hiddenIn[kind].domains));
      if (nb.listed) parts.push(networkboxNote(nb));
      grid.appendChild(state.relay
        ? rankCard("Einliefernde Clients", [], "client", "Für ein einzelnes Relay nicht verfügbar – Clients werden nur gesamt gezählt.")
        : rankCard("Einliefernde Clients", data.clients, "client"));
      if (!state.relay) grid.appendChild(rankCard("Verteilung auf Relays", data.relays, "relay"));
      parts.push(grid);
      setKids(content, ...parts);
    }

    /** Hinweis über den Ranglisten: was dort fehlt und dass Summen und Verlauf es mitzählen */
    function networkboxNote(nb) {
      const part = (x, one, many) => (x.domains ? `${num(x.domains)} ${x.domains === 1 ? one : many} (${num(x.total)} ${x.total === 1 ? "Vorgang" : "Vorgänge"})` : null);
      const what = [part(nb.senders, "Absenderdomain", "Absenderdomains"), part(nb.recipients, "Empfängerdomain", "Empfängerdomains")].filter(Boolean);
      return h("div", { class: "notice notice-row nb-note", role: "note" }, icon("eye"), h("div", null,
        h("strong", { text: "NetworkBox Domains sind ausgeblendet. " }),
        what.length ? `In diesem Zeitraum: ${what.join(" und ")}. In Summen und Verlauf sind sie enthalten. `
          : `In diesem Zeitraum gab es dazu keine Vorgänge (${num(nb.listed)} ${nb.listed === 1 ? "Domain" : "Domains"} auf der Liste). `,
        goLink("#/einstellungen?s=networkbox", "Liste bearbeiten")));
    }

    /** Fenster mit den einzelnen Adressen einer Domain, gleicher Zeitraum und gleiches Relay wie die Statistik */
    function openAddresses(domain, kind) {
      tip.hide();
      const box = h("div", { class: "addr-box" }, loading());
      const relayName = state.relay ? (app.relays.find((r) => String(r.id) === state.relay) || {}).label || `Relay ${state.relay}` : "";
      const hide = h("button", { type: "button", class: "btn" }, icon("plus"), "Zu NetworkBox Domains hinzufügen");
      hide.title = "Blendet die Domain bei Absender- und Empfängerdomains aus";
      hide.addEventListener("click", busyButton(hide, async () => {
        try {
          await api("POST", "/api/networkbox-domains", { add: [domain] });
          toast("ok", "Zu NetworkBox Domains hinzugefügt", `${domain} ist jetzt ausgeblendet. Rückgängig unter Einstellungen, NetworkBox Domains.`);
          dlg.close();
          if (ctx.alive) load();
        } catch (e) { toastErr("Hinzufügen fehlgeschlagen", e); }
      }));
      const dlg = openInfo({
        title: domain, body: box, action: adm(hide),
        sub: `${kind === "sender" ? "Absenderadressen" : "Empfängeradressen"} · ${RANGES.find((r) => r[0] === state.range)[1]}${relayName ? " · " + relayName : ""}`,
      });
      ctx.onCleanup(() => dlg.close());
      const q = new URLSearchParams({ domain, kind, range: state.range });
      if (state.relay) q.set("relay", state.relay);
      const cols = SERIES.filter((sr) => sr.key !== "rejected");    // Ablehnungen werden keiner Domain zugeordnet
      const fetchList = async () => {
        setKids(box, loading());
        try {
          const d = await api("GET", `/api/stats/addresses?${q}`);
          if (!dlg.isConnected) return;
          const notes = [];
          if (d.addresses > d.items.length) notes.push(`Die ${num(d.items.length)} häufigsten von ${num(d.addresses)} Adressen.`);
          if (d.unknown) notes.push(`Bei ${num(d.unknown)} von ${num(d.total)} Vorgängen ist die Adresse nicht bekannt. Adressen werden erst seit Version 1.4 gespeichert.`);
          setKids(box,
            d.items.length ? h("div", { class: "table-scroll" }, tableEl(
              ["Adresse", ...cols.map((sr) => ({ t: sr.label, cls: "r" })), { t: "gesamt", cls: "r" }],
              d.items.map((it) => h("tr", null, h("td", { class: "wrap", text: it.name }),
                ...cols.map((sr) => h("td", { class: "r", text: num(it[sr.key]) })),
                h("td", { class: "r", text: num(it.total) })))))
              : empty("info", "Keine Adressen", "Für diesen Zeitraum sind keine einzelnen Adressen gespeichert."),
            notes.length ? h("p", { class: "muted addr-note", text: notes.join(" ") }) : null);
        } catch (e) {
          if (dlg.isConnected && e.status !== 401) setKids(box, errorBox(e, fetchList));
        }
      };
      fetchList();
    }

    function rankCard(title, items, kind, unavailable, hidden) {
      const card = h("section", { class: "card", "aria-label": title },
        h("div", { class: "card-head" }, h("h3", { text: title }),
          h("span", { class: "muted", text: items.length ? `Top ${items.length} nach Anzahl` : "" })));
      if (unavailable) { card.appendChild(empty("info", "Nicht verfügbar", unavailable)); return card; }
      if (!items.length) {
        card.appendChild(hidden ? empty("eye", "Alles ausgeblendet", "Im gewählten Zeitraum gibt es hier nur NetworkBox Domains.")
          : empty("chart", "Keine Daten", "Im gewählten Zeitraum gibt es hier nichts anzuzeigen."));
        return card;
      }
      const nameOf = (it) => (it.name === "" || it.name == null ? "(leer)" : String(it.name));
      // „(bounce)“, „(unbekannt)“ sind Sammelnamen ohne Adressen
      const hasAddresses = (it) => (kind === "sender" || kind === "rcpt") && it.name && !it.name.startsWith("(");
      // ganze Zeile anklickbar (Klick steigt zur Zeile auf); für Tastatur und Screenreader ist der Name eine Schaltfläche
      const addrBtn = (it) => h("button", { type: "button", class: "open-btn",
        "aria-haspopup": "dialog", "aria-label": `${it.name}: Adressen anzeigen` }, h("span", { text: it.name }), icon("chevron"));
      const openRow = (it) => (hasAddresses(it) ? { class: "clickable", onclick: () => openAddresses(it.name, kind) } : null);
      if (state.table) {
        card.appendChild(tableEl(
          [kind === "client" ? "Client" : kind === "relay" ? "Relay" : "Domain",
            { t: "zugestellt", cls: "r" }, { t: "zurückgestellt", cls: "r" }, { t: "unzustellbar", cls: "r" },
            { t: "abgelehnt", cls: "r" }, { t: "gesamt", cls: "r" }],
          items.map((it) => h("tr", openRow(it),
            h("td", { class: "wrap" }, hasAddresses(it) ? addrBtn(it)
              : h("span", { class: kind === "relay" ? "host" : "", text: nameOf(it) }),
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
        const open = hasAddresses(it);
        const li = h("li", open ? openRow(it) : { tabindex: "0", "aria-label": aria },
          h("span", { class: "name", title: label }, open ? addrBtn(it) : h("span", { class: kind === "relay" ? "mono" : "", text: name }),
            kind === "client" && it.sasl_user ? h("span", { class: "sub", text: `· ${it.sasl_user}` }) : null),
          h("span", { class: "total", text: num(it.total) }), bar);
        const show = (x, y) => tip.show(ttRows(label, SERIES.map((sr) => ({ key: sr.key, label: sr.label, value: it[sr.key] })), it.total), x, y);
        li.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
        li.addEventListener("pointerdown", (e) => show(e.clientX, e.clientY));
        li.addEventListener("pointerleave", (e) => { if (e.pointerType !== "touch") tip.hide(); });
        li.addEventListener("focusin", (e) => {
          if (!e.target.matches(":focus-visible")) return; const r = li.getBoundingClientRect(); show(r.left + r.width * 0.5, r.bottom - 6); });
        li.addEventListener("focusout", () => tip.hide());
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

  /** Gestapeltes Säulendiagramm (SVG). Zeichnet bei Größenänderung neu.
   *  opts (optional): series, height (Zeichenfläche in px), label (aria-label), tooltip(bucket) */
  function mountTimeline(box, data, opts = {}) {
    let lastW = 0, ro = null;
    const draw = () => {
      const W = Math.max(280, Math.floor(box.clientWidth));
      if (W === lastW) return;
      lastW = W;
      setKids(box, buildTimeline(W, data, opts));
    };
    draw();
    if (window.ResizeObserver) {
      ro = new ResizeObserver(() => draw());
      ro.observe(box);
    }
    return () => { if (ro) ro.disconnect(); };
  }

  function buildTimeline(W, data, opts) {
    const series = opts.series || SERIES;
    const tl = data.timeline;
    const n = tl.length;
    const totals = tl.map((b) => series.reduce((a, sr) => a + b[sr.key], 0));
    const ticks = niceTicks(Math.max(...totals, 1));
    const top = ticks[ticks.length - 1];
    const tickLabels = ticks.map((v) => compact(v));
    const ML = Math.max(28, Math.max(...tickLabels.map((t) => t.length)) * 6.6 + 10);
    const MR = 6, MT = 8, PH = opts.height || (W < 520 ? 170 : 220), XB = 26;
    const H = MT + PH + XB;
    const PW = W - ML - MR;
    const band = PW / n;
    let barW = Math.min(24, band * 0.7);
    if (band - barW < 2 && band >= 4) barW = Math.max(1, band - 2);   // sehr schmale Bänder: 70 % statt Haarlinie
    const scale = PH / top;
    const y0 = MT + PH;
    const GAP = 2;

    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", tabindex: "0",
      "aria-label": `${opts.label || "Gestapeltes Säulendiagramm"}, ${n} ${data.bucket === "hour" ? "Stunden" : "Tage"}. Pfeiltasten wählen einen Zeitpunkt; Werte auch über „Tabelle“.` });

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
      const segs = series.map((sr) => ({ key: sr.key, v: b[sr.key] })).filter((sg) => sg.v > 0);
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
          g.appendChild(s("rect", { class: `fill-${sg.key}`, x, y: y - hDraw, width: barW, height: hDraw }));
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
      if (opts.tooltip) return opts.tooltip(b);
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
    ["bounced", "Unzustellbar"]];

  VIEWS.zustellungen = (main, params, ctx) => {
    // Der frühere Statusfilter „Abgelehnt“ ist jetzt eine eigene Ansicht: alte Links weiterleiten
    if (params.get("status") === "rejected") {
      const p = new URLSearchParams({ range: "30d" });
      if (params.get("q")) p.set("q", params.get("q"));
      location.replace(`#/abgelehnt?${p}`);
      return;
    }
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
    main.append(pageHead("Zustellungen", "Einzelne Zustellversuche, neueste zuerst", [refreshBtn]),
      h("div", { class: "toolbar" },
        segmented(DFILTER, state.status, (v) => { state.status = v; sync(); load(); }, "Status"),
        h("div", { class: "search grow" }, icon("search"), search), relaySel, limitSel),
      h("p", { class: "hint toolbar-help" }, h("span", { id: "deliv-search-help",
        text: "Die Suche findet Teile von Absender- und Empfängerdomain, Client-IP, Login, Queue-ID und dem Text der SMTP-Antwort (z. B. „Greylisting“, „5.7.1“ oder einen Blacklist-Namen)." }),
        " Sie findet auch abgelehnte Einlieferungen; ohne Suche stehen diese nur unter ", h("a", { href: "#/abgelehnt", text: "Abgelehnt" }), "."),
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
        // ohne Suche ohne Ablehnungen: Eine Flut davon würde die Zustellungen aus der Liste verdrängen
        if (state.q) q.set("q", state.q);
        else q.set("rejected", "0");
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
        h("td", { class: "nowrap" }, badge(DSTATUS, it.status, true), it.dsn ? h("span", { class: "sub mono", text: it.dsn }) : null,
          it.status === "rejected" && it.reason ? h("span", { class: "sub reason-link" }, goLink(rejectionLink(it), reasonInfo(it.reason).label)) : null),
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
  // Ansicht: Abgelehnt
  // ====================================================================================
  // Gründe aus dem Backend (REASONS in logparse.py). fix: Einstellungsabschnitt, in dem sich das beheben lässt
  const REASON = {
    not_whitelisted: { label: "IP nicht freigegeben", icon: "ban", fix: ["server", "Erlaubte Netze öffnen"],
      text: (p) => `Der Client steht nicht in den erlaubten Netzen für Port ${p.smtp}. Darf er einliefern, seine IP dort eintragen.` },
    auth_failed: { label: "Falsche Zugangsdaten", icon: "key", fix: ["benutzer", "SMTP-Benutzer öffnen"],
      text: () => "Benutzername oder Passwort war falsch. Bei eigenen Geräten die Zugangsdaten prüfen, bei fremden IPs sind es meist Rateversuche." },
    sender_blocked: { label: "Spam-Bremse", icon: "shield", fix: ["alarme", "Spam-Bremse einstellen"],
      text: () => "Der Absender hat viel mehr verschickt als üblich oder wurde von Hand gesperrt. Er wird vorläufig abgewiesen." },
    auth_required: { label: "Anmeldung erforderlich", icon: "lock", fix: ["benutzer", "SMTP-Benutzer öffnen"],
      text: () => "Der Client wollte ohne Anmeldung senden. Im Gerät oder Programm die Zugangsdaten eines SMTP-Benutzers hinterlegen." },
    tls_required: { label: "TLS erforderlich", icon: "shield",
      text: (p) => `Der Client hat die Verbindung nicht verschlüsselt. Im Gerät oder Programm STARTTLS für Port ${p.submission} einschalten.` },
    too_large: { label: "Mail zu groß", icon: "mail", fix: ["server", "Maximale Mailgröße öffnen"],
      text: () => "Die Mail überschreitet die erlaubte Größe. Kleiner senden oder das Limit anheben, soweit die Relays es zulassen." },
    invalid_address: { label: "Ungültige Adresse", icon: "edit",
      text: () => "Absender- oder Empfängeradresse ist fehlerhaft geschrieben. Die Adresse im sendenden Programm korrigieren." },
    rate_limited: { label: "Zu viele Verbindungen", icon: "clock",
      text: () => "Der Client hat zu viele Verbindungen auf einmal geöffnet. Im sendenden Programm weniger parallele Verbindungen einstellen." },
    other: { label: "Sonstiges", icon: "info",
      text: () => "Keinem bekannten Grund zugeordnet. Die Ursache steht im Antworttext der einzelnen Ablehnungen." },
  };
  function reasonInfo(code) {
    return Object.hasOwn(REASON, code) ? REASON[code]
      : { label: `Unbekannter Grund (${code || "leer"})`, icon: "info",
        text: () => "Diesen Grund kennt das Dashboard noch nicht. Die Ursache steht im Antworttext der einzelnen Ablehnungen." };
  }
  const isIp = (v) => /^(\d{1,3}(\.\d{1,3}){3}|[0-9a-f.]*:[0-9a-f:.]*)$/i.test(v);
  /** Sammelposten statt einer Client-IP (CLIENT_BUCKETS in logparse.py) */
  const CLIENT_BUCKETS = { "(weitere)": "weitere Clients", "(unbekannt)": "Client unbekannt" };
  const isClient = (v) => !!v && (isIp(v) || Object.hasOwn(CLIENT_BUCKETS, v));
  const clientName = (v) => (Object.hasOwn(CLIENT_BUCKETS, v) ? CLIENT_BUCKETS[v] : v);

  /** Link auf die Ansicht „Abgelehnt“ mit dem kleinsten Zeitraum, der den Eintrag sicher enthält */
  function rejectionLink(it) {
    const age = nowSec() - it.ts;
    const range = age < 23 * 3600 ? "24h" : age < 6 * 86400 ? "7d" : age < 29 * 86400 ? "30d" : "90d";
    const p = new URLSearchParams({ range, reason: it.reason });
    if (isClient(it.client)) p.set("client", it.client);
    return `#/abgelehnt?${p}`;
  }

  /** In die Zwischenablage; ohne HTTPS gibt es navigator.clipboard nicht, dann über ein Hilfsfeld */
  async function copyIp(ip) {
    let ok = false;
    try { await navigator.clipboard.writeText(ip); ok = true; } catch (e) {
      const back = document.activeElement;
      const ta = h("textarea", { class: "sr-only", readonly: true, "aria-hidden": "true", value: ip });
      document.body.appendChild(ta);
      ta.select();
      try { ok = document.execCommand("copy"); } catch (e2) { /* unten gemeldet */ }
      ta.remove();
      if (back) back.focus({ preventScroll: true });
    }
    if (ok) toast("ok", "IP kopiert", ip);
    else toast("info", "Kopieren nicht möglich", `Bitte von Hand markieren und kopieren: ${ip}`);
  }

  VIEWS.abgelehnt = (main, params, ctx) => {
    const LIMITS = [["100", "100 Einträge"], ["200", "200 Einträge"], ["500", "500 Einträge"], ["1000", "1000 Einträge"]];
    const CLIENTS_SHORT = 6;
    const state = {
      range: RANGES.some((r) => r[0] === params.get("range")) ? params.get("range") : "24h",
      reason: /^[a-z0-9_]{1,40}$/.test(params.get("reason") || "") ? params.get("reason") : "",
      service: ["smtp", "submission"].includes(params.get("service")) ? params.get("service") : "",
      client: isClient(params.get("client")) ? params.get("client") : "",
      q: (params.get("q") || "").slice(0, 200),
      limit: LIMITS.some((l) => l[0] === params.get("limit")) ? params.get("limit") : "200",
      table: params.get("view") === "table",
    };
    const sync = () => {
      const p = new URLSearchParams();
      if (state.range !== "24h") p.set("range", state.range);
      for (const k of ["reason", "service", "client", "q"]) if (state[k]) p.set(k, state[k]);
      if (state.limit !== "200") p.set("limit", state.limit);
      if (state.table) p.set("view", "table");
      setParams(p);
    };

    let data = null, seq = 0, allClients = false, disposeChart = null;
    const dropChart = () => { if (disposeChart) { disposeChart(); disposeChart = null; } };
    ctx.onCleanup(dropChart);

    const refreshBtn = h("button", { type: "button", class: "btn" }, icon("refresh"), "Aktualisieren");
    refreshBtn.addEventListener("click", busyButton(refreshBtn, () => load()));

    // Filter der Liste
    const search = h("input", { type: "search", value: state.q, maxlength: "200", placeholder: "IP, Login, Domain, Antworttext",
      "aria-label": "Suche in Client-IP, Login, Domains und Antworttext", autocomplete: "off", spellcheck: "false" });
    let deb;
    search.addEventListener("input", () => { clearTimeout(deb); deb = setTimeout(() => { state.q = search.value.trim(); sync(); load(); }, 300); });
    ctx.onCleanup(() => clearTimeout(deb));
    const reasonSel = selectEl(reasonOptions(), state.reason, (v) => setFilter({ reason: v }), "Grund");
    const serviceSeg = segmented([["", "Alle Ports"], ["smtp", "Port 25"], ["submission", "Port 587"]], state.service,
      (v) => setFilter({ service: v }), "Port");
    const limitSel = selectEl(LIMITS, state.limit, (v) => setFilter({ limit: v }), "Anzahl");

    const summaryBox = h("div", null, loading());
    const context = h("div");
    const list = h("div", { class: "card" });
    const listSec = h("section", { class: "rej-list", "aria-label": "Einzelne Ablehnungen", hidden: true },
      h("div", { class: "section-title" }, h("h2", { text: "Einzelne Ablehnungen" })),
      h("div", { class: "toolbar" }, reasonSel, serviceSeg, h("div", { class: "search grow" }, icon("search"), search), limitSel),
      context, list);
    main.append(pageHead("Abgelehnt", "Einlieferungen, die dieser Server nicht angenommen hat, und warum", [refreshBtn]),
      h("div", { class: "toolbar" }, segmented(RANGES, state.range, (v) => { state.range = v; sync(); load(); }, "Zeitraum")),
      summaryBox, listSec);

    function reasonOptions() {
      const codes = new Set([...Object.keys(REASON), ...Object.keys((data && data.reasons) || {})]);
      if (state.reason) codes.add(state.reason);
      return [["", "Alle Gründe"], ...[...codes].map((c) => [c, reasonInfo(c).label])];
    }

    /** Filter setzen und Bedienelemente nachziehen. show: zur Liste scrollen, falls sie außerhalb des Bildes liegt */
    async function setFilter(change, show) {
      clearTimeout(deb);
      Object.assign(state, change);
      fillSelect(reasonSel, reasonOptions(), state.reason);
      search.value = state.q;
      for (const b of serviceSeg.children) b.setAttribute("aria-pressed", String(b.dataset.v === state.service));
      sync();
      await load();
      if (show && ctx.alive && !listSec.hidden && listSec.getBoundingClientRect().top > window.innerHeight * 0.6) {
        listSec.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
      }
    }
    const resetFilter = () => setFilter({ reason: "", service: "", client: "", q: "" });

    async function load() {
      const my = ++seq;
      const boxes = [summaryBox, listSec];
      if (data) boxes.forEach((b) => b.classList.add("is-refreshing"));
      try {
        const q = new URLSearchParams({ range: state.range, limit: state.limit });
        for (const k of ["reason", "service", "client", "q"]) if (state[k]) q.set(k, state[k]);
        const d = await api("GET", `/api/rejections?${q}`);
        if (!ctx.alive || my !== seq) return;
        data = d;
        render();
      } catch (e) {
        if (!ctx.alive || my !== seq || e.status === 401) return;
        // Link mit einem Grund oder Client, den der Server nicht kennt
        if (e.status === 400 && (state.client || (state.reason && !Object.hasOwn(REASON, state.reason)))) {
          resetFilter();
          return;
        }
        data = null;
        dropChart();
        tip.hide();
        listSec.hidden = true;
        setKids(summaryBox, errorBox(e, load));
      } finally {
        if (my === seq) boxes.forEach((b) => b.classList.remove("is-refreshing"));
      }
    }

    const ports = () => ({ smtp: (data && data.smtp_port) || 25, submission: (data && data.submission_port) || 587 });
    const portOf = (service) => ports()[service] || "–";
    const sorted = (reasons) => Object.entries(reasons || {}).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]);

    function render() {
      const active = document.activeElement;
      const fk = active && main.contains(active) ? active.dataset.fk : null;
      dropChart();
      tip.hide();
      const none = !data.total && !(data.items || []).length;
      listSec.hidden = none;
      if (none) {
        setKids(summaryBox, h("div", { class: "card" }, empty("ok", "Keine abgelehnten Einlieferungen im gewählten Zeitraum",
          "Weist der Server eine Einlieferung ab, erscheint sie hier mit Grund und Client-IP.")));
        return;
      }
      for (const b of serviceSeg.children) if (b.dataset.v) b.textContent = `Port ${portOf(b.dataset.v)}`;
      fillSelect(reasonSel, reasonOptions(), state.reason);
      const chartBox = h("div", { class: "chart" });
      setKids(summaryBox, h("div", { class: "rej-grid" }, reasonCard(), h("div", { class: "rej-side" }, timelineCard(chartBox), clientCard())));
      if (!state.table) mountChart(chartBox);
      renderList();
      if (fk) { const el = main.querySelector(`[data-fk="${CSS.escape(fk)}"]`); if (el) el.focus({ preventScroll: true }); }
    }

    function reasonCard() {
      const rows = sorted(data.reasons);
      const max = Math.max(...rows.map((r) => r[1]), 1);
      const missing = Object.keys(data.reasons || {}).filter((c) => !data.reasons[c]);
      const p = ports(), sv = data.services || {};
      const items = rows.map(([code, n]) => {
        const info = reasonInfo(code);
        const on = state.reason === code;
        const fill = h("i");
        fill.style.width = `${(n / max) * 100}%`;
        return h("li", { class: on ? "on" : null },
          h("button", { type: "button", class: "rej-reason", "aria-pressed": String(on), dataset: { fk: `reason-${code}` },
            title: on ? "Filter aufheben" : "Liste nach diesem Grund filtern", onclick: () => setFilter({ reason: on ? "" : code }, !on) },
          h("span", { class: "rej-name" }, icon(info.icon), info.label, icon("filter", "flt")),
          h("span", { class: "rej-count" }, h("b", { text: num(n) }), h("span", { class: "muted", text: fmtPct(n / (data.total || 1)) })),
          h("span", { class: "rej-bar", "aria-hidden": "true" }, fill)),
          h("p", { class: "hint" }, info.text(p), info.fix ? [" ", h("a", { href: `#/einstellungen?s=${info.fix[0]}`, text: info.fix[1] })] : null));
      });
      return h("section", { class: "card", "aria-label": "Gründe" },
        h("div", { class: "card-head" }, h("h2", { text: "Gründe" }),
          h("span", { class: "muted", text: `${num(data.total)} gesamt · Port ${p.smtp}: ${num(sv.smtp)} · Port ${p.submission}: ${num(sv.submission)}` })),
        h("ul", { class: "rej-reasons" }, items),
        missing.length ? h("p", { class: "hint rej-none", text: `Nicht vorgekommen: ${missing.map((c) => reasonInfo(c).label).join(", ")}` }) : null);
    }

    function timelineCard(chartBox) {
      const btn = h("button", { type: "button", class: "btn btn-sm", "aria-pressed": String(state.table), dataset: { fk: "table" },
        onclick: () => { state.table = !state.table; sync(); render(); } }, icon(state.table ? "chart" : "table"), state.table ? "Diagramm" : "Tabelle");
      return h("section", { class: "card", "aria-label": "Verlauf" },
        h("div", { class: "card-head" },
          h("div", null, h("h2", { text: "Verlauf" }),
            h("span", { class: "muted", text: `${RANGES.find((r) => r[0] === data.range)?.[1] || data.range}, ${data.bucket === "hour" ? "je Stunde" : "je Tag"}` })), btn),
        state.table ? h("div", { class: "rej-timetable" }, timeTable())
          : h("div", { class: "card-body" }, state.reason ? h("div", { class: "legend rej-legend", role: "group", "aria-label": "Legende" },
            chartSeries().map((sr) => h("span", null, h("i", { class: `key key-${sr.key}` }), sr.label))) : null, chartBox));
    }

    const timeTable = () => tableEl([data.bucket === "hour" ? "Stunde" : "Tag", { t: "Abgelehnt", cls: "r" }, "Gründe"],
      data.timeline.slice().reverse().map((b) => h("tr", null,
        h("td", { class: "nowrap", text: bucketTitle(b.t, data.bucket) }), h("td", { class: "r", text: num(b.total) }),
        h("td", { class: "wrap", text: sorted(b.reasons).map(([c, n]) => `${reasonInfo(c).label} ${num(n)}`).join(", ") || "–" }))));

    // Ein Farbton für alle Ablehnungen; mit Grundfilter hebt er diesen Grund hervor, der Rest wird grau
    const chartSeries = () => (state.reason
      ? [{ key: "rejected", label: reasonInfo(state.reason).label }, { key: "rest", label: "andere Gründe" }]
      : [{ key: "rejected", label: "abgelehnt" }]);

    function mountChart(box) {
      const timeline = data.timeline.map((b) => {
        const hit = state.reason ? (b.reasons || {})[state.reason] || 0 : b.total;
        return { t: b.t, total: b.total, reasons: b.reasons, rejected: hit, rest: b.total - hit };
      });
      disposeChart = mountTimeline(box, { bucket: data.bucket, timeline }, {
        series: chartSeries(), height: 150, label: "Säulendiagramm der Ablehnungen",
        tooltip: (b) => {
          const all = sorted(b.reasons), shown = all.length > 5 ? all.slice(0, 4) : all;
          const rows = shown.map(([c, n]) => ({ key: state.reason && c !== state.reason ? "rest" : "rejected", label: reasonInfo(c).label, value: n }));
          if (shown.length < all.length) {
            rows.push({ key: state.reason ? "rest" : "rejected", label: "weitere Gründe", value: all.slice(4).reduce((a, r) => a + r[1], 0) });
          }
          return ttRows(bucketTitle(b.t, data.bucket, true), rows, b.total);
        },
      });
    }

    const ipButton = (ip, on, fk) => h("button", { type: "button", class: "open-btn mono", "aria-pressed": on == null ? null : String(on),
      dataset: fk ? { fk } : null, title: on ? "Filter aufheben" : "Liste nach diesem Client filtern",
      onclick: (e) => { e.stopPropagation(); setFilter({ client: on ? "" : ip }, !on); } }, h("span", { text: clientName(ip) }), icon("filter", "flt"));
    const copyBtn = (ip) => h("button", { type: "button", class: "btn btn-ghost btn-sm rej-copy", title: "IP kopieren",
      "aria-label": `IP ${ip} kopieren`, onclick: (e) => { e.stopPropagation(); copyIp(ip); } }, icon("copy"));

    function clientCard() {
      const all = data.clients || [];
      const shown = allClients ? all : all.slice(0, CLIENTS_SHORT);
      return h("section", { class: "card", "aria-label": "Clients mit den meisten Ablehnungen" },
        h("div", { class: "card-head" }, h("h2", { text: "Clients" }), h("span", { class: "muted", text: "nach Anzahl der Ablehnungen" })),
        h("ul", { class: "rej-clients" }, shown.map((c) => {
          const more = Object.keys(c.reasons || {}).length - 1;
          const on = !!c.client && state.client === c.client;
          return h("li", { class: `${c.client ? "clickable" : ""}${on ? " on" : ""}` || null,
            onclick: c.client ? () => setFilter({ client: on ? "" : c.client }, !on) : null },
            h("span", { class: "rej-ip" }, c.client ? [ipButton(c.client, on, `client-${c.client}`), isIp(c.client) ? copyBtn(c.client) : null]
              : h("span", { class: "faint", text: "Client unbekannt" })),
            h("b", { class: "num", title: "Ablehnungen im Zeitraum", text: num(c.count) }),
            h("span", { class: "hint" }, `${reasonInfo(c.reason).label}${more > 0 ? ` (+ ${more} weitere)` : ""}`,
              (c.services || []).length ? ` · Port ${c.services.map(portOf).join(", ")}` : null),
            h("span", { class: "hint", title: c.last_ts ? fmtFull(c.last_ts) : "Kein Einzeleintrag mehr gespeichert",
              text: c.last_ts ? `zuletzt ${fmtWhen(c.last_ts)}` : "" }));
        })),
        all.length > CLIENTS_SHORT ? h("div", { class: "rej-more" }, h("button", { type: "button", class: "link-btn", dataset: { fk: "more" },
          text: allClients ? "Weniger anzeigen" : `Alle ${all.length} anzeigen`, onclick: () => { allClients = !allClients; render(); } })) : null);
    }

    const domain = (d) => (d && d !== "(unbekannt)" ? d : null);

    function renderList() {
      const items = data.items || [];
      const more = items.length >= Number(state.limit);
      const client = state.client;
      const blocked = isIp(client) && (((data.clients || []).find((c) => c.client === client)?.reasons || {}).not_whitelisted
        || items.some((it) => it.reason === "not_whitelisted"));
      const longRange = nowSec() - data.since > data.detail_retention_days * 86400;
      setKids(context,
        client ? h("div", { class: "notice notice-row rej-context" }, h("div", null, "Nur Client ", h("strong", { class: "mono", text: clientName(client) }), ". ",
          blocked ? ["Darf er auf Port ", String(portOf("smtp")), " einliefern, die IP kopieren und unter ",
            h("a", { href: "#/einstellungen?s=server", text: "Erlaubte Netze" }), " eintragen."] : null),
        h("div", { class: "rej-context-act" },
          isIp(client) ? h("button", { type: "button", class: "btn btn-sm", onclick: () => copyIp(client) }, icon("copy"), "IP kopieren") : null,
          h("button", { type: "button", class: "btn btn-sm btn-ghost", text: "Alle Clients", onclick: () => setFilter({ client: "" }) }))) : null,
        data.not_stored > 0 ? h("p", { class: "hint rej-stored" },
          `Nicht jede Ablehnung ist einzeln aufgeführt: Gespeichert sind ${num(data.stored)} von ${num(data.total)}, höchstens 20 je Client-IP und Stunde${longRange ? ` und nur für ${num(data.detail_retention_days)} Tage` : ""}. Die Zahlen oben sind vollständig.`) : null);

      if (!items.length) {
        const filtered = state.reason || state.service || state.client || state.q;
        setKids(list, filtered
          ? empty("search", "Keine Treffer", "Für diesen Filter ist im gewählten Zeitraum keine einzelne Ablehnung gespeichert.",
            h("button", { type: "button", class: "btn", text: "Filter zurücksetzen", onclick: resetFilter }))
          : empty("clock", "Nur noch als Summe vorhanden", "Die Einzeleinträge aus diesem Zeitraum sind bereits gelöscht, gezählt sind sie oben."));
        return;
      }
      const rows = items.map((it) => {
        const info = reasonInfo(it.reason), from = domain(it.sender_domain), to = domain(it.rcpt_domain);
        return h("tr", null,
          h("td", { class: "nowrap num", title: fmtFull(it.ts), text: fmtWhen(it.ts, true) }),
          h("td", null, h("span", { class: "rej-name" }, icon(info.icon), info.label)),
          h("td", { class: "num", text: portOf(it.service) }),
          h("td", { class: "wrap" }, it.client ? ipButton(it.client, null) : h("span", { class: "faint", text: "–" }),
            it.sasl_user ? h("span", { class: "sub", text: `Login: ${it.sasl_user}` }) : null),
          h("td", { class: from || to ? "wrap" : "wrap no-domain" }, from || to ? [from || h("span", { class: "faint", text: "unbekannt" }), " → ",
            to || h("span", { class: "faint", text: "unbekannt" })] : h("span", { class: "faint", text: "–" })),
          h("td", { class: "reply" }, it.detail ? expandable(it.detail, "err-text") : h("span", { class: "faint", text: "–" })));
      });
      const tbl = tableEl(["Zeit", "Grund", "Port", "Client", "Absender → Empfänger", "Antwort"], rows);
      tbl.firstChild.classList.add("tbl-rej");
      setKids(list, h("div", { class: "table-scroll" }, tbl), h("div", { class: "table-foot" },
        h("span", { text: more
          ? `Die neuesten ${num(items.length)} Einträge – für ältere Einträge Filter oder Suche verwenden.`
          : `${num(items.length)} ${items.length === 1 ? "Eintrag" : "Einträge"}` }),
        h("span", { text: `Einzelne Ablehnungen werden ${num(data.detail_retention_days)} Tage aufbewahrt, Summen ${num(data.retention_days)} Tage.` })));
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
    main.append(pageHead("Warteschlange", sub, [refreshBtn, adm(flushBtn)]), head, content);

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

  const ALL_TABS = [["server", "Server"], ["relays", "Relays"], ["pruefung", "Verteilung & Prüfungen"],
    ["alarme", "Alarme & Spam-Bremse"], ["networkbox", "NetworkBox Domains"], ["benutzer", "SMTP-Benutzer"], ["passwort", "Zugang"]];

  VIEWS.einstellungen = (main, params, ctx) => {
    const SETTINGS_TABS = viewer() ? ALL_TABS.filter((t) => t[0] === "passwort") : ALL_TABS;
    // ---------- Tabs: alle Bereiche bleiben im DOM (Eingaben überleben den Wechsel), der aktive steht als ?s= in der Adresse ----------
    const tabIds = SETTINGS_TABS.map((t) => t[0]);
    const tabs = {}, panels = {}, dots = {};
    for (const [id, text] of SETTINGS_TABS) {
      dots[id] = h("span", { class: "tab-dot", title: "Ungespeicherte Änderungen", hidden: true },
        h("span", { class: "sr-only", text: " (ungespeicherte Änderungen)" }));
      tabs[id] = h("button", { type: "button", class: "tab", role: "tab", id: `tab-${id}`, "aria-controls": `set-${id}`,
        onclick: () => { arrowRun = false; openTab(id); } }, text, dots[id]);
      panels[id] = h("section", { class: "card", role: "tabpanel", id: `set-${id}`, "aria-labelledby": `tab-${id}`, hidden: true }, loading());
    }
    const tablist = h("div", { class: "tabs", role: "tablist", "aria-label": "Bereiche der Einstellungen" }, Object.values(tabs));
    let current = null;
    let arrowRun = false;   // mehrere Pfeiltasten hintereinander ergeben nur einen Eintrag im Browserverlauf

    const tabFrom = (p) => (tabIds.includes(p.get("s")) ? p.get("s") : tabIds[0]);

    function showTab(id) {
      if (id === current) return;
      const focusInside = current && panels[current].contains(document.activeElement);
      current = id;
      for (const t of tabIds) {
        tabs[t].setAttribute("aria-selected", String(t === id));
        tabs[t].setAttribute("tabindex", t === id ? "0" : "-1");
        panels[t].hidden = t !== id;
      }
      document.title = `${SETTINGS_TABS[tabIds.indexOf(id)][1]} · Einstellungen · smtp-relay`;
      // schmale Fenster: Leiste seitlich so schieben, dass der aktive Tab in der Mitte steht
      tablist.scrollLeft = tabs[id].offsetLeft - (tablist.clientWidth - tabs[id].offsetWidth) / 2;
      if (focusInside) tabs[id].focus({ preventScroll: true });
      const covered = matchMedia("(max-width: 900px)").matches ? $(".sidebar").offsetHeight : 0;
      if (tablist.getBoundingClientRect().top < covered) window.scrollTo(0, 0);
    }

    function openTab(id, replace) {
      if (id === current) return;
      history[replace ? "replaceState" : "pushState"](null, "", `#/einstellungen?s=${id}`);
      showTab(id);
    }

    tablist.addEventListener("keydown", (e) => {
      if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      const n = tabIds.length, i = tabIds.indexOf(current);
      const to = { ArrowRight: (i + 1) % n, ArrowLeft: (i + n - 1) % n, Home: 0, End: n - 1 }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      if (to === i) return;
      openTab(tabIds[to], arrowRun);
      arrowRun = true;
      tabs[current].focus({ preventScroll: true });
    });
    tablist.addEventListener("focusout", (e) => { if (!tablist.contains(e.relatedTarget)) arrowRun = false; });
    ctx.onParams = (p) => { arrowRun = false; showTab(tabFrom(p)); };   // Zurück/Vor, Links

    // ---------- Formulare: Änderungsmarke am Tab, Fehleranzeige, Speichern ----------
    const markDirty = (id, on) => { if (dots[id]) dots[id].hidden = !on; };

    /** hält die Marke am Tab aktuell; Rückgabe: nach Änderungen per Programm selbst aufrufen */
    function watchDirty(id, form, isDirty) {
      const update = () => markDirty(id, isDirty());
      form.addEventListener("input", update);
      form.addEventListener("change", update);
      update();
      return update;
    }

    /** Fehler direkt am Feld, sonst (kein Feld bekannt) über dem Speichern-Knopf; der betroffene Tab kommt nach vorn */
    function formError(id, form, general) {
      let note = null, field = null;
      const clear = () => {
        general.hidden = true;
        if (note) { note.remove(); field.removeAttribute("aria-invalid"); field.removeAttribute("aria-describedby"); }
        note = field = null;
      };
      form.addEventListener("input", clear);
      const show = (text, el) => {
        clear();
        if (!ctx.alive) { toast("err", "Speichern fehlgeschlagen", text); return; }   // Ansicht inzwischen verlassen
        openTab(id);
        if (!el || el.disabled) {
          general.textContent = text;
          general.hidden = false;
          general.scrollIntoView({ block: "nearest" });
          return;
        }
        field = el;
        note = h("span", { class: "form-error", id: `err-${id}`, role: "alert", text });
        (el.closest(".suffix-input, .input-group") || el).after(note);
        el.setAttribute("aria-invalid", "true");
        el.setAttribute("aria-describedby", note.id);
        el.focus();
      };
      return { clear, show };
    }

    /** Speichern mit gesperrtem Formular (sonst ginge eine Eingabe beim Neuzeichnen verloren). -> Fehler oder null */
    async function saving(form, btn, fn) {
      const label = btn.textContent;
      form.inert = true;
      btn.disabled = true;
      btn.replaceChildren(h("span", { class: "spinner" }), label);
      try { await fn(); return null; } catch (e) { return e; } finally {
        form.inert = false;
        btn.disabled = false;
        btn.textContent = label;
      }
    }

    /** nach dem Neuzeichnen: Tastaturfokus wieder auf den Speichern-Knopf */
    function refocusSave(id) {
      const btn = panels[id].querySelector("button[type=submit]");
      if (ctx.alive && current === id && btn && document.activeElement === document.body) btn.focus({ preventScroll: true });
    }

    const loadError = (e, retry) => h("div", { class: "card-body" }, errorBox(e, retry));

    for (const [id] of ALL_TABS) if (!panels[id]) panels[id] = h("section");      // „nur ansehen“: gibt es, wird aber nicht gezeigt
    const secServer = panels.server, secRelays = panels.relays, secSettings = panels.pruefung,
      secUsers = panels.benutzer, secPw = panels.passwort, secBox = panels.networkbox, secAlarm = panels.alarme;
    main.append(pageHead("Einstellungen", "Gespeicherte Änderungen wirken sofort und werden im Protokoll vermerkt"),
      tablist, h("div", { class: "settings" }, tabIds.map((id) => panels[id])));
    showTab(tabFrom(params));

    let settings = null;
    let relays = [];
    let refreshCalc = null;   // aktualisiert nur den Hinweis „Bei n Relays …“, ohne das Formular neu zu zeichnen

    // ---------- (b) Relays ----------
    async function loadRelays() {
      try {
        const ov = await api("GET", "/api/overview");
        if (!ctx.alive) return;
        relays = ov.relays;
        app.relays = relays;
        renderRelays();
        if (refreshCalc) refreshCalc();   // ungespeicherte Eingaben im Einstellungsformular bleiben erhalten
      } catch (e) {
        if (ctx.alive && e.status !== 401) setKids(secRelays, loadError(e, () => { setKids(secRelays, loading()); loadRelays(); }));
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

    /** Installationsbefehl für den Agenten auf dem Relay (Einrichtungscode gilt einmal, eine Stunde) */
    function agentDialog(r) {
      const url = h("input", { value: location.origin, spellcheck: "false", autocapitalize: "off", autocomplete: "off" });
      const cmd = h("code", { class: "cmd" });
      const warn = h("p", { class: "hint warn-text", hidden: true, text: "Ohne HTTPS gehen Schlüssel und Meldungen unverschlüsselt durchs Netz." });
      const out = h("div", { class: "agent-cmd", hidden: true }, h("span", { class: "hint", text: "Auf dem Relay ausführen (gilt einmal, eine Stunde lang):" }),
        h("div", { class: "secret-box" }, cmd, h("button", { type: "button", class: "btn btn-sm", onclick: () => copyText(cmd.textContent) }, icon("copy"), "Kopieren")));
      let code = null;
      const base = () => url.value.trim().replace(/\/+$/, "");
      const show = () => {
        warn.hidden = !/^http:/i.test(base());
        if (code) cmd.textContent = `curl -fsSL ${base()}/agent/install.sh | sudo bash -s -- ${base()} ${code}`;
      };
      url.addEventListener("input", show);
      show();
      const make = h("button", { type: "button", class: "btn btn-primary" }, r.agent ? "Neu einrichten" : "Befehl erzeugen");
      make.addEventListener("click", busyButton(make, async () => {
        if (!/^https?:\/\/[a-z0-9.:[\]-]+(\/[\w./-]*)?$/i.test(base())) { toast("err", "Adresse ungültig", "Bitte die Adresse des Dashboards angeben, wie sie das Relay erreicht."); return; }
        try { code = (await api("POST", `/api/relays/${r.id}/agent`)).code; show(); out.hidden = false; } catch (e) { toastErr("Einrichtung fehlgeschlagen", e); }
      }));
      const remove = r.agent ? h("button", { type: "button", class: "btn btn-danger", onclick: async () => {
        try { await api("DELETE", `/api/relays/${r.id}/agent`); toast("ok", "Agent getrennt", "Auf dem Relay läuft er weiter, bis er dort entfernt wird."); dlg.close(); loadRelays(); }
        catch (e) { toastErr("Trennen fehlgeschlagen", e); }
      } }, "Trennen") : null;
      const dlg = openInfo({ title: `Agent: ${r.label}`, sub: "Meldet die Warteschlange des Relays und ob Gmail, Microsoft & Co. die Mails wirklich annehmen.",
        action: [remove, make],
        body: h("div", { class: "agent-body" },
          r.agent ? h("p", null, r.agent.seen ? `Version ${r.agent.version}, letzte Meldung ${rel(r.agent.seen)}. ` : null, agentQueue(r.agent)) : null,
          h("label", { class: "field" }, h("span", { text: "Adresse des Dashboards, vom Relay aus gesehen" }), url), warn, out,
          h("p", { class: "hint", text: "Voraussetzungen auf dem Relay: Postfix, systemd, Python 3 und Zugriff per HTTPS auf das Dashboard. Der Agent öffnet keinen Port, nimmt keine Befehle entgegen und ändert nichts an Postfix. Übertragen werden Empfängerdomains und Antworten der Empfängerserver, keine vollständigen Empfängeradressen und keine Inhalte." })) });
      ctx.onCleanup(() => dlg.close());
      dlg.addEventListener("close", () => { if (code) loadRelays(); });
    }

    function renderRelays() {
      const add = h("button", { type: "button", class: "btn btn-primary btn-sm", onclick: () => relayDialog(null) }, icon("plus"), "Relay hinzufügen");
      const head = h("div", { class: "card-head" },
        h("p", { class: "muted", text: "Die SMTP-Relays, auf die ausgehende Mails verteilt werden." }), add);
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
          h("button", { type: "button", class: "btn btn-sm btn-ghost", "aria-label": `Agent für ${r.label}`, onclick: () => agentDialog(r) }, icon("send"),
            r.agent ? "Agent" : "Agent einrichten"),
          h("button", { type: "button", class: "btn btn-sm btn-ghost", "aria-label": `${r.label} bearbeiten`, onclick: () => relayDialog(r) }, icon("edit"), "Bearbeiten"),
          h("button", { type: "button", class: "btn btn-sm btn-ghost", "aria-label": `${r.label} löschen`, onclick: () => deleteRelay(r) }, icon("trash"), "Löschen"))));
      setKids(secRelays, head, tableEl(["Hostname", { t: "Port", cls: "r" }, "Versand-IP", { t: "Max. Größe", cls: "r" }, "Zustand", { t: "", cls: "r" }], rows));
    }

    // ---------- Laden (Server, Verteilung & Prüfungen, NetworkBox Domains) ----------
    /** parts: welche Formulare neu gezeichnet werden – ungespeicherte Eingaben im anderen bleiben erhalten */
    async function loadSettings(parts = ["server", "rest", "alarme", "networkbox"], serverWarning) {
      try {
        const st = await api("GET", "/api/settings");
        if (!ctx.alive) return;
        settings = st;
        if (parts.includes("server")) renderServer(serverWarning);
        const snd = secAlarm.querySelector("input[name=notify_from]");
        if (snd) snd.placeholder = st.notify_default;      // Hostname im Tab „Server“ geändert
        if (parts.includes("rest")) renderSettings();
        if (parts.includes("alarme")) renderAlarms(st);
        if (parts.includes("networkbox")) renderNetworkbox(st.networkbox_domains || []);
      } catch (e) {
        if (!ctx.alive || e.status === 401) return;
        const secs = [parts.includes("server") && secServer, parts.includes("rest") && secSettings,
          parts.includes("alarme") && secAlarm, parts.includes("networkbox") && secBox].filter(Boolean);
        const retry = () => { secs.forEach((el) => setKids(el, loading())); loadSettings(parts, serverWarning); };
        secs.forEach((el) => setKids(el, loadError(e, retry)));
      }
    }

    // ---------- (a) Server ----------
    const MIB = 1048576;
    const splitList = (v) => String(v || "").split(/[\s,]+/).filter(Boolean);
    const fmtMiB = (b) => (Number(b) ? String(Math.round((Number(b) / MIB) * 100) / 100) : "");

    function renderServer(warning) {
      const st = settings;
      const smtpPort = st.smtp_port ?? 25, subPort = st.submission_port ?? 587;
      const group = (title, ...kids) => h("div", { class: "fieldset", role: "group", "aria-label": title },
        h("h2", { class: "legend-title", text: title }), ...kids);
      const field = (label, input, hint, cls) => h("label", { class: `field${cls ? " " + cls : ""}` },
        h("span", { text: label }), input, hint ? h("span", { class: "hint" }, hint) : null);

      const host = h("input", { name: "mail_hostname", value: st.mail_hostname || "", required: true, maxlength: "253",
        autocomplete: "off", spellcheck: "false", autocapitalize: "off", placeholder: "smtp-lb.example.com" });
      const nets = h("textarea", { name: "mynetworks", rows: "4", spellcheck: "false", autocapitalize: "off",
        placeholder: "z. B.\n10.0.0.0/8\n192.168.10.25" });
      nets.value = (st.mynetworks || []).join("\n");
      const sizeShown = fmtMiB(st.message_size_limit);
      const size = h("input", { type: "number", name: "message_size_limit", min: "1", max: "1024", step: "any", value: sizeShown, required: true });
      const PROTO = [["all", "IPv4 und IPv6"], ["ipv4", "nur IPv4"], ["ipv6", "nur IPv6"]];
      const protoNow = PROTO.some((p) => p[0] === st.inet_protocols) ? st.inet_protocols : "all";
      const proto = h("select", { name: "inet_protocols" },
        PROTO.map(([v, t]) => h("option", { value: v, text: t, selected: v === protoNow })));
      const proxies = h("textarea", { name: "trusted_proxies", rows: "3", spellcheck: "false", autocapitalize: "off",
        placeholder: "z. B.\n127.0.0.1\n172.18.0.0/16" });
      proxies.value = (st.trusted_proxies || []).join("\n");
      const admin = h("input", { name: "admin_user", value: st.admin_user || "", required: true, maxlength: "64",
        autocomplete: "off", spellcheck: "false", autocapitalize: "off" });

      const eff = Number(st.message_size_limit_effective) || 0;
      const sizeHint = [`Größere Mails werden schon bei der Einlieferung abgelehnt (1 bis 1024 MiB). Kündigt ein Relay ein kleineres Limit an, gilt das kleinere`,
        eff && eff < Number(st.message_size_limit) ? ` – derzeit wirksam: ${NF1.format(eff / MIB)} MiB.` : "."];
      const bind = String(st.http_bind || "0.0.0.0");
      const dash = `${bind.includes(":") ? `[${bind}]` : bind}:${st.http_port ?? 8443}`;

      const saveBtn = h("button", { type: "submit", class: "btn btn-primary", text: "Server-Einstellungen speichern" });
      const msg = h("p", { class: "form-error", role: "alert", hidden: true });
      const warn = h("div", { class: "notice notice-warn notice-row", role: "status", hidden: !warning }, icon("warn"),
        h("div", { text: warning || "" }));

      const form = h("form", { class: "card-body", novalidate: true },
        group("Mailannahme und Versand", h("div", { class: "form-grid" },
          field("Hostname (FQDN)", host, "Mit diesem Namen meldet sich Postfix (SMTP-Banner, HELO bei den Relays). Das TLS-Zertifikat für Port " +
            `${subPort} wird bei einer Änderung nicht neu erzeugt – für den neuen Namen auf dem Server data/tls/cert.pem und key.pem ersetzen, danach ./setup.sh restart.`, "span-all"),
          field("Erlaubte Netze (Port " + smtpPort + " ohne Anmeldung)", nets,
            `Eine IP-Adresse oder ein Netz (CIDR) pro Zeile. Von hier darf auf Port ${smtpPort} ohne Anmeldung eingeliefert werden; 127.0.0.1 und ::1 sind immer erlaubt. ` +
            `Alle anderen müssen Port ${subPort} mit einem SMTP-Benutzer verwenden. Höchstens /8 (IPv4) bzw. /32 (IPv6).`, "span-all"),
          h("label", { class: "field" }, h("span", { text: "Maximale Mailgröße" }),
            h("span", { class: "suffix-input" }, size, h("span", { text: "MiB" })), h("span", { class: "hint" }, sizeHint)),
          field("IP-Protokolle", proto, "Über welche IP-Versionen Postfix annimmt und zustellt. Eine Änderung startet Postfix kurz neu; Mails in der Warteschlange bleiben erhalten."))),
        group("Dashboard", h("div", { class: "form-grid" },
          field("Vertraute Proxys", proxies,
            "IP-Adressen oder Netze des Reverse-Proxys vor diesem Dashboard – nur von dort wird die mitgeschickte Client-IP (X-Forwarded-For) übernommen. " +
            "Stimmt der Eintrag nicht, erscheinen alle Nutzer mit der IP des Proxys, und fünf falsche Passwörter von irgendwem sperren die Anmeldung für alle für 10 Minuten.", "span-all"),
          field("Admin-Benutzername", admin, "Anmeldename für dieses Dashboard (A–Z a–z 0–9 . _ @ -). Die aktuelle Sitzung bleibt bestehen. Vergessen: ./setup.sh status auf dem Server zeigt ihn an."))),
        group("Ports (nur lesen)",
          h("dl", { class: "kv" },
            h("dt", { text: "Ports" }), h("dd", null, h("span", { class: "mono", text: `SMTP ${smtpPort} · Submission ${subPort} · Dashboard ${dash}` })),
            h("dt", { text: "Ändern" }), h("dd", null, "in ", h("code", { text: ".env" }), " auf dem Server, danach ", h("code", { text: "./setup.sh restart" }),
              " – oder geführt mit ", h("code", { text: "./setup.sh reconfigure" })))),
        warn, msg, h("div", { class: "form-actions" }, saveBtn));

      const err = formError("server", form, msg);
      // Texte aus settings.py beginnen mit dem Namen des Felds
      const apiFields = [["Hostname", host], ["Erlaubte Netze", nets], ["Maximale Mailgröße", size],
        ["IP-Protokolle", proto], ["Vertraute Proxys", proxies], ["Admin-Benutzername", admin]];

      /** nur die gegenüber dem Server geänderten Werte (noch ungeprüft), Größe in Bytes */
      function changes() {
        const body = {};
        const hv = host.value.trim().toLowerCase(), nv = splitList(nets.value), pv = splitList(proxies.value), av = admin.value.trim();
        if (hv !== st.mail_hostname) body.mail_hostname = hv;
        if (nv.join(" ") !== (st.mynetworks || []).join(" ")) body.mynetworks = nv;
        if (size.value.trim() !== sizeShown) body.message_size_limit = Math.round(Number(size.value) * MIB);
        if (proto.value !== protoNow) body.inet_protocols = proto.value;
        if (pv.join(" ") !== (st.trusted_proxies || []).join(" ")) body.trusted_proxies = pv;
        if (av !== st.admin_user) body.admin_user = av;
        return body;
      }

      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        err.clear();
        const body = changes();
        if (body.mail_hostname === "") return err.show("Bitte einen Hostnamen angeben.", host);
        if ("message_size_limit" in body && !(body.message_size_limit >= MIB && body.message_size_limit <= 1024 * MIB)) {
          return err.show("Maximale Mailgröße: erlaubt ist 1 bis 1024 MiB.", size);
        }
        if ("admin_user" in body && !/^[A-Za-z0-9._@-]{1,64}$/.test(body.admin_user)) {
          return err.show("Admin-Benutzername ungültig (1 bis 64 Zeichen: A–Z a–z 0–9 . _ @ -).", admin);
        }
        if (!Object.keys(body).length) { toast("info", "Keine Änderungen", "Es wurde nichts geändert."); return; }
        const ex = await saving(form, saveBtn, async () => {
          const r = await api("PUT", "/api/settings", body);
          toast(r.warning ? "info" : "ok", "Server-Einstellungen gespeichert",
            r.warning ? "Bitte den Hinweis im Formular beachten." : body.inet_protocols ? "Postfix wurde dafür neu gestartet." : "");
          if (body.admin_user) {
            app.me.user = body.admin_user;
            $("#side-user").textContent = body.admin_user;
            showPwUser();
          }
          if (body.mail_hostname) {
            app.me.hostname = body.mail_hostname;
            $("#side-host").textContent = body.mail_hostname;
            $("#side-host").title = body.mail_hostname;
          }
          if (ctx.alive) await loadSettings(["server"], r.warning || null);
        });
        if (!ex) refocusSave("server");
        else if (ex.status !== 401) err.show(ex.message, (apiFields.find(([p]) => ex.message.startsWith(p)) || [])[1]);
      });

      setKids(secServer, h("div", { class: "card-head" },
        h("p", { class: "muted", text: "Wie sich der Loadbalancer meldet und wer ohne Anmeldung einliefern darf. Ein Neustart des Containers ist nicht nötig." })), form);
      watchDirty("server", form, () => Object.keys(changes()).length > 0);
    }

    // ---------- (c) Verteilung & Prüfungen ----------

    function renderSettings() {
      const st = settings;
      const { numField, checkField } = fieldsFor(st);
      const calc = h("span");
      const ap = numField("active_percent", "Anteil aktiver Relays", "%", 1, 100, calc);
      const updCalc = () => {
        const n = relays.length, t = targetCount(n, Number(ap.inp.value) || 0);
        calc.textContent = n ? `Bei ${n} Relays: ${t} aktiv, ${n - t} in Reserve.` : "Noch keine Relays angelegt.";
      };
      ap.inp.addEventListener("input", updCalc);
      updCalc();
      refreshCalc = updCalc;
      const pa = checkField("provider_avoid", "Anbieter-Ausweichen",
        "Lehnt z. B. Gmail die Mails eines Relays wegen dessen Ruf oder der Menge ab, stellt für 6 Stunden ein anderes Relay dorthin zu. Braucht den Agenten auf dem Relay.");
      const wu = numField("warmup_days", "Schonend hochfahren", "Tage", 0, 30,
        "Ein wieder freigegebenes Relay bekommt erst 10 %, dann 25, 50 und 75 % der normalen Last, bis es nach dieser Zeit voll mitläuft. 0 = sofort volle Last.");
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

      const form = h("form", { class: "card-body", novalidate: true },
        h("div", { class: "fieldset", role: "group", "aria-label": "Verteilung" }, h("h2", { class: "legend-title", text: "Verteilung" }),
          h("div", { class: "form-grid" }, ap.el, wu.el, hi.el, h("div", { class: "span-all" }, pa.el))),
        h("div", { class: "fieldset", role: "group", "aria-label": "Blacklist-Prüfung (DNSBL)" }, h("h2", { class: "legend-title", text: "Blacklist-Prüfung (DNSBL)" }),
          h("div", { class: "form-grid" },
            h("div", { class: "span-all" }, en.el), h("div", { class: "span-all" }, ab.el), th.el, iv.el,
            h("label", { class: "field span-all" }, h("span", { text: "Blacklist-Zonen" }), zones,
              h("span", { class: "hint", text: "Eine Zone pro Zeile (oder durch Leerzeichen getrennt). Spamhaus-Zonen wie zen.spamhaus.org werden direkt abgefragt – mit DQS-Key automatisch über den Data Query Service." })),
            h("div", { class: "field span-all" },
              h("label", { class: "field-label", for: "dqs-key", text: "Spamhaus-DQS-Key (optional)" }),
              key,
              h("span", { class: "hint", text: "Nur nötig, wenn Spamhaus die direkten Anfragen dieses Servers nicht beantwortet (Spamhaus antwortet z. B. nicht über große öffentliche DNS-Resolver oder bei hohem Volumen). Gilt nur für eingetragene Spamhaus-Zonen. Den kostenlosen Key gibt es nach Registrierung beim Spamhaus Data Query Service. Ein gespeicherter Key wird nicht wieder angezeigt." }),
              st.spamhaus_dqs_key_set ? h("label", { class: "check" }, keyRemove, h("span", null, h("strong", { text: "Hinterlegten Key entfernen" }))) : null))),
        h("div", { class: "fieldset", role: "radiogroup", "aria-label": "Verschlüsselung zu den Relays" }, h("h2", { class: "legend-title", text: "Verschlüsselung zu den Relays (TLS)" }),
          h("div", { class: "form-grid" },
            TLS.map(([v, label, hint], i) => h("label", { class: "check span-all" }, tlsInputs[i],
              h("span", null, h("strong", { text: label }), h("span", { class: "hint", text: hint })))),
            tlsWarn)),
        h("div", { class: "fieldset", role: "group", "aria-label": "Aufbewahrung" }, h("h2", { class: "legend-title", text: "Aufbewahrung" }),
          h("div", { class: "form-grid" }, rd.el, dd.el)),
        msg,
        h("div", { class: "form-actions" }, saveBtn));
      key.id = "dqs-key";

      const err = formError("pruefung", form, msg);
      const badNum = ({ inp }) => {
        const v = Number(inp.value);
        return inp.value === "" || !Number.isInteger(v) || v < Number(inp.min) || v > Number(inp.max);
      };

      /** nur geänderte Werte (Zahlen noch ungeprüft); Unsinn in ausgegrauten Feldern zählt nicht */
      function changes() {
        const body = {};
        for (const f of [ap, wu, hi, th, iv, rd, dd]) {
          if (f.inp.value !== String(st[f.inp.name] ?? "") && !(f.inp.disabled && badNum(f))) body[f.inp.name] = Number(f.inp.value);
        }
        for (const f of [en, ab, pa]) { const v = f.inp.checked ? 1 : 0; if (v !== st[f.inp.name]) body[f.inp.name] = v; }
        if (tlsValue() !== tlsNow) body.relay_tls = tlsValue();
        const z = splitList(zones.value).join(" ").toLowerCase();
        if (z !== splitList(st.dnsbl_zones).join(" ")) body.dnsbl_zones = z;
        if (keyRemove.checked) body.spamhaus_dqs_key = "";
        else if (key.value.trim()) body.spamhaus_dqs_key = key.value.trim();
        return body;
      }

      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        err.clear();
        const body = changes();
        const bad = [ap, wu, hi, th, iv, rd, dd].find((f) => f.inp.name in body && badNum(f));
        if (bad) return err.show(`${bad.el.querySelector("span").textContent}: erlaubt ist ${bad.inp.min} bis ${bad.inp.max}.`, bad.inp);
        if (!Object.keys(body).length) { toast("info", "Keine Änderungen", "Es wurde nichts geändert."); return; }
        const ex = await saving(form, saveBtn, async () => {
          await api("PUT", "/api/settings", body);
          toast("ok", "Einstellungen gespeichert");
          if (ctx.alive) await Promise.all([loadSettings(["rest"]), loadRelays()]);
        });
        if (!ex) refocusSave("pruefung");
        else if (ex.status !== 401) {
          err.show(ex.message, ex.message.startsWith("Ungültige Blacklist-Zone") ? zones : ex.message.startsWith("Spamhaus-DQS-Key") ? key : null);
        }
      });

      setKids(secSettings, h("div", { class: "card-head" },
        h("p", { class: "muted", text: "Wie viele Relays gleichzeitig benutzt werden und wie sie überwacht werden." })), form);
      watchDirty("pruefung", form, () => Object.keys(changes()).length > 0);
    }

    /** Eingabefelder, vorbelegt aus den Einstellungen st */
    function fieldsFor(st) {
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
      return { numField, checkField };
    }

    // ---------- Alarme & Spam-Bremse ----------
    const HOOKS = [["", "aus"], ["slack", "Slack"], ["teams", "Microsoft Teams"], ["telegram", "Telegram"], ["json", "eigener Webhook (JSON)"]];
    const GUARD_MODES = [["warn", "Nur warnen"], ["block", "Login und Absenderadresse sperren, bei IPs warnen"],
      ["block_ip", "Login, Absenderadresse und IP sperren"], ["off", "Aus"]];
    function renderAlarms(st) {
      const { numField, checkField } = fieldsFor(st);
      const mailTo = h("input", { type: "email", name: "notify_email", value: st.notify_email || "", maxlength: "254",
        autocomplete: "off", spellcheck: "false", autocapitalize: "off", placeholder: "z. B. admin@example.com" });
      const mailFrom = h("input", { type: "email", name: "notify_from", value: st.notify_from || "", maxlength: "254",
        autocomplete: "off", spellcheck: "false", autocapitalize: "off", placeholder: st.notify_default });
      const testBtn = h("button", { type: "button", class: "btn", text: "Testmail senden" });
      const syncTest = () => { testBtn.disabled = !st.notify_email || mailTo.value.trim() !== st.notify_email || mailFrom.value.trim() !== (st.notify_from || ""); };
      mailTo.addEventListener("input", syncTest);
      mailFrom.addEventListener("input", syncTest);
      syncTest();
      testBtn.addEventListener("click", async () => {
        testBtn.disabled = true;
        try {
          const r = await api("POST", "/api/notify/test");
          toast("ok", "Testmail eingeliefert", `An ${r.to}. Ob sie angekommen ist, zeigt das Postfach bzw. „Zustellungen“.`);
        } catch (e) { toastErr("Testmail nicht verschickt", e); }
        syncTest();
      });
      const hookType = selectEl(HOOKS, st.webhook_type || "", () => syncHook(), "Webhook");
      hookType.name = "webhook_type";
      const hookUrl = h("input", { type: "password", name: "webhook_url", autocomplete: "off", spellcheck: "false", maxlength: "2000" });
      const hookChat = h("input", { name: "webhook_chat", value: st.webhook_chat || "", autocomplete: "off", spellcheck: "false", placeholder: "-1001234567890" });
      const urlLabel = h("span"), urlHint = h("span", { class: "hint" });
      const urlField = h("label", { class: "field span-all" }, urlLabel, hookUrl, urlHint);
      const chatField = h("label", { class: "field" }, h("span", { text: "Chat-ID" }), hookChat);
      const hookTest = h("button", { type: "button", class: "btn", text: "Testnachricht senden" });
      const syncHook = () => {
        const k = hookType.value, same = k === st.webhook_type && st.webhook_set;
        urlField.hidden = !k;
        chatField.hidden = k !== "telegram";
        urlLabel.textContent = k === "telegram" ? "Bot-Token" : "Webhook-Adresse";
        hookUrl.placeholder = same ? "gespeichert – leer lassen, um nichts zu ändern" : k === "telegram" ? "123456789:ABC…" : "https://…";
        urlHint.textContent = { slack: "Slack: App mit „Incoming Webhooks“ anlegen und die Adresse hier eintragen.",
          teams: "Teams: im Kanal unter „Workflows“ den Ablauf „Bei Empfang einer Webhookanforderung in einem Kanal posten“ anlegen.",
          telegram: "Telegram: Bot bei @BotFather anlegen und in den Chat einladen.", json: "Sendet per POST: host, subject, text, time." }[k] || "";
        hookTest.disabled = !same || !!hookUrl.value || hookChat.value.trim() !== (st.webhook_chat || "");
      };
      hookUrl.addEventListener("input", syncHook);
      hookChat.addEventListener("input", syncHook);
      hookTest.addEventListener("click", busyButton(hookTest, async () => {
        try { await api("POST", "/api/webhook/test"); toast("ok", "Testnachricht verschickt"); } catch (e) { toastErr("Testnachricht nicht verschickt", e); }
      }));
      syncHook();
      const al = checkField("alert_listed", "Jede Blacklist-Listung melden", "Auch wenn das Relay nur in Reserve ist, mit den auffälligsten Absendern der letzten 24 Stunden.");
      const aq = numField("alert_queue", "Warteschlange melden ab", "Mails", 0, 1000000, "Auf dem Loadbalancer und, mit Agent, auf jedem Relay. 0 = nicht melden.");
      const abn = numField("alert_bounce", "Unzustellbare Mails melden ab", "%", 0, 100, "Der Mails einer Stunde, frühestens ab 50 Stück. 0 = nicht melden.");
      const wr = checkField("weekly_report", "Wochenbericht per E-Mail", "Montags ab 8 Uhr an die Adresse oben: Mengen, Listungen, Annahme bei den Empfängern, stärkste Absender.");
      const wrBtn = h("button", { type: "button", class: "btn", text: "Bericht jetzt senden", disabled: !st.notify_email });
      wrBtn.addEventListener("click", busyButton(wrBtn, async () => {
        try { const r = await api("POST", "/api/report/send"); toast("ok", "Bericht verschickt", `An ${r.to}`); } catch (e) { toastErr("Bericht nicht verschickt", e); }
      }));
      const mode = selectEl(GUARD_MODES, st.guard_mode, () => {}, "Spam-Bremse");
      mode.name = "guard_mode";
      const gf = numField("guard_factor", "Auslösen ab dem", "-Fachen", 1, 100, "der stärksten Stunde, die dieser Absender in den letzten 14 Tagen hatte.");
      const gm = numField("guard_min", "Aber frühestens ab", "Empfängern/Std.", 10, 1000000, "Gilt auch für Absender, die noch nie verschickt haben.");
      const gb = numField("guard_block_min", "Sperrdauer", "Minuten", 5, 43200, "Danach darf der Absender wieder; verschickt er weiter zu viel, wird er erneut gesperrt.");
      const ign = h("textarea", { name: "guard_ignore", rows: "4", spellcheck: "false", autocapitalize: "off", class: "mono", placeholder: "newsletter@example.com" });
      ign.value = (st.guard_ignore || []).join("\n");

      const saveBtn = h("button", { type: "submit", class: "btn btn-primary", text: "Einstellungen speichern" });
      const msg = h("p", { class: "form-error", role: "alert", hidden: true });
      const form = h("form", { class: "card-body", novalidate: true },
        h("div", { class: "fieldset", role: "group", "aria-label": "Benachrichtigung" }, h("h2", { class: "legend-title", text: "E-Mail" }),
          h("div", { class: "form-grid" },
            h("label", { class: "field span-all" }, h("span", { text: "Alarme per E-Mail an" }), mailTo,
              h("span", { class: "hint", text: "Bei jedem Relay-Wechsel und den Problemen unten. Leer lassen für keine E-Mails." })),
            h("label", { class: "field span-all" }, h("span", { text: "Absender" }), mailFrom,
              h("span", { class: "hint", text: "Leer lassen für die vorgeschlagene Adresse. Der SPF-Eintrag dieser Domain sollte die IPs der Relays erlauben, sonst landet die Mail leicht im Spam." })),
            h("div", { class: "span-all" }, testBtn))),
        h("div", { class: "fieldset", role: "group", "aria-label": "Webhook" }, h("h2", { class: "legend-title", text: "Webhook" }),
          h("div", { class: "form-grid" }, h("label", { class: "field" }, h("span", { text: "Zusätzlich melden an" }), hookType), chatField, urlField,
            h("p", { class: "hint span-all", text: "Empfohlen: Fallen alle Relays aus, kommt auch die Alarm-Mail nicht mehr raus. Der Webhook kommt trotzdem an." }),
            h("div", { class: "span-all" }, hookTest))),
        h("div", { class: "fieldset", role: "group", "aria-label": "Alarme" }, h("h2", { class: "legend-title", text: "Alarme" }),
          h("div", { class: "form-grid" }, h("div", { class: "span-all" }, al.el), aq.el, abn.el, h("div", { class: "span-all" }, wr.el), h("div", { class: "span-all" }, wrBtn))),
        h("div", { class: "fieldset", role: "group", "aria-label": "Spam-Bremse" }, h("h2", { class: "legend-title", text: "Spam-Bremse" }),
          h("div", { class: "form-grid" }, h("label", { class: "field span-all" }, h("span", { text: "Verschickt jemand plötzlich viel mehr als üblich" }), mode,
            h("span", { class: "hint", text: "Gesperrte Absender bekommen eine vorläufige Ablehnung (450). Beginne mit „Nur warnen“ und trage Massenversender als Ausnahme ein." })),
          gf.el, gm.el, gb.el,
          h("label", { class: "field span-all" }, h("span", { text: "Ausnahmen" }), ign,
            h("span", { class: "hint", text: "Domains (*.example.com für Subdomains), IPs, Netze (10.0.0.0/8), Absenderadressen oder Logins, eine pro Zeile. Passende Mails zählen gar nicht mit, auch nicht bei IP und Login. Mails von NetworkBox Domains zählen nie mit." })))),
        msg, h("div", { class: "form-actions" }, saveBtn));
      const err = formError("alarme", form, msg);
      const nums = [aq, abn, gf, gm, gb];
      function changes() {
        const body = {};
        for (const f of nums) if (f.inp.value !== String(st[f.inp.name] ?? "")) body[f.inp.name] = Number(f.inp.value);
        for (const f of [al, wr]) { const v = f.inp.checked ? 1 : 0; if (v !== st[f.inp.name]) body[f.inp.name] = v; }
        if (mailTo.value.trim() !== (st.notify_email || "")) body.notify_email = mailTo.value.trim();
        if (mailFrom.value.trim() !== (st.notify_from || "")) body.notify_from = mailFrom.value.trim();
        if (mode.value !== st.guard_mode) body.guard_mode = mode.value;
        const list = splitList(ign.value).map((x) => x.toLowerCase());
        if (list.join(" ") !== (st.guard_ignore || []).join(" ")) body.guard_ignore = list;
        const chat = hookType.value === "telegram" && hookChat.value.trim() !== (st.webhook_chat || "");
        if (hookType.value !== (st.webhook_type || "") || hookUrl.value.trim() || chat) {
          Object.assign(body, { webhook_type: hookType.value, webhook_url: hookUrl.value.trim(), webhook_chat: hookChat.value.trim() });
        }
        return body;
      }
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        err.clear();
        const body = changes();
        const bad = nums.find((f) => f.inp.name in body && (f.inp.value === "" || !Number.isInteger(Number(f.inp.value)) || Number(f.inp.value) < Number(f.inp.min) || Number(f.inp.value) > Number(f.inp.max)));
        if (bad) return err.show(`Erlaubt ist ${bad.inp.min} bis ${bad.inp.max}.`, bad.inp);
        if (!Object.keys(body).length) { toast("info", "Keine Änderungen", "Es wurde nichts geändert."); return; }
        const ex = await saving(form, saveBtn, async () => {
          await api("PUT", "/api/settings", body);
          toast("ok", "Einstellungen gespeichert");
          if (ctx.alive) await loadSettings(["alarme"]);
        });
        if (!ex) refocusSave("alarme");
        else if (ex.status !== 401) err.show(ex.message, ex.message.startsWith("Benachrichtigungsadresse") ? mailTo : ex.message.startsWith("Absenderadresse") ? mailFrom : /Chat-ID/.test(ex.message) ? hookChat
          : ex.message.startsWith("Webhook") ? hookUrl : ex.message.startsWith("Ausnahmen") ? ign : null);
      });
      setKids(secAlarm, h("div", { class: "card-head" }, h("p", { class: "muted", text: "Wer bei Problemen benachrichtigt wird und was bei auffälligem Versand passiert." })), form);
      watchDirty("alarme", form, () => Object.keys(changes()).length > 0);
    }

    // ---------- NetworkBox Domains ----------
    function renderNetworkbox(saved) {
      const area = h("textarea", { name: "networkbox_domains", rows: "14", spellcheck: "false", autocapitalize: "off", class: "mono",
        placeholder: "report.example.com" });
      area.value = saved.join("\n");
      const saveBtn = h("button", { type: "submit", class: "btn btn-primary", text: "Liste speichern" });
      const msg = h("p", { class: "form-error", role: "alert", hidden: true });
      const form = h("form", { class: "card-body", novalidate: true },
        h("label", { class: "field" }, h("span", { text: "Domains" }), area,
          h("span", { class: "hint", text: "Eine Domain pro Zeile. example.com blendet genau diese Domain aus, *.example.com alle ihre Subdomains. In der Statistik geht es auch per Klick auf eine Domain." })),
        msg, h("div", { class: "form-actions" }, saveBtn));
      const err = formError("networkbox", form, msg);
      /** nur die Änderung: was inzwischen anderswo hinzukam, bleibt erhalten */
      function changes() {
        const now = splitList(area.value).map((d) => d.toLowerCase().replace(/^@/, "").replace(/^\.+|\.+$/g, "") || d);
        return { add: [...new Set(now)].filter((d) => !saved.includes(d)), remove: saved.filter((d) => !now.includes(d)) };
      }
      const changed = () => { const c = changes(); return c.add.length + c.remove.length > 0; };
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        err.clear();
        if (!changed()) { toast("info", "Keine Änderungen", "Es wurde nichts geändert."); return; }
        const ex = await saving(form, saveBtn, async () => {
          const r = await api("POST", "/api/networkbox-domains", changes());
          toast("ok", "NetworkBox Domains gespeichert", `${num(r.domains.length)} ${r.domains.length === 1 ? "Domain" : "Domains"} auf der Liste`);
          if (ctx.alive) renderNetworkbox(r.domains);
        });
        if (!ex) refocusSave("networkbox");
        else if (ex.status !== 401) err.show(ex.message, area);
      });
      setKids(secBox, h("div", { class: "card-head" },
        h("p", { class: "muted", text: "Interne Report-Domains, die in der Statistik bei Absender- und Empfängerdomains ausgeblendet werden. Zustellung, Summen und Verlauf ändern sich dadurch nicht." })), form);
      watchDirty("networkbox", form, changed);
    }

    // ---------- (d) SMTP-Benutzer ----------
    async function loadUsers(revealed) {
      try {
        const d = await api("GET", "/api/smtp-users");
        if (!ctx.alive) return;
        renderUsers(d.items || [], revealed);
      } catch (e) {
        if (ctx.alive && e.status !== 401) setKids(usersBox, revealBox(revealed), loadError(e, () => { setKids(usersBox, loading()); loadUsers(revealed); }));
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

    // Liste und Formular getrennt: ein Neuladen der Liste lässt angefangene Eingaben stehen
    const usersBox = h("div", null, loading());
    const userForm = buildUserForm();
    setKids(secUsers, usersBox, h("div", { class: "card-head card-head-mid" }, h("h2", { text: "Benutzer anlegen oder Passwort ändern" })), userForm.form);

    function buildUserForm() {
      const uname = h("input", { name: "username", autocomplete: "off", spellcheck: "false", autocapitalize: "off", placeholder: "z. B. scanner oder erp@firma.de", maxlength: "64" });
      const pw = h("input", { name: "password", type: "password", autocomplete: "new-password", minlength: "12", placeholder: "mindestens 12 Zeichen" });
      const showBtn = h("button", { type: "button", class: "btn", title: "Passwort anzeigen", "aria-label": "Passwort anzeigen" }, icon("eye"));
      showBtn.addEventListener("click", () => { pw.type = pw.type === "password" ? "text" : "password"; });
      const genBtn = h("button", { type: "button", class: "btn" }, icon("wand"), "Erzeugen");
      const generate = () => { err.clear(); pw.value = genPassword(); pw.type = "text"; pw.focus(); pw.select(); dirty(); };
      genBtn.addEventListener("click", generate);
      const msg = h("p", { class: "form-error", role: "alert", hidden: true });
      const submit = h("button", { type: "submit", class: "btn btn-primary", text: "Benutzer speichern" });
      const form = h("form", { class: "card-body", novalidate: true },
        h("div", { class: "form-grid user-grid" },
          h("label", { class: "field" }, h("span", { text: "Benutzername" }), uname,
            h("span", { class: "hint", text: "Erlaubt: a–z, 0–9 und . _ @ + -" })),
          h("div", { class: "field" }, h("label", { class: "field-label", for: "smtp-pw", text: "Passwort" }),
            h("div", { class: "input-group" }, pw, showBtn, genBtn),
            h("span", { class: "hint", text: "Bei vorhandenem Benutzernamen wird das Passwort ersetzt." }))),
        msg, h("div", { class: "form-actions" }, submit));
      pw.id = "smtp-pw";
      const err = formError("benutzer", form, msg);
      const dirty = watchDirty("benutzer", form, () => !!(uname.value.trim() || pw.value));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        err.clear();
        const name = uname.value.trim().toLowerCase();
        const pass = pw.value;
        if (!/^[a-z0-9][a-z0-9._@+-]{0,63}$/.test(name)) return err.show("Benutzername ungültig (erlaubt: a–z 0–9 . _ @ + -, beginnt mit Buchstabe oder Ziffer).", uname);
        if (pass.length < 12) return err.show("Das Passwort muss mindestens 12 Zeichen haben.", pw);
        const ex = await saving(form, submit, async () => {
          await api("POST", "/api/smtp-users", { username: name, password: pass });
          toast("ok", "SMTP-Benutzer gespeichert", name);
          uname.value = pw.value = "";
          pw.type = "password";
          dirty();
          if (ctx.alive) await loadUsers({ name, pass });
        });
        if (!ex) {
          const box = usersBox.querySelector(".secret-box");   // das Passwort steht über der Liste und wird nur jetzt gezeigt
          if (box && current === "benutzer") box.scrollIntoView({ block: "center", behavior: scrollBehavior() });
          refocusSave("benutzer");
        } else if (ex.status !== 401) {
          err.show(ex.message, ex.message.startsWith("Benutzername") ? uname : ex.message.startsWith("Passwort") ? pw : null);
        }
      });
      const newPassword = (name) => {
        uname.value = name;
        generate();
        form.scrollIntoView({ block: "center", behavior: scrollBehavior() });
      };
      return { form, newPassword };
    }

    function revealBox(revealed) {
      return revealed ? h("div", { class: "card-body" },
        h("div", { class: "secret-box", role: "status" },
          icon("key"), h("span", null, "Passwort für ", h("strong", { text: revealed.name }), ":"),
          h("code", { text: revealed.pass }),
          h("button", { type: "button", class: "btn btn-sm", onclick: () => copyText(revealed.pass) }, icon("copy"), "Kopieren")),
        h("p", { class: "hint muted", text: "Das Passwort wird nur jetzt angezeigt und ist auf dem Server nur als Hash gespeichert. Jetzt notieren oder in den Client eintragen." })) : null;
    }

    function renderUsers(users, revealed) {
      const port = settings ? settings.submission_port : 587;
      const list = users.length
        ? tableEl(["Benutzername", "Angelegt", { t: "", cls: "r" }], users.map((u) => h("tr", null,
          h("td", { class: "host", text: u.username }),
          h("td", { class: "nowrap", title: fmtFull(u.created), text: fmtDate(u.created, true) }),
          h("td", { class: "r nowrap" },
            h("button", { type: "button", class: "btn btn-sm btn-ghost", onclick: () => userForm.newPassword(u.username) },
              icon("key"), "Neues Passwort"),
            h("button", { type: "button", class: "btn btn-sm btn-ghost", onclick: async () => {
              const ok = await confirmDialog({ title: "SMTP-Benutzer löschen?", danger: true, confirmLabel: "Löschen",
                text: `${u.username} kann sich danach nicht mehr auf Port ${port} anmelden. Geräte, die diesen Zugang nutzen, können keine Mails mehr einliefern.` });
              if (!ok) return;
              try { await api("DELETE", `/api/smtp-users/${encodeURIComponent(u.username)}`); toast("ok", "Benutzer gelöscht", u.username); loadUsers(); }
              catch (ex) { toastErr("Löschen fehlgeschlagen", ex); }
            } }, icon("trash"), "Löschen")))))
        : empty("key", "Noch keine SMTP-Benutzer", `Für Geräte und Programme außerhalb der erlaubten Netze: Anmeldung auf Port ${port} mit STARTTLS.`);

      setKids(usersBox,
        h("div", { class: "card-head" },
          h("p", { class: "muted", text: `Clients liefern auf Port ${port} mit STARTTLS und Benutzername/Passwort ein (z. B. Außendienst, Scanner, Cloud-Dienste).` })),
        revealBox(revealed), list);
    }

    // ---------- (e) Admin-Passwort ----------
    // Anmeldename in Text und (für Passwortmanager) im versteckten Feld; ändert sich im Tab „Server“
    const pwUser = h("input", { type: "text", name: "username", autocomplete: "username", hidden: true, readonly: true });
    const pwUserText = h("strong");
    function showPwUser() { pwUser.value = app.me.user || ""; pwUserText.textContent = app.me.user || "admin"; }

    // ---------- Zwei-Faktor-Anmeldung (eigenes Konto) ----------
    function twoFactorBox() {
      const box = h("div", { class: "card-body section-top" });
      const draw = () => {
        const on = app.me.totp, left = app.me.codes_left;
        const btn = h("button", { type: "button", class: `btn ${on ? "btn-danger" : ""}`, text: on ? "Ausschalten" : "Einrichten", onclick: on ? turnOff : setUp });
        setKids(box, h("h2", { class: "legend-title", text: "Zwei-Faktor-Anmeldung" }),
          h("p", null, on ? h("span", { class: "badge good badge-sm" }, icon("ok"), "eingeschaltet") : h("span", { class: "badge neutral badge-sm" }, icon("pause"), "ausgeschaltet"),
            on ? ` Noch ${num(left)} ${left === 1 ? "Ersatzcode" : "Ersatzcodes"}.` : ""),
          h("p", { class: "hint", text: "Bei der Anmeldung wird zusätzlich ein Code aus einer App abgefragt (z. B. Google Authenticator, Aegis, 1Password). Ein gestohlenes Passwort reicht dann nicht mehr." }), h("div", { class: "form-actions" }, btn));
      };
      const pwField = () => h("input", { type: "password", autocomplete: "current-password" });
      async function setUp() {
        const pw = pwField();
        let s = null;
        const ok = await openDialog({ title: "Zwei-Faktor-Anmeldung einrichten", submitLabel: "Weiter", body: [h("label", { class: "field" }, h("span", { text: "Aktuelles Passwort" }), pw)],
          onSubmit: async () => { s = await api("POST", "/api/2fa/setup", { password: pw.value }); } });
        if (!ok) return;
        const code = h("input", { inputmode: "numeric", autocomplete: "one-time-code", maxlength: "10" });
        let codes = null;
        const ok2 = await openDialog({ title: "Mit der App scannen", submitLabel: "Einschalten", body: [
          h("div", { class: "qr" }, h("img", { src: s.qr, alt: "QR-Code für die Authenticator-App", width: "220", height: "220" })),
          h("p", { class: "hint" }, "Ohne Kamera diesen Schlüssel eintippen: ", h("code", { class: "cmd", text: s.secret.replace(/(.{4})/g, "$1 ").trim() })),
          h("label", { class: "field" }, h("span", { text: "Code aus der App" }), code)],
        onSubmit: async () => { codes = (await api("POST", "/api/2fa/enable", { code: code.value })).codes; } });
        if (!ok2) return;
        await openDialog({ title: "Ersatzcodes aufbewahren", noCancel: true, submitLabel: "Ich habe sie gespeichert", body: [
          h("p", { text: "Damit kommst du hinein, wenn das Telefon weg ist. Jeder gilt einmal. Sie werden nur jetzt angezeigt." }),
          h("pre", { class: "codes", text: codes.join("\n") }), h("button", { type: "button", class: "btn btn-sm", onclick: () => copyText(codes.join("\n")) }, icon("copy"), "Kopieren")] });
        await loadMe();
        toast("ok", "Zwei-Faktor-Anmeldung eingeschaltet");
        if (ctx.alive) draw();
      }
      async function turnOff() {
        const pw = pwField();
        const ok = await openDialog({ title: "Zwei-Faktor-Anmeldung ausschalten?", submitLabel: "Ausschalten", submitClass: "btn-danger-solid",
          body: [h("p", { text: "Danach reicht wieder das Passwort allein." }), h("label", { class: "field" }, h("span", { text: "Aktuelles Passwort" }), pw)],
          onSubmit: () => api("POST", "/api/2fa/disable", { password: pw.value }).then(() => true) });
        if (!ok) return;
        await loadMe();
        if (ctx.alive) draw();
      }
      draw();
      return box;
    }

    // ---------- weitere Dashboard-Benutzer ----------
    const ROLES = [["viewer", "Nur ansehen"], ["admin", "Administrator"]];
    const roleName = (r) => (ROLES.find((x) => x[0] === r) || [r, r])[1];
    const usersList = h("div");
    async function loadUserList() {
      try { const d = await api("GET", "/api/users"); if (ctx.alive) drawUsers(d); }
      catch (e) { if (ctx.alive && e.status !== 401) setKids(usersList, loadError(e, loadUserList)); }
    }
    function userDialog(u) {
      const name = h("input", { autocomplete: "off", autocapitalize: "off", spellcheck: "false", maxlength: "64" });
      const role = selectEl(ROLES, u ? u.role : "viewer", () => {}, "Rolle");
      const pw = h("input", { type: "password", autocomplete: "new-password" });
      const reset = h("input", { type: "checkbox" });
      const me = u && u.username === app.me.user;
      return openDialog({ title: u ? `Benutzer ${u.username}` : "Benutzer anlegen", submitLabel: u ? "Speichern" : "Anlegen", body: [
        u ? null : h("label", { class: "field" }, h("span", { text: "Benutzername" }), name),
        me ? null : h("label", { class: "field" }, h("span", { text: "Rolle" }), role, h("span", { class: "hint", text: "„Nur ansehen“ sieht alles außer den Einstellungen und kann nichts ändern." })),
        h("label", { class: "field" }, h("span", { text: u ? "Neues Passwort" : "Passwort" }), pw, h("span", { class: "hint", text: u ? "Leer lassen, um es nicht zu ändern." : "Mindestens 10 Zeichen. Der Benutzer kann es später selbst ändern." })),
        u && u.totp ? h("label", { class: "check" }, reset, h("span", null, h("strong", { text: "Zwei-Faktor zurücksetzen" }), h("span", { class: "hint", text: "Wenn Telefon und Ersatzcodes verloren sind." }))) : null],
      onSubmit: async () => {
        if (u) await api("PUT", `/api/users/${encodeURIComponent(u.username)}`, { ...(me ? {} : { role: role.value }), ...(pw.value ? { password: pw.value } : {}), ...(reset.checked ? { reset_2fa: true } : {}) });
        else await api("POST", "/api/users", { username: name.value.trim(), password: pw.value, role: role.value });
        toast("ok", u ? "Benutzer gespeichert" : "Benutzer angelegt");
        loadUserList();
      } });
    }
    function drawUsers(d) {
      const tf = (on) => (on ? h("span", { class: "badge good badge-sm" }, icon("ok"), "an") : h("span", { class: "faint", text: "aus" }));
      setKids(usersList, h("div", { class: "card-head section-top" }, h("div", null, h("h2", { text: "Dashboard-Benutzer" }), h("span", { class: "muted", text: "Wer sich hier anmelden darf" })),
        h("button", { type: "button", class: "btn btn-sm", onclick: () => userDialog(null) }, icon("plus"), "Benutzer anlegen")),
      tableEl(["Benutzername", "Rolle", "Zwei-Faktor", { t: "", cls: "r" }], [
        h("tr", null, h("td", { class: "host", text: d.main.username }), h("td", null, "Haupt-Admin"), h("td", null, tf(d.main.totp)), h("td", { class: "r" }, h("span", { class: "faint", text: "Name unter „Server“ änderbar" }))),
        ...d.items.map((u) => h("tr", null, h("td", { class: "host", text: u.username }), h("td", null, roleName(u.role)), h("td", null, tf(u.totp)),
          h("td", { class: "r nowrap" }, h("button", { type: "button", class: "btn btn-sm btn-ghost", onclick: () => userDialog(u) }, icon("edit"), "Bearbeiten"),
            u.username === app.me.user ? null : h("button", { type: "button", class: "btn btn-sm btn-ghost", onclick: async () => {
              if (!await confirmDialog({ title: "Benutzer löschen?", danger: true, confirmLabel: "Löschen", text: `${u.username} wird sofort abgemeldet und kann sich nicht mehr anmelden.` })) return;
              try { await api("DELETE", `/api/users/${encodeURIComponent(u.username)}`); toast("ok", "Benutzer gelöscht", u.username); loadUserList(); } catch (e) { toastErr("Löschen fehlgeschlagen", e); }
            } }, icon("trash"), "Löschen"))))]));
    }

    function renderPw() {
      showPwUser();
      const cur = h("input", { type: "password", autocomplete: "current-password", name: "current" });
      const nw = h("input", { type: "password", autocomplete: "new-password", name: "new", minlength: "10" });
      const nw2 = h("input", { type: "password", autocomplete: "new-password", name: "new2", minlength: "10" });
      const msg = h("p", { class: "form-error", role: "alert", hidden: true });
      const submit = h("button", { type: "submit", class: "btn btn-primary", text: "Passwort ändern" });
      const form = h("form", { class: "card-body", novalidate: true },
        pwUser,
        h("div", { class: "form-grid form-narrow" },
          h("label", { class: "field" }, h("span", { text: "Aktuelles Passwort" }), cur),
          h("label", { class: "field" }, h("span", { text: "Neues Passwort" }), nw, h("span", { class: "hint", text: "Mindestens 10 Zeichen." })),
          h("label", { class: "field" }, h("span", { text: "Neues Passwort wiederholen" }), nw2)),
        msg, h("div", { class: "form-actions" }, submit));
      const err = formError("passwort", form, msg);
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        err.clear();
        if (!cur.value) return err.show("Bitte das aktuelle Passwort eingeben.", cur);
        if (nw.value.length < 10) return err.show("Das neue Passwort muss mindestens 10 Zeichen haben.", nw);
        if (nw.value !== nw2.value) return err.show("Die beiden neuen Passwörter stimmen nicht überein.", nw2);
        const ex = await saving(form, submit, () => api("POST", "/api/password", { current: cur.value, new: nw.value }));
        if (!ex) {
          app.me.authenticated = false;
          showLogin();
          toast("ok", "Passwort geändert", "Bitte mit dem neuen Passwort anmelden.");
        } else if (ex.status !== 401) err.show(ex.message, ex.message.startsWith("Aktuelles Passwort") ? cur : null);
      });
      setKids(secPw, h("div", { class: "card-head" },
        h("p", { class: "muted" }, "Zugang zu diesem Dashboard für ", pwUserText,
          ". Nach einer Passwortänderung werden alle Sitzungen dieses Kontos beendet, auch diese.")),
        h("h2", { class: "legend-title sub-title", text: "Passwort" }), form, twoFactorBox(), usersList);
      watchDirty("passwort", form, () => !!(cur.value || nw.value || nw2.value));
    }

    renderPw();
    if (viewer()) return;
    loadUserList();
    loadRelays();
    loadSettings().then(() => loadUsers());   // danach: die Texte nennen den Submission-Port aus den Einstellungen
  };

  // ====================================================================================
  // Ansicht: Relay-Historie
  // ====================================================================================
  const LANES = [["active", "aktiv"], ["listed", "gelistet"], ["blocked", "gesperrt"], ["down", "nicht erreichbar"]];
  const fmtSpan = (sec) => (sec < 3600 ? `${Math.max(1, Math.round(sec / 60))} Min.` : sec < 172800 ? `${NF1.format(sec / 3600)} Std.` : `${NF1.format(sec / 86400)} Tage`);

  VIEWS.historie = (main, params, ctx) => {
    const ranges = RANGES.filter((r) => r[0] !== "24h");
    let range = ranges.some((r) => r[0] === params.get("range")) ? params.get("range") : "30d";
    let openRelay = isId(params.get("relay")) ? params.get("relay") : null;
    const content = h("div", null, loading());
    main.append(pageHead("Relay-Historie", "Wann welches Relay aktiv, gesperrt, nicht erreichbar oder auf einer Blacklist war"),
      h("div", { class: "toolbar" }, segmented(ranges, range, (v) => { range = v; setParams(new URLSearchParams({ range })); load(); }, "Zeitraum")), content);

    let seq = 0;
    async function load() {
      const my = ++seq;
      try {
        const d = await api("GET", `/api/history?range=${range}`);
        if (!ctx.alive || my !== seq) return;
        render(d);
        if (openRelay) {
          const r = d.relays.find((x) => String(x.id) === openRelay);
          openRelay = null;
          if (r) {
            // laufende Listung: der Zeitraum vor ihrem Beginn, sonst die letzten 24 Stunden
            const cur = r.items.filter((it) => it.kind === "listed" && !it.end).map((it) => it.start);
            openCulprits(ctx, r, cur.length ? Math.min(...cur) : null);
          }
        }
      } catch (e) {
        if (ctx.alive && my === seq && e.status !== 401) setKids(content, errorBox(e, load));
      }
    }

    function render(d) {
      tip.hide();
      if (!d.relays.length) { setKids(content, h("div", { class: "card" }, empty("history", "Noch keine Relays", "Lege unter Einstellungen das erste Relay an."))); return; }
      const span = d.until - d.since;
      const pos = (t) => `${((Math.min(Math.max(t, d.since), d.until) - d.since) / span) * 100}%`;
      setKids(content, d.relays.map((r) => {
        const lane = ([kind, label]) => {
          const track = h("div", { class: "hist-track" });
          for (const it of r.items.filter((x) => x.kind === kind)) {
            const bar = h("i", { class: `hist-bar hist-${kind}` });
            bar.style.left = pos(it.start);
            bar.style.width = `${((Math.min(it.end || d.until, d.until) - Math.max(it.start, d.since)) / span) * 100}%`;
            const rows = [h("div", { class: "tt-title", text: it.detail ? `${label}: ${it.detail}` : label }),
              h("div", { class: "tt-row" }, h("span", { text: `${fmtWhen(it.start)} – ${it.end ? fmtWhen(it.end) : "jetzt"} (${fmtSpan((it.end || d.until) - it.start)})` }))];
            bar.addEventListener("pointermove", (e) => tip.show(rows, e.clientX, e.clientY));
            bar.addEventListener("pointerdown", (e) => tip.show(rows, e.clientX, e.clientY));
            bar.addEventListener("pointerleave", (e) => { if (e.pointerType !== "touch") tip.hide(); });
            track.appendChild(bar);
          }
          const sec = r.seconds[kind];
          return h("div", { class: "hist-lane" }, h("span", { class: "hist-lbl", text: label }), track,
            h("span", { class: "hist-sum", text: sec ? fmtSpan(sec) : "–" }));
        };
        const ticks = h("div", { class: "hist-axis", "aria-hidden": "true" }, [0, 0.25, 0.5, 0.75].map((f) => {
          const el = h("span", { text: fmtDate(d.since + span * f) });
          el.style.left = `${f * 100}%`;
          return el;
        }));
        const listings = r.items.filter((x) => x.kind === "listed").reverse();
        const late = r.first && r.first > d.since + 3600;
        return h("section", { class: "card hist-card", "aria-label": r.label },
          h("div", { class: "card-head" },
            h("div", null, h("h2", { text: r.label }), h("span", { class: "muted", text: r.listings
              ? `${r.listings} ${r.listings === 1 ? "neue Listung" : "neue Listungen"} im Zeitraum` : "keine neue Listung im Zeitraum" })),
            h("button", { type: "button", class: "btn btn-sm", onclick: () => openCulprits(ctx, r, null) }, icon("search"), "Letzte 24 Stunden analysieren")),
          h("div", { class: "card-body" }, LANES.map(lane), h("div", { class: "hist-lane" }, h("span"), ticks, h("span")),
            late ? h("p", { class: "hint", text: `Aufgezeichnet seit ${fmtWhen(r.first)}.` }) : null),
          listings.length ? h("div", { class: "table-scroll" }, tableEl(["Blacklist", "Von", "Bis", { t: "Dauer", cls: "r" }, { t: "", cls: "r" }],
            listings.map((it) => h("tr", null, h("td", { class: "wrap", text: it.detail }), h("td", { class: "nowrap", text: fmtWhen(it.start) }),
              h("td", { class: "nowrap" }, it.end ? fmtWhen(it.end) : h("span", { class: "badge crit badge-sm" }, icon("warn"), "dauert an")),
              h("td", { class: "r nowrap", text: fmtSpan((it.end || d.until) - it.start) }),
              h("td", { class: "r nowrap" }, h("button", { type: "button", class: "btn btn-sm", onclick: () => openCulprits(ctx, r, it.start) }, "Verursacher")))))) : null);
      }));
    }
    load();
  };

  const FLAGS = { spike: ["warn", "Anstieg"], new: ["info", "neu"], bounces: ["xc", "viele Fehler"] };

  /** Wer hat vor `until` (Beginn einer Listung; null = jetzt) am auffälligsten über das Relay verschickt? */
  function openCulprits(ctx, relay, until) {
    tip.hide();
    let hours = "24", seq = 0;
    const box = h("div", { class: "addr-box" }, loading());
    const sub = until ? `Vor der Listung am ${fmtWhen(until)}` : "Bis jetzt";
    const dlg = openInfo({ title: `Verursacher: ${relay.label}`, sub, body: h("div", { class: "culprits" },
      segmented([["6", "6 Stunden"], ["24", "24 Stunden"], ["72", "3 Tage"]], hours, (v) => { hours = v; load(); }, "Zeitraum davor"), box) });
    ctx.onCleanup(() => dlg.close());

    function table(title, rows, first, nameOf, block) {
      if (!rows.length) return null;
      return [h("h3", { class: "culprit-title", text: title }), h("div", { class: "table-scroll" }, tableEl(
        [first, { t: "Mails", cls: "r" }, { t: "Anteil", cls: "r" }, { t: "üblich", cls: "r" }, { t: "Fehler", cls: "r" }, "Auffällig", { t: "", cls: "r" }],
        rows.map((r) => h("tr", null, h("td", { class: "wrap" }, nameOf(r)), h("td", { class: "r", text: num(r.total) }),
          h("td", { class: "r nowrap", text: fmtPct(r.share) }), h("td", { class: "r", text: r.usual ? num(Math.round(r.usual)) : "–" }),
          h("td", { class: "r", text: num(r.bounced) }),
          h("td", { class: "nowrap" }, r.flags.length ? r.flags.map((f) => [h("span", { class: `badge badge-sm ${f === "new" ? "neutral" : "warn"}` },
            icon(FLAGS[f][0]), f === "spike" ? `${NF1.format(r.factor)}-fach` : FLAGS[f][1]), " "]) : h("span", { class: "faint", text: "–" })),
          h("td", { class: "r nowrap" }, r.name && block && !viewer() ? h("button", { type: "button", class: "btn btn-sm btn-ghost",
            onclick: () => guardBlockDialog(r.sasl_user ? "login" : block, r.sasl_user || r.name) }, icon("lock"), "Sperren") : null)))))];
    }
    async function load() {
      const my = ++seq;
      setKids(box, loading());
      try {
        const q = new URLSearchParams({ relay: relay.id, hours });
        if (until) q.set("until", until);
        const d = await api("GET", `/api/culprits?${q}`);
        if (!dlg.isConnected || my !== seq) return;
        if (!d.total) { setKids(box, empty("info", "Keine Mails", "In diesem Zeitraum ging nichts über dieses Relay.")); return; }
        setKids(box,
          table("Absenderadressen", d.addresses, "Adresse", (r) => r.name, "address"),
          table("Absenderdomains", d.domains, "Domain", (r) => r.name),
          table("Clients und Logins", d.clients, "Client", (r) => [r.name || "unbekannt", r.sasl_user ? h("span", { class: "sub", text: `Login: ${r.sasl_user}` }) : null], "ip"),
          h("p", { class: "muted addr-note", text: `${num(d.total)} Mails von ${fmtWhen(d.since)} bis ${fmtWhen(d.until)}. Sortiert nach Auffälligkeit: Menge, Anstieg gegenüber dem Üblichen und Fehlerquote. `
            + (d.has_base ? `„Üblich“ ist der Durchschnitt gleich langer Zeiträume in den ${d.base_days} Tagen davor, über alle Relays. ` : "Für einen Vergleich mit dem Üblichen gibt es noch zu wenig ältere Daten. ")
            + (d.clients_known ? "" : "Clients und Logins sind für diesen Zeitraum nicht mehr gespeichert. ")
            + "Das ist ein Hinweis, kein Beweis: Blacklists nennen den Auslöser nicht." }));
      } catch (e) {
        if (dlg.isConnected && my === seq && e.status !== 401) setKids(box, errorBox(e, load));
      }
    }
    load();
  }

  // ====================================================================================
  // Ansicht: Endzustellung (Meldungen der Agenten auf den Relays)
  // ====================================================================================
  const CATS = {
    reputation: "Ruf der IP, Blacklist", rate: "zu viele Mails", auth: "SPF, DKIM oder DMARC", spam: "als Spam eingestuft",
    unknown_user: "Empfänger unbekannt", mailbox_full: "Postfach voll", connect: "Server nicht erreichbar", other: "Sonstiges",
  };
  VIEWS.endzustellung = (main, params, ctx) => {
    const state = { range: RANGES.some((r) => r[0] === params.get("range")) ? params.get("range") : "24h",
      relay: isId(params.get("relay")) ? params.get("relay") : "", provider: params.get("provider") || "",
      category: CATS[params.get("category")] ? params.get("category") : "", q: params.get("q") || "" };
    const content = h("div", { class: "stack" }, loading());
    const search = h("input", { type: "search", value: state.q, placeholder: "Absender, Domain, Client, Antworttext", "aria-label": "Suche", autocomplete: "off", maxlength: "200" });
    const refreshBtn = h("button", { type: "button", class: "btn" }, icon("refresh"), "Aktualisieren");
    refreshBtn.addEventListener("click", busyButton(refreshBtn, () => load()));
    main.append(pageHead("Endzustellung", "Was die Empfängerserver zu den Mails sagen, gemeldet von den Agenten auf den Relays", [refreshBtn]),
      h("div", { class: "toolbar" }, segmented(RANGES, state.range, (v) => { state.range = v; load(); }, "Zeitraum")), content);
    let timer = null, seq = 0, data = null;
    search.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => { state.q = search.value.trim(); load(); }, 350); });
    ctx.onCleanup(() => clearTimeout(timer));

    async function load() {
      const my = ++seq;
      const q = new URLSearchParams(Object.entries(state).filter(([k, v]) => v && !(k === "range" && v === "24h")));
      setParams(q);
      const aq = new URLSearchParams(q);
      aq.set("range", state.range);
      try {
        const d = await api("GET", `/api/final?${aq}`);
        if (!ctx.alive || my !== seq) return;
        data = d;
        render();
      } catch (e) { if (ctx.alive && my === seq && e.status !== 401) setKids(content, errorBox(e, load)); }
    }
    const setFilter = (o) => { Object.assign(state, o); load(); };

    function render() {
      const focus = document.activeElement === search;
      const withAgent = data.relays.filter((r) => data.agents[r.id]);
      if (!withAgent.length && !data.cells.length) {
        setKids(content, h("div", { class: "card" }, empty("globe", "Noch kein Agent eingerichtet",
          "Ein kleiner Dienst auf jedem Relay meldet, ob die Empfängerserver die Mails wirklich annehmen, und wie voll die Warteschlange dort ist.",
          h("a", { class: "btn btn-primary", href: "#/einstellungen?s=relays", text: "Agent einrichten" }))));
        return;
      }
      const label = (id) => (data.relays.find((r) => r.id === id) || { label: `Relay ${id}` }).label;
      const relays = data.relays.filter((r) => data.agents[r.id] || data.cells.some((c) => c.relay_id === r.id));
      const cards = h("div", { class: "tiles" }, withAgent.map((r) => {
        const a = data.agents[r.id], q = a.queue || {};
        const ok = a.online && !q.error;
        return h("div", { class: "tile" }, h("div", { class: "tile-label", text: r.label }),
          h("div", { class: "tile-value" }, ok ? num(q.count) : "?", h("small", { text: " in der Warteschlange" })),
          h("div", { class: "tile-sub" }, ok ? [q.count && q.oldest ? `älteste Mail ${rel(q.oldest)}` : "leer", q.count && (q.domains || []).length ? `, vor allem ${q.domains[0][0]} (${num(q.domains[0][1])})` : null]
            : agentQueue(a), a.version && a.version !== data.version ? " · Agent veraltet, Installationsbefehl ohne Code erneut ausführen" : null));
      }));

      const avoid = data.avoid.map((a) => h("div", { class: "notice notice-warn notice-row avoid-note" }, icon("warn"), h("div", null,
        h("strong", { text: `${a.provider}: ${label(a.relay_id)} wird gemieden bis ${fmtWhen(a.until)}. ` }), `Letzte Antwort: ${a.detail} `,
        viewer() ? null : h("button", { type: "button", class: "link-btn", text: "Jetzt wieder versuchen", onclick: async () => {
          try { await api("DELETE", `/api/avoid?${new URLSearchParams({ relay: a.relay_id, provider: a.provider })}`); toast("ok", "Wieder freigegeben", `${label(a.relay_id)} für ${a.provider}`); load(); }
          catch (e) { toastErr("Freigeben fehlgeschlagen", e); }
        } }))));

      // Anbieter × Relay: angenommen / (angenommen + endgültig abgelehnt); Wiederholungen getrennt
      const sum = (f) => data.cells.filter(f).reduce((a, c) => { a[c.status] += c.count; return a; }, { sent: 0, deferred: 0, bounced: 0 });
      const provs = [...new Set(data.cells.map((c) => c.provider))].map((p) => [p, sum((c) => c.provider === p)])
        .sort((a, b) => (a[0] === "andere") - (b[0] === "andere") || (b[1].sent + b[1].bounced + b[1].deferred) - (a[1].sent + a[1].bounced + a[1].deferred));
      const cell = (p, r) => {
        const x = sum((c) => c.provider === p && c.relay_id === r.id), done = x.sent + x.bounced;
        if (!done && !x.deferred) return h("td", { class: "r faint", text: "–" });
        const rate = done ? x.sent / done : 0, on = state.provider === p && state.relay === String(r.id);
        const bad = x.bounced + x.deferred;
        return h("td", { class: `r matrix${on ? " on" : ""}${bad ? " clickable" : ""}`, onclick: bad ? () => setFilter(on ? { provider: "", relay: "" } : { provider: p, relay: String(r.id) }) : null },
          h(bad ? "button" : "span", bad ? { type: "button", class: "open-btn", title: "Fehler dazu anzeigen" } : null,
            h("b", { class: done && rate < 0.9 ? "crit-text" : done && rate < 0.97 ? "warn-text" : null, text: done ? `${NF1.format(Math.floor(rate * 1000) / 10)} %` : "0 %" })),
          h("span", { class: "sub", text: `${num(x.sent)} angenommen` }),
          bad ? h("span", { class: "sub", text: `${num(x.bounced)} abgelehnt, ${num(x.deferred)} verzögert` }) : null);
      };
      const matrix = h("section", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Annahme je Anbieter" }),
        h("span", { class: "muted", text: "Anteil angenommener Mails" })),
      provs.length ? h("div", { class: "table-scroll" }, tableEl(["Anbieter", ...relays.map((r) => ({ t: r.label, cls: "r" }))],
        provs.map(([p]) => h("tr", null, h("td", { class: "nowrap", text: p }), relays.map((r) => cell(p, r))))))
        : empty("clock", "Noch keine Ergebnisse", "Sobald die Relays Mails zustellen, erscheinen sie hier."));

      const cats = Object.keys(CATS).map((c) => [c, data.cells.filter((x) => x.category === c && (!state.relay || String(x.relay_id) === state.relay)
        && (!state.provider || x.provider === state.provider)).reduce((a, x) => a + x.count, 0)]).filter((x) => x[1]).sort((a, b) => b[1] - a[1]);
      const max = Math.max(1, ...cats.map((c) => c[1]));
      const reasons = cats.length ? h("section", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Gründe" }), h("span", { class: "muted", text: "Ablehnungen und Verzögerungen" })),
        h("ul", { class: "rank" }, cats.map(([c, n]) => {
          const bar = h("div", { class: "bar", "aria-hidden": "true" }, h("i", { class: "seg-rejected" }));
          bar.firstChild.style.flex = "1";
          bar.style.width = `${(n / max) * 100}%`;
          const on = state.category === c;
          return h("li", { class: `clickable${on ? " on" : ""}`, onclick: () => setFilter({ category: on ? "" : c }) },
            h("span", { class: "name" }, h("button", { type: "button", class: "open-btn", "aria-pressed": String(on) }, h("span", { text: CATS[c] }), icon("filter", "flt"))),
            h("span", { class: "total", text: num(n) }), bar);
        }))) : null;

      const fl = [state.provider, state.relay && label(Number(state.relay)), state.category && CATS[state.category]].filter(Boolean);
      const rows = data.items.map((it) => h("tr", null,
        h("td", { class: "nowrap num", title: fmtFull(it.ts), text: fmtWhen(it.ts, true) }),
        h("td", { class: "nowrap" }, badge(DSTATUS, it.status, true), h("span", { class: "sub", text: CATS[it.category] || "" })),
        h("td", { class: "wrap" }, it.known ? (it.sender || "(Bounce)") : h("span", { class: "faint", text: "nicht über den Loadbalancer" }),
          it.sasl_user ? h("span", { class: "sub", text: `Login: ${it.sasl_user}` }) : it.client ? h("span", { class: "sub", text: it.client }) : null),
        h("td", { class: "wrap" }, it.rcpt_domain || "–", h("span", { class: "sub", text: it.provider })),
        h("td", { class: "nowrap", text: label(it.relay_id) }),
        h("td", { class: "reply" }, it.detail ? expandable(it.detail, "err-text") : "–")));
      const list = h("section", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Fehler" }),
        fl.length ? h("span", { class: "chips" }, h("span", { class: "muted", text: fl.join(" · ") }),
          h("button", { type: "button", class: "btn btn-sm btn-ghost", text: "Filter aufheben", onclick: () => setFilter({ provider: "", relay: "", category: "" }) })) : null),
      h("div", { class: "card-body" }, h("div", { class: "search grow" }, icon("search"), search)),
      rows.length ? h("div", { class: "table-scroll" }, tableEl(["Zeit", "Ergebnis", "Absender", "Empfängerdomain", "Relay", "Antwort"], rows))
        : empty("ok", "Keine Fehler", fl.length || state.q ? "Für diesen Filter gibt es keine Einträge." : "In diesem Zeitraum haben die Empfänger alles angenommen."),
      h("div", { class: "table-foot", text: `Die neuesten ${num(rows.length)} Einträge, aufbewahrt ${num(data.detail_retention_days)} Tage.` }));
      setKids(content, cards, avoid, matrix, reasons, list);
      if (focus) search.focus();
    }
    load();
    ctx.every(60000, () => { if (document.activeElement !== search) load(); });
  };

  // ====================================================================================
  // Ansicht: Domain-Prüfung (SPF, DKIM, DMARC der Absenderdomains)
  // ====================================================================================
  const DOM_ST = { ok: { label: "in Ordnung", cls: "good", icon: "ok" }, warn: { label: "unvollständig", cls: "warn", icon: "warn" },
    bad: { label: "Problem", cls: "crit", icon: "xc" }, unknown: { label: "nicht prüfbar", cls: "neutral", icon: "info" }, open: { label: "noch nicht geprüft", cls: "neutral", icon: "clock" } };
  VIEWS.domains = (main, params, ctx) => {
    let filter = params.get("nur") === "problem" ? "problem" : "alle", q = "", data = null;
    const content = h("div", { class: "card" }, loading());
    const search = h("input", { type: "search", placeholder: "Domain suchen", "aria-label": "Domain suchen", autocomplete: "off" });
    search.addEventListener("input", () => { q = search.value.trim().toLowerCase(); if (data) render(); });
    main.append(pageHead("Domain-Prüfung", "Ob die Absenderdomains den Versand über die Relays erlauben. Fehlt das, landen Mails im Spam und der Ruf der Relays leidet."),
      h("div", { class: "toolbar" }, segmented([["alle", "Alle"], ["problem", "Nur Probleme"]], filter, (v) => { filter = v; setParams(new URLSearchParams(v === "alle" ? {} : { nur: v })); if (data) render(); }, "Filter"),
        h("div", { class: "search grow" }, icon("search"), search)), content);
    async function load() {
      try { const d = await api("GET", "/api/domains"); if (!ctx.alive) return; data = d; render(); }
      catch (e) { if (ctx.alive && e.status !== 401) setKids(content, errorBox(e, load)); }
    }
    const stOf = (it) => (it.result ? it.result.status : "open");
    const relayName = (id) => (data.relays.find((r) => String(r.id) === String(id)) || { label: `Relay ${id}` }).label;

    function spfCell(r) {
      if (r.error) return h("span", { class: "faint", text: "–" });
      if (r.spf_error) return h("span", { class: "crit-text", text: "fehlerhaft" });
      if (!r.spf_record) return h("span", { class: "crit-text", text: "fehlt" });
      const v = Object.values(r.spf), bad = v.filter((x) => x !== "pass").length;
      if (!v.length) return "vorhanden";
      return bad ? h("span", { class: "crit-text", text: bad === v.length ? "kein Relay erlaubt" : `${bad} von ${v.length} Relays fehlen` }) : h("span", { class: "good-text", text: "alle Relays erlaubt" });
    }
    const dkimCell = (r) => (r.error ? h("span", { class: "faint", text: "–" }) : !r.dkim.length ? h("span", { class: "warn-text", text: "keine Signatur gesehen" })
      : r.dkim.some((k) => !k.key) ? h("span", { class: "crit-text", text: "Schlüssel fehlt im DNS" }) : h("span", { class: "good-text", text: "signiert" }));
    const dmarcCell = (r) => (r.error ? h("span", { class: "faint", text: "–" }) : r.dmarc.policy ? h("span", { class: "good-text", text: { none: "nur beobachten", quarantine: "Quarantäne", reject: "ablehnen" }[r.dmarc.policy] })
      : h("span", { class: "warn-text", text: r.dmarc.error ? "fehlerhaft" : "fehlt" }));

    function open(it) {
      const box = h("div", { class: "agent-body" });
      const again = h("button", { type: "button", class: "btn" }, icon("refresh"), "Neu prüfen");
      again.addEventListener("click", busyButton(again, async () => {
        try { it.result = (await api("POST", "/api/domains/check", { domain: it.domain })).result; it.ts = nowSec(); draw(); render(); } catch (e) { toastErr("Prüfung fehlgeschlagen", e); }
      }));
      const dlg = openInfo({ title: it.domain, sub: `${num(it.count)} Mails in den letzten ${data.days} Tagen`, body: box, action: adm(again) });
      ctx.onCleanup(() => dlg.close());
      function draw() {
        const r = it.result;
        if (!r) { setKids(box, h("p", { text: "Noch nicht geprüft. Neue Domains prüft der Dienst innerhalb von etwa 15 Minuten." })); return; }
        if (r.error) { setKids(box, h("p", { text: r.error })); return; }
        const missing = Object.entries(r.spf).filter(([, v]) => v !== "pass").map(([id]) => data.relays.find((x) => String(x.id) === id)).filter(Boolean);
        const RES = { pass: "erlaubt", fail: "verboten (-all)", softfail: "nicht erlaubt (~all)", neutral: "nicht erwähnt", none: "kein Eintrag" };
        const add = missing.map((x) => `ip4:${x.ip}`).join(" ");
        setKids(box,
          h("div", null, h("h3", { class: "culprit-title", text: "SPF: Welche Server dürfen verschicken?" }),
            r.spf_error ? h("p", { class: "crit-text", text: r.spf_error }) : null,
            h("ul", { class: "plain" }, Object.entries(r.spf).map(([id, v]) => h("li", null, h("span", { class: v === "pass" ? "good-text" : "crit-text", text: RES[v] || v }), `: ${relayName(id)}`))),
            r.spf_record ? h("code", { class: "cmd", text: r.spf_record }) : null,
            missing.length ? h("p", { class: "hint" }, r.spf_record ? "Im SPF-Eintrag ergänzen (vor „all“): " : "TXT-Eintrag anlegen, zusammen mit allen anderen Servern, die für diese Domain verschicken: ",
              h("code", { class: "cmd", text: r.spf_record ? add : `v=spf1 ${add} ~all` })) : null),
          h("div", null, h("h3", { class: "culprit-title", text: "DKIM: Sind die Mails signiert?" }),
            r.dkim.length ? h("ul", { class: "plain" }, r.dkim.map((k) => h("li", null, h("span", { class: k.key ? "good-text" : "crit-text", text: k.key ? "Schlüssel gefunden" : "Schlüssel fehlt" }), `: ${k.selector}._domainkey.${k.domain}, zuletzt gesehen ${rel(k.seen)}`)))
              : h("p", { text: "In den Mails war noch keine Signatur dieser Domain zu sehen. Das ist in Ordnung, wenn erst das Relay signiert. Sonst sollte der einliefernde Server signieren." })),
          h("div", null, h("h3", { class: "culprit-title", text: "DMARC: Was gilt für gefälschte Mails?" }),
            r.dmarc.record ? h("code", { class: "cmd", text: `_dmarc.${r.dmarc.at}: ${r.dmarc.record}` }) : h("p", null, r.dmarc.error ? `${r.dmarc.error}. ` : "Kein Eintrag. Google und Yahoo verlangen ihn von Massenversendern. Zum Anfang reicht: ", h("code", { class: "cmd", text: `_dmarc.${it.domain} TXT "v=DMARC1; p=none"` }))),
          h("p", { class: "hint", text: `Stand ${fmtWhen(it.ts)}. Ausgewertet wird die technische Absenderdomain (Return-Path); die sichtbare Absenderadresse kann abweichen.` }));
      }
      draw();
    }

    function render() {
      const items = data.items.filter((it) => (filter === "alle" || stOf(it) === "bad") && (!q || it.domain.includes(q)));
      if (!data.items.length) { setKids(content, empty("key", "Noch keine Absenderdomains", `Hier erscheinen die Domains, über die in den letzten ${data.days} Tagen verschickt wurde.`)); return; }
      const rows = items.map((it) => {
        const r = it.result;
        return h("tr", { class: "clickable", onclick: () => open(it) },
          h("td", { class: "wrap" }, h("button", { type: "button", class: "open-btn", "aria-haspopup": "dialog" }, h("span", { text: it.domain }), icon("chevron"))),
          h("td", { class: "r", text: num(it.count) }), h("td", { class: "nowrap" }, badge(DOM_ST, stOf(it), true)),
          ...(r ? [spfCell(r), dkimCell(r), dmarcCell(r)] : ["–", "–", "–"]).map((x) => h("td", null, x)));
      });
      setKids(content, rows.length ? h("div", { class: "table-scroll tall" }, tableEl(["Domain", { t: "Mails", cls: "r" }, "Ergebnis", "SPF", "DKIM", "DMARC"], rows)) : empty("ok", "Nichts gefunden", q ? "Keine Domain passt zur Suche." : "Bei keiner Domain gibt es ein Problem."),
        data.relays.length ? null : h("p", { class: "table-foot", text: "Für kein Relay ist eine öffentliche IP bekannt, SPF lässt sich deshalb nicht prüfen. Trage sie unter Einstellungen, Relays ein." }),
        h("div", { class: "table-foot", text: `${num(items.length)} von ${num(data.items.length)} Domains, letzte ${data.days} Tage, täglich geprüft. NetworkBox Domains sind ausgenommen.` }));
    }
    load();
    ctx.every(60000, load);
  };

  // ====================================================================================
  // Ansicht: Spam-Bremse
  // ====================================================================================
  const GKIND = { login: "Login", ip: "Client-IP", address: "Absenderadresse" };

  /** Absender von Hand sperren. -> true, wenn gesperrt */
  function guardBlockDialog(kind, key) {
    const k = selectEl(Object.entries(GKIND), kind || "address", () => {}, "Art");
    const inp = h("input", { value: key || "", autocomplete: "off", spellcheck: "false", autocapitalize: "off", maxlength: "320" });
    const dur = selectEl([["60", "1 Stunde"], ["240", "4 Stunden"], ["1440", "1 Tag"], ["10080", "1 Woche"], ["525600", "1 Jahr"]], "1440", () => {}, "Dauer");
    return openDialog({ title: "Absender sperren", sub: "Seine Mails werden vorläufig abgewiesen (450), schon angenommene Mails werden noch zugestellt.",
      submitLabel: "Sperren", submitClass: "btn-danger-solid",
      body: [h("div", { class: "form-grid" }, h("label", { class: "field" }, h("span", { text: "Art" }), k), h("label", { class: "field" }, h("span", { text: "Dauer" }), dur),
        h("label", { class: "field span-all" }, h("span", { text: "Login, IP oder Adresse" }), inp))],
      onSubmit: async () => {
        await api("POST", "/api/guard/block", { kind: k.value, key: inp.value.trim(), minutes: Number(dur.value) });
        toast("ok", "Absender gesperrt", inp.value.trim());
      } });
  }

  VIEWS.bremse = (main, params, ctx) => {
    const content = h("div", { class: "stack" }, loading());
    const add = h("button", { type: "button", class: "btn btn-danger", onclick: async () => { if (await guardBlockDialog()) load(); } }, icon("lock"), "Absender sperren");
    main.append(pageHead("Spam-Bremse", "Wer gerade viel verschickt, und wer deshalb gewarnt oder gesperrt wurde", [adm(add)]), content);
    const act = (btn, title, fn) => { btn.addEventListener("click", busyButton(btn, async () => { try { await fn(); await load(); } catch (e) { toastErr(title, e); } })); return btn; };
    let seq = 0, draft = "";      // angefangene Eingabe übersteht das Neuzeichnen
    async function load() {
      const my = ++seq;
      try {
        const d = await api("GET", "/api/guard");
        if (ctx.alive && my === seq) render(d);
      } catch (e) { if (ctx.alive && my === seq && e.status !== 401) setKids(content, errorBox(e, load)); }
    }
    function render(d) {
      const text = { off: "Die Spam-Bremse ist ausgeschaltet.", warn: "Es wird nur gewarnt, nichts automatisch gesperrt.",
        block: `Logins und Absenderadressen werden automatisch für ${num(d.block_min)} Minuten gesperrt, bei IPs wird gewarnt.`,
        block_ip: `Logins, Absenderadressen und IPs werden automatisch für ${num(d.block_min)} Minuten gesperrt.` }[d.mode];
      const note = h("div", { class: "notice notice-row avoid-note" }, icon("shield"), h("div", null, h("strong", { text: `${text} ` }),
        `Auslöser: mehr als das ${d.factor}-Fache der stärksten Stunde der letzten 14 Tage, frühestens ab ${num(d.min)} Empfängern je Stunde. `, goLink("#/einstellungen?s=alarme", "Einstellen")));
      const ignoreBtn = (key) => act(h("button", { type: "button", class: "btn btn-sm btn-ghost" }, "Ausnahme"), "Ausnahme nicht gespeichert",
        async () => { await api("PUT", "/api/settings", { guard_ignore: [...d.ignore, key] }); toast("ok", "Ausnahme eingetragen", key); });
      const blockBtn = (kind, key) => h("button", { type: "button", class: "btn btn-sm btn-ghost", onclick: async () => { if (await guardBlockDialog(kind, key)) load(); } }, icon("lock"), "Sperren");
      const active = d.events.filter((e) => e.active);
      const act1 = active.length ? h("section", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Gerade gesperrt" })),
        h("div", { class: "table-scroll" }, tableEl(["Absender", "Bis", "Grund", { t: "", cls: "r" }], active.map((e) => h("tr", null,
          h("td", { class: "wrap" }, e.key, h("span", { class: "sub", text: GKIND[e.kind] })), h("td", { class: "nowrap", text: fmtWhen(e.until) }),
          h("td", { class: "wrap", text: e.count ? `${num(e.count)} Empfänger in einer Stunde, üblich höchstens ${num(e.usual)}` : `von Hand (${e.actor})` }),
          h("td", { class: "r nowrap" }, viewer() ? null : act(h("button", { type: "button", class: "btn btn-sm" }, icon("unlock"), "Freigeben"), "Freigeben fehlgeschlagen",
            async () => { await api("POST", `/api/guard/${e.id}/release`); toast("ok", "Absender freigegeben", e.key); }))))))) : null;
      const top = h("section", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Letzte Stunde" }), h("span", { class: "muted", text: "angenommene Empfänger je Absender" })),
        d.top.length ? h("ul", { class: "rank guard-top" }, d.top.map((x) => {
          const share = Math.min(1, x.count / x.limit), over = x.count > x.limit && !x.ignored;
          const bar = h("div", { class: "bar guard-bar", "aria-hidden": "true" }, h("i", { class: over ? "seg-rejected" : "seg-sent" }));
          bar.firstChild.style.width = `${share * 100}%`;
          return h("li", null, h("span", { class: "name" }, x.key, h("span", { class: "sub", text: `· ${GKIND[x.kind]}${x.ignored ? " · Ausnahme" : ""}` })),
            h("span", { class: "total" }, `${num(x.count)} von ${num(x.limit)}`), bar);
        })) : empty("ok", "Kein Versand", "In der letzten Stunde wurde keine Mail angenommen."));
      const saveIgnore = async (list) => { await api("PUT", "/api/settings", { guard_ignore: list }); };
      const exInp = h("input", { name: "exception", value: draft, placeholder: "example.com, *.example.com, 192.0.2.10 oder 10.0.0.0/8", "aria-label": "Neue Ausnahme", autocomplete: "off", autocapitalize: "off", spellcheck: "false", maxlength: "320" });
      exInp.addEventListener("input", () => { draft = exInp.value; });
      const exBtn = h("button", { type: "submit", class: "btn" }, icon("plus"), "Hinzufügen");
      const exErr = h("p", { class: "form-error", role: "alert", hidden: true });
      const exForm = viewer() ? null : h("form", { class: "card-body", novalidate: true }, h("div", { class: "ex-add" }, exInp, exBtn), exErr);
      if (exForm) exForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const add = exInp.value.split(/[\s,]+/).filter(Boolean);
        if (!add.length) return;
        exBtn.disabled = true;
        try { await saveIgnore([...d.ignore, ...add]); draft = ""; exInp.value = ""; toast("ok", "Ausnahme eingetragen", add.join(", ")); await load(); $("input[name=exception]", content)?.focus(); }
        catch (e) { exErr.textContent = e.message; exErr.hidden = false; exBtn.disabled = false; }
      });
      const except = h("section", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Ausnahmen" }), h("span", { class: "muted", text: "Domains und IPs, die nie auslösen" })),
        exForm, d.ignore.length ? h("div", { class: "table-scroll" }, tableEl(["Eintrag", "Art", { t: "", cls: "r" }], d.ignore.map((x) => h("tr", null,
          h("td", { class: "wrap", text: x }), h("td", { class: "nowrap", text: x.includes("@") ? "Absenderadresse" : x.startsWith("*.") ? "Subdomains" : x.includes("/") ? "Netz" : /^[\d.]+$/.test(x) || x.includes(":") ? "IP" : x.includes(".") ? "Domain" : "Login" }),
          h("td", { class: "r nowrap" }, viewer() ? null : act(h("button", { type: "button", class: "btn btn-sm btn-ghost", "aria-label": `${x} entfernen` }, icon("trash"), "Entfernen"), "Entfernen fehlgeschlagen",
            async () => { await saveIgnore(d.ignore.filter((y) => y !== x)); toast("ok", "Ausnahme entfernt", x); }))))))
          : h("p", { class: "table-foot", text: "Noch keine Ausnahmen. NetworkBox Domains zählen ohnehin nicht mit." }));
      const past = d.events.filter((e) => !e.active);
      const log = h("section", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Bisherige Fälle" }), h("span", { class: "muted", text: "90 Tage" })),
        past.length ? h("div", { class: "table-scroll" }, tableEl(["Zeit", "Absender", "Verschickt", "Folge", { t: "", cls: "r" }], past.map((e) => h("tr", null,
          h("td", { class: "nowrap", title: fmtFull(e.ts), text: fmtWhen(e.ts) }), h("td", { class: "wrap" }, e.key, h("span", { class: "sub", text: GKIND[e.kind] })),
          h("td", null, e.count ? [`${num(e.count)} in einer Stunde`, h("span", { class: "sub", text: `üblich höchstens ${num(e.usual)}` })] : h("span", { class: "faint", text: "–" })),
          h("td", { class: "nowrap" }, e.action === "warn" ? h("span", { class: "badge warn badge-sm" }, icon("warn"), "gewarnt")
            : h("span", { class: "badge neutral badge-sm" }, icon("unlock"), e.released ? "gesperrt, von Hand freigegeben" : "gesperrt, abgelaufen")),
          h("td", { class: "r nowrap" }, viewer() ? null : d.ignore.includes(e.key) ? h("span", { class: "faint", text: "Ausnahme" }) 
            : ignoreBtn(e.key), adm(blockBtn(e.kind, e.key)))))))
          : empty("shield", "Noch keine Auffälligkeiten", "Hier erscheinen Absender, die plötzlich viel mehr verschicken als sonst."));
      const typing = document.activeElement && document.activeElement.name === "exception";
      setKids(content, note, act1, top, except, log);
      if (typing) { exInp.focus(); exInp.setSelectionRange(draft.length, draft.length); }
    }
    load();
    ctx.every(30000, load);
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
      "Anmeldung fehlgeschlagen": "warn", "aktiviert": "ok", "deaktiviert": "pause", "fährt hoch": "clock", "Absender gesperrt": "lock", "Absender freigegeben": "unlock", "Spam-Bremse: Warnung": "warn", "Alarm verschickt": "mail", "Wochenbericht verschickt": "mail", "Zwei-Faktor eingeschaltet": "shield", "Zwei-Faktor ausgeschaltet": "warn", "Anbieter gemieden": "ban", "Anbieter wieder freigegeben": "ok", "Agent verbunden": "ok", "hochgefahren": "ok",
      "Benachrichtigung verschickt": "mail", "Testmail verschickt": "mail",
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
