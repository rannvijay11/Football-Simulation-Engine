from __future__ import annotations

import gzip
import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .career import ManagerCareer

DEFAULT_SAVE = Path(__file__).resolve().parent / "saves" / "career.json"

STATE: dict[str, Any] = {"career": None, "save": DEFAULT_SAVE, "clubs": None}
LOCK = threading.RLock()
CLUBS_LOCK = threading.RLock()


def _club_catalog() -> list[dict[str, Any]]:
    """Cached club catalog so the new-career search works without a career."""
    clubs = STATE.get("clubs")
    if clubs is not None:
        return clubs
    with CLUBS_LOCK:
        clubs = STATE.get("clubs")
        if clubs is not None:
            return clubs
        from .data import club_catalog

        clubs = club_catalog()
        STATE["clubs"] = clubs
        return clubs


def _query(handler: BaseHTTPRequestHandler) -> dict[str, str]:
    parsed = urlparse(handler.path)
    return {key: values[0] for key, values in parse_qs(parsed.query).items()}


def _accepts_gzip(handler: BaseHTTPRequestHandler) -> bool:
    return "gzip" in (handler.headers.get("Accept-Encoding") or "").lower()


def _write_body(
    handler: BaseHTTPRequestHandler,
    status: int,
    body: bytes,
    content_type: str,
    *,
    cache_control: str | None = None,
) -> None:
    """Write a response, gzipping larger bodies for compatible clients."""
    encoding = None
    if len(body) >= 1024 and _accepts_gzip(handler):
        body = gzip.compress(body, 5)
        encoding = "gzip"
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    if encoding:
        handler.send_header("Content-Encoding", encoding)
        handler.send_header("Vary", "Accept-Encoding")
    handler.send_header("Content-Length", str(len(body)))
    if cache_control:
        handler.send_header("Cache-Control", cache_control)
    handler.end_headers()
    handler.wfile.write(body)


def _json(handler: BaseHTTPRequestHandler, status: int, payload: Any) -> None:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _write_body(
        handler,
        status,
        body,
        "application/json; charset=utf-8",
        cache_control="no-store",
    )


def _read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    if not length:
        return {}
    try:
        return json.loads(handler.rfile.read(length).decode("utf-8"))
    except Exception:
        return {}


def _career() -> ManagerCareer:
    career = STATE.get("career")
    if career is None:
        raise ValueError("no career loaded; create one first")
    return career


def _autosave(career: ManagerCareer) -> None:
    path = Path(STATE["save"])
    path.parent.mkdir(parents=True, exist_ok=True)
    career.save(path)


def _serve_asset(handler: BaseHTTPRequestHandler, url_path: str) -> bool:
    suffix = url_path[len("/assets/"):]
    root = Path(__file__).resolve().parent / "assets"
    candidate = (root / suffix).resolve()
    if not candidate.is_relative_to(root.resolve()) or not candidate.is_file():
        return False
    content_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
        ".gif": "image/gif",
    }
    stat = candidate.stat()
    etag = f'"{stat.st_size:x}-{int(stat.st_mtime):x}"'
    cache_control = "public, max-age=31536000, immutable"
    if handler.headers.get("If-None-Match") == etag:
        handler.send_response(304)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cache_control)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return True
    body = candidate.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", content_types.get(candidate.suffix.lower(), "application/octet-stream"))
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", cache_control)
    handler.send_header("ETag", etag)
    handler.end_headers()
    handler.wfile.write(body)
    return True


INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Game 27 — Deep Career</title>
<style>
:root{
  --bg:#0b1220;--panel:#111c31;--panel2:#16243d;--line:#233758;--text:#e8eefc;
  --muted:#8fa3c4;--accent:#38e07b;--accent2:#4aa8ff;--warn:#ffb347;--bad:#ff5c72;
  --gold:#ffd166;
}
*{box-sizing:border-box}
body{margin:0;font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:
  radial-gradient(1200px 600px at 80% -10%,#17305a 0%,transparent 60%),
  radial-gradient(900px 500px at -10% 10%,#123d31 0%,transparent 55%),var(--bg);
  color:var(--text);min-height:100vh}
a{color:var(--accent2);text-decoration:none}
.top{display:flex;align-items:center;gap:14px;padding:14px 22px;border-bottom:1px solid var(--line);
  background:rgba(9,16,29,.85);backdrop-filter:blur(10px);position:sticky;top:0;z-index:20}
.brand{font-weight:800;letter-spacing:.12em;font-size:13px;color:var(--accent)}
.brand span{color:var(--muted);font-weight:600}
.crumbs{display:flex;gap:8px;align-items:center;color:var(--muted);font-size:13px;flex:1;min-width:0}
.crumbs b{color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.season{background:var(--panel2);border:1px solid var(--line);padding:5px 10px;border-radius:999px;font-size:12px;color:var(--gold)}
.layout{display:grid;grid-template-columns:230px 1fr;min-height:calc(100vh - 60px)}
.side{border-right:1px solid var(--line);padding:16px 12px;display:flex;flex-direction:column;gap:6px;background:rgba(13,22,39,.55)}
.nav{display:flex;align-items:center;gap:10px;padding:11px 12px;border-radius:10px;cursor:pointer;color:var(--muted);font-weight:600;font-size:14px;border:1px solid transparent}
.nav:hover{background:var(--panel);color:var(--text)}
.nav.active{background:linear-gradient(90deg,rgba(56,224,123,.18),rgba(56,224,123,.03));border-color:rgba(56,224,123,.35);color:var(--text)}
.side .spacer{flex:1}
.side .foot{font-size:11px;color:var(--muted);line-height:1.5;padding:10px}
main{padding:22px;max-width:1400px;width:100%}
.grid{display:grid;gap:16px}
.g2{grid-template-columns:1.5fr 1fr}
.g3{grid-template-columns:repeat(3,1fr)}
@media(max-width:1000px){.layout{grid-template-columns:1fr}.side{flex-direction:row;overflow:auto;border-right:0;border-bottom:1px solid var(--line);padding:8px}.side .spacer,.side .foot{display:none}.g2,.g3{grid-template-columns:1fr}}
.card{background:linear-gradient(180deg,var(--panel),rgba(17,28,49,.7));border:1px solid var(--line);border-radius:14px;padding:16px;box-shadow:0 10px 30px rgba(0,0,0,.18)}
.card h2{margin:0 0 12px;font-size:14px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}
.hero{display:flex;gap:18px;align-items:center}
.crest{width:74px;height:74px;object-fit:contain;background:#fff;border-radius:12px;padding:6px;flex:none}
.crest.sm{width:26px;height:26px;border-radius:6px;padding:2px;background:#fff}
.crest.lg{width:56px;height:56px;border-radius:10px;padding:5px;background:#fff}
.hero h1{margin:0;font-size:26px;line-height:1.1}
.hero .sub{color:var(--muted);margin-top:5px;font-size:13px}
.pill{display:inline-flex;align-items:center;gap:6px;padding:4px 9px;border-radius:999px;font-size:11px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;border:1px solid var(--line);color:var(--muted);background:var(--panel2)}
.pill.good{color:var(--accent);border-color:rgba(56,224,123,.4);background:rgba(56,224,123,.09)}
.pill.bad{color:var(--bad);border-color:rgba(255,92,114,.4);background:rgba(255,92,114,.09)}
.pill.warn{color:var(--warn);border-color:rgba(255,179,71,.4);background:rgba(255,179,71,.09)}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:16px}
@media(max-width:700px){.stats{grid-template-columns:repeat(2,1fr)}}
.stat{background:rgba(8,14,26,.55);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.stat .k{font-size:10px;text-transform:uppercase;letter-spacing:.1em;color:var(--muted)}
.stat .v{font-size:20px;font-weight:800;margin-top:3px}
.stat .v small{font-size:11px;color:var(--muted);font-weight:600}
.btn{appearance:none;border:1px solid var(--line);background:var(--panel2);color:var(--text);padding:9px 14px;border-radius:10px;font-weight:700;font-size:13px;cursor:pointer;transition:.15s}
.btn:hover{border-color:var(--accent2)}
.btn.primary{background:linear-gradient(180deg,#39e884,#23b967);color:#04120a;border-color:transparent}
.btn.primary:hover{filter:brightness(1.08)}
.btn.ghost{background:transparent}
.btn.small{padding:6px 10px;font-size:12px;border-radius:8px}
.btn.danger:hover{border-color:var(--bad);color:var(--bad)}
.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--muted);padding:7px 8px;border-bottom:1px solid var(--line)}
td{padding:8px;border-bottom:1px solid rgba(35,55,88,.5);vertical-align:middle}
tr:hover td{background:rgba(74,168,255,.045)}
.num{text-align:right;font-variant-numeric:tabular-nums}
.center{text-align:center}
.muted{color:var(--muted)}
.small{font-size:12px}
.tiny{font-size:11px}
.teamcell{display:flex;align-items:center;gap:9px;min-width:0}
.teamcell b{font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pos{width:26px;height:22px;border-radius:6px;display:inline-flex;align-items:center;justify-content:center;font-size:11px;font-weight:800;background:var(--panel2);color:var(--muted)}
.pos.up{background:rgba(56,224,123,.18);color:var(--accent)}
.pos.down{background:rgba(255,92,114,.18);color:var(--bad)}
.pos.eur{background:rgba(74,168,255,.16);color:var(--accent2)}
.msg{border:1px solid var(--line);background:rgba(8,14,26,.45);border-radius:10px;padding:11px 12px;margin-bottom:9px}
.msg .from{font-size:10px;text-transform:uppercase;letter-spacing:.1em;color:var(--accent2);font-weight:800}
.msg .subj{font-weight:700;margin:3px 0 4px}
.msg .body{font-size:12.5px;color:var(--muted);white-space:pre-wrap;line-height:1.5}
.fixture{display:grid;grid-template-columns:60px 1fr auto 1fr;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid rgba(35,55,88,.5);font-size:13px}
.fixture .md{font-size:10px;color:var(--muted);letter-spacing:.08em}
.fixture .h{text-align:right}
.fixture .v{font-size:10px;color:var(--muted);padding:2px 7px;border:1px solid var(--line);border-radius:6px}
input,select{background:#0a1322;border:1px solid var(--line);color:var(--text);border-radius:9px;padding:9px 11px;font-size:13px;outline:none}
input:focus,select:focus{border-color:var(--accent2)}
label{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:700;display:block;margin-bottom:5px}
.formgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;align-items:end}
.toast{position:fixed;right:18px;bottom:18px;padding:12px 16px;border-radius:10px;background:#173f2b;border:1px solid rgba(56,224,123,.5);color:#d8ffe8;font-size:13px;font-weight:650;opacity:0;transform:translateY(8px);transition:.25s;z-index:50;max-width:420px}
.toast.show{opacity:1;transform:none}
.toast.err{background:#3f1720;border-color:rgba(255,92,114,.5);color:#ffdbe1}
.hidden{display:none!important}
.bar{height:6px;border-radius:99px;background:#0a1322;overflow:hidden}
.bar i{display:block;height:100%;background:linear-gradient(90deg,var(--accent),#9ef0bf)}
.overlay{position:fixed;inset:0;background:rgba(4,9,18,.82);backdrop-filter:blur(6px);display:flex;align-items:center;justify-content:center;z-index:40;padding:20px}
.modal{width:min(760px,100%);max-height:88vh;overflow:auto}
.kv{display:grid;grid-template-columns:1fr 1fr;gap:8px 18px;font-size:13px}
.kv .k{color:var(--muted)}
.empty{padding:26px;text-align:center;color:var(--muted);font-size:13px}
.tabs{display:flex;gap:6px;margin-bottom:12px;flex-wrap:wrap}
.tab{padding:6px 11px;border-radius:8px;border:1px solid var(--line);background:transparent;color:var(--muted);font-size:12px;font-weight:700;cursor:pointer}
.tab.active{background:var(--panel2);color:var(--text);border-color:var(--accent2)}
.status{font-size:12px;color:var(--muted);padding:6px 10px;border-radius:999px;border:1px solid var(--line);background:rgba(8,14,26,.45);max-width:38vw;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.status.busy{color:var(--accent2);border-color:rgba(74,168,255,.35)}
.status.err{color:var(--bad);border-color:rgba(255,92,114,.35)}
.loading{display:flex;align-items:center;gap:12px;padding:22px;color:var(--muted);font-size:13px}
.spin{width:18px;height:18px;border-radius:50%;border:2px solid #2a3b5f;border-top-color:var(--accent2);animation:spin .8s linear infinite;flex:none}
@keyframes spin{to{transform:rotate(360deg)}}
.event{display:grid;grid-template-columns:44px 22px 1fr;gap:8px;align-items:start;padding:5px 6px;border-bottom:1px solid rgba(35,55,88,.45);font-size:12.5px}
.event .min{color:var(--muted);font-variant-numeric:tabular-nums;font-weight:700}
.event .ico{width:20px;height:20px;border-radius:6px;display:inline-flex;align-items:center;justify-content:center;background:var(--panel2);font-size:11px}
.event.goal .ico{background:rgba(56,224,123,.22);color:var(--accent)}
.event.card .ico{background:rgba(255,179,71,.2);color:var(--warn)}
.event.sub .ico{background:rgba(74,168,255,.2);color:var(--accent2)}
.event .detail{color:var(--muted);font-size:11px;margin-top:1px}
.scoreline{font-size:30px;font-weight:800;letter-spacing:.06em}
.pillrow{display:flex;gap:6px;flex-wrap:wrap}
.pillrow .pill{cursor:pointer}
.pillrow .pill.on{color:var(--accent);border-color:rgba(56,224,123,.5);background:rgba(56,224,123,.12)}
.pitch-wrap{background:#135239;border:1px solid rgba(255,255,255,.25);border-radius:12px;padding:8px;margin:12px 0}
.pitch{width:100%;height:auto;display:block;max-height:42vh}
.pitch-line{fill:none;stroke:rgba(230,255,240,.72);stroke-width:2}
.pitch-arrow{fill:#ffe082;stroke:#493900;stroke-width:1}
.pitch-dot{fill:#fff;stroke:#15583a;stroke-width:2}
.pitch-ball{fill:#ffdc4a;stroke:#111;stroke-width:3}
</style>
</head>
<body>
<div class="top">
  <div class="brand">GAME<span>27</span></div>
  <div class="crumbs" id="crumbs"><b>Deep career mode</b><span class="muted">· loading…</span></div>
  <span class="season" id="season">—</span>
  <span id="status" class="status">Starting… (v5)</span>
  <button class="btn small primary" id="nextDayBtn">Next day</button>
</div>
<div class="layout">
  <aside class="side">
    <div class="nav active" data-tab="dashboard">▦ Dashboard</div>
    <div class="nav" data-tab="day">▶ Day</div>
    <div class="nav" data-tab="squad">👥 Squad</div>
    <div class="nav" data-tab="clubs">🏟 Clubs</div>
    <div class="nav" data-tab="transfers">⇄ Transfers</div>
    <div class="nav" data-tab="tactics">⚽ Tactics</div>
    <div class="nav" data-tab="academy">🎓 Academy</div>
    <div class="nav" data-tab="scouting">🔭 Scouting</div>
    <div class="nav" data-tab="fixtures">📅 Fixtures</div>
    <div class="nav" data-tab="league">🏆 League</div>
    <div class="nav" data-tab="inbox">✉ Inbox</div>
    <div class="spacer"></div>
    <div class="foot">Real 2026-27 squads, real club and league crests, promotion &amp; relegation across every league, transfers, tactics and a living inbox.<br/><br/>Seed: <b id="seedLabel">—</b></div>
  </aside>
  <main id="app">
    <div class="card loading"><div class="spin"></div><div><b>Starting Game 27…</b><div class="muted tiny" style="margin-top:4px">If this message does not change, the page script did not run. Make sure you started the server with <code>python3 -m Game web --port 8127</code> and hard-refresh the page.</div></div></div>
  </main>
</div>
<div class="toast" id="toast"></div>

<script>
(function(){
  var el=document.getElementById('status');
  if(el){el.textContent='Loading script…'; el.className='status busy';}
  window.__g27boot = function(msg,err){
    var el=document.getElementById('status');
    if(el){el.textContent=msg; el.className='status ' + (err?'err':'busy');}
    if(err){
      var app=document.getElementById('app');
      if(app && !app.dataset.err){app.dataset.err='1'; app.innerHTML='<div class="card"><h2>Page script error</h2><div class="empty" style="text-align:left"><p><b>'+msg+'</b></p><p class="muted">The UI script crashed before it could load data. Restart the Game server and hard-refresh this page.</p></div></div>';}
    }
  };
  window.addEventListener('error', function(e){ window.__g27boot('JS error: ' + (e && e.message ? e.message : String(e)) + ((e&&e.lineno)?' (line '+e.lineno+')':''), true); });
  window.addEventListener('unhandledrejection', function(e){ var msg = e && e.reason ? (e.reason.message || String(e.reason)) : String(e); window.__g27boot('Error: '+msg, true); });
})();
</script>
<script>
const $ = (sel) => document.querySelector(sel);
const el = (tag, attrs={}, html="") => {
  const n = document.createElement(tag);
  // Accept el("div","card") as shorthand for el("div",{class:"card"}).
  // Older code used the string form; browsers that reject setAttribute("0", ...)
  // crashed the whole UI with "Invalid qualified name: '0'".
  if (typeof attrs === "string") n.className = attrs;
  else for (const [k,v] of Object.entries(attrs || {})) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  if (html !== "") n.innerHTML = html;
  return n;
};
const fmt = (n) => n == null ? "—" : Number(n).toLocaleString("en-GB");
const money = (n) => {
  if (n == null) return "—";
  if (n >= 1e9) return "£" + (n/1e9).toFixed(2) + "B";
  if (n >= 1e6) return "£" + (n/1e6).toFixed(2) + "M";
  if (n >= 1e3) return "£" + Math.round(n/1e3) + "k";
  return "£" + n;
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let STATE = null;
let TAB = "dashboard";
let BUSY = null;
let RENDER_SEQ = 0;  // cancels stale async renders when the user changes tabs

function toast(msg, err=false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast show" + (err ? " err" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.className = "toast", 3400);
}

function setStatus(msg, kind="") {
  const s = $("#status");
  if (!s) return;
  s.textContent = msg || "";
  s.className = "status" + (kind ? " " + kind : "");
}

function setLoading(msg) {
  const app = $("#app");
  if (!app) return;
  app.innerHTML = `<div class="card loading"><div class="spin"></div><div><b>${esc(msg)}</b><div class="muted tiny" style="margin-top:4px">This can take a moment on Android while real data is being prepared.</div></div></div>`;
}

async function api(path, opts={}, label="") {
  if (label) setStatus(label, "busy");
  const t0 = performance.now();
  try {
    const res = await fetch(path, {headers:{"Content-Type":"application/json"}, ...opts});
    let data = null;
    try { data = await res.json(); } catch(e) {}
    if (!res.ok) {
      const msg = (data && (data.error || data.detail)) || ("HTTP " + res.status);
      throw new Error(msg);
    }
    const ms = Math.round(performance.now() - t0);
    if (label) setStatus(`${label.replace(/…$/, "")} ✓ (${ms} ms)`);
    return data;
  } catch (e) {
    if (label) setStatus(`${label.replace(/…$/, "")} failed: ${e.message}`, "err");
    throw e;
  }
}

async function busy(label, fn) {
  if (BUSY) throw new Error("Please wait — " + BUSY);
  BUSY = label;
  setStatus(label, "busy");
  try { return await fn(); }
  finally { if (BUSY === label) BUSY = null; }
}

function crest(url, cls="crest sm") {
  if (!url) return '<span class="crest sm" style="display:inline-block;background:#20304d"></span>';
  return `<img class="${cls}" src="${esc(url)}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">`;
}
function leaguePill(league) {
  if (!league) return '<span class="pill">No league</span>';
  return `<span class="pill">${crest(league.logo, "crest sm")}<span>${esc(league.name)}</span></span>`;
}
function formDots(form) {
  if (!form) return '<span class="muted tiny">—</span>';
  return [...form].map(c => `<span class="pill ${c==="W"?"good":c==="L"?"bad":"warn"}" style="padding:2px 6px;font-size:9px">${c}</span>`).join(" ");
}

function renderDashboard() {
  const c = STATE;
  const club = c.club || {};
  const fin = c.finances || {};
  const app = $("#app");
  app.innerHTML = "";
  const hero = el("div","card");
  hero.innerHTML = `
    <div class="hero">
      ${crest(club.logo, "crest lg")}
      <div style="min-width:0;flex:1">
        <div class="row" style="gap:8px;margin-bottom:4px">
          <h1>${esc(club.name || "—")}</h1>
          <span class="pill good">${esc(c.manager.name)}</span>
        </div>
        <div class="sub row" style="gap:8px">${leaguePill(c.league)} <span class="muted">Reputation ${esc(c.manager.reputation)}</span> <span class="muted">·</span> <span class="muted">${esc(c.season)} season</span></div>
      </div>
      <div style="text-align:right">
        <div class="muted tiny">Squad average</div>
        <div style="font-size:26px;font-weight:800">${(club.avg_overall ?? 0).toFixed(2)}</div>
      </div>
    </div>
    <div class="stats">
      <div class="stat"><div class="k">Transfer budget</div><div class="v">${money(fin.transfer_budget)}</div></div>
      <div class="stat"><div class="k">Weekly wages</div><div class="v">${money(fin.weekly_wage_bill)}</div></div>
      <div class="stat"><div class="k">Squad value</div><div class="v">${money(fin.squad_value)}</div></div>
      <div class="stat"><div class="k">Squad size</div><div class="v">${fin.squad_size ?? 0} <small>/ 30</small></div></div>
    </div>
  `;
  app.appendChild(hero);

  const grid = el("div","grid g2");
  const left = el("div","grid");
  const right = el("div","grid");

  // League table preview
  const tableCard = el("div","card");
  const rows = (c.current_table || []).map((r, i) => {
    const pos = r.position || i+1;
    const cls = pos <= 4 ? "eur" : pos >= (c.current_table.length - 3) ? "down" : "";
    return `<tr>
      <td><span class="pos ${cls}">${pos}</span></td>
      <td><div class="teamcell">${crest((c.logos.clubs||{})[r.team])}<b>${esc(r.team)}</b></div></td>
      <td class="num">${r.played ?? 0}</td>
      <td class="num">${r.won ?? 0}</td>
      <td class="num">${r.drawn ?? 0}</td>
      <td class="num">${r.lost ?? 0}</td>
      <td class="num">${r.goal_difference > 0 ? "+" : ""}${r.goal_difference ?? 0}</td>
      <td class="num"><b>${r.points ?? 0}</b></td>
      <td class="center">${formDots(r.form)}</td>
    </tr>`;
  }).join("");
  tableCard.innerHTML = `<h2>League table ${c.current_table?.[0]?.projected ? '<span class="pill warn" style="margin-left:8px">Pre-season projection</span>' : ""}</h2>
    <table><thead><tr><th>#</th><th>Club</th><th class="num">P</th><th class="num">W</th><th class="num">D</th><th class="num">L</th><th class="num">GD</th><th class="num">Pts</th><th class="center">Form</th></tr></thead><tbody>${rows || '<tr><td colspan="9" class="empty">No table yet</td></tr>'}</tbody></table>`;
  left.appendChild(tableCard);

  // Recent season history
  const histCard = el("div","card");
  const hist = (c.history || []).slice().reverse();
  histCard.innerHTML = `<h2>Manager history</h2>` + (hist.length ? hist.map(h => `
    <div class="row" style="justify-content:space-between;border-bottom:1px solid rgba(35,55,88,.5);padding:8px 0">
      <div><b>${esc(h.season)}</b> <span class="muted small">${esc(h.league || "")}</span></div>
      <div class="row" style="gap:8px">
        <span class="pill ${h.promoted?"good":h.relegated?"bad":""}">${h.promoted?"Promoted":h.relegated?"Relegated":"P"+(h.position ?? "—")}</span>
        <span class="muted small">${h.points ?? 0} pts</span>
      </div>
    </div>`).join("") : '<div class="empty">No completed seasons yet. Use the Day tab to progress, or Simulate full season.</div>');
  left.appendChild(histCard);

  // Inbox
  const inboxCard = el("div","card");
  inboxCard.innerHTML = `<h2>Inbox</h2>` + ((c.inbox||[]).length ? c.inbox.slice(0,4).map(m => `
    <div class="msg"><div class="from">${esc(m.from)}</div><div class="subj">${esc(m.subject)}</div><div class="body">${esc(m.body)}</div></div>`).join("") : '<div class="empty">No messages.</div>');
  right.appendChild(inboxCard);

  // Job offers
  const jobsCard = el("div","card");
  jobsCard.innerHTML = `<h2>Job offers</h2>` + ((c.job_offers||[]).length ? c.job_offers.map(o => `
    <div class="row" style="justify-content:space-between;border-bottom:1px solid rgba(35,55,88,.5);padding:9px 0;gap:10px">
      <div style="min-width:0">
        <div class="teamcell">${crest((c.logos.clubs||{})[o.club])}<b>${esc(o.club)}</b></div>
        <div class="tiny muted" style="margin-top:3px">${esc(o.league_name)} · ${esc(o.reason)}</div>
      </div>
      <button class="btn small" onclick="acceptJob('${esc(o.club).replace(/'/g,"\\'")}')">Take job</button>
    </div>`).join("") : '<div class="empty">No offers right now. Win matches to raise your reputation.</div>');
  right.appendChild(jobsCard);

  // Transfer log
  const logCard = el("div","card");
  logCard.innerHTML = `<h2>Recent transfers</h2>` + ((c.transfer_log||[]).length ? c.transfer_log.slice(0,8).map(t => `
    <div class="row" style="justify-content:space-between;padding:6px 0;border-bottom:1px solid rgba(35,55,88,.4);font-size:13px">
      <div><b>${esc(t.player)}</b> <span class="pill" style="padding:1px 6px">${esc(t.position)}</span></div>
      <div class="muted small">${esc(t.from)} → ${esc(t.to || "released")} · ${money(t.fee)}</div>
    </div>`).join("") : '<div class="empty">No transfer business yet.</div>');
  right.appendChild(logCard);

  grid.append(left,right);
  app.appendChild(grid);
  const quality = c.data_quality || {};
  const qualityCard = el("div","card");
  qualityCard.style.marginTop = "16px";
  qualityCard.innerHTML = `<h2>Bundled data coverage</h2>
    <div class="row small muted">${fmt(quality.players)} player records across ${fmt(quality.clubs)} clubs · ${fmt(quality.known_ages)} have a source age · ${fmt(quality.clubs_without_players)} clubs have no player rows.</div>
    <div class="tiny muted" style="margin-top:5px">A ~ beside an age means it was estimated because the bundled data has no age for that player. Missing real roster details need a source dataset; academy intakes are clearly marked fictional.</div>`;
  app.appendChild(qualityCard);
}

function renderSquad(seq) {
  const app = $("#app");
  app.innerHTML = '<div class="card"><div class="empty">Loading squad…</div></div>';
  api("/api/squad").then(s => {
    if (seq !== RENDER_SEQ) return;
    app.innerHTML = "";
    const card = el("div","card");
    const counts = {GK:0,DF:0,MF:0,FW:0};
    s.players.forEach(p => counts[p.position] = (counts[p.position]||0)+1);
    card.innerHTML = `
      <div class="row" style="justify-content:space-between;margin-bottom:12px">
        <div class="row">${crest(s.logo,"crest lg")}<div><h2 style="margin:0">${esc(s.club)} squad</h2><div class="muted small">${esc(s.league?.name || "")} · ${s.players.length} players · avg age ${s.average_age} · ${esc(s.personality || "")}</div></div></div>
        <div class="row">${Object.entries(counts).map(([k,v]) => `<span class="pill">${k} ${v}</span>`).join("")}</div>
      </div>
      <table><thead><tr><th>Player</th><th>Pos</th><th class="num">Age</th><th class="num">OVR</th><th class="num">Value</th><th class="num">Wage</th><th class="num">Fin</th><th class="num">Cre</th><th class="num">Def</th><th class="num">Pac</th><th class="num">Sta</th><th class="num">Form</th><th></th></tr></thead>
      <tbody>${s.players.map(p => `
        <tr>
          <td><b>${esc(p.name)}</b> <span class="tiny muted">${esc(p.personality || "")}</span> ${p.injured ? '<span class="pill bad" style="margin-left:6px">INJ</span>' : ""}
            ${p.on_loan ? '<span class="pill warn" style="margin-left:6px">LOAN OUT</span>' : ""}
            ${p.loan_from ? `<span class="pill" style="margin-left:6px">LOAN IN · ${esc(p.loan_from)}</span>` : ""}</td>
          <td><span class="pill">${esc(p.position)}</span></td>
          <td class="num">${p.age}${p.age_estimated ? '<span class="muted" title="Age estimated; not provided in the bundled data">~</span>' : ""}</td>
          <td class="num"><b>${p.overall.toFixed(2)}</b></td>
          <td class="num">${money(p.value)}</td>
          <td class="num">${money(p.wage)}</td>
          <td class="num">${p.finishing.toFixed(2)}</td>
          <td class="num">${p.creativity.toFixed(2)}</td>
          <td class="num">${p.defense.toFixed(2)}</td>
          <td class="num">${p.pace.toFixed(2)}</td>
          <td class="num">${p.stamina.toFixed(2)}</td>
          <td class="num">${p.form.toFixed(2)}</td>
          <td class="num"><div class="row" style="gap:4px;justify-content:flex-end">
            <button class="btn small danger" onclick="sellPlayer('${jsq(p.name)}')">Sell</button>
            <button class="btn small" onclick="listPlayer('${jsq(p.name)}','transfer')">List</button>
            <button class="btn small" onclick="listPlayer('${jsq(p.name)}','loan')">Loan list</button>
          </div></td>
        </tr>`).join("")}</tbody></table>
    `;
    if (seq === RENDER_SEQ) app.appendChild(card);
  }).catch(e => { if (seq === RENDER_SEQ) toast(e.message,true); });
}

async function listPlayer(name, type) {
  const price = Number(prompt(`${type === "loan" ? "Weekly loan value" : "Asking price"} for ${name}?`, String(Math.round(STATE?.finances?.squad_value / Math.max(1,STATE?.finances?.squad_size) || 1000000))));
  if (!price || price < 0) return;
  try {
    await api("/api/list", {method:"POST", body:JSON.stringify({player:name, listing_type:type, asking_price:price})});
    toast(`${name} listed for ${type}`);
    await reload();
  } catch(e) { toast(e.message, true); }
}

function sellPlayer(name) {
  const wrap = el("div","overlay");
  const modal = el("div","card modal");
  modal.style.maxWidth = "520px";
  modal.innerHTML = `<h2>Sell ${esc(name)}</h2>
    <p class="muted small">Choose the destination club. The fee and buying club are recorded in your transfer history.</p>
    <div><label>Destination club</label><select id="sellDest">${clubOptions()}</select></div>
    <div class="row" style="margin-top:14px;justify-content:flex-end">
      <button class="btn ghost" id="cancelSell">Cancel</button>
      <button class="btn primary" id="confirmSell">Confirm sale</button>
    </div>`;
  wrap.appendChild(modal);
  document.body.appendChild(wrap);
  $("#cancelSell").onclick = () => wrap.remove();
  $("#confirmSell").onclick = async () => {
    const dest = $("#sellDest").value;
    try {
      const rec = await api("/api/sell", {method:"POST", body:JSON.stringify({player:name, to_club:dest})});
      wrap.remove();
      toast(`Sold ${rec.player} to ${rec.to} for ${money(rec.fee)}`);
      await reload();
    } catch(e) { toast(e.message, true); }
  };
}

let SEARCH = {q:"", position:"", max:""};
const jsq = (s) => String(s ?? "").replace(/\\/g,"\\\\").replace(/'/g,"\\'");
function clubOptions(selected) {
  const names = Object.keys(STATE?.logos?.clubs || {}).sort();
  return names.map(n => `<option ${n===selected?"selected":""}>${esc(n)}</option>`).join("");
}

function renderTransfers() {
  const seq = RENDER_SEQ;
  const app = $("#app");
  // The dashboard (and any other tab) must be removed before this tab renders.
  app.innerHTML = "";
  const form = el("div","card");
  form.innerHTML = `
    <h2>Recruitment</h2>
    <div class="formgrid">
      <div><label>Player name</label><input id="q" placeholder="Search players…" value="${esc(SEARCH.q)}"></div>
      <div><label>Position</label><select id="pos"><option value="">Any</option>${["GK","DF","MF","FW"].map(p=>`<option ${SEARCH.position===p?"selected":""}>${p}</option>`).join("")}</select></div>
      <div><label>Max value</label><input id="max" type="number" placeholder="Any" value="${esc(SEARCH.max)}"></div>
      <div><button class="btn primary" id="searchBtn">Search</button></div>
    </div>
    <div class="tiny muted" style="margin-top:10px">Budget: <b>${money(STATE?.finances?.transfer_budget)}</b> · squad limit 30 players. Use <b>Request</b> to open a negotiation.</div>
  `;
  app.appendChild(form);
  const results = el("div","card");
  results.id = "results";
  results.innerHTML = '<div class="empty">Searching the market…</div>';
  app.appendChild(results);
  const market = el("div","card");
  market.id = "marketCard";
  market.innerHTML = '<div class="empty">Loading negotiations…</div>';
  app.appendChild(market);

  $("#searchBtn").onclick = () => runSearch(seq);
  $("#q").addEventListener("keydown", e => { if (e.key === "Enter") runSearch(seq); });
  renderMarket(market);
  runSearch(seq);
}

function renderMarket(card) {
  const m = STATE?.market || {};
  const offers = (m.offers || []).map(o => {
    const bid = o.counter_fee || o.fee;
    const buttons = o.status === "accepted" || o.status === "withdrawn"
      ? `<span class="pill ${o.status==="accepted"?"good":""}">${esc(o.status)}</span>`
      : `<input id="bid-${esc(o.id)}" type="number" value="${bid}" style="width:110px">
         <button class="btn small primary" onclick="negotiate('${jsq(o.id)}','increase')">Raise bid</button>
         ${o.status==="countered"?`<button class="btn small" onclick="negotiate('${jsq(o.id)}','accept_counter')">Accept ${money(o.counter_fee)}</button>`:""}
         <button class="btn small ghost" onclick="negotiate('${jsq(o.id)}','withdraw')">Withdraw</button>`;
    return `<div style="padding:9px 0;border-bottom:1px solid rgba(35,55,88,.5)">
      <div class="row" style="justify-content:space-between"><div><b>${esc(o.player)}</b> <span class="muted small">from ${esc(o.from_club)} · round ${o.round} · ${money(o.fee)}</span></div>
      <span class="pill ${o.status==="countered"?"warn":o.status==="rejected"?"bad":""}">${esc(o.status)}</span></div>
      <div class="row tiny muted" style="margin:3px 0 7px">${esc((o.history||[]).slice(-1)[0]?.text || "")}</div>
      <div class="row">${buttons}</div>
    </div>`;
  }).join("");
  const listings = (m.listings || []).map(row => `
    <div class="row" style="justify-content:space-between;padding:9px 0;border-bottom:1px solid rgba(35,55,88,.5)">
      <div><b>${esc(row.player)}</b> <span class="pill" style="margin-left:6px">${esc(row.type)}</span> <span class="muted small">${money(row.asking_price)}</span></div>
      <div class="row">
        <select id="dest-${jsq(row.player)}" style="max-width:190px">${clubOptions()}</select>
        <button class="btn small primary" onclick="sellListed('${jsq(row.player)}')">Sell</button>
        <button class="btn small" onclick="loanOut('${jsq(row.player)}')">Loan out</button>
        <button class="btn small ghost" onclick="unlist('${jsq(row.player)}')">Unlist</button>
      </div>
    </div>`).join("");
  const loans = (m.loans || []).map(row => `
    <div class="row" style="justify-content:space-between;padding:7px 0;border-bottom:1px solid rgba(35,55,88,.45)">
      <div><b>${esc(row.player)}</b> <span class="muted small">${esc(row.from_club)} → ${esc(row.to_club)}</span></div>
      <span class="pill" style="${row.from_club===STATE.manager.club?"":"color:var(--accent)"}">${row.from_club===STATE.manager.club?"OUT":"IN"} · returns day ${row.until_day}</span>
    </div>`).join("");
  const log = (m.transfer_log || []).slice(0,8).map(t => `
    <div class="row" style="justify-content:space-between;padding:6px 0;border-bottom:1px solid rgba(35,55,88,.4);font-size:12px">
      <div><b>${esc(t.player)}</b> <span class="muted small">${esc(t.position)}</span></div>
      <div class="muted small">${esc(t.from)} → ${esc(t.to)} · ${money(t.fee)}</div>
    </div>`).join("");
  card.innerHTML = `
    <h2>Negotiations <span class="muted small">(${(m.offers||[]).length})</span></h2>
    ${offers || '<div class="empty">No active bids. Search for a player and press Request.</div>'}
    <h2 style="margin-top:18px">Your listed players</h2>
    ${listings || '<div class="empty">Nobody is listed. Use the List button in the Squad tab.</div>'}
    <h2 style="margin-top:18px">Loans</h2>
    ${loans || '<div class="empty">No active loans.</div>'}
    <h2 style="margin-top:18px">Transfer history</h2>
    ${log || '<div class="empty">No deals yet.</div>'}`;
}

async function runSearch(seq) {
  if (!$("#q")) return;
  SEARCH = {q: $("#q").value || "", position: $("#pos")?.value || "", max: $("#max")?.value || ""};
  const box = $("#results");
  box.innerHTML = '<div class="empty">Scouting…</div>';
  try {
    const params = new URLSearchParams();
    if (SEARCH.q) params.set("q", SEARCH.q);
    if (SEARCH.position) params.set("position", SEARCH.position);
    if (SEARCH.max) params.set("max_value", SEARCH.max);
    const rows = await api("/api/search?" + params.toString());
    if (seq !== RENDER_SEQ || !box.isConnected) return;
    box.innerHTML = `<h2>Scouting results <span class="muted small" style="text-transform:none;letter-spacing:0">(${rows.length})</span></h2>` +
      (rows.length ? `<table><thead><tr><th>Player</th><th>Club</th><th>Pos</th><th class="num">Age</th><th class="num">OVR</th><th class="num">Value</th><th class="num">Wage</th><th></th></tr></thead><tbody>${
        rows.map(p => `<tr>
          <td><b>${esc(p.name)}</b></td>
          <td><div class="teamcell">${crest(p.club_logo)}<span class="small">${esc(p.club)}</span></div></td>
          <td><span class="pill">${esc(p.position)}</span></td>
          <td class="num">${p.age}${p.age_estimated ? '<span class="muted" title="Estimated; no source age supplied">~</span>' : ""}</td>
          <td class="num"><b>${p.overall.toFixed(2)}</b></td>
          <td class="num">${money(p.value)}</td>
          <td class="num">${money(p.wage)}</td>
          <td class="num"><button class="btn small primary" onclick="requestTransfer('${jsq(p.name)}','${jsq(p.club)}',${p.value})">Request</button>
            <button class="btn small" onclick="signPlayer('${jsq(p.name)}','${jsq(p.club)}',${p.value})">Sign</button>
            <button class="btn small" onclick="loanIn('${jsq(p.name)}','${jsq(p.club)}')">Loan</button></td>
        </tr>`).join("")}</tbody></table>` : '<div class="empty">No players matched your filters.</div>');
  } catch(e) { if (seq === RENDER_SEQ && box.isConnected) box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

async function signPlayer(name, club, value) {
  if (!confirm(`Sign ${name} from ${club} for ${money(value)}?`)) return;
  try {
    const rec = await api("/api/sign", {method:"POST", body:JSON.stringify({player:name, from_club:club})});
    toast(`Signed ${rec.player} · Elo ${rec.elo_change >= 0 ? "+" : ""}${rec.elo_change}`);
    await reload();
  } catch(e) { toast(e.message, true); }
}
async function requestTransfer(name, club, value) {
  const fee = Number(prompt(`Opening bid for ${name} (${club}). Market value ${money(value)}.`, String(value)));
  if (!fee || fee < 0) return;
  try {
    const r = await api("/api/request", {method:"POST", body:JSON.stringify({player:name, from_club:club, fee})}, "Sending bid /api/request…");
    toast(r.status === "accepted" ? `Deal agreed for ${name}` : `${club} reply: ${r.status} (round ${r.round})`);
    await reload();
  } catch(e) { toast(e.message, true); }
}
async function negotiate(id, action) {
  const input = $("#bid-" + id);
  const fee = input ? Number(input.value) : 0;
  try {
    const r = await api("/api/negotiate", {method:"POST", body:JSON.stringify({id, action, fee})}, "Negotiating /api/negotiate…");
    toast(r.status === "accepted" ? "Transfer agreed" : `Counter: ${money(r.counter_fee || r.fee)}`);
    await reload();
  } catch(e) { toast(e.message, true); }
}
async function sellListed(name) {
  const dest = $("#dest-" + name)?.value;
  if (!dest) { toast("Choose a destination club", true); return; }
  if (!confirm(`Sell ${name} to ${dest}?`)) return;
  try {
    const rec = await api("/api/sell", {method:"POST", body:JSON.stringify({player:name, to_club:dest})});
    toast(`Sold ${rec.player} to ${rec.to} for ${money(rec.fee)}`);
    await reload();
  } catch(e) { toast(e.message, true); }
}
async function unlist(name) {
  try { await api("/api/unlist", {method:"POST", body:JSON.stringify({player:name})}); toast(`${name} removed from the list`); await reload(); }
  catch(e) { toast(e.message, true); }
}
async function loanOut(name) {
  const dest = $("#dest-" + name)?.value;
  if (!dest) { toast("Choose a destination club", true); return; }
  const weeks = Number(prompt(`How many weeks should ${name} spend at ${dest}?`, "8"));
  if (!weeks || weeks < 1) return;
  try {
    await api("/api/loan-out", {method:"POST", body:JSON.stringify({player:name, to_club:dest, weeks})});
    toast(`${name} loaned to ${dest}`);
    await reload();
  } catch(e) { toast(e.message, true); }
}
async function loanIn(name, club) {
  const weeks = Number(prompt(`Loan ${name} from ${club} for how many weeks?`, "8"));
  if (!weeks || weeks < 1) return;
  try {
    await api("/api/loan-in", {method:"POST", body:JSON.stringify({player:name, from_club:club, weeks, fee:0})});
    toast(`${name} joins on loan from ${club}`);
    await reload();
  } catch(e) { toast(e.message, true); }
}
async function acceptJob(club) {
  if (!confirm(`Accept the job at ${club}?`)) return;
  try {
    const r = await api("/api/job", {method:"POST", body:JSON.stringify({club})});
    toast(`You are now manager of ${r.to}`);
    await reload();
  } catch(e) { toast(e.message, true); }
}

const EVENT_ICON = {
  kickoff:"▶", lineup:"XI", bench:"B", goal:"⚽", shot:"◎", yellow_card:"Y", red_card:"R",
  substitution:"⇄", injury:"✚", corner:"C", half_time:"HT", stoppage_time:"+", full_time:"FT",
};
function eventClass(kind) {
  if (kind === "goal") return "goal";
  if (kind === "yellow_card" || kind === "red_card" || kind === "injury") return "card";
  if (kind === "substitution") return "sub";
  return "";
}
function daysUntil(iso) {
  if (!iso) return "?";
  const a = new Date((STATE?.date || "") + "T00:00:00");
  const b = new Date(iso + "T00:00:00");
  const n = Math.round((b - a) / 86400000);
  return n <= 0 ? "today" : "in " + n + (n === 1 ? " day" : " days");
}

function renderDay() {
  const app = $("#app");
  app.innerHTML = "";
  const d = STATE.day_view || {};
  const dv = (STATE?.club || {});
  const next = d.next_match;
  const mine = (d.recent_matches || []).filter(m => m.home === STATE.manager.club || m.away === STATE.manager.club);
  const used = new Set(d.actions_today || []);

  const head = el("div","card");
  head.innerHTML = `
    <div class="row" style="justify-content:space-between">
      <div><div class="tiny muted" style="text-transform:uppercase;letter-spacing:.1em">Career day ${STATE.day} · ${esc(STATE.weekday || d.weekday || "")}</div>
        <h1 style="margin:4px 0">${esc(STATE.date || d.date || "")}</h1>
        <div class="muted small">${esc(dv.name || STATE.manager.club)} · morale <b>${esc(d.morale ?? STATE.morale ?? 1)}</b></div></div>
      <div class="row">
        <button class="btn" onclick="simulateSeason()">Sim full season</button>
        <button class="btn" onclick="skipToMatch()">Skip to matchday</button>
        <button class="btn primary" onclick="nextDay()">Next day →</button>
      </div>
    </div>
    ${next ? `<div class="row" style="margin-top:14px;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:rgba(8,14,26,.4)">
      ${crest((STATE.logos?.clubs||{})[next.home])}<b>${esc(next.home)}</b><span class="muted">v</span>${crest((STATE.logos?.clubs||{})[next.away])}<b>${esc(next.away)}</b>
      <span class="pill warn">MD ${next.matchday} · ${daysUntil(next.date)}</span>
    </div>` : '<div class="empty">No scheduled fixture — season complete.</div>'}
  `;
  app.appendChild(head);

  const actions = el("div","card");
  actions.innerHTML = `<h2>Daily actions <span class="muted small">${used.size}/1 used</span></h2>
    <div class="row">
      <select id="trainFocus" style="min-width:150px">${["fitness","attacking","defending","keeper"].map(f=>`<option>${f}</option>`).join("")}</select>
      <button class="btn ${used.has("training")?"":"primary"}" ${used.has("training")?"disabled":""} onclick="doAction('training')">Training</button>
      <button class="btn ${used.has("brief")?"":"primary"}" ${used.has("brief")?"disabled":""} onclick="doAction('brief')">Team brief</button>
      <button class="btn ${used.has("rest")?"":"primary"}" ${used.has("rest")?"disabled":""} onclick="doAction('rest')">Rest / recovery</button>
      <button class="btn ${used.has("scout")?"":"primary"}" ${used.has("scout")?"disabled":""} onclick="doAction('scout')">Scout next opponent</button>
    </div>
    <div class="tiny muted" style="margin-top:9px">One action per day. Training improves attributes, the brief lifts morale and rest rebuilds fitness before a match.</div>`;
  app.appendChild(actions);

  const matches = el("div","card");
  matches.innerHTML = `<h2>${esc(STATE.manager.club)} match centre</h2>` + (mine.length ? mine.map(m => `
    <div class="row" style="justify-content:space-between;padding:9px 0;border-bottom:1px solid rgba(35,55,88,.5)">
      <div class="row"><span class="tiny muted" style="width:80px">${esc(m.date || "")}</span>
        <b>${esc(m.home)} ${m.home_goals}</b><span class="muted">–</span><b>${m.away_goals} ${esc(m.away)}</b>
        <span class="pill" style="padding:2px 7px">${esc(m.league || "")} MD${m.matchday}</span></div>
      <button class="btn small primary" onclick="openMatch('${jsq(m.id)}')">Play-by-play</button>
    </div>`).join("") : '<div class="empty">No matches yet. Advance a day to reach the next matchday.</div>');
  app.appendChild(matches);

  const fx = el("div","card");
  fx.innerHTML = `<h2>Today around the leagues</h2>` + ((d.recent_matches || []).length ? d.recent_matches.slice(0,12).map(m => `
    <div class="row" style="justify-content:space-between;padding:5px 0;border-bottom:1px solid rgba(35,55,88,.4);font-size:12px">
      <span class="muted tiny" style="width:70px">${esc(m.league || "")}</span>
      <span>${esc(m.home)} <b>${m.home_goals}-${m.away_goals}</b> ${esc(m.away)}</span>
      ${m.mine?'<span class="pill good" style="padding:1px 6px">YOU</span>':""}
    </div>`).join("") : '<div class="empty">No games today — training time.</div>');
  app.appendChild(fx);
}

async function doAction(kind) {
  const focus = $("#trainFocus")?.value || "fitness";
  try {
    const r = await api("/api/action", {method:"POST", body:JSON.stringify({kind, focus})}, "Daily action /api/action…");
    toast(r.detail);
    await reload();
  } catch(e) { toast(e.message, true); }
}
async function nextDay() {
  if (BUSY) { toast("Please wait — " + BUSY, true); return; }
  try {
    await busy("Advancing day", async () => {
      const r = await api("/api/day", {method:"POST", body:JSON.stringify({})}, "Advancing to next day /api/day…");
      toast(r.my_matches.length ? `${r.date}: ${r.my_matches.map(m => `${m.home} ${m.score} ${m.away}`).join(", ")}` : `${r.date}: no fixtures`);
      await reload();
    });
  } catch(e) { toast(e.message, true); }
}
async function skipToMatch() {
  if (BUSY) { toast("Please wait — " + BUSY, true); return; }
  try {
    await busy("Skipping to matchday", async () => {
      let found = false;
      for (let i = 0; i < 10 && !found; i++) {
        const r = await api("/api/day", {method:"POST", body:JSON.stringify({})}, `Skipping day ${i+1} /api/day…`);
        found = r.my_matches.length > 0;
        if (found) toast(`${r.date}: ${r.my_matches.map(m => `${m.home} ${m.score} ${m.away}`).join(", ")}`);
      }
      if (!found) toast("No fixture in the next 10 days");
      await reload();
    });
  } catch(e) { toast(e.message, true); }
}
async function simulateSeason() {
  if (!confirm("Simulate the remaining season without day-by-day control?")) return;
  try {
    await busy("Simulating season", async () => {
      const r = await api("/api/advance", {method:"POST", body:JSON.stringify({seasons:1, transfers:true})}, "Simulating season /api/advance…");
      toast(`Season complete: ${r.season}`);
      await reload();
    });
  } catch(e) { toast(e.message, true); }
}

let MATCH_TIMER = null;
let AUTO_EXPAND_IMPORTANT = false;
async function openMatch(id) {
  try {
    const m = await api("/api/match?id=" + encodeURIComponent(id), {}, "Loading match /api/match…");
    const wrap = el("div","overlay");
    wrap.id = "matchOverlay";
    const modal = el("div","card modal");
    const mine = m.home === STATE.manager.club ? m.home : m.away;
    const stat = m.stats || {};
    modal.innerHTML = `
      <div class="row" style="justify-content:space-between">
        <div><div class="tiny muted">${esc(m.league)} · MD${m.matchday} · ${esc(m.date)}</div>
        <div class="scoreline">${esc(m.home)} <span style="color:var(--accent)">${m.home_goals}-${m.away_goals}</span> ${esc(m.away)}</div></div>
        <div class="row"><select id="eventFilter"><option value="all">All events</option><option value="mine">${esc(mine)} only</option></select>
        <button class="btn small primary" id="playEvents">▶ Play</button>
        <button class="btn small ghost" id="closeMatch">Close</button></div>
      </div>
      <label class="row small muted" style="margin-top:9px;text-transform:none;letter-spacing:0">
        <input id="autoImportant" type="checkbox" style="width:auto" ${AUTO_EXPAND_IMPORTANT?"checked":""}> Automatically expand goals and big chances
      </label>
      <div class="pitch-wrap">
        <svg class="pitch" id="matchPitch" viewBox="0 0 1000 600" role="img" aria-label="Top-down match pitch and ball trail">
          <rect x="2" y="2" width="996" height="596" rx="8" fill="#176b46" stroke="rgba(255,255,255,.72)" stroke-width="3"/>
          <path class="pitch-line" d="M500 2V598 M2 300H998 M2 160H150V440H2 M998 160H850V440H998 M2 235H60V365H2 M998 235H940V365H998"/>
          <circle class="pitch-line" cx="500" cy="300" r="90"/><circle cx="500" cy="300" r="4" fill="rgba(255,255,255,.8)"/>
          <g id="pitchPlayers"></g><g id="pitchTrail"></g><circle id="pitchBall" class="pitch-ball" r="10" cx="500" cy="300"/>
        </svg>
        <div class="tiny muted" style="color:#dcf8e7">Top-down match view · wider arrow gaps indicate slower ball movement between events.</div>
      </div>
      <div class="row tiny muted" style="margin:8px 0">Shots ${(stat.shots||{})[m.home]??0}-${(stat.shots||{})[m.away]??0} ·
        On target ${(stat.shots_on_target||{})[m.home]??0}-${(stat.shots_on_target||{})[m.away]??0} ·
        Possession ${(stat.possession||{})[m.home]??0}%/${(stat.possession||{})[m.away]??0}% ·
        xG ${(stat.xg||{})[m.home]??0}-${(stat.xg||{})[m.away]??0}</div>
      <div id="timeline" style="max-height:52vh;overflow:auto;border:1px solid var(--line);border-radius:10px"></div>`;
    wrap.appendChild(modal);
    document.body.appendChild(wrap);
    const expandedPlays = new Set();
    const playsById = new Map((stat.plays || []).map(play => [play.id, play]));
    let autoImportant = AUTO_EXPAND_IMPORTANT;
    const traceHtml = (play) => {
      if (!play || !(play.movements || []).length) return '<div class="detail">No ball path was recorded for this event.</div>';
      const points = play.movements;
      const seconds = Number(play.possession_seconds || 0);
      const time = `${Math.floor(seconds/60)}:${String(seconds%60).padStart(2,"0")}`;
      const contributors = [...new Set(points.map(p=>p.player))].map(name => {
        const row = ((stat.players || {})[play.team] || []).find(p => p.name === name) || {};
        const initials = String(name||"?").split(/\s+/).map(part=>part[0]||"").join("").slice(0,2).toUpperCase();
        return `<div style="display:flex;align-items:center;gap:6px;min-width:100px">
          <span style="width:34px;height:34px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;background:#243c55;color:#dceaff;border:1px solid #6884a2;font-size:11px;font-weight:800">${esc(initials)}</span>
          <span><b class="small">${esc(name)}</b><span class="tiny muted" style="display:block">${row.goals||0} G · ${row.assists||0} A · ${Number(row.rating||6).toFixed(1)} rating</span></span>
        </div>`;
      }).join("");
      const xg = Number(play.xg || 0);
      const xgot = Number(play.xgot || 0);
      const pathLines = points.slice(1).map((point,i) => {
        const previous = points[i];
        const dashed = point.action === "Pass" ? 'stroke-dasharray="10 8"' : "";
        return `<line x1="${previous.x}" y1="${previous.y}" x2="${point.x}" y2="${point.y}" stroke="#e8f3e9" stroke-width="4" opacity=".78" ${dashed}/>`;
      }).join("");
      const tags = [
        Number(play.minute)>=46 ? "#second half" : "#first half",
        `#${play.outcome}`,
        play.on_target ? "#on target" : "#off target",
        play.movements.some(p=>p.action==="Pass") ? "#assisted build-up" : "#carry",
      ];
      return `<div style="margin-top:9px;padding:12px;border:1px solid var(--line);border-radius:12px;background:linear-gradient(160deg,rgba(18,32,53,.96),rgba(8,14,26,.96))">
        <div style="display:grid;grid-template-columns:1fr minmax(190px,.7fr);gap:14px;align-items:start">
          <div>
            <div class="tiny muted" style="text-transform:uppercase;letter-spacing:.09em">${esc(play.team)} possession · simulated attack trace</div>
            <div class="row" style="gap:18px;margin:7px 0 11px">
              <div><b style="font-size:23px">${time}</b><div class="tiny muted">TIME</div></div>
              <div><b style="font-size:23px">${play.passes||0}</b><div class="tiny muted">PASSES</div></div>
              <div><b style="font-size:23px">${play.distance_yards||0}</b><div class="tiny muted">YDS</div></div>
            </div>
            <div class="row" style="gap:12px">${contributors}</div>
          </div>
          <div style="display:grid;grid-template-columns:92px 1fr;gap:12px;align-items:center">
            <svg viewBox="0 0 160 100" style="width:92px;height:60px">
              <path d="M10 10H150V90H10 M22 20H138V80H22 M35 30H125V70H35 M50 40H110V60H50" fill="none" stroke="#a8b9c6" stroke-width="3"/>
              <circle cx="${xgot>0?118:play.movements[play.movements.length-1].x>500?132:28}" cy="${xgot>0?38:55}" r="8" fill="#fff" stroke="#142235" stroke-width="2"/>
            </svg>
            <div>
              <div style="font-size:25px;font-weight:800">${xg.toFixed(2)} <span class="tiny muted">xG</span></div>
              <div class="bar" style="margin:4px 0 8px"><i style="width:${Math.max(4,Math.min(100,xg*100))}%;background:#e2b51a"></i></div>
              <div style="font-size:25px;font-weight:800">${xgot.toFixed(2)} <span class="tiny muted">xGOT*</span></div>
              <div class="bar" style="margin-top:4px"><i style="width:${Math.max(4,Math.min(100,xgot*100))}%;background:#13b883"></i></div>
            </div>
          </div>
        </div>
        <svg viewBox="0 0 1000 600" style="display:block;width:100%;max-height:340px;margin-top:12px;background:#105538;border:2px solid #397f60;border-radius:9px">
          <rect x="3" y="3" width="994" height="594" fill="none" stroke="rgba(235,255,242,.55)" stroke-width="4"/>
          <path d="M500 3V597 M3 300H997 M3 160H150V440H3 M997 160H850V440H997 M3 235H62V365H3 M997 235H938V365H997" fill="none" stroke="rgba(235,255,242,.48)" stroke-width="5"/>
          ${pathLines}
          ${points.map((p,i)=>`<g><circle cx="${p.x}" cy="${p.y}" r="${i===points.length-1?12:8}" fill="${i===points.length-1?"#f7f7f1":"#fff"}" stroke="#c9e7d2" stroke-width="2"/><text x="${p.x}" y="${p.y+4}" text-anchor="middle" font-size="9" font-weight="bold" fill="#183b2e">${i+1}</text><title>${esc(p.player)} · ${esc(p.action)}</title></g>`).join("")}
          <circle cx="${points[points.length-1].x}" cy="${points[points.length-1].y}" r="19" fill="none" stroke="#ffd64e" stroke-width="3" opacity=".8"/>
        </svg>
        <div class="row" style="gap:8px;margin-top:9px">${tags.map(tag=>`<span style="color:#54b9ff;font-weight:700">${esc(tag)}</span>`).join("")}</div>
        <div class="tiny muted" style="margin-top:10px">Ball movement</div>
        <div class="tiny" style="display:flex;gap:6px;flex-wrap:wrap;margin-top:5px">${points.map((p,i)=>`<span class="pill" style="text-transform:none;letter-spacing:0">${i+1}. ${esc(p.action)} · ${esc(p.player)}</span>`).join("")}</div>
        <div class="tiny muted" style="margin-top:9px">* xGOT is an in-game estimate for on-target attempts, not a sourced tracking metric.</div>
      </div>`;
    };
    const draw = (maxMinute) => {
      const filter = $("#eventFilter")?.value || "all";
      const events = (m.events || []).filter(e => e.minute <= maxMinute && (filter === "all" || e.team === mine));
      const tl = $("#timeline");
      if (!tl) return;
      tl.innerHTML = events.length ? events.map(e => {
        const play = e.play_id ? playsById.get(e.play_id) : null;
        const important = e.kind === "shot" && (Number(e.xg||0) >= 0.30 || (m.events||[]).some(other=>other.kind==="goal" && other.play_id===e.play_id));
        const expanded = !!play && (expandedPlays.has(e.play_id) || (autoImportant && important));
        return `
        <div class="event ${eventClass(e.kind)}">
          <span class="min">${e.minute}'</span>
          <span class="ico">${EVENT_ICON[e.kind] || "•"}</span>
          <div><b>${esc(e.player || e.team || "")}</b> <span class="muted small">${esc(e.kind.replace(/_/g," "))}</span>
            ${e.detail?`<div class="detail">${esc(e.detail)}</div>`:""}
            ${play ? `<div class="row" style="margin-top:5px"><button class="btn small play-toggle" data-play="${esc(e.play_id)}">${expanded?"▾ Hide":"▸ Expand"} play · ${play.movements.length} ball actions</button></div>${expanded?traceHtml(play):""}` : ""}
          </div>
        </div>`;
      }).join("") : '<div class="empty">No events yet.</div>';
      tl.scrollTop = tl.scrollHeight;
      tl.querySelectorAll(".play-toggle").forEach(button => button.onclick = () => {
        const key = button.dataset.play;
        if (expandedPlays.has(key)) expandedPlays.delete(key);
        else expandedPlays.add(key);
        draw(maxMinute);
      });
      const ballEvents = (m.events || []).filter(e => e.minute <= maxMinute && ["shot","goal","corner"].includes(e.kind));
      const trail = $("#pitchTrail");
      const ball = $("#pitchBall");
      const playerLayer = $("#pitchPlayers");
      if (playerLayer) {
        const all = m.stats?.lineups || {};
        const homePlayers = (all[m.home] || []).filter(p => p.started);
        const awayPlayers = (all[m.away] || []).filter(p => p.started);
        const positions = {GK:75,DF:225,MF:380,FW:455};
        const place = (rows,home) => rows.map((p,i) => {
          const group = rows.filter(q=>q.position===p.position);
          const index = group.findIndex(q=>q.name===p.name);
          const x0 = positions[p.position] || 300;
          const x = home ? x0 : 1000-x0;
          const y = 300 + (index-(group.length-1)/2) * Math.min(86, 220/Math.max(1,group.length-1));
          return `<g><circle cx="${x}" cy="${Math.max(45,Math.min(555,y))}" r="15" fill="${home?"#d9f4ff":"#ffd7d7"}" stroke="${home?"#155a8a":"#912e39"}" stroke-width="3"/><text x="${x}" y="${Math.max(49,Math.min(559,y))+4}" text-anchor="middle" font-size="9" font-weight="bold" fill="#122">${esc(p.position)}</text><title>${esc(p.name)}</title></g>`;
        }).join("");
        playerLayer.innerHTML = place(homePlayers,true) + place(awayPlayers,false);
      }
      if (trail && ball) {
        const points = ballEvents.map((e,i) => {
          const seed = (Number(e.minute)||0) * 31 + i * 71 + (e.team === m.away ? 137 : 0);
          const attack = e.team === m.home ? 1 : -1;
          const phase = ((seed % 83) + 83) / 83;
          const x = Math.round(70 + phase * 860);
          const y = Math.round(65 + ((seed * 17) % 470));
          return {x:attack === 1 ? x : 1000-x, y, minute:e.minute, kind:e.kind};
        });
        const pieces = [];
        if (points.length > 1) {
          pieces.push(`<polyline points="${points.map(p=>`${p.x},${p.y}`).join(" ")}" fill="none" stroke="#ffe082" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" opacity=".8"/>`);
          for (let i=1;i<points.length;i++) {
            const a=points[i-1], b=points[i], dx=b.x-a.x, dy=b.y-a.y;
            const len=Math.hypot(dx,dy), gap=Math.max(26,Math.min(120,18+(b.minute-a.minute)*2));
            for(let d=gap;d<len;d+=gap) {
              const x=a.x+dx*d/len, y=a.y+dy*d/len, angle=Math.atan2(dy,dx)*180/Math.PI;
              pieces.push(`<path class="pitch-arrow" d="M-9,-7 L9,0 L-9,7 Z" transform="translate(${x.toFixed(1)} ${y.toFixed(1)}) rotate(${angle.toFixed(1)})"/>`);
            }
          }
          pieces.push(points.map(p=>`<circle class="pitch-dot" cx="${p.x}" cy="${p.y}" r="${p.kind==="goal"?10:6}"/>`).join(""));
          const last=points[points.length-1];
          ball.setAttribute("cx",String(last.x)); ball.setAttribute("cy",String(last.y));
        } else {
          ball.setAttribute("cx","500"); ball.setAttribute("cy","300");
        }
        trail.innerHTML = pieces.join("");
      }
    };
    draw(9999);
    $("#eventFilter").onchange = () => draw(9999);
    $("#autoImportant").onchange = (event) => {
      autoImportant = !!event.target.checked;
      AUTO_EXPAND_IMPORTANT = autoImportant;
      draw(9999);
    };
    $("#closeMatch").onclick = () => { if (MATCH_TIMER) clearInterval(MATCH_TIMER); MATCH_TIMER = null; wrap.remove(); };
    $("#playEvents").onclick = () => {
      if (MATCH_TIMER) clearInterval(MATCH_TIMER);
      const minutes = [...new Set((m.events || []).map(e => e.minute))].sort((a,b)=>a-b);
      let i = 0;
      draw(0);
      MATCH_TIMER = setInterval(() => {
        if (i >= minutes.length) { clearInterval(MATCH_TIMER); MATCH_TIMER = null; return; }
        draw(minutes[i++]);
      }, 260);
    };
  } catch(e) { toast(e.message, true); }
}

function renderTactics() {
  const app = $("#app");
  app.innerHTML = "";
  const t = STATE.tactics || {};
  const f = STATE.day_view?.forecast || {};
  const squad = STATE.club?.top_players || [];
  const card = el("div","card");
  card.innerHTML = `
    <h2>Match plan</h2>
    <div class="formgrid">
      <div><label>Formation</label><select id="formation">${["4-3-3","4-2-3-1","3-5-2","4-4-2","5-3-2"].map(x=>`<option ${x===t.formation?"selected":""}>${x}</option>`).join("")}</select></div>
      <div><label>Mentality</label><select id="mentality">${["Attacking","Positive","Balanced","Cautious","Defensive"].map(x=>`<option ${x===t.mentality?"selected":""}>${x}</option>`).join("")}</select></div>
      <div><button class="btn primary" id="saveTactics">Save plan</button></div>
    </div>
    <h2 style="margin-top:18px">Starting XI <span class="muted small">${STATE.lineup?.length || 0}/11 selected · empty = automatic best XI</span></h2>
    <div class="pillrow" id="lineupPills">${squad.map(p => `<span class="pill ${(STATE.lineup||[]).includes(p.name)?"on":""}" data-name="${jsq(p.name)}">${esc(p.name)} <span class="tiny muted">${esc(p.position)}</span></span>`).join("") || '<span class="muted small">Open the Squad tab to see the full squad.</span>'}</div>
    <div class="tiny muted" style="margin-top:8px">Your XI and tactics change expected goals and the player-level play-by-play, so results really do move.</div>
  `;
  app.appendChild(card);
  const fc = el("div","card");
  fc.innerHTML = `<h2>Next match forecast</h2>` + (f.home ? `
    <div class="row" style="justify-content:space-between"><div class="scoreline" style="font-size:20px">${esc(f.home)} v ${esc(f.away)}</div>
      <span class="pill">${esc(f.date || "")} · MD${f.matchday}</span></div>
    <div class="stats" style="margin-top:14px">
      <div class="stat"><div class="k">Expected goals</div><div class="v">${(f.expected_home_goals||0).toFixed(2)} – ${(f.expected_away_goals||0).toFixed(2)}</div></div>
      <div class="stat"><div class="k">Home win</div><div class="v">${Math.round((f.home_win||0)*100)}%</div></div>
      <div class="stat"><div class="k">Draw</div><div class="v">${Math.round((f.draw||0)*100)}%</div></div>
      <div class="stat"><div class="k">Away win</div><div class="v">${Math.round((f.away_win||0)*100)}%</div></div>
    </div>
    <div class="tiny muted" style="margin-top:12px">Attack ×${f.attack_multiplier} · defence weakness ×${f.defence_weakness_multiplier} · morale ${f.morale}</div>`
    : '<div class="empty">No upcoming fixture.</div>');
  app.appendChild(fc);
  const chosen = new Set(STATE.lineup || []);
  $("#lineupPills").querySelectorAll(".pill[data-name]").forEach(p => p.onclick = () => {
    const name = p.dataset.name;
    if (chosen.has(name)) chosen.delete(name);
    else if (chosen.size >= 11) { toast("A starting XI has 11 players", true); return; }
    else chosen.add(name);
    p.classList.toggle("on", chosen.has(name));
  });
  $("#saveTactics").onclick = async () => {
    try {
      await busy("Saving tactics", async () => {
        await api("/api/tactics", {method:"POST", body:JSON.stringify({formation:$("#formation").value, mentality:$("#mentality").value})}, "Saving tactics /api/tactics…");
        await api("/api/lineup", {method:"POST", body:JSON.stringify({players:[...chosen]})}, "Saving XI /api/lineup…");
        await reload();
      });
      toast("Match plan saved");
    } catch(e) { toast(e.message, true); }
  };
}

async function renderClubs() {
  const seq = RENDER_SEQ;
  const app = $("#app");
  app.innerHTML = `<div class="card"><h2>Club directory</h2><div class="formgrid"><div><label>Find a club</label><input id="clubQuery" placeholder="Club, league or country"></div><div><button class="btn primary" id="clubSearchBtn">Search</button></div></div><div id="clubRows" class="empty">Loading clubs…</div></div><div id="clubDetail"></div>`;
  const search = async () => {
    const q = $("#clubQuery")?.value || "";
    const rowsBox = $("#clubRows");
    if (!rowsBox) return;
    rowsBox.innerHTML = '<div class="empty">Loading clubs…</div>';
    try {
      const rows = await api("/api/clubs?query=" + encodeURIComponent(q));
      if (seq !== RENDER_SEQ || !rowsBox.isConnected) return;
      rowsBox.innerHTML = `<div class="grid g3" style="margin-top:12px">${rows.slice(0,90).map(c => `
        <button class="btn" style="text-align:left;display:flex;align-items:center;gap:9px" onclick="viewClub('${jsq(c.name)}')">
          ${crest(c.logo)}<span><b>${esc(c.name)}</b><span class="tiny muted" style="display:block">${esc(c.league_name)} · ${esc(c.country)}</span></span></button>`).join("") || '<div class="empty">No clubs found.</div>'}</div>`;
    } catch(e) { rowsBox.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };
  $("#clubSearchBtn").onclick = search;
  $("#clubQuery").onkeydown = e => { if (e.key === "Enter") search(); };
  await search();
}
async function viewClub(name) {
  try {
    if (TAB !== "clubs") {
      TAB = "clubs";
      render();
    }
    const c = await api("/api/club?name=" + encodeURIComponent(name));
    if (TAB !== "clubs") return;
    const detail = $("#clubDetail");
    if (!detail) return;
    detail.innerHTML = `<div class="card">
      <div class="row">${crest(c.logo,"crest lg")}<div><h2 style="margin:0">${esc(c.name)}</h2><div class="muted small">${esc(c.league?.name || "No league")} · ${esc(c.personality)} · Elo ${c.elo}</div></div>
      <span class="pill ${c.squad_coverage==="limited"?"warn":"good"}">${c.squad_size} players · ${esc(c.squad_coverage)} data</span></div>
      <div class="stats"><div class="stat"><div class="k">Average overall</div><div class="v">${Number(c.avg_overall||0).toFixed(2)}</div></div><div class="stat"><div class="k">Squad size</div><div class="v">${c.squad_size}</div></div><div class="stat"><div class="k">League</div><div class="v">${esc(c.league?.name || "—")}</div></div><div class="stat"><div class="k">Team personality</div><div class="v" style="font-size:14px">${esc(c.personality)}</div></div></div>
      <h2 style="margin-top:18px">Squad</h2><table><thead><tr><th>Player</th><th>Pos</th><th>Age</th><th class="num">OVR</th><th>Personality</th></tr></thead><tbody>${(c.players||[]).map(p=>`<tr><td>${esc(p.name)}</td><td>${esc(p.position)}</td><td>${p.age}${p.age_estimated?"~":""}</td><td class="num">${Number(p.overall).toFixed(2)}</td><td>${esc(p.personality)}</td></tr>`).join("")}</tbody></table>
    </div>`;
    detail.scrollIntoView({behavior:"smooth",block:"start"});
  } catch(e) { toast(e.message,true); }
}

function renderAcademy() {
  const a = STATE.academy || {};
  const app = $("#app");
  app.innerHTML = `<div class="card">
    <div class="row" style="justify-content:space-between"><div><h2>Youth academy</h2><div class="muted small">Academy intake is fictional and locally generated because the bundled dataset has no youth-team records.</div></div><span class="pill">Next intake ${a.intake_in_days ?? 28} days</span></div>
    <div class="formgrid" style="margin:12px 0"><div><label>Academy manager</label><input id="academyManager" value="${esc(a.manager || "Unassigned")}"></div><div><button class="btn primary" id="appointAcademy">Appoint manager</button></div></div>
    <h2>Prospects</h2>${(a.prospects||[]).length ? `<table><thead><tr><th>Player</th><th>Pos</th><th>Age</th><th>Potential</th><th>Personality</th><th></th></tr></thead><tbody>${a.prospects.map(p=>`<tr><td><b>${esc(p.name)}</b></td><td>${esc(p.position)}</td><td>${p.age}</td><td>${p.potential}</td><td>${esc(p.personality)}</td><td><button class="btn small primary" onclick="promoteProspect('${jsq(p.name)}')">Promote</button></td></tr>`).join("")}</tbody></table>` : '<div class="empty">No youth prospects yet. Intake happens every 28 career days.</div>'}
  </div>`;
  $("#appointAcademy").onclick = async () => {
    try { await api("/api/academy/manager",{method:"POST",body:JSON.stringify({name:$("#academyManager").value})}); await reload(); toast("Academy manager appointed"); }
    catch(e) { toast(e.message,true); }
  };
}
async function promoteProspect(name) {
  try { await api("/api/academy/promote",{method:"POST",body:JSON.stringify({name})}); await reload(); toast(`${name} promoted to the first team`); }
  catch(e) { toast(e.message,true); }
}

function renderScouting() {
  const regions = Object.keys(STATE.logos?.leagues || {});
  const reports = STATE.scout_reports || [];
  $("#app").innerHTML = `<div class="card"><h2>Scouting network</h2>
    <div class="formgrid"><div><label>Region</label><select id="scoutRegion">${(STATE.countries||["England"]).map(c=>`<option ${c===STATE.scouting_region?"selected":""}>${esc(c)}</option>`).join("")}</select></div>
      <div><button class="btn primary" id="runScout">Send scouts</button></div></div>
    <div class="tiny muted" style="margin-top:8px">Scout reports show player age-data quality and estimated market value where source data is incomplete.</div>
    <div id="scoutOutput" style="margin-top:14px">${reports.length ? scoutReportHtml(reports[0]) : '<div class="empty">Choose a country and send the network out.</div>'}</div></div>`;
  $("#runScout").onclick = async () => {
    try {
      const region = $("#scoutRegion").value;
      const report = await api("/api/scout",{method:"POST",body:JSON.stringify({region})});
      $("#scoutOutput").innerHTML = scoutReportHtml(report);
      toast(`Scouted ${report.players_scanned} players in ${region}`);
    } catch(e) { toast(e.message,true); }
  };
}
function scoutReportHtml(report) {
  return `<h2>${esc(report.region)} · ${report.players_scanned} players</h2><table><thead><tr><th>Player</th><th>Club</th><th>Pos</th><th>Age</th><th class="num">OVR</th><th class="num">Value</th><th>Personality</th><th></th></tr></thead><tbody>${(report.shortlist||[]).map(p=>`<tr><td><b>${esc(p.name)}</b></td><td>${esc(p.club)}</td><td>${esc(p.position)}</td><td>${p.age}${p.age_estimated?"~":""}</td><td class="num">${p.overall}</td><td class="num">${money(p.value)}</td><td>${esc(p.personality)}</td><td><button class="btn small" onclick="viewClub('${jsq(p.club)}')">View club</button></td></tr>`).join("")}</tbody></table>`;
}

async function renderFixtures() {
  const app = $("#app");
  const seq = RENDER_SEQ;
  app.innerHTML = '<div class="card"><div class="empty">Loading fixtures…</div></div>';
  try {
    const fx = await api("/api/fixtures");
    const myClub = STATE?.manager?.club;
    const byMd = {};
    fx.forEach(f => (byMd[f.matchday] = byMd[f.matchday] || []).push(f));
    const card = el("div","card");
    card.innerHTML = `<h2>${esc(STATE?.league?.name || "League")} fixtures</h2>` +
      Object.keys(byMd).sort((a,b)=>a-b).map(md => `
        <div style="margin-top:12px"><div class="pill" style="margin-bottom:4px">Matchday ${md}</div>
        ${byMd[md].map(f => {
          const isMine = f.home === myClub || f.away === myClub;
          return `<div class="fixture" style="${isMine?"background:rgba(74,168,255,.07);border-radius:8px;padding-left:8px;padding-right:8px":""}">
            <div class="md">MD ${f.matchday}</div>
            <div class="h teamcell" style="justify-content:flex-end">${esc(f.home)} ${crest((STATE.logos.clubs||{})[f.home])}</div>
            <div class="v">v</div>
            <div class="teamcell">${crest((STATE.logos.clubs||{})[f.away])} ${esc(f.away)}</div>
          </div>`;
        }).join("")}</div>`).join("");
    if (seq !== RENDER_SEQ) return;
    app.innerHTML = "";
    app.appendChild(card);
  } catch(e) { if (seq === RENDER_SEQ) app.innerHTML = `<div class="card"><div class="empty">${esc(e.message)}</div></div>`; }
}

function renderLeague() {
  const app = $("#app");
  const table = STATE?.current_table || [];
  const card = el("div","card");
  card.innerHTML = `<div class="row" style="justify-content:space-between;margin-bottom:10px">
      <div class="row">${crest(STATE?.league?.logo, "crest lg")}<h2 style="margin:0">${esc(STATE?.league?.name || "League")}</h2></div>
      <span class="pill">${esc(STATE?.league?.country || "")}</span>
    </div>
    <table><thead><tr><th>#</th><th>Club</th><th class="num">P</th><th class="num">W</th><th class="num">D</th><th class="num">L</th><th class="num">GF</th><th class="num">GA</th><th class="num">GD</th><th class="num">Pts</th><th></th></tr></thead>
    <tbody>${table.map((r,i)=>`<tr>
      <td><span class="pos ${r.position<=4?"eur":r.position>=table.length-3?"down":""}">${r.position}</span></td>
      <td><div class="teamcell">${crest((STATE.logos.clubs||{})[r.team])}<b>${esc(r.team)}</b></div></td>
      <td class="num">${r.played}</td><td class="num">${r.won}</td><td class="num">${r.drawn}</td><td class="num">${r.lost}</td>
      <td class="num">${r.goals_for}</td><td class="num">${r.goals_against}</td><td class="num">${r.goal_difference>0?"+":""}${r.goal_difference}</td>
      <td class="num"><b>${r.points}</b></td><td>${formDots(r.form)}</td>
    </tr>`).join("")}</tbody></table>`;
  app.innerHTML = "";
  app.appendChild(card);
}

function renderInbox() {
  const app = $("#app");
  const card = el("div","card");
  card.innerHTML = `<h2>Inbox</h2>` + ((STATE?.inbox||[]).length ? STATE.inbox.map(m => `
    <div class="msg"><div class="row" style="justify-content:space-between"><span class="from">${esc(m.from)}</span><span class="tiny muted">${esc(STATE.season)}</span></div><div class="subj">${esc(m.subject)}</div><div class="body">${esc(m.body)}</div></div>`).join("") : '<div class="empty">No messages yet.</div>');
  app.innerHTML = "";
  app.appendChild(card);
}

function render() {
  if (!STATE) return;
  const seq = ++RENDER_SEQ;  // invalidate any in-flight async render
  $("#season").textContent = STATE.season || "—";
  $("#crumbs").innerHTML = `<b>${esc(STATE.manager.club)}</b><span class="muted">· ${esc(STATE.manager.name)}</span> · ${esc(STATE.date || "")}`;
  document.querySelectorAll(".nav").forEach(n => n.classList.toggle("active", n.dataset.tab === TAB));
  if (TAB === "dashboard") renderDashboard();
  else if (TAB === "day") renderDay();
  else if (TAB === "squad") renderSquad(seq);
  else if (TAB === "clubs") renderClubs();
  else if (TAB === "transfers") renderTransfers();
  else if (TAB === "tactics") renderTactics();
  else if (TAB === "academy") renderAcademy();
  else if (TAB === "scouting") renderScouting();
  else if (TAB === "fixtures") renderFixtures();
  else if (TAB === "league") renderLeague();
  else if (TAB === "inbox") renderInbox();
}

async function reload() {
  try {
    setLoading("Loading career state…");
    STATE = await api("/api/state", {}, "Fetching /api/state…");
    render();
    setStatus("Ready");
  } catch(e) {
    if (/no career/i.test(e.message)) {
      $("#crumbs").innerHTML = `<b>Deep career mode</b><span class="muted">· start a new career</span>`;
      $("#app").innerHTML = `<div class="card"><h2>Welcome to Game 27</h2><p class="muted">No active career found. Choose a club to begin.</p><div class="row" style="margin-top:10px"><button class="btn primary" id="openNew">Start new career</button></div></div>`;
      $("#openNew").onclick = () => showNewCareer();
      setStatus("No career loaded — choose a club");
      showNewCareer();
    } else {
      setStatus("Failed: " + e.message, "err");
      $("#app").innerHTML = `<div class="card"><h2>Could not load career</h2><div class="empty" style="text-align:left">
        <p><b>What failed:</b> ${esc(e.message)}</p>
        <p class="muted">The UI tried to fetch <code>/api/state</code>. Check that the Game 27 server is running on this port and was restarted after updates.</p>
        <p class="muted">Try: <code>python3 -m Game web --port 8127</code> from the football-sim folder, then refresh this page.</p>
      </div></div>`;
      toast(e.message, true);
    }
  }
}

function showNewCareer() {
  const wrap = el("div","overlay");
  const modal = el("div","card modal");
  modal.innerHTML = `
    <h2>Start a new career</h2>
    <p class="muted small">Take charge of any of the 428 real clubs across 24 leagues. Season 2026-27 squads, real crests, promotion and relegation, transfers, tactics and a living inbox.</p>
    <div class="formgrid" style="grid-template-columns:1fr 1fr">
      <div><label>Manager name</label><input id="mgr" value="Alex Morgan"></div>
      <div><label>Club</label><input id="clubSearch" placeholder="Type to search 428 clubs…" autocomplete="off"></div>
    </div>
    <div id="clubResults" style="max-height:260px;overflow:auto;margin-top:10px;border:1px solid var(--line);border-radius:10px" class="hidden"></div>
    <div class="row" style="margin-top:14px;justify-content:flex-end">
      <button class="btn ghost" id="cancelNew">Cancel</button>
      <button class="btn primary" id="startNew">Start career</button>
    </div>
  `;
  wrap.appendChild(modal);
  document.body.appendChild(wrap);
  $("#cancelNew").onclick = () => wrap.remove();
  let selected = null;
  const results = $("#clubResults");
  $("#clubSearch").addEventListener("input", async (e) => {
    const q = e.target.value.trim();
    if (q.length < 2) { results.classList.add("hidden"); results.innerHTML = ""; return; }
    results.classList.remove("hidden");
    results.innerHTML = '<div class="empty"><span class="spin" style="display:inline-block;vertical-align:middle;margin-right:8px"></span>Fetching clubs…</div>';
    try {
      const clubs = await api("/api/clubs?query=" + encodeURIComponent(q), {}, "Fetching /api/clubs…");
      // only render if query is still current
      if (($("#clubSearch")?.value || "").trim() !== q) return;
      results.innerHTML = clubs.slice(0,40).map(cl => `<div class="row clubpick" data-name="${esc(cl.name)}" data-league="${esc(cl.league_name)}" style="padding:8px 10px;border-bottom:1px solid var(--line);cursor:pointer"><span class="crest sm" style="display:inline-block">${crest(cl.logo)}</span><div style="flex:1"><b>${esc(cl.name)}</b><div class="tiny muted">${esc(cl.league_name)} · ${esc(cl.country)}</div></div><span class="pill">${cl.elo}</span></div>`).join("") || '<div class="empty">No clubs found.</div>';
      results.querySelectorAll('.clubpick').forEach(row => {
        row.addEventListener('mouseenter', () => row.style.background='#16243d');
        row.addEventListener('mouseleave', () => row.style.background='transparent');
        row.addEventListener('click', () => selectClub(row.dataset.name || '', row.dataset.league || ''));
      });
    } catch(err) {
      results.innerHTML = `<div class="empty">Could not load clubs: ${esc(err.message)}</div>`;
      toast(err.message, true);
    }
  });
  window.selectClub = (name, league) => {
    selected = name;
    $("#clubSearch").value = name;
    results.classList.add("hidden");
    toast(`Selected ${name} (${league})`);
  };
  $("#startNew").onclick = async () => {
    const manager = $("#mgr").value.trim() || "Alex Morgan";
    const club = selected || $("#clubSearch").value.trim();
    if (!club) { toast("Choose a club first", true); return; }
    const btn = $("#startNew");
    btn.disabled = true; btn.textContent = "Creating career…";
    setStatus("Creating career (loading real squads)…", "busy");
    try {
      await api("/api/new", {method:"POST", body:JSON.stringify({manager, club, seed:2027})}, "Creating career /api/new…");
      wrap.remove();
      await reload();
      toast(`Welcome to ${club}`);
    } catch(e) {
      toast(e.message, true);
      setStatus("Create career failed: " + e.message, "err");
    } finally {
      btn.disabled = false; btn.textContent = "Start career";
    }
  };
}

document.querySelectorAll(".nav").forEach(n => n.onclick = () => { TAB = n.dataset.tab; render(); });
$("#nextDayBtn").onclick = () => STATE ? nextDay() : showNewCareer();
window.nextDay = nextDay;
window.skipToMatch = skipToMatch;
window.simulateSeason = simulateSeason;
window.doAction = doAction;
window.openMatch = openMatch;
window.negotiate = negotiate;
window.requestTransfer = requestTransfer;
window.signPlayer = signPlayer;
window.sellListed = sellListed;
window.unlist = unlist;
window.loanOut = loanOut;
window.loanIn = loanIn;
window.listPlayer = listPlayer;
window.sellPlayer = sellPlayer;
window.acceptJob = acceptJob;

reload();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    # Keep-alive: the page, its API calls and its crests reuse connections.
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        pass

    def _serve_index(self) -> None:
        _write_body(
            self,
            200,
            INDEX_HTML.encode("utf-8"),
            "text/html; charset=utf-8",
            cache_control="no-store",
        )

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        query = _query(self)
        try:
            if path == "/":
                self._serve_index()
            elif path.startswith("/assets/"):
                if not _serve_asset(self, path):
                    _json(self, 404, {"error": "asset not found"})
            elif path == "/api/state":
                with LOCK:
                    career = STATE.get("career")
                    if career is None:
                        _json(self, 404, {"error": "no career loaded"})
                    else:
                        _json(self, 200, career.dashboard())
            elif path == "/api/squad":
                with LOCK:
                    _json(self, 200, _career().squad())
            elif path == "/api/fixtures":
                with LOCK:
                    _json(self, 200, _career().fixtures())
            elif path == "/api/day":
                with LOCK:
                    _json(self, 200, _career().day_view())
            elif path == "/api/market":
                with LOCK:
                    _json(self, 200, _career().market_view())
            elif path == "/api/club":
                with LOCK:
                    _json(self, 200, _career().club_view(query.get("name", "")))
            elif path == "/api/academy":
                with LOCK:
                    _json(self, 200, _career().academy_view())
            elif path == "/api/scouting":
                with LOCK:
                    career = _career()
                    _json(self, 200, {
                        "region": career.scouting_region,
                        "reports": career.scout_reports[:10],
                    })
            elif path == "/api/forecast":
                with LOCK:
                    _json(self, 200, _career().forecast())
            elif path == "/api/match":
                with LOCK:
                    match_id = query.get("id", "")
                    match = next((row for row in _career().matches if row.get("id") == match_id), None)
                    if match is None:
                        _json(self, 404, {"error": "match not found"})
                    else:
                        _json(self, 200, match)
            elif path == "/api/search":
                with LOCK:
                    rows = _career().search_players(
                        query=query.get("q", ""),
                        position=query.get("position", ""),
                        max_value=int(query["max_value"]) if query.get("max_value") else None,
                    )
                    _json(self, 200, rows)
            elif path == "/api/clubs":
                needle = query.get("query", "").strip().lower()
                with LOCK:
                    career = STATE.get("career")
                if career is None:
                    rows = _club_catalog()
                    if needle:
                        rows = [
                            r for r in rows
                            if needle in str(r["name"]).lower()
                            or needle in str(r.get("country", "")).lower()
                            or needle in str(r.get("league_name", "")).lower()
                        ]
                else:
                    rows = []
                    for league in career.world._sorted_leagues():
                        for name in league.teams:
                            if needle and needle not in name.lower() and needle not in league.country.lower() and needle not in career.league_names.get(league.id, league.name).lower():
                                continue
                            rows.append(
                                {
                                    "name": name,
                                    "country": league.country,
                                    "league_id": league.id,
                                    "league_name": career.league_names.get(league.id, league.name),
                                    "elo": round(career.world.teams[name].elo),
                                    "logo": career.club_logos.get(name),
                                }
                            )
                    rows.sort(key=lambda r: (-int(r["elo"]), str(r["name"])))
                _json(self, 200, rows[:200])
            else:
                _json(self, 404, {"error": "not found"})
        except Exception as exc:  # pragma: no cover - defensive
            _json(self, 400, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        payload = _read_json(self)
        try:
            if path == "/api/new":
                with LOCK:
                    club = str(payload.get("club", "")).strip()
                    career = ManagerCareer.create(
                        manager_name=str(payload.get("manager", "Manager")),
                        club_name=club,
                        seed=int(payload.get("seed", 2027)),
                    )
                    STATE["career"] = career
                    _autosave(career)
                    _json(self, 200, career.dashboard())
            elif path == "/api/advance":
                with LOCK:
                    career = _career()
                    reports = career.advance(
                        seasons=int(payload.get("seasons", 1)),
                        transfers=bool(payload.get("transfers", True)),
                    )
                    _autosave(career)
                    _json(self, 200, {"season": career.season, "reports": reports})
            elif path == "/api/day":
                with LOCK:
                    career = _career()
                    result = career.advance_day()
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/action":
                with LOCK:
                    career = _career()
                    result = career.daily_action(str(payload.get("kind", "")), str(payload.get("focus", "")))
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/academy/manager":
                with LOCK:
                    career = _career()
                    result = career.appoint_academy_manager(str(payload.get("name", "")))
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/academy/promote":
                with LOCK:
                    career = _career()
                    result = career.promote_prospect(str(payload.get("name", "")))
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/scout":
                with LOCK:
                    career = _career()
                    career.set_scouting_region(str(payload.get("region", career.scouting_region)))
                    result = career.scouting_view(str(payload.get("region", career.scouting_region)))
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/request":
                with LOCK:
                    career = _career()
                    result = career.request_transfer(
                        str(payload["player"]),
                        str(payload["from_club"]),
                        int(payload.get("fee", 0)),
                    )
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/negotiate":
                with LOCK:
                    career = _career()
                    result = career.respond_offer(
                        str(payload.get("id", "")),
                        str(payload.get("action", "")),
                        payload.get("fee"),
                    )
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/list":
                with LOCK:
                    career = _career()
                    result = career.list_player(
                        str(payload["player"]),
                        str(payload.get("listing_type", "transfer")),
                        payload.get("asking_price"),
                    )
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/unlist":
                with LOCK:
                    career = _career()
                    result = career.unlist_player(str(payload["player"]))
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/loan-in":
                with LOCK:
                    career = _career()
                    result = career.loan_in(
                        str(payload["player"]),
                        str(payload["from_club"]),
                        int(payload.get("weeks", 8)),
                        int(payload.get("fee", 0)),
                    )
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/loan-out":
                with LOCK:
                    career = _career()
                    result = career.loan_out(
                        str(payload["player"]),
                        str(payload["to_club"]),
                        int(payload.get("weeks", 8)),
                    )
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/lineup":
                with LOCK:
                    career = _career()
                    result = career.set_lineup(list(payload.get("players", [])))
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/sign":
                with LOCK:
                    career = _career()
                    record = career.sign_player(str(payload["player"]), str(payload["from_club"]))
                    _autosave(career)
                    _json(self, 200, record)
            elif path == "/api/sell":
                with LOCK:
                    career = _career()
                    record = career.sell_player(str(payload["player"]), payload.get("to_club"))
                    _autosave(career)
                    _json(self, 200, record)
            elif path == "/api/tactics":
                with LOCK:
                    career = _career()
                    result = career.set_tactics(str(payload.get("formation", "4-3-3")), str(payload.get("mentality", "Balanced")))
                    _autosave(career)
                    _json(self, 200, result)
            elif path == "/api/job":
                with LOCK:
                    career = _career()
                    result = career.accept_job(str(payload["club"]))
                    _autosave(career)
                    _json(self, 200, result)
            else:
                _json(self, 404, {"error": "not found"})
        except Exception as exc:  # pragma: no cover - defensive
            _json(self, 400, {"error": str(exc)})


def create_server(host: str = "127.0.0.1", port: int = 8127) -> ThreadingHTTPServer:
    save = Path(STATE["save"])
    if save.exists():
        try:
            STATE["career"] = ManagerCareer.load(save, seed=2027)
        except Exception:
            STATE["career"] = None
    return ThreadingHTTPServer((host, port), Handler)


def serve(host: str = "127.0.0.1", port: int = 8127, open_browser: bool = False) -> None:
    try:
        server = create_server(host, port)
    except OSError as exc:
        print(
            f"Could not start on http://{host}:{port} ({exc}). "
            "Another server may already be using that port; pass --port to choose another."
        )
        return
    url = f"http://{host}:{port}"
    print(f"Game 27 career UI: {url}")
    if open_browser:
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
