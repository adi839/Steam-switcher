"""Steam Account Switcher — Pro Edition (by _gabyro).

The window is pywebview (Microsoft Edge WebView2); the interface lives in ui/ (HTML/CSS/JS).
All Steam login logic is in steam_vault.py. Run:  py -3 steam_switcher.py
"""
import base64
import copy
import ctypes
import html
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import webbrowser
import winreg
import xml.etree.ElementTree as ET

import requests
import webview
from PIL import Image

import steam_vault as sv

try:
    import pystray
    from pystray import MenuItem as item
except ImportError:
    pystray = None

APP_NAME = "SteamSwitcherPro"
APP_VERSION = "2.1.2"
FROZEN = getattr(sys, "frozen", False)
# bundled files (ui/, icon) live next to the script, or inside the exe when built with PyInstaller
RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
# your data: next to the script when run from source; %APPDATA%\SteamSwitcherPro for the exe,
# so the exe can sit anywhere and be replaced by a newer version without losing anything
BASE_DIR = (os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME) if FROZEN
            else os.path.dirname(os.path.abspath(__file__)))
DATA_FILE = os.path.join(BASE_DIR, "steam_accounts_v3.json")
BACKUP_DIR = os.path.join(BASE_DIR, "backups")
UI_FILE = os.path.join(RES_DIR, "ui", "index.html")
ICON_FILE = os.path.join(RES_DIR, "assets", "icon.png")
ICO_FILE = os.path.join(RES_DIR, "assets", "icon.ico")
BUILTIN_BG_DIR = os.path.join(RES_DIR, "backgrounds")      # gallery shipped with the app
CUSTOM_BG_DIR = os.path.join(BASE_DIR, "my_backgrounds")   # pictures the user added
BG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
STARTUP_ENABLED = b"\x02" + b"\x00" * 11      # the value Task Manager writes for "Enabled"
REFRESH_INTERVAL = 6 * 3600           # profile data (avatar, bans, games): on startup, then every 6 hours
CATEGORIES = ["Main", "Smurf", "Storage", "Other"]
DEFAULT_SETTINGS = {"first_run": True, "run_at_startup": False, "theme": "aurora", "accent": None,
                    "background": None, "wallpaper": "windows", "blur": 22, "motion": True, "api_key": ""}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SteamSwitcher"}


# ----------------------------------------------------------------------------------------- Steam profile data
def fetch_steam_data(sid: str, api_key: str = "", steam_dir: str | None = None) -> dict:
    """Avatar, bans and games for one account.

    Without a key: public profile XML (avatar, VAC, trade ban, limited) + the ban box on the
    profile page (game bans, days since last ban); games from the playtime Steam records on this
    PC plus the profile's recently played list. With a Steam Web API key: full ban details and
    the complete games list with hours."""
    r = {"avatar": None, "persona": None, "active_bans": [], "ban_info": "", "privacy_status": "Public",
         "limited": False, "games": [], "all_games": [], "game_count": 0, "games_hidden": False,
         "games_source": ""}
    recent = {}
    if not sid:
        return r
    try:
        x = ET.fromstring(requests.get(f"https://steamcommunity.com/profiles/{sid}?xml=1", headers=UA, timeout=8).content)
        r["avatar"] = x.findtext("avatarFull") or None
        r["persona"] = x.findtext("steamID") or None
        if x.findtext("privacyState") not in (None, "public"):
            r["privacy_status"] = "Private Profile"
        r["limited"] = x.findtext("isLimitedAccount") == "1"
        if x.findtext("vacBanned") == "1":
            r["active_bans"].append("VAC BAN")
        for g in x.iterfind("mostPlayedGames/mostPlayedGame"):
            m = re.search(r"/app/(\d+)", g.findtext("gameLink") or "")
            try:
                hrs = float((g.findtext("hoursOnRecord") or "0").replace(",", ""))
            except ValueError:
                hrs = 0
            if m:
                recent[m.group(1)] = (g.findtext("gameName"), int(hrs * 60))
        trade = (x.findtext("tradeBanState") or "None").strip()
        if trade not in ("None", ""):
            r["active_bans"].append("TRADE BAN" if trade.lower() == "banned" else f"TRADE {trade.upper()}")
    except Exception:
        pass

    info = []
    try:
        page = requests.get(f"https://steamcommunity.com/profiles/{sid}", headers=UA, timeout=8).text
        m = re.search(r'<div class="profile_ban_status">(.*?)</div>\s*</div>', page, re.S)
        if m:
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1)))
            vac = re.search(r"(\d+)\s+VAC ban", text, re.I)
            game = re.search(r"(\d+)\s+game ban", text, re.I)
            days = re.search(r"(\d+)\s+day\(s\) since last ban", text, re.I)
            if vac:
                info.append(f"{vac.group(1)} VAC ban{'s' if vac.group(1) != '1' else ''}")
                if "VAC BAN" not in r["active_bans"]:
                    r["active_bans"].append("VAC BAN")
            if game:
                info.append(f"{game.group(1)} game ban{'s' if game.group(1) != '1' else ''}")
                r["active_bans"].append("GAME BAN")
            if days:
                info.append(f"{days.group(1)} days since last ban")
    except Exception:
        pass

    if api_key:
        try:
            p = requests.get("https://api.steampowered.com/ISteamUser/GetPlayerBans/v1/",
                             params={"key": api_key, "steamids": sid}, timeout=8).json().get("players", [])
            if p:
                p = p[0]
                bans, info = [], []
                if p.get("VACBanned") or p.get("NumberOfVACBans", 0):
                    bans.append("VAC BAN")
                    info.append(f"{p.get('NumberOfVACBans', 1)} VAC ban{'s' if p.get('NumberOfVACBans', 1) != 1 else ''}")
                if p.get("NumberOfGameBans", 0):
                    bans.append("GAME BAN")
                    info.append(f"{p['NumberOfGameBans']} game ban{'s' if p['NumberOfGameBans'] != 1 else ''}")
                if p.get("CommunityBanned"):
                    bans.append("COMMUNITY BAN")
                if p.get("EconomyBan", "none") != "none":
                    bans.append("TRADE BAN")
                if bans and p.get("DaysSinceLastBan") is not None:
                    info.append(f"{p['DaysSinceLastBan']} days since last ban")
                r["active_bans"] = bans
        except Exception:
            pass
        try:
            g = requests.get("https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/",
                             params={"key": api_key, "steamid": sid, "include_appinfo": 1,
                                     "include_played_free_games": 1}, timeout=10).json().get("response", {})
            games = g.get("games", [])
            if games:
                games.sort(key=lambda x: x.get("playtime_forever", 0), reverse=True)
                r["all_games"] = [{"name": x.get("name"), "playtime": x.get("playtime_forever", 0),
                                   "appid": x.get("appid"), "icon": x.get("img_icon_url")} for x in games]
                r["games"] = [x.get("name") for x in games[:3]]
                r["game_count"] = g.get("game_count", len(games))
                r["games_source"] = "api"
            elif not g:
                r["games_hidden"] = True
        except Exception:
            pass
    if not r["all_games"]:
        try:
            games = keyless_games(sid, steam_dir, recent)
        except Exception:
            games = []
        if games:
            r["all_games"], r["games"], r["game_count"] = games, [g["name"] for g in games[:3]], len(games)
            r["games_source"] = "local"
            r["games_hidden"] = False
    r["ban_info"] = " · ".join(info)
    return r


STEAMID64_BASE = 76561197960265728
NAMES_FILE = os.path.join(BASE_DIR, "app_names.json")
_names_lock = threading.Lock()
_names: dict | None = None
KNOWN_NAMES = {"480": "Spacewar"}


def _app_names() -> dict:
    global _names
    if _names is None:
        try:
            with open(NAMES_FILE, encoding="utf-8") as f:
                _names = json.load(f)
        except (OSError, ValueError):
            _names = {}
    return _names


def _installed_names(steam_dir: str) -> dict:
    """appid -> name for every installed game (appmanifest files in all Steam libraries)."""
    libs = [os.path.join(steam_dir, "steamapps")]
    lf = sv.read_text(os.path.join(steam_dir, "steamapps", "libraryfolders.vdf"))
    if lf:
        try:
            node = sv.VdfDoc(lf).find(["libraryfolders"])
            for c in (node.children if node is not None and node.is_block else []):
                p = c.child("path") if c.is_block else None
                if p is not None and p.value:
                    libs.append(os.path.join(p.value.replace("\\\\", "\\"), "steamapps"))
        except sv.VaultError:
            pass
    out = {}
    for lib in dict.fromkeys(os.path.normcase(l) for l in libs):
        try:
            files = [f for f in os.listdir(lib) if f.startswith("appmanifest_") and f.endswith(".acf")]
        except OSError:
            continue
        for fn in files:
            m = re.search(r'"name"\s*"([^"]*)"', sv.read_text(os.path.join(lib, fn)) or "")
            if m:
                out[fn[12:-4]] = m.group(1)
    return out


def resolve_names(appids, steam_dir: str | None) -> dict:
    """Names for app ids: installed manifests, then a local cache, then the public store API (cached)."""
    with _names_lock:
        cache = _app_names()
        missing = [a for a in appids if a not in cache]
        if missing and steam_dir:
            inst = _installed_names(steam_dir)
            for a in missing:
                if a in inst:
                    cache[a] = inst[a]
        changed = False
        for a in [a for a in appids if a not in cache]:
            name = KNOWN_NAMES.get(a)
            if not name:
                try:
                    j = requests.get("https://store.steampowered.com/api/appdetails",
                                     params={"appids": a, "filters": "basic"}, headers=UA, timeout=8).json()
                    if j.get(a, {}).get("success"):
                        name = j[a]["data"].get("name")
                    time.sleep(0.25)
                except Exception:
                    continue          # network trouble: try again next refresh
            cache[a] = name or f"App {a}"
            changed = True
        if changed:
            try:
                sv.atomic_write_text(NAMES_FILE, json.dumps(cache, ensure_ascii=False, indent=0))
            except OSError:
                pass
        return {a: cache.get(a, f"App {a}") for a in appids}


def local_playtime(steam_dir: str | None, sid: str) -> dict:
    """appid -> minutes played, as recorded by the Steam client on this PC for this account
    (userdata/<accountid>/config/localconfig.vdf). Read-only."""
    if not steam_dir or not sid:
        return {}
    try:
        path = os.path.join(steam_dir, "userdata", str(int(sid) - STEAMID64_BASE), "config", "localconfig.vdf")
    except ValueError:
        return {}
    text = sv.read_text(path)
    if not text:
        return {}
    try:
        apps = sv.VdfDoc(text).find(["UserLocalConfigStore", "Software", "Valve", "Steam", "apps"])
    except sv.VaultError:
        return {}
    out = {}
    for c in (apps.children if apps is not None and apps.is_block else []):
        pt = c.child("Playtime") if c.is_block else None
        if pt is not None and (pt.value or "").isdigit() and int(pt.value) > 0 and c.key.isdigit():
            out[c.key] = int(pt.value)
    return out


def keyless_games(sid: str, steam_dir: str | None, recent: dict) -> list:
    """Games with hours, no API key: playtime Steam keeps on this PC, merged with the
    'most played' list of the public profile (games played recently on any PC)."""
    minutes = local_playtime(steam_dir, sid)
    for appid, (name, mins) in recent.items():
        minutes[appid] = max(minutes.get(appid, 0), mins)
    names = resolve_names(list(minutes), steam_dir)
    for appid, (name, _) in recent.items():
        if name and names.get(appid, "").startswith("App "):
            names[appid] = name
    games = [{"name": names[a], "playtime": m, "appid": int(a), "icon": ""} for a, m in minutes.items()]
    games.sort(key=lambda g: g["playtime"], reverse=True)
    return games


def game_icon(g: dict) -> str:
    if g.get("icon"):
        return f"https://media.steampowered.com/steamcommunity/public/images/apps/{g['appid']}/{g['icon']}.jpg"
    return f"https://cdn.cloudflare.steamstatic.com/steam/apps/{g['appid']}/capsule_sm_120.jpg"


# "All games" page, opened in the browser. Data is injected as JSON and rendered with textContent.
GAMES_PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ · games</title>
<style>
:root{--bg:#07080d;--card:#10131d;--line:rgba(255,255,255,.07);--text:#eef1f7;--mute:#8d96ab;
  --a1:#8b5cf6;--a2:#3b82f6;--a3:#06b6d4;--red:#f87171;--green:#34d399}
*{box-sizing:border-box}
html{color-scheme:dark}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.45 "Segoe UI Variable Text","Segoe UI",system-ui,sans-serif;
  min-height:100vh}
a{color:inherit;text-decoration:none}
.hero{position:relative;overflow:hidden;padding:56px 0 34px;border-bottom:1px solid var(--line)}
.hero-bg{position:absolute;inset:-60px;background-size:cover;background-position:center;filter:blur(60px) saturate(1.5);
  opacity:.45;transform:scale(1.1)}
.hero::after{content:"";position:absolute;inset:0;background:linear-gradient(180deg,rgba(7,8,13,.25),var(--bg))}
.wrap{position:relative;z-index:1;max-width:1180px;margin:0 auto;padding:0 32px}
.who{display:flex;align-items:center;gap:22px}
.ava{width:92px;height:92px;border-radius:24px;object-fit:cover;flex:none;background:linear-gradient(135deg,var(--a1),var(--a3));
  box-shadow:0 12px 40px rgba(0,0,0,.45),0 0 0 1px rgba(255,255,255,.12)}
h1{margin:0;font:600 34px/1.15 "Segoe UI Variable Display","Segoe UI",sans-serif;letter-spacing:-.4px}
.sub{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}
.chip{display:inline-flex;align-items:center;gap:6px;padding:4px 11px;border-radius:999px;font-size:12.5px;
  background:rgba(255,255,255,.07);border:1px solid var(--line);color:#cfd5e3}
.chip.bad{background:rgba(248,113,113,.14);border-color:rgba(248,113,113,.35);color:#fecaca}
.chip.ok{background:rgba(52,211,153,.12);border-color:rgba(52,211,153,.3);color:#bbf7d0}
.chip b{width:7px;height:7px;border-radius:50%;background:currentColor}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:30px}
.stat{padding:16px 18px;border-radius:16px;background:rgba(255,255,255,.045);border:1px solid var(--line);
  backdrop-filter:blur(10px);min-width:0}
.stat .k{color:var(--mute);font-size:12px;text-transform:uppercase;letter-spacing:.8px}
.stat .v{font:600 24px/1.2 "Segoe UI Variable Display","Segoe UI",sans-serif;margin-top:4px;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.stat .v.sm{font-size:17px;padding-top:5px}
.bar-top{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:26px 0 18px}
.search{flex:1;min-width:220px;position:relative}
.search input{width:100%;padding:12px 16px 12px 42px;border-radius:14px;border:1px solid var(--line);background:var(--card);
  color:var(--text);font:inherit;outline:none;transition:border-color .15s,box-shadow .15s}
.search input:focus{border-color:rgba(139,92,246,.6);box-shadow:0 0 0 4px rgba(139,92,246,.15)}
.search svg{position:absolute;left:14px;top:50%;transform:translateY(-50%);width:18px;height:18px;stroke:var(--mute);fill:none;stroke-width:2}
.seg{display:flex;padding:4px;border-radius:14px;background:var(--card);border:1px solid var(--line)}
.seg button{border:0;background:none;color:var(--mute);font:inherit;font-size:13.5px;padding:8px 14px;border-radius:10px;cursor:pointer}
.seg button.on{background:linear-gradient(135deg,var(--a1),var(--a2));color:#fff;box-shadow:0 4px 14px rgba(99,102,241,.35)}
.toggle{display:flex;align-items:center;gap:8px;color:var(--mute);font-size:13.5px;cursor:pointer;user-select:none}
.toggle input{accent-color:var(--a1);width:16px;height:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:16px;padding-bottom:30px}
.card{position:relative;border-radius:16px;overflow:hidden;background:var(--card);border:1px solid var(--line);
  transition:transform .18s ease,box-shadow .18s ease,border-color .18s;animation:in .35s ease both}
.card:hover{transform:translateY(-4px);border-color:rgba(139,92,246,.45);box-shadow:0 16px 40px rgba(0,0,0,.45)}
@keyframes in{from{opacity:0;transform:translateY(8px)}}
.art{position:relative;aspect-ratio:460/215;background:linear-gradient(135deg,#1c2033,#121522);display:grid;place-items:center}
.art img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.art img.icon{position:static;width:64px;height:64px;border-radius:14px;box-shadow:0 8px 24px rgba(0,0,0,.5)}
.art .ph{font:600 34px "Segoe UI Variable Display","Segoe UI",sans-serif;color:rgba(255,255,255,.55)}
.rank{position:absolute;top:10px;left:10px;padding:3px 9px;border-radius:9px;font-size:12px;font-weight:600;
  background:rgba(7,8,13,.72);backdrop-filter:blur(6px);border:1px solid rgba(255,255,255,.12)}
.rank.top{background:linear-gradient(135deg,var(--a1),var(--a3));border-color:transparent}
.body{padding:13px 15px 15px}
.name{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.meta{display:flex;justify-content:space-between;align-items:baseline;margin-top:8px;font-size:13px;color:var(--mute)}
.meta .h{color:var(--text);font-weight:600}
.track{height:5px;border-radius:5px;background:rgba(255,255,255,.07);margin-top:8px;overflow:hidden}
.fill{height:100%;border-radius:5px;background:linear-gradient(90deg,var(--a1),var(--a2),var(--a3))}
.empty{text-align:center;color:var(--mute);padding:70px 0}
.note{color:var(--mute);font-size:13px;border-top:1px solid var(--line);padding:18px 0 40px;display:flex;
  justify-content:space-between;gap:20px;flex-wrap:wrap}
@media (max-width:760px){.stats{grid-template-columns:repeat(2,1fr)}h1{font-size:26px}.ava{width:70px;height:70px}}
@media (prefers-reduced-motion:reduce){.card{animation:none;transition:none}}
</style></head>
<body>
<header class="hero"><div class="hero-bg" id="hero-bg"></div><div class="wrap">
  <div class="who"><img class="ava" id="ava" alt=""><div><h1 id="name"></h1><div class="sub" id="sub"></div></div></div>
  <div class="stats" id="stats"></div>
</div></header>
<main class="wrap">
  <div class="bar-top">
    <label class="search"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
      <input id="q" type="search" placeholder="Search games…" autocomplete="off"></label>
    <div class="seg" id="sort"><button data-s="time" class="on">Most played</button><button data-s="name">A–Z</button>
      <button data-s="least">Least played</button></div>
    <label class="toggle"><input type="checkbox" id="played"> Played only</label>
  </div>
  <div class="grid" id="grid"></div>
  <div class="empty" id="empty" hidden></div>
  <div class="note"><span id="src"></span><span>Steam Switcher __VERSION__</span></div>
</main>
<script>
const D = __DATA__;
const $ = id => document.getElementById(id);
const el = (tag, cls, txt) => { const n = document.createElement(tag); if (cls) n.className = cls; if (txt != null) n.textContent = txt; return n; };
const fmt = m => m <= 0 ? "Not played" : m < 60 ? m + " min" : (m / 60 >= 100 ? Math.round(m / 60).toLocaleString("en") : (m / 60).toFixed(1)) + " h";
const games = D.games.slice();
const total = games.reduce((s, g) => s + g.min, 0), max = Math.max(1, ...games.map(g => g.min));
const ranked = games.slice().sort((a, b) => b.min - a.min);
const rankOf = new Map(ranked.filter(g => g.min > 0).map((g, i) => [g.appid, i + 1]));

document.title = D.name + " · games";
$("name").textContent = D.name;
if (D.avatar) { $("ava").src = D.avatar; $("hero-bg").style.backgroundImage = `url("${D.avatar.replace(/"/g, "")}")`; }
const sub = $("sub");
if (D.bans.length) { const c = el("span", "chip bad"); c.append(el("b"), D.banInfo || D.bans.join(" · ")); c.title = D.bans.join(" · "); sub.append(c); }
else if (D.checked) { const c = el("span", "chip ok"); c.append(el("b"), "No bans on record"); sub.append(c); }
if (/^\d{17}$/.test(D.sid)) { const a = el("a", "chip", "Steam profile ↗"); a.href = "https://steamcommunity.com/profiles/" + D.sid; a.target = "_blank"; sub.append(a); }

const played = games.filter(g => g.min > 0).length;
[["Games", games.length.toLocaleString("en")], ["Hours played", Math.round(total / 60).toLocaleString("en")],
 ["Played", played + (games.length ? " / " + games.length : "")], ["Most played", ranked[0] && ranked[0].min > 0 ? ranked[0].name : "—", true]]
  .forEach(([k, v, sm]) => { const s = el("div", "stat"); s.append(el("div", "k", k), el("div", "v" + (sm ? " sm" : ""), v)); if (sm) s.title = v; $("stats").append(s); });

$("src").textContent = D.source === "api" ? "Full library and hours from the Steam Web API."
  : D.source === "local" ? "Hours from the playtime Steam saved on this PC — games played only on other PCs may be missing. Add a Steam Web API key in Settings for the full library."
  : "";

function art(g) {
  const box = el("div", "art"), steps = [
    () => { const i = new Image(); i.src = `https://cdn.cloudflare.steamstatic.com/steam/apps/${g.appid}/header.jpg`; return i; },
    () => { const i = new Image(); i.className = "icon"; i.src = g.icon; return i; },
    () => el("div", "ph", (g.name.match(/[A-Za-z0-9]/) || ["?"])[0].toUpperCase())];
  let k = 0;
  const next = () => { box.querySelector("img,.ph")?.remove(); const n = steps[k++](); if (n.tagName === "IMG") n.onerror = next; box.prepend(n); };
  next();
  const r = rankOf.get(g.appid);
  if (r && r <= 10) box.append(el("div", "rank" + (r <= 3 ? " top" : ""), "#" + r));
  return box;
}
function card(g, i) {
  const a = el("a", "card"); a.href = "https://store.steampowered.com/app/" + g.appid; a.target = "_blank";
  a.style.animationDelay = Math.min(i, 24) * 18 + "ms";
  const body = el("div", "body"), meta = el("div", "meta"), track = el("div", "track"), fill = el("div", "fill");
  const name = el("div", "name", g.name); name.title = g.name;
  meta.append(el("span", "", total ? (g.min / total * 100 >= 1 ? Math.round(g.min / total * 100) + "% of your time" : "") : ""), el("span", "h", fmt(g.min)));
  fill.style.width = (g.min / max * 100).toFixed(1) + "%"; track.append(fill);
  body.append(name, meta, track); a.append(art(g), body);
  return a;
}
let sort = "time";
function render() {
  const q = $("q").value.trim().toLowerCase(), only = $("played").checked;
  let list = games.filter(g => (!q || g.name.toLowerCase().includes(q)) && (!only || g.min > 0));
  list.sort(sort === "name" ? (a, b) => a.name.localeCompare(b.name) : sort === "least" ? (a, b) => a.min - b.min : (a, b) => b.min - a.min);
  $("grid").replaceChildren(...list.map(card));
  $("empty").hidden = list.length > 0;
  $("empty").textContent = games.length ? "No games match your search." : "No games to show for this account yet.";
}
$("q").addEventListener("input", render);
$("played").addEventListener("change", render);
$("sort").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return;
  sort = b.dataset.s; $("sort").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); render(); });
render();
</script></body></html>"""


def windows_wallpaper_path() -> str | None:
    candidates = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
            candidates.append(winreg.QueryValueEx(k, "WallPaper")[0])
    except OSError:
        pass
    candidates.append(os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Themes", "TranscodedWallpaper"))
    return next((p for p in candidates if p and os.path.isfile(p)), None)


def image_data_url(path: str | None, size=(2560, 1600), quality=86) -> str | None:
    """A picture as a JPEG data URL, scaled down to fit `size`."""
    if not path:
        return None
    try:
        img = Image.open(path).convert("RGB")
        img.thumbnail(size)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


def windows_wallpaper_data_url() -> str | None:
    """The current Windows wallpaper as a JPEG data URL."""
    return image_data_url(windows_wallpaper_path(), (1920, 1200), 84)


def _natural(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def background_files() -> list:
    """Gallery pictures, then the user's own: [{id, name, path, custom}]."""
    out = []
    for kind, folder in (("builtin", BUILTIN_BG_DIR), ("custom", CUSTOM_BG_DIR)):
        try:
            names = sorted((f for f in os.listdir(folder) if f.lower().endswith(BG_EXT)), key=_natural)
        except OSError:
            continue
        for f in names:
            out.append({"id": f"{kind}:{f}", "name": os.path.splitext(f)[0], "path": os.path.join(folder, f),
                        "custom": kind == "custom"})
    return out


def background_path(bg_id: str) -> str | None:
    if bg_id == "windows":
        return windows_wallpaper_path()
    kind, _, name = (bg_id or "").partition(":")
    folder = {"builtin": BUILTIN_BG_DIR, "custom": CUSTOM_BG_DIR}.get(kind)
    if not folder or not name or os.path.basename(name) != name:
        return None
    path = os.path.join(folder, name)
    return path if os.path.isfile(path) else None


# ----------------------------------------------------------------------------------------- API used by the UI
class Api:
    """Every public method is callable from JavaScript as window.pywebview.api.<name>(...)."""

    def __init__(self):
        self._lock = threading.RLock()
        self._window = None
        self._tray = None
        self._quitting = False
        self._bg_cache, self._thumbs = {}, {}
        self._read_only = False
        self._load_warning = None
        self._paths = sv.SteamPaths.detect()
        self._switcher = sv.Switcher(self._paths, BACKUP_DIR)
        data = self._load()
        self._accounts, self._settings = data["accounts"], data["settings"]
        if data["stripped"]:
            self._save()  # old versions stored passwords: remove them from disk

    # ---------------- data file
    def _load(self):
        default = {"accounts": [], "settings": dict(DEFAULT_SETTINGS), "stripped": False}
        if not os.path.exists(DATA_FILE):
            return default
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            # Never start empty on top of the old file: that is how accounts used to get lost.
            aside = DATA_FILE + time.strftime(".corrupt-%Y%m%d-%H%M%S")
            try:
                os.replace(DATA_FILE, aside)
                self._load_warning = f"Your accounts file could not be read ({e}). It was kept as {aside}."
            except OSError:
                self._read_only = True
                self._load_warning = (f"Your accounts file could not be read ({e}) and could not be moved aside. "
                                      "Nothing will be saved this session so it is not overwritten.")
            return default
        if isinstance(data, list):
            data = {"accounts": data}
        settings = dict(DEFAULT_SETTINGS)
        settings.update(data.get("settings") or {})
        accounts = [a for a in data.get("accounts", []) if isinstance(a, dict)]
        stripped = False
        for a in accounts:
            for k in ("pass", "guard"):
                if k in a:
                    del a[k]
                    stripped = True
        return {"accounts": accounts, "settings": settings, "stripped": stripped}

    def _save(self):
        if self._read_only:
            return False
        with self._lock:
            text = json.dumps({"accounts": self._accounts, "settings": self._settings}, indent=4, ensure_ascii=False)
        sv.atomic_write_text(DATA_FILE, text)
        return True

    def _find(self, sid=None, user=None):
        for a in self._accounts:
            if (sid and a.get("sid") == sid) or (user and a.get("user", "").lower() == user.lower()):
                return a
        return None

    def _emit(self, event, payload=None):
        if self._window is not None:
            try:
                self._window.evaluate_js(f"window.__emit && window.__emit({json.dumps(event)}, {json.dumps(payload)})")
            except Exception:
                pass

    def _view(self, acc, active_user):
        """What the UI needs about an account. Login pieces (tokens) never go to the page."""
        problem = sv.binding_problem(acc)
        missing = sv.missing_pieces(acc)
        return {
            "sid": acc.get("sid"), "user": acc.get("user", ""), "name": acc.get("name") or acc.get("user", ""),
            "category": acc.get("category") if acc.get("category") in CATEGORIES else "Other",
            "email": acc.get("email", ""), "desc": acc.get("desc", ""), "api": acc.get("api", ""),
            "avatar": acc.get("avatar"), "bans": acc.get("active_bans", []), "ban_info": acc.get("ban_info", ""),
            "private": acc.get("privacy_status", "Public") != "Public", "limited": bool(acc.get("is_limited")),
            "games": (acc.get("all_games") or [])[:8], "top_games": acc.get("top_games", []),
            "game_count": acc.get("game_count", 0), "games_hidden": bool(acc.get("games_hidden")),
            "games_source": acc.get("games_source", ""),
            "status": "other" if problem else "needs" if missing else "ready",
            "problem": problem, "missing": missing,
            "active": bool(active_user) and acc.get("user", "").lower() == active_user,
            "last_update": acc.get("last_update", 0),
        }

    # ---------------- state
    def get_state(self):
        active = (sv.current_account_name() or "").lower()
        with self._lock:
            accounts = [self._view(a, active) for a in self._accounts]
        return {"accounts": accounts, "settings": self._settings, "categories": CATEGORIES,
                "warning": self._load_warning, "has_tray": pystray is not None}

    def detect(self):
        """Which account Steam is logged into now, and how many it remembers (read-only)."""
        try:
            name = sv.current_account_name()
            caps = sv.list_remembered(self._paths)
        except sv.VaultError as e:
            return {"error": str(e)}
        cap = next((c for c in caps if name and c.account_name.lower() == name.lower()), None)
        current = None
        if cap is not None:
            existing = self._find(cap.steamid, cap.account_name)
            current = {"name": cap.persona or cap.account_name, "user": cap.account_name, "sid": cap.steamid,
                       "ready": not cap.missing, "saved": existing is not None,
                       "avatar": (existing or {}).get("avatar")}
        unsaved = sum(1 for c in caps if self._find(c.steamid, c.account_name) is None)
        return {"current": current, "remembered": len(caps), "unsaved": unsaved}

    # ---------------- adding accounts
    def _upsert(self, cap, meta=None):
        with self._lock:
            acc = self._find(cap.steamid, cap.account_name)
            is_new = acc is None
            if is_new:
                acc = {"name": cap.persona or cap.account_name, "category": CATEGORIES[0], "desc": "", "email": "",
                       "api": "", "last_update": 0}
                self._accounts.append(acc)
            for k, v in (meta or {}).items():
                if v and k in ("name", "email", "desc", "category"):
                    acc[k] = v
            sv.apply_capture(acc, cap)
        return acc, is_new

    def save_current(self, meta):
        try:
            name = sv.current_account_name()
            cap = next((c for c in sv.list_remembered(self._paths) if name and c.account_name.lower() == name.lower()), None)
        except sv.VaultError as e:
            return {"ok": False, "error": str(e)}
        if cap is None:
            return {"ok": False, "error": "Steam has no remembered account right now. Log into Steam with "
                                          "\"Remember me\" ticked, then try again."}
        acc, is_new = self._upsert(cap, meta or {})
        self._save()
        self._refresh_async([acc.get("sid")])
        return {"ok": True, "sid": acc.get("sid"), "name": acc.get("name"), "new": is_new,
                "missing": sv.missing_pieces(acc)}

    def import_all(self):
        try:
            caps = sv.list_remembered(self._paths)
        except sv.VaultError as e:
            return {"ok": False, "error": str(e)}
        added = [self._upsert(c)[0] for c in caps]
        self._save()
        self._refresh_async([a.get("sid") for a in added])
        return {"ok": True, "count": len(caps), "incomplete": [a.get("name") for a in added if sv.missing_pieces(a)]}

    # ---------------- switching
    def switch(self, sid):
        with self._lock:
            acc = self._find(sid)
            if acc is None:
                return {"ok": False, "error": "Account not found."}
            accounts_copy = copy.deepcopy(self._accounts)
            target = accounts_copy[self._accounts.index(acc)]
        try:
            report = self._switcher.switch(target, accounts_copy, status=lambda s: self._emit("switchStatus", s))
        except sv.VaultError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:
            return {"ok": False, "error": f"Unexpected error: {e}"}
        with self._lock:  # keep tokens Steam renewed, picked up during the switch
            for c in accounts_copy:
                a = self._find(c.get("sid"), c.get("user"))
                if a is not None:
                    for k in ("pieces", "bound_to", "captured_at"):
                        if k in c:
                            a[k] = c[k]
        self._save()
        return {"ok": True, "missing": report.missing}

    def steam_running(self):
        return bool(self._switcher.processes.running())

    # ---------------- editing
    def update_account(self, sid, fields):
        with self._lock:
            acc = self._find(sid)
            if acc is None:
                return False
            for k in ("name", "email", "desc", "api", "category"):
                if k in fields:
                    acc[k] = str(fields[k]).strip()
            if not acc.get("name"):
                acc["name"] = acc.get("user", "")
            if acc.get("category") not in CATEGORIES:
                acc["category"] = "Other"
        self._save()
        return True

    def delete_account(self, sid):
        with self._lock:
            self._accounts = [a for a in self._accounts if a.get("sid") != sid]
        self._save()
        return True

    # ---------------- profile data
    def _refresh_async(self, sids):
        threading.Thread(target=self._refresh, args=(list(sids),), daemon=True).start()

    def _refresh(self, sids):
        for sid in sids:
            with self._lock:
                acc = self._find(sid)
                key = (acc or {}).get("api") or self._settings.get("api_key", "")
            if acc is None:
                continue
            d = fetch_steam_data(sid, key, getattr(self._paths, "steam_dir", None))
            with self._lock:
                acc = self._find(sid)
                if acc is None:
                    continue
                if d["avatar"]:
                    acc["avatar"] = d["avatar"]
                acc["active_bans"] = d["active_bans"]
                acc["ban_info"] = d["ban_info"]
                acc["vac_status"] = "Banned" if d["active_bans"] else "Clean"
                acc["privacy_status"] = d["privacy_status"]
                acc["is_limited"] = d["limited"]
                acc["games_hidden"] = d["games_hidden"]
                if d["all_games"] or key:
                    acc["all_games"], acc["top_games"], acc["game_count"] = d["all_games"], d["games"], d["game_count"]
                    acc["games_source"] = d["games_source"]
                acc["last_update"] = time.time()
            self._save()
            self._emit("accountsChanged")

    def refresh_account(self, sid):
        self._refresh([sid])
        return True

    def refresh_all(self):
        self._refresh_async([a.get("sid") for a in self._accounts])
        return True

    # ---------------- settings
    def save_settings(self, patch):
        api_changed = "api_key" in patch and patch["api_key"] != self._settings.get("api_key")
        with self._lock:
            for k, v in (patch or {}).items():
                if k in DEFAULT_SETTINGS and k not in ("first_run",):
                    self._settings[k] = v
        self._save()
        if api_changed:
            self.refresh_all()
        return self._settings

    def first_run_done(self, startup):
        self._settings["first_run"] = False
        if startup:
            self.set_startup(True)
        self._save()
        return True

    @staticmethod
    def _startup_command() -> str:
        if FROZEN:
            return f'"{sys.executable}"'
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        return f'"{pyw if os.path.exists(pyw) else "pythonw.exe"}" "{os.path.abspath(__file__)}"'

    def set_startup(self, enabled):
        """Start with Windows. Needs two registry values: the command under ...\\Run, and the
        'enabled' flag Windows keeps for it under ...\\StartupApproved\\Run (the switch in Task
        Manager > Startup apps). Recent Windows builds skip a Run entry that has no such flag."""
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, self._startup_command())
                else:
                    try:
                        winreg.DeleteValue(key, APP_NAME)
                    except FileNotFoundError:
                        pass
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, APPROVED_KEY, 0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_BINARY, STARTUP_ENABLED)
                else:
                    try:
                        winreg.DeleteValue(key, APP_NAME)
                    except FileNotFoundError:
                        pass
            self._settings["run_at_startup"] = bool(enabled)
            self._save()
            return True
        except Exception:
            return False

    def _repair_startup(self):
        """If 'Run at system startup' is on, make sure Windows will really run us: fix a missing or
        outdated command (e.g. the exe was moved) and a missing 'enabled' flag. A flag the user turned
        off in Task Manager is left alone."""
        if not self._settings.get("run_at_startup"):
            return
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                cmd = winreg.QueryValueEx(key, APP_NAME)[0]
        except OSError:
            cmd = None
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY) as key:
                flag = winreg.QueryValueEx(key, APP_NAME)[0]
        except OSError:
            flag = None
        if flag and flag[:1] != b"\x02":
            return   # disabled on purpose in Task Manager
        if cmd != self._startup_command() or not flag:
            self.set_startup(True)

    def set_titlebar(self, color, dark):
        """Match the Windows title bar to the theme."""
        try:
            hwnd = int(self._window.native.Handle.ToInt64())
            dwm = ctypes.windll.dwmapi

            def attr(a, v):
                val = ctypes.c_uint(v)
                dwm.DwmSetWindowAttribute(hwnd, a, ctypes.byref(val), ctypes.sizeof(val))
            attr(20, 1 if dark else 0)
            r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
            attr(35, r | (g << 8) | (b << 16))
        except Exception:
            pass
        return True

    # ---------------- backgrounds
    def list_backgrounds(self):
        items = [{"id": "windows", "name": "Windows wallpaper", "custom": False}]
        items += [{k: v for k, v in b.items() if k != "path"} for b in background_files()]
        for it in items:
            if it["id"] not in self._thumbs:
                self._thumbs[it["id"]] = image_data_url(background_path(it["id"]), (320, 180), 74) or ""
            it["thumb"] = self._thumbs[it["id"]]
        return items

    def get_background(self, bg_id=None):
        bg_id = bg_id or self._settings.get("wallpaper") or "windows"
        if bg_id not in self._bg_cache:
            url = windows_wallpaper_data_url() if bg_id == "windows" else image_data_url(background_path(bg_id))
            if not url:
                return ""   # not cached: a wallpaper set later is picked up next time
            self._bg_cache[bg_id] = url
        return self._bg_cache[bg_id]

    def get_wallpaper(self):
        return self.get_background()

    def add_background(self):
        """Pick pictures with the Windows file dialog; a resized copy is kept in my_backgrounds."""
        try:
            paths = self._window.create_file_dialog(
                webview.FileDialog.OPEN, allow_multiple=True,
                file_types=("Pictures (*.jpg;*.jpeg;*.png;*.webp;*.bmp)", "All files (*.*)"))
        except Exception:
            paths = None
        if not paths:
            return None
        os.makedirs(CUSTOM_BG_DIR, exist_ok=True)
        added = None
        for src in paths:
            try:
                img = Image.open(src).convert("RGB")
                img.thumbnail((2560, 2560))
                base = re.sub(r"[^\w\- ]+", "", os.path.splitext(os.path.basename(src))[0]).strip()[:60] or "picture"
                name, i = base + ".jpg", 2
                while os.path.exists(os.path.join(CUSTOM_BG_DIR, name)):
                    name, i = f"{base} {i}.jpg", i + 1
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=90)
                sv.atomic_write_bytes(os.path.join(CUSTOM_BG_DIR, name), buf.getvalue())
                added = f"custom:{name}"
            except Exception:
                continue
        return added

    def remove_background(self, bg_id):
        if not str(bg_id).startswith("custom:"):
            return self._settings
        path = background_path(bg_id)
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
        self._bg_cache.pop(bg_id, None)
        self._thumbs.pop(bg_id, None)
        if self._settings.get("wallpaper") == bg_id:
            self._settings["wallpaper"] = "windows"
            self._save()
        return self._settings

    # ---------------- small actions
    def open_backups(self):
        os.makedirs(BACKUP_DIR, exist_ok=True)
        os.startfile(BACKUP_DIR)

    def open_url(self, which, sid=None):
        urls = {"apikey": "https://steamcommunity.com/dev/apikey",
                "github": "https://github.com/adi839/Steam-switcher",
                "releases": "https://github.com/adi839/Steam-switcher/releases/latest",
                "profile": f"https://steamcommunity.com/profiles/{sid}" if sid and str(sid).isdigit() else None}
        if urls.get(which):
            webbrowser.open(urls[which])

    def show_games(self, sid):
        acc = self._find(sid)
        if not acc:
            return
        data = {
            "name": acc.get("name") or "Steam",
            "avatar": acc.get("avatar") or "",
            "sid": str(acc.get("sid") or ""),
            "source": acc.get("games_source", ""),
            "bans": acc.get("active_bans") or [],
            "banInfo": acc.get("ban_info") or "",
            "checked": bool(acc.get("last_update")),
            "games": [{"appid": g.get("appid"), "name": g.get("name") or f"App {g.get('appid')}",
                       "min": int(g.get("playtime") or 0), "icon": game_icon(g)}
                      for g in acc.get("all_games", [])],
        }
        blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
        page = (GAMES_PAGE.replace("__TITLE__", html.escape(data["name"]))
                .replace("__VERSION__", APP_VERSION).replace("__DATA__", blob))
        path = os.path.join(tempfile.gettempdir(), f"steam_games_{sid}.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(page)
        webbrowser.open(f"file:///{path}")

    # ---------------- window / tray
    def _on_shown(self):
        threading.Thread(target=self._startup_tasks, daemon=True).start()
        if pystray is not None and self._tray is None:
            self._start_tray()

    def _startup_tasks(self):
        self._cleanup_temp()
        self._repair_startup()
        try:  # pick up tokens Steam renewed since last time (read-only on Steam's files)
            caps = sv.list_remembered(self._paths)
            changed = False
            with self._lock:
                for cap in caps:
                    acc = self._find(cap.steamid, cap.account_name)
                    if acc is not None:
                        changed |= sv.apply_capture(acc, cap)
            if changed:
                self._save()
                self._emit("accountsChanged")
        except Exception:
            pass
        # bans can appear at any time: check every account on startup, then every few hours
        while True:
            self._refresh([a.get("sid") for a in list(self._accounts)])
            time.sleep(REFRESH_INTERVAL)

    def _cleanup_temp(self):
        tmp = tempfile.gettempdir()
        for fn in os.listdir(tmp):
            if fn.startswith("steam_games_") and fn.endswith(".html"):
                p = os.path.join(tmp, fn)
                try:
                    if time.time() - os.path.getmtime(p) > 86400:
                        os.remove(p)
                except OSError:
                    pass

    def _start_tray(self):
        try:
            img = Image.open(ICON_FILE)
        except OSError:
            img = Image.new("RGB", (64, 64), (124, 108, 255))
        menu = pystray.Menu(item("Show", lambda i, it: self._window.show(), default=True),
                            item("Exit", lambda i, it: self._exit()))
        self._tray = pystray.Icon("SteamSwitcher", img, "Steam Switcher", menu)
        threading.Thread(target=self._tray.run, daemon=True).start()

    def _on_closing(self):
        if self._tray is not None and not self._quitting:
            self._window.hide()  # keep running in the tray
            return False
        return True

    def _exit(self):
        self._quitting = True
        if self._tray is not None:
            self._tray.stop()
        self._window.destroy()


def _prepare_data_dir():
    """Exe only: create the %APPDATA% data folder and bring over the accounts file of an older
    copy that kept it next to the program (the source version does)."""
    if not FROZEN:
        return
    os.makedirs(BASE_DIR, exist_ok=True)
    old = os.path.join(os.path.dirname(sys.executable), os.path.basename(DATA_FILE))
    if not os.path.exists(DATA_FILE) and os.path.exists(old):
        try:
            with open(old, "rb") as f:
                sv.atomic_write_bytes(DATA_FILE, f.read())
        except OSError:
            pass


def _already_running() -> bool:
    """One copy at a time: two switchers editing Steam's files together would be bad.
    A second launch just brings the first window to the front."""
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.CreateMutexW.restype = ctypes.c_void_p
    _already_running.handle = k32.CreateMutexW(None, False, "Local\\" + APP_NAME)
    if k32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = u32.FindWindowW(None, "Steam Switcher")
    if hwnd:
        u32.ShowWindow(hwnd, 9)
        u32.SetForegroundWindow(hwnd)
    return True


def main():
    if _already_running():
        return
    _prepare_data_dir()
    # own taskbar identity, so Windows shows our icon instead of grouping us under python.exe
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("gabyro." + APP_NAME)
    except (AttributeError, OSError):
        pass
    api = Api()
    window = webview.create_window("Steam Switcher", url=UI_FILE, js_api=api, width=1320, height=860,
                                   min_size=(1080, 680), background_color="#07080d", text_select=False)
    api._window = window
    window.events.shown += api._on_shown
    window.events.closing += api._on_closing
    webview.start(icon=ICO_FILE if os.path.isfile(ICO_FILE) else None)


if __name__ == "__main__":
    main()
