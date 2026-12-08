"use strict";
/* Steam Switcher UI. Talks to Python through window.pywebview.api (see steam_switcher.py). */

// ------------------------------------------------------------------ themes
const ACCENTS = {
  violet: ["#8b7bff", "#3fd0ff"], blue: ["#4f8cff", "#22d3ee"], sky: ["#7dd3fc", "#a78bfa"], green: ["#34d399", "#a3e635"],
  orange: ["#ff7a45", "#ffc14d"], rose: ["#fb7185", "#c084fc"], indigo: ["#5b5bf7", "#06b6d4"], white: ["#f4f4f5", "#a1a1aa"],
};
const DARK = { panel: "rgba(255,255,255,.045)", panel2: "rgba(255,255,255,.075)", input: "rgba(255,255,255,.04)",
  border: "rgba(255,255,255,.08)", border2: "rgba(255,255,255,.15)", text: "#f3f5fa", muted: "#9aa3b8", faint: "#646c81",
  ok: "#3ee08f", warn: "#ffb547", bad: "#ff5d73", overlay: "rgba(5,6,10,.38)", shadow: "0 12px 32px rgba(0,0,0,.38)" };
const THEMES = {
  aurora:   { name: "Aurora", ...DARK, bg: "#07080d", accent: "violet", background: "animated", blobs: ["#6d5dfc", "#22d3ee", "#f472b6"], blobOpacity: .5 },
  glass:    { name: "Glass", ...DARK, bg: "#0a0c12", panel: "rgba(16,18,28,.40)", panel2: "rgba(255,255,255,.11)", input: "rgba(255,255,255,.07)",
              border: "rgba(255,255,255,.15)", border2: "rgba(255,255,255,.24)", text: "#fff", muted: "#cfd4df", faint: "#98a0b2",
              accent: "sky", background: "wallpaper", blobs: ["#38bdf8", "#a78bfa", "#f0abfc"], blobOpacity: .45, overlay: "rgba(6,8,14,.28)" },
  midnight: { name: "Midnight", ...DARK, bg: "#070c18", panel: "rgba(120,160,255,.05)", border: "rgba(140,170,255,.10)",
              accent: "blue", background: "animated", blobs: ["#1d4ed8", "#0e7490", "#4338ca"], blobOpacity: .45 },
  ember:    { name: "Ember", ...DARK, bg: "#0d0807", panel: "rgba(255,190,150,.045)", border: "rgba(255,190,150,.10)", muted: "#b9a59c",
              accent: "orange", background: "animated", blobs: ["#ea580c", "#be123c", "#d97706"], blobOpacity: .38 },
  daylight: { name: "Daylight", light: true, bg: "#eef1f8", panel: "rgba(255,255,255,.62)", panel2: "rgba(255,255,255,.95)", input: "rgba(255,255,255,.75)",
              border: "rgba(15,23,42,.08)", border2: "rgba(15,23,42,.15)", text: "#0f172a", muted: "#566074", faint: "#98a1b4",
              ok: "#059669", warn: "#c2770c", bad: "#e11d48", overlay: "rgba(255,255,255,.30)", shadow: "0 12px 32px rgba(30,41,59,.14)",
              accent: "indigo", background: "animated", blobs: ["#a5b4fc", "#67e8f9", "#f9a8d4"], blobOpacity: .75 },
  oled:     { name: "OLED", ...DARK, bg: "#000000", panel: "#0a0a0a", panel2: "#171717", input: "#050505", border: "#1c1c1c", border2: "#2c2c2c",
              muted: "#8c8c8c", faint: "#575757", accent: "white", background: "solid", blobs: ["#333", "#222", "#111"], blobOpacity: .3 },
};

// ------------------------------------------------------------------ helpers
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const api = () => window.pywebview.api;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (id) => `<svg><use href="#i-${id}"/></svg>`;
const pill = (text, color) => `<span class="pill" style="--c:${color}">${esc(text)}</span>`;
const hue = (s) => [...String(s)].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);

function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function avatar(a, size, ring) {
  const letter = esc((a.name || a.user || "?").trim().charAt(0).toUpperCase() || "?");
  const h = hue(a.user || a.name || "");
  const ini = `<div class="ini" style="background:linear-gradient(135deg,hsl(${h} 72% 60%),hsl(${(h + 50) % 360} 70% 45%))">${letter}</div>`;
  const inner = a.avatar ? `<img src="${esc(a.avatar)}" alt="" data-fallback="${letter}" data-h="${h}">` : ini;
  return `<div class="av ${size}${ring ? " ring" : ""}">${inner}</div>`;
}
document.addEventListener("error", (e) => {  // broken avatar URL -> colored initial
  const img = e.target;
  if (img.tagName === "IMG" && img.dataset.fallback) {
    const d = document.createElement("div");
    d.className = "ini";
    d.textContent = img.dataset.fallback;
    d.style.background = `linear-gradient(135deg,hsl(${img.dataset.h} 72% 60%),hsl(${(+img.dataset.h + 50) % 360} 70% 45%))`;
    img.replaceWith(d);
  }
}, true);

function ago(ts) {
  if (!ts) return "never";
  const s = Date.now() / 1000 - ts;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

async function copy(text, what = "Copied") {
  try { await navigator.clipboard.writeText(text); }
  catch {
    const t = Object.assign(document.createElement("textarea"), { value: text });
    document.body.append(t); t.select(); document.execCommand("copy"); t.remove();
  }
  toast(what, "ok");
}

// ------------------------------------------------------------------ toasts + modals
function toast(text, kind = "ok") {
  const color = { ok: "var(--ok)", warn: "var(--warn)", bad: "var(--bad)", info: "var(--accent)" }[kind];
  const ic = { ok: "check", warn: "alert", bad: "alert", info: "swap" }[kind];
  const el = document.createElement("div");
  el.className = "toast";
  el.style.setProperty("--c", color);
  el.innerHTML = `${icon(ic)}<span>${esc(text)}</span>`;
  $("#toasts").append(el);
  setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 300); }, 3200);
}

let closeModal = null;
function modal({ title, body = "", ic = "alert", color = "var(--accent)", ok = "OK", cancel = "Cancel", danger = false, html = "" }) {
  return new Promise((resolve) => {
    const root = $("#modal-root");
    root.innerHTML = `<div class="overlay"><div class="modal" style="--c:${color}">
        <div class="m-ico">${icon(ic)}</div><h2>${esc(title)}</h2><p>${esc(body)}</p>${html}
        <div class="acts">${cancel ? `<button class="btn ghost" data-r="0">${esc(cancel)}</button>` : ""}
        <button class="btn ${danger ? "ghost danger" : "primary"}" data-r="1">${esc(ok)}</button></div></div></div>`;
    const done = (v) => {
      closeModal = null;
      const o = $(".overlay", root);
      o.classList.add("out");
      setTimeout(() => (root.innerHTML = ""), 180);
      resolve(v);
    };
    closeModal = () => done(false);
    $$("[data-r]", root).forEach((b) => (b.onclick = () => done(b.dataset.r === "1")));
    $(".overlay", root).onclick = (e) => { if (e.target.classList.contains("overlay") && cancel) done(false); };
    $("[data-r='1']", root).focus();
  });
}

// ------------------------------------------------------------------ state
let S = { accounts: [], settings: {}, categories: [] };
let selected = null, filter = "All", page = "accounts", animateTiles = true, dirty = false, switching = null;

async function reload() {
  S = await api().get_state();
  if (!S.accounts.some((a) => a.sid === selected)) {
    const act = S.accounts.find((a) => a.active) || S.accounts[0];
    selected = act ? act.sid : null;
    dirty = false;
  }
  renderAccounts();
}

window.__emit = (event, payload) => {
  if (event === "accountsChanged") reload();
  if (event === "switchStatus" && switching) switching(payload);
};

// ------------------------------------------------------------------ theme application
function effective() {
  const st = S.settings || {};
  const th = THEMES[st.theme] || THEMES.aurora;
  const accent = ACCENTS[st.accent] || ACCENTS[th.accent];
  return { th, accent, background: st.background || th.background, blur: st.blur ?? 22, motion: st.motion !== false };
}

let loadedBg = null;   // id of the picture currently on #wall
async function applyTheme() {
  const { th, accent, background, blur, motion } = effective();
  const r = document.documentElement.style;
  const vars = { bg: th.bg, panel: th.panel, "panel-2": th.panel2, input: th.input, border: th.border, "border-2": th.border2,
    text: th.text, muted: th.muted, faint: th.faint, ok: th.ok, warn: th.warn, bad: th.bad, overlay: th.overlay, shadow: th.shadow,
    accent: accent[0], accent2: accent[1], "on-accent": luminance(accent[0]) > 0.6 ? "#0b0d12" : "#ffffff",
    blob1: th.blobs[0], blob2: th.blobs[1], blob3: th.blobs[2], "blob-opacity": th.blobOpacity, blur: blur + "px" };
  for (const [k, v] of Object.entries(vars)) r.setProperty("--" + k, v);
  document.body.className = `bg-${background}${motion ? "" : " no-motion"}${th.light ? " light" : ""}`;
  const wid = S.settings.wallpaper || "windows";
  if (background === "wallpaper" && loadedBg !== wid) {
    loadedBg = wid;
    const url = await api().get_background(wid);
    if (loadedBg !== wid) return;            // another picture was picked meanwhile
    if (url) $("#wall").style.backgroundImage = `url("${url}")`;
    else { loadedBg = null; toast(wid === "windows" ? "Couldn't read your Windows wallpaper" : "Couldn't open that picture", "warn"); }
  }
  api().set_titlebar(th.bg, !th.light);
}

async function setSetting(patch) {
  S.settings = await api().save_settings(patch);
  applyTheme();
  renderSettings();
}

// ------------------------------------------------------------------ navigation
function showPage(name) {
  page = name;
  $$(".nav").forEach((n) => n.classList.toggle("on", n.dataset.page === name));
  $$(".page").forEach((p) => p.classList.toggle("active", p.id === "page-" + name));
  if (name === "accounts") { animateTiles = true; renderAccounts(); }
  if (name === "add") renderAdd();
  if (name === "settings") renderSettings();
}
$$(".nav").forEach((n) => (n.onclick = () => showPage(n.dataset.page)));
$$("[data-go]").forEach((b) => (b.onclick = () => showPage(b.dataset.go)));

// ------------------------------------------------------------------ accounts page
const statusLabel = { ready: "Ready", needs: "Needs login", other: "Other PC" };
const statusColor = { ready: "var(--ok)", needs: "var(--warn)", other: "var(--bad)" };

function visible() {
  const q = $("#search").value.trim().toLowerCase();
  return S.accounts.filter((a) => (filter === "All" || a.category === filter) &&
    (!q || a.name.toLowerCase().includes(q) || a.user.toLowerCase().includes(q)));
}

function renderAccounts() {
  const n = S.accounts.length;
  const ready = S.accounts.filter((a) => a.status === "ready").length;
  const act = S.accounts.find((a) => a.active);
  $("#stats").textContent = `${n} account${n === 1 ? "" : "s"} · ${ready} ready to switch` + (act ? ` · Steam is on ${act.name}` : "");

  const counts = { All: n };
  S.categories.forEach((c) => (counts[c] = S.accounts.filter((a) => a.category === c).length));
  $("#chips").innerHTML = ["All", ...S.categories].filter((c) => c === "All" || counts[c] || filter === c)
    .map((c) => `<button class="chip${c === filter ? " on" : ""}" data-cat="${c}">${c}<b>${counts[c] || 0}</b></button>`).join("");

  const list = visible();
  const grid = $("#grid");
  if (!n) {
    grid.innerHTML = `<div class="empty glass"><div class="big-ico">${icon("users")}</div><h2>No accounts yet</h2>
      <p class="muted">Add the account Steam is logged into, or import every account Steam remembers.</p>
      <button class="btn primary" data-go-add>${icon("plus")}Add account</button></div>`;
  } else if (!list.length) {
    grid.innerHTML = `<div class="empty glass"><div class="big-ico">${icon("search")}</div><h2>No matches</h2>
      <p class="muted">Try another search or category.</p></div>`;
  } else {
    grid.innerHTML = list.map((a, i) => `
      <div class="tile glass${a.sid === selected ? " sel" : ""}" data-sid="${esc(a.sid)}"
           style="${animateTiles ? `animation-delay:${i * 35}ms` : "animation:none"}">
        <div class="tile-top"><span class="status ${a.status}"><i></i>${statusLabel[a.status]}</span>
          ${a.bans.length ? pill(a.bans.length > 1 ? `${a.bans.length} BANS` : a.bans[0].replace(" BAN", ""), "var(--bad)") : ""}</div>
        ${avatar(a, "xl", a.active)}
        <div class="name">${esc(a.name)}</div>
        <div class="handle">@${esc(a.user)}</div>
        <div class="cat">${esc(a.category)}</div>
        ${a.active
          ? `<button class="btn ghost on" data-switch>${icon("check")}Logged in</button>`
          : `<button class="btn primary" data-switch ${a.status === "other" ? "disabled" : ""}>${icon("swap")}Switch</button>`}
      </div>`).join("");
  }
  animateTiles = false;
  renderDetails();
}

$("#chips").onclick = (e) => {
  const c = e.target.closest("[data-cat]");
  if (c) { filter = c.dataset.cat; animateTiles = true; renderAccounts(); }
};
$("#search").oninput = () => { animateTiles = true; renderAccounts(); };
$("#grid").onclick = (e) => {
  if (e.target.closest("[data-go-add]")) return showPage("add");
  const tile = e.target.closest(".tile");
  if (!tile) return;
  const acc = S.accounts.find((a) => a.sid === tile.dataset.sid);
  if (e.target.closest("[data-switch]")) return doSwitch(acc);
  if (acc.sid !== selected) {
    selected = acc.sid;
    dirty = false;
    $$(".tile").forEach((t) => t.classList.toggle("sel", t.dataset.sid === selected));
    renderDetails(true);
  }
};

function renderDetails(force = false) {
  const box = $("#details");
  const a = S.accounts.find((x) => x.sid === selected);
  if (dirty && !force && box.dataset.sid === selected) return; // don't wipe what the user is typing
  box.dataset.sid = selected || "";
  if (!a) { box.innerHTML = `<div class="hint" style="text-align:center;margin-top:60px">Select an account</div>`; return; }

  const pills = [pill(statusLabel[a.status].toUpperCase(), statusColor[a.status])];
  if (a.active) pills.push(pill("ACTIVE", "var(--accent)"));
  if (a.private) pills.push(pill("PRIVATE", "var(--warn)"));
  if (a.limited) pills.push(pill("LIMITED", "var(--muted)"));

  let note = "";
  if (a.problem) note = `<div class="note" style="--c:var(--bad)">${icon("alert")}<span>${esc(a.problem)}</span></div>`;
  else if (a.missing.length) note = `<div class="note" style="--c:var(--warn)">${icon("alert")}<span>Missing: ${esc(a.missing.join(", "))}.
      Log into this account in Steam with “Remember me” ticked, then save it again on the Add page.</span></div>`;

  const cats = S.categories.map((c) => `<option ${c === a.category ? "selected" : ""}>${c}</option>`).join("");
  const bans = a.bans.length
    ? `<div class="pills" style="justify-content:flex-start">${a.bans.map((b) => pill(b, "var(--bad)")).join("")}</div>
       ${a.ban_info ? `<div class="hint" style="margin-top:8px">${esc(a.ban_info)}</div>` : ""}`
    : `<div class="note" style="--c:var(--ok);margin-top:0">${icon("shield")}<span>No bans on record</span></div>`;

  const maxP = Math.max(1, ...a.games.map((g) => g.playtime || 0));
  let games;
  if (a.games.length) {
    games = a.games.slice(0, 6).map((g) => `<div class="game"><div>${esc(g.name)}</div><span>${(g.playtime / 60).toFixed(1)} h</span>
        <div class="bar"><i style="width:${Math.max(3, (g.playtime / maxP) * 100)}%"></i></div></div>`).join("") +
      (a.game_count > 6 ? `<button class="btn link sm" data-d="games" style="margin-top:6px">View all ${a.game_count} games${icon("external")}</button>` : "") +
      (a.games_source === "local" ? `<div class="hint" style="margin-top:8px">Games played on this PC (plus recent ones from the profile). A Steam Web API key in Settings shows the whole library.</div>` : "");
  } else if (!S.settings.api_key && !a.api) {
    games = `<div class="hint">No games played with this account on this PC yet. Add a free Steam Web API key in Settings to see the whole library.</div>
      <button class="btn link sm" data-d="to-settings" style="margin-top:6px">Open Settings</button>`;
  } else {
    games = `<div class="hint">${a.games_hidden || a.private ? "Game details are private on this profile." : "No games found yet."}</div>`;
  }

  box.innerHTML = `<div class="swap">
    <div class="d-head">${avatar(a, "xxl", a.active)}<h2>${esc(a.name)}</h2><div class="muted">@${esc(a.user)}</div>
      <div class="pills">${pills.join("")}</div></div>
    ${note}
    <button class="btn primary d-action" data-d="switch" ${a.status === "other" ? "disabled" : ""}>
      ${icon(a.active ? "refresh" : "swap")}${a.active ? "Restart Steam" : "Switch to this account"}</button>

    <div class="d-sec"><h5>Bans</h5>${bans}</div>
    <div class="d-sec"><h5>Top games ${a.game_count ? `<span class="muted">${a.game_count}</span>` : ""}</h5>${games}</div>

    <div class="d-sec"><h5>Profile</h5>
      <input class="field" data-f="name" placeholder="Display name" value="${esc(a.name)}">
      <input class="field" data-f="email" placeholder="Email" value="${esc(a.email)}">
      <input class="field" data-f="desc" placeholder="Note" value="${esc(a.desc)}">
      <select class="field" data-f="category">${cats}</select>
      <button class="btn ghost sm" data-d="save" style="width:100%">${icon("save")}Save changes</button>
    </div>

    <div class="d-sec"><h5>Account <button class="btn link sm" data-d="refresh">${icon("refresh")}Refresh</button></h5>
      <div class="kv">SteamID64 <b class="copyable" data-d="copy-sid" title="Copy">${esc(a.sid)}</b></div>
      <div class="kv">Profile updated <span>${ago(a.last_update)}</span></div>
      <div class="row-btns">
        <button class="btn ghost sm" data-d="copy">${icon("copy")}Copy user</button>
        <button class="btn ghost sm" data-d="profile">${icon("external")}Profile</button>
        <button class="btn ghost sm danger" data-d="delete">${icon("trash")}</button>
      </div>
    </div></div>`;
}

$("#details").addEventListener("input", (e) => { if (e.target.dataset.f) dirty = true; });
$("#details").onclick = async (e) => {
  const b = e.target.closest("[data-d]");
  if (!b) return;
  const a = S.accounts.find((x) => x.sid === selected);
  if (!a) return;
  const act = b.dataset.d;
  if (act === "switch") doSwitch(a);
  if (act === "copy") copy(a.user, "Username copied");
  if (act === "copy-sid") copy(a.sid, "SteamID64 copied");
  if (act === "profile") api().open_url("profile", a.sid);
  if (act === "games") api().show_games(a.sid);
  if (act === "to-settings") showPage("settings");
  if (act === "refresh") {
    b.disabled = true;
    toast("Refreshing profile…", "info");
    await api().refresh_account(a.sid);
    await reload();
    toast("Profile refreshed");
  }
  if (act === "save") {
    const fields = {};
    $$("[data-f]", $("#details")).forEach((f) => (fields[f.dataset.f] = f.value));
    await api().update_account(a.sid, fields);
    dirty = false;
    await reload();
    toast("Changes saved");
  }
  if (act === "delete") {
    const yes = await modal({ title: `Remove ${a.name}?`, body: "It is removed from this app only. Steam's own files are not changed.",
      ic: "trash", color: "var(--bad)", ok: "Remove", danger: true });
    if (yes) { await api().delete_account(a.sid); selected = null; await reload(); toast(`${a.name} removed`, "warn"); }
  }
};

// ------------------------------------------------------------------ switching
async function doSwitch(a) {
  if (switching) return;
  if (a.problem) return modal({ title: "Can't switch to this account", body: a.problem, color: "var(--bad)", cancel: null });
  if (a.missing.length && !(await modal({ title: "This account is incomplete",
      body: `Missing: ${a.missing.join(", ")}.\n\nSteam will open on it but will ask you to log in.`, color: "var(--warn)", ok: "Switch anyway" }))) return;
  if (a.active && (await api().steam_running()) &&
      !(await modal({ title: "Restart Steam?", body: `${a.name} is already logged in. Restart Steam on it?`, ic: "refresh", ok: "Restart" }))) return;

  const steps = ["Closing Steam", "Reading Steam files", "Updating the login", "Starting Steam"];
  const root = $("#modal-root");
  root.innerHTML = `<div class="overlay"><div class="modal sw-modal">
      ${avatar(a, "xl", true)}<h2>Switching to ${esc(a.name)}</h2><p>@${esc(a.user)}</p>
      <div class="sw-steps">${steps.map((s, i) => `<div class="sw-step" data-i="${i}"><span class="dot">${icon("check")}</span>${s}</div>`).join("")}</div>
      <div class="sw-result"></div><div class="acts" style="justify-content:center;display:none"><button class="btn ghost">Close</button></div>
    </div></div>`;
  const mark = (upTo) => $$(".sw-step", root).forEach((el, i) => {
    el.classList.toggle("done", i < upTo);
    el.classList.toggle("active", i === upTo);
  });
  const map = { "Closing Steam...": 0, "Reading Steam files...": 1, "Starting Steam...": 3 };
  switching = (s) => { if (s in map) mark(map[s]); if (s === "Reading Steam files...") setTimeout(() => switching && mark(2), 450); };
  mark(0);
  const res = await api().switch(a.sid);
  switching = null;
  const out = $(".sw-result", root);
  if (res.ok) {
    mark(4);
    out.className = "sw-result ok";
    out.textContent = res.missing.length ? "Steam started — it will ask you to log in." : "Done! Steam is starting.";
    setTimeout(() => { const o = $(".overlay", root); if (o) { o.classList.add("out"); setTimeout(() => (root.innerHTML = ""), 180); } }, 1500);
    selected = a.sid;
    await reload();
    toast(`Switched to ${a.name}`);
  } else {
    $$(".sw-step.active", root).forEach((el) => el.classList.remove("active"));
    out.className = "sw-result bad";
    out.textContent = res.error;
    const acts = $(".acts", root);
    acts.style.display = "flex";
    acts.querySelector("button").onclick = () => (root.innerHTML = "");
    reload();
  }
}

// ------------------------------------------------------------------ add page
async function renderAdd() {
  $("#f-cat").innerHTML = S.categories.map((c) => `<option>${c}</option>`).join("");
  const box = $("#detected");
  box.innerHTML = `<div class="hint">Looking at Steam…</div>`;
  const d = await api().detect();
  if (d.error || !d.current) {
    box.innerHTML = `<div class="warn-ico">${icon("alert")}</div><div class="grow"><h3>No remembered Steam login found</h3>
      <p class="muted">${esc(d.error || "Log into Steam with “Remember me” ticked, then come back here.")}</p></div>
      <button class="btn ghost icon" id="re-detect" title="Check again">${icon("refresh")}</button>`;
  } else {
    const c = d.current;
    box.innerHTML = `${avatar(c, "md", true)}<div class="grow"><small>STEAM IS LOGGED IN AS</small><h3>${esc(c.name)}</h3>
      <p class="muted">@${esc(c.user)}${c.saved ? " · already saved — saving updates it" : ""}</p></div>
      ${pill(c.ready ? "READY" : "NEEDS REMEMBER ME", c.ready ? "var(--ok)" : "var(--warn)")}
      <button class="btn ghost icon" id="re-detect" title="Check again">${icon("refresh")}</button>`;
  }
  $("#re-detect").onclick = renderAdd;
  $("#btn-save").disabled = !d.current;
  if (!d.error) $("#import-hint").textContent = `Steam remembers ${d.remembered} account${d.remembered === 1 ? "" : "s"} on this PC · ${d.unsaved} not saved yet.`;
}

$("#btn-save").onclick = async () => {
  const meta = { name: $("#f-name").value.trim(), email: $("#f-email").value.trim(), desc: $("#f-desc").value.trim(), category: $("#f-cat").value };
  const r = await api().save_current(meta);
  if (!r.ok) return modal({ title: "Couldn't save", body: r.error, color: "var(--warn)", cancel: null });
  ["#f-name", "#f-email", "#f-desc"].forEach((s) => ($(s).value = ""));
  selected = r.sid;
  await reload();
  showPage("accounts");
  toast(`${r.name} ${r.new ? "saved" : "updated"}`);
  if (r.missing.length) modal({ title: "Saved, but incomplete", color: "var(--warn)", cancel: null,
    body: `Steam hasn't stored everything needed for a password-free switch:\n• ${r.missing.join("\n• ")}\n\nLog into this account in Steam with “Remember me” ticked, then save it again.` });
};

$("#btn-import").onclick = async () => {
  const r = await api().import_all();
  if (!r.ok) return modal({ title: "Couldn't import", body: r.error, color: "var(--warn)", cancel: null });
  await reload();
  showPage("accounts");
  toast(`${r.count} account${r.count === 1 ? "" : "s"} imported`);
  if (r.incomplete.length) modal({ title: "Some accounts need one more login", color: "var(--warn)", cancel: null,
    body: `Log into these once in Steam with “Remember me” ticked:\n• ${r.incomplete.join("\n• ")}` });
};

// ------------------------------------------------------------------ settings page
function renderSettings() {
  const st = S.settings;
  const cur = st.theme in THEMES ? st.theme : "aurora";
  $("#themes").innerHTML = Object.entries(THEMES).map(([id, t]) => {
    const ac = ACCENTS[t.accent];
    return `<button class="theme glass${id === cur ? " on" : ""}" data-theme="${id}">
      <div class="prev" style="background:${t.bg};border:1px solid ${t.border}">
        ${t.background !== "solid" ? `<span class="pb" style="background:${t.blobs[0]};left:-20px;top:-30px"></span>
        <span class="pb" style="background:${t.blobs[1]};right:-30px;bottom:-40px"></span>` : ""}
        <span class="ps" style="background:${t.panel};border:1px solid ${t.border}"></span>
        ${[0, 1].map(() => `<span class="pc" style="background:${t.panel};border:1px solid ${t.border}">
          <i style="background:linear-gradient(135deg,${ac[0]},${ac[1]})"></i><u style="background:${ac[0]}"></u></span>`).join("")}
      </div>
      <div class="tn">${t.name}${id === cur ? `<span style="color:var(--accent)">${icon("check")}</span>` : t.background === "wallpaper" ? "<small>uses a picture</small>" : ""}</div>
    </button>`;
  }).join("");
  const { th, background, blur, motion } = effective();
  const accentId = st.accent || th.accent;
  $("#accents").innerHTML = Object.entries(ACCENTS).map(([id, c]) =>
    `<button class="sw${id === accentId ? " on" : ""}" data-accent="${id}" title="${id}" style="background:linear-gradient(135deg,${c[0]},${c[1]})"></button>`).join("");
  $$("#bg-seg button").forEach((b) => b.classList.toggle("on", b.dataset.bg === background));
  $("#bg-pick").hidden = background !== "wallpaper";
  if (background === "wallpaper") renderGallery();
  $("#blur").value = blur;
  $("#blur").style.setProperty("--p", (blur / 40) * 100 + "%");
  $("#blur-val").textContent = blur + "px";
  $("#motion").checked = motion;
  $("#startup").checked = !!st.run_at_startup;
  if (document.activeElement !== $("#api-key")) $("#api-key").value = st.api_key || "";
}

$("#themes").onclick = (e) => {
  const t = e.target.closest("[data-theme]");
  if (!t) return;
  // a background the user picked on purpose (e.g. Daylight + a picture) survives a theme change
  const st = S.settings, oldDefault = (THEMES[st.theme] || THEMES.aurora).background;
  const keep = st.background && st.background !== oldDefault ? st.background : null;
  setSetting({ theme: t.dataset.theme, accent: null, background: keep });
};
$("#accents").onclick = (e) => { const s = e.target.closest("[data-accent]"); if (s) setSetting({ accent: s.dataset.accent }); };
// ---- background pictures
let bgList = null;
async function renderGallery(reload = false) {
  if (!bgList || reload) {
    if (!bgList) $("#bg-gallery").innerHTML = `<div class="hint">Loading pictures…</div>`;
    bgList = await api().list_backgrounds();
  }
  const cur = S.settings.wallpaper || "windows";
  $("#bg-gallery").innerHTML = bgList.map((b) => `<button class="bgt${b.id === cur ? " on" : ""}" data-bgid="${esc(b.id)}" title="${esc(b.name)}">
      ${b.thumb ? `<img src="${b.thumb}" alt="" loading="lazy">` : `<div class="none">No picture</div>`}
      <span class="lbl">${esc(b.name)}</span><span class="ok">${icon("check")}</span>
      ${b.custom ? `<span class="rm" data-rm title="Remove">${icon("x")}</span>` : ""}</button>`).join("") +
    `<button class="bgt add" id="bg-add">${icon("plus")}<span>Add your own</span></button>`;
}
$("#bg-gallery").onclick = async (e) => {
  if (e.target.closest("#bg-add")) {
    const id = await api().add_background();
    if (id) { await renderGallery(true); await setSetting({ wallpaper: id, background: "wallpaper" }); toast("Picture added", "ok"); }
    return;
  }
  const t = e.target.closest("[data-bgid]");
  if (!t) return;
  if (e.target.closest("[data-rm]")) {
    S.settings = await api().remove_background(t.dataset.bgid);
    loadedBg = null;
    await renderGallery(true);
    applyTheme();
    return;
  }
  setSetting({ wallpaper: t.dataset.bgid });
};
$("#bg-seg").onclick = (e) => { const b = e.target.closest("[data-bg]"); if (b) setSetting({ background: b.dataset.bg }); };
$("#blur").oninput = (e) => {
  const v = +e.target.value;
  document.documentElement.style.setProperty("--blur", v + "px");
  e.target.style.setProperty("--p", (v / 40) * 100 + "%");
  $("#blur-val").textContent = v + "px";
};
$("#blur").onchange = (e) => setSetting({ blur: +e.target.value });
$("#motion").onchange = (e) => setSetting({ motion: e.target.checked });
$("#startup").onchange = async (e) => {
  const ok = await api().set_startup(e.target.checked);
  if (!ok) { e.target.checked = !e.target.checked; toast("Couldn't change the startup setting", "bad"); }
  else toast(e.target.checked ? "Will start with Windows" : "Won't start with Windows");
};
$("#btn-backups").onclick = () => api().open_backups();
$("#btn-apikey-get").onclick = () => api().open_url("apikey");
$("#btn-github").onclick = () => api().open_url("github");
$("#btn-updates").onclick = () => api().open_url("releases");
$("#btn-apikey-save").onclick = async () => {
  const key = $("#api-key").value.trim();
  if (key && !/^[0-9A-Fa-f]{32}$/.test(key)) return toast("That doesn't look like a Steam API key (32 characters)", "warn");
  await setSetting({ api_key: key });
  toast(key ? "Key saved — refreshing all profiles" : "Key removed", key ? "ok" : "warn");
};
$("#btn-refresh-all").onclick = async () => { await api().refresh_all(); toast("Refreshing all profiles…", "info"); };
$("#btn-gen").onclick = () => {
  const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%^&*";
  const v = crypto.getRandomValues(new Uint32Array(16));
  const pw = [...v].map((n) => chars[n % chars.length]).join("");
  $("#gen").value = pw;
  copy(pw, "Password copied");
};

// ------------------------------------------------------------------ keyboard
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && closeModal) closeModal();
  if ((e.ctrlKey && e.key.toLowerCase() === "f") || (e.key === "/" && document.activeElement.tagName !== "INPUT")) {
    e.preventDefault();
    if (page !== "accounts") showPage("accounts");
    $("#search").focus();
  }
});

// ------------------------------------------------------------------ boot
async function boot() {
  S = await api().get_state();
  await applyTheme();
  await reload();
  if (S.warning) await modal({ title: "Accounts file", body: S.warning, cancel: null, color: "var(--warn)" });
  if (S.settings.first_run) {
    const yes = await modal({ title: "Welcome!", body: "Steam Switcher by _gabyro.\n\nStart it automatically with Windows?",
      ic: "swap", ok: "Yes, start with Windows", cancel: "Not now" });
    await api().first_run_done(yes);
    S.settings.first_run = false;
    S.settings.run_at_startup = yes;
  }
}
if (window.pywebview && window.pywebview.api) boot();
else window.addEventListener("pywebviewready", boot);
