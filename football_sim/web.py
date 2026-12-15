from __future__ import annotations

import gzip
import json
import shutil
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .data.csv_source import attach_players, build_team_name_map, load_matches_csv, load_teams_csv
from .data.models import Team
from .data.sample import build_sample_teams
from .ratings.models import DixonColesModel, PoissonModel
from .sim.match import MatchSimulator
from .sim.playbyplay import PlayByPlaySimulator
from .sim.season import SeasonSimulator
from .sim.tournament import KnockoutSimulator
from .utils.rng import make_rng

# Reuse the local crest manifests bundled with the Game manager UI.
try:
    from Game.logos import CLUB_LOGOS, LEAGUE_LOGOS
except Exception:  # pragma: no cover - optional in isolated installs
    CLUB_LOGOS, LEAGUE_LOGOS = {}, {}


def _crest_url(name: str) -> str | None:
    rel = CLUB_LOGOS.get(name)
    return f"/assets/logos/{rel.lstrip('/')}" if rel else None


def _league_logo_url(league_id: str) -> str | None:
    rel = LEAGUE_LOGOS.get(league_id)
    return f"/assets/logos/{rel.lstrip('/')}" if rel else None


def _team_payload(team: Team) -> dict[str, Any]:
    return {
        "name": team.name,
        "attack": team.attack,
        "defense": team.defense,
        "elo": team.elo,
        "squad_size": len(team.players),
        "logo": _crest_url(team.name),
    }


def _logos_for_names(names: list[str] | set[str]) -> dict[str, str | None]:
    return {name: _crest_url(name) for name in names}


def _load_teams_payload(payload: dict[str, Any]) -> list[Team]:
    league = payload.get("league")
    competition = payload.get("competition")
    data_dir = payload.get("data_dir")
    teams_csv = payload.get("teams_csv")
    players_csv = payload.get("players_csv")
    if league and competition:
        raise ValueError("choose either league or competition, not both")
    if league:
        from .data.packs import load_pack, resolve_pack
        teams, _matches, _meta = load_pack("league", league, data_dir)
        if not payload.get("matches_csv"):
            p = resolve_pack("league", league, data_dir) / "matches.csv"
            if p.exists():
                payload["matches_csv"] = str(p)
    elif competition:
        from .data.packs import load_pack, resolve_pack
        teams, _matches, _meta = load_pack("competition", competition, data_dir)
        if not payload.get("matches_csv"):
            p = resolve_pack("competition", competition, data_dir) / "matches.csv"
            if p.exists():
                payload["matches_csv"] = str(p)
    elif teams_csv:
        teams_path = Path(teams_csv)
        if not players_csv:
            candidate = teams_path.with_name("players.csv")
            players_csv = str(candidate) if candidate.exists() else None
        teams = load_teams_csv(teams_csv, players_csv)
    else:
        teams = build_sample_teams()

    if (league or competition or teams_csv) and players_csv:
        from .data.csv_source import load_players_csv
        squads = load_players_csv(players_csv)
        attach_players(teams, squads)

    state = payload.get("state")
    if state:
        from .cli import _apply_state_file
        teams = _apply_state_file(teams, state)
    return teams


def _build_model_payload(payload: dict[str, Any], teams: list[Team]):
    model_path = payload.get("model")
    matches_csv = payload.get("matches_csv")
    if model_path:
        return DixonColesModel.from_dict(json.loads(Path(model_path).read_text(encoding="utf-8")))
    if matches_csv:
        matches = load_matches_csv(matches_csv, build_team_name_map(teams))
        if matches:
            return DixonColesModel.fit(
                matches,
                elo={team.name: team.elo for team in teams},
                elo_weight=float(payload.get("elo_weight", 0.25)),
            )
    return PoissonModel({t.name: t for t in teams})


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
    """Send ``body``, compressing larger payloads when the client allows it."""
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
    handler.send_header("Access-Control-Allow-Origin", "*")
    if cache_control:
        handler.send_header("Cache-Control", cache_control)
    handler.end_headers()
    handler.wfile.write(body)


def _json(handler: BaseHTTPRequestHandler, status: int, payload: Any) -> None:
    # Compact separators keep large payloads (season tables, careers) small;
    # the browser does not need pretty-printed JSON.
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _write_body(handler, status, body, "application/json; charset=utf-8", cache_control="no-store")


LOGO_ASSETS_DIR = Path(__file__).resolve().parent.parent / "Game" / "assets" / "logos"


def _serve_logo_asset(handler: BaseHTTPRequestHandler, url_path: str) -> bool:
    suffix = url_path[len("/assets/"):]
    candidate = (LOGO_ASSETS_DIR / suffix).resolve()
    if not candidate.is_relative_to(LOGO_ASSETS_DIR.resolve()) or not candidate.is_file():
        return False
    content_types = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".svg": "image/svg+xml", ".gif": "image/gif",
        ".json": "application/json; charset=utf-8",
    }
    body = candidate.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", content_types.get(candidate.suffix.lower(), "application/octet-stream"))
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "public, max-age=31536000, immutable")
    handler.end_headers()
    handler.wfile.write(body)
    return True


def _read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0") or 0)
    raw = handler.rfile.read(length) if length else b"{}"
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8"))


HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Football Sim</title>
  <style>
    :root { --bg:#0b1020; --panel:#141b2d; --panel2:#10172a; --text:#ecf2ff; --muted:#9fb0d0; --accent:#6ee7b7; --accent2:#60a5fa; --danger:#f87171; --line:#26314d; }
    * { box-sizing:border-box; }
    body { margin:0; font-family: Inter, system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background:linear-gradient(180deg,#0b1020,#0f172a); color:var(--text); }
    .wrap { max-width:1200px; margin:0 auto; padding:16px; }
    h1 { margin:0 0 4px; font-size:28px; }
    .sub { color:var(--muted); margin-bottom:16px; }
    .grid { display:grid; grid-template-columns: 320px 1fr; gap:16px; }
    .panel { background:rgba(20,27,45,.95); border:1px solid var(--line); border-radius:14px; padding:14px; box-shadow:0 10px 30px rgba(0,0,0,.2); }
    .panel h2 { margin:0 0 10px; font-size:16px; color:#dbe7ff; }
    label { display:block; font-size:12px; color:var(--muted); margin:10px 0 4px; }
    input, select, button, textarea { width:100%; padding:10px 12px; border-radius:10px; border:1px solid #33415f; background:#0d1426; color:var(--text); }
    button { cursor:pointer; background:linear-gradient(135deg,#1f8f6a,#2563eb); border:none; font-weight:700; margin-top:12px; }
    button.secondary { background:#1b243a; border:1px solid #34405e; }
    .row { display:flex; gap:8px; } .row > * { flex:1; }
    .tabs { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px; }
    .tab { padding:8px 12px; border-radius:999px; background:#18213a; border:1px solid #2d3857; color:var(--muted); cursor:pointer; }
    .tab.active { background:#1f3a5f; color:white; border-color:#4d7dc2; }
    .hidden { display:none; }
    .cards { display:grid; grid-template-columns: repeat(auto-fit,minmax(160px,1fr)); gap:10px; margin-bottom:12px; }
    .card { background:var(--panel2); border:1px solid var(--line); border-radius:12px; padding:12px; }
    .k { color:var(--muted); font-size:12px; } .v { font-size:22px; font-weight:800; margin-top:4px; }
    table { width:100%; border-collapse:collapse; font-size:13px; }
    th, td { padding:8px 6px; border-bottom:1px solid #24304a; text-align:left; vertical-align:top; }
    th { color:#bfd0ef; position:sticky; top:0; background:#141b2d; }
    .muted { color:var(--muted); }
    .pill { display:inline-block; padding:2px 8px; border-radius:999px; background:#1a2742; color:#b9d7ff; font-size:12px; }
    .two { display:grid; grid-template-columns:1fr 1fr; gap:12px; }
    .events { max-height:420px; overflow:auto; border:1px solid var(--line); border-radius:10px; }
    .event { padding:8px 10px; border-bottom:1px solid #22304a; display:flex; gap:10px; }
    .minute { width:42px; color:#93c5fd; font-weight:700; }
    pre { white-space:pre-wrap; word-break:break-word; background:#0d1426; padding:10px; border-radius:10px; border:1px solid var(--line); max-height:320px; overflow:auto; }
    .footer { margin-top:12px; color:var(--muted); font-size:12px; }
    @media (max-width: 900px) { .grid, .two { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <div class="wrap">
    <h1>⚽ Football Sim</h1>
    <div class="sub">Match forecasts, play-by-play, season projections, player progression, and an optional multi-season career world (local engine).</div>

    <div class="grid">
      <div class="panel">
        <h2>Setup</h2>
        <label>League / competition pack</label>
        <select id="packSelect"><option value="">Custom / demo</option></select>
        <div class="row"><button class="secondary" onclick="loadPacks()" style="margin-top:0">Refresh packs</button><button class="secondary" onclick="usePack()" style="margin-top:0">Use pack</button></div>
        <label>Teams CSV (optional)</label>
        <input id="teamsCsv" placeholder="data/teams.csv" />
        <label>Players CSV (optional)</label>
        <input id="playersCsv" placeholder="data/players.csv" />
        <label>Matches CSV (optional, fits model)</label>
        <input id="matchesCsv" placeholder="data/matches.csv" />
        <label>Elo prior weight (0-1, 0 disables)</label>
        <input id="eloWeight" type="number" value="0.25" step="0.05" min="0" max="1" />
        <label>Model JSON (optional)</label>
        <input id="modelPath" placeholder="model.json" />
        <label>Season state JSON (optional)</label>
        <input id="statePath" placeholder="season_state.json" />
        <div class="row">
          <div><label>Seed</label><input id="seed" type="number" value="42" /></div>
          <div><label>Simulations</label><input id="sims" type="number" value="2000" /></div>
        </div>
        <button class="secondary" onclick="loadTeams()">Load teams</button>
        <div id="teamStatus" class="footer">Using built-in demo teams until you load data.</div>
      </div>

      <div class="panel">
        <div class="tabs">
          <div class="tab active" data-tab="match" onclick="showTab('match')">Match</div>
          <div class="tab" data-tab="play" onclick="showTab('play')">Play-by-play</div>
          <div class="tab" data-tab="season" onclick="showTab('season')">Season</div>
          <div class="tab" data-tab="cup" onclick="showTab('cup')">Cup</div>
          <div class="tab" data-tab="career" onclick="showTab('career')">Career</div>
        </div>

        <div id="tab-match">
          <div class="row">
            <div><label>Home team</label><select id="homeTeam"></select></div>
            <div><label>Away team</label><select id="awayTeam"></select></div>
          </div>
          <button onclick="runMatch()">Forecast match</button>
        </div>

        <div id="tab-play" class="hidden">
          <div class="row">
            <div><label>Home team</label><select id="playHome"></select></div>
            <div><label>Away team</label><select id="playAway"></select></div>
          </div>
          <label><input type="checkbox" id="allEvents" style="width:auto; margin-right:8px;">Show all events</label>
          <button onclick="runPlay()">Simulate match</button>
        </div>

        <div id="tab-season" class="hidden">
          <div class="row">
            <div><label>Season sims</label><input id="seasonSims" type="number" value="150" /></div>
            <div><label>Mode</label><select id="seasonMode"><option value="fast">Fast (recommended)</option><option value="progression">Play-by-play + progression (slow)</option></select></div>
          </div>
          <div class="row">
            <div><label>Top N</label><input id="topN" type="number" value="4" /></div>
            <div><label>Relegation N</label><input id="relN" type="number" value="3" /></div>
          </div>
          <label>Save state to (optional)</label><input id="saveState" placeholder="season_state.json" />
          <button onclick="runSeason()">Run season</button>
          <div class="footer">Same seed + inputs = identical results. More season sims = steadier probabilities.</div>
        </div>

        <div id="tab-cup" class="hidden">
          <div class="row">
            <div><label>Cup sims</label><input id="cupSims" type="number" value="500" /></div>
            <div><label>Draw</label><select id="cupSeeded"><option value="random">Random draw</option><option value="seeded">Seeded/order kept</option></select></div>
          </div>
          <label>Teams (comma-separated, optional)</label>
          <input id="cupTeams" placeholder="Leave empty for all loaded teams" />
          <button onclick="runCup()">Run cup</button>
        </div>

        <div id="tab-career" class="hidden">
          <div class="row">
            <div><label>Countries (comma-separated, empty = all)</label><input id="careerCountries" placeholder="England,Spain" /></div>
            <div><label>Seasons to advance</label><input id="careerSeasons" type="number" value="1" min="1" /></div>
          </div>
          <div class="row">
            <div><label>Transfer activity (0-1)</label><input id="careerActivity" type="number" value="0.1" step="0.05" min="0" max="1" /></div>
            <div><label>Temporary transfers</label><label style="margin-top:0"><input type="checkbox" id="careerTransfers" style="width:auto;margin-right:8px" />Enable</label></div>
          </div>
          <div class="row">
            <button onclick="startCareer()">Start / reset career</button>
            <button onclick="advanceCareer()">Advance season(s)</button>
          </div>
          <div class="footer">Every league promotes and relegates together, including play-offs. Temporary transfers change squad quality and club Elo, so they affect later seasons. Same seed + inputs = identical career. The bundled data packs are never modified.</div>
        </div>

        <div id="error" class="footer" style="color: #fca5a5;"></div>
      </div>
    </div>

    <div style="height:16px"></div>
    <div class="panel">
      <h2>Result</h2>
      <div id="output" class="muted">Run a simulation to see results.</div>
    </div>
  </div>

<script>
let teams = [];
function showTab(name) {
  for (const el of document.querySelectorAll('.tab')) el.classList.toggle('active', el.dataset.tab === name);
  for (const id of ['match','play','season','cup','career']) document.getElementById('tab-'+id).classList.toggle('hidden', id !== name);
}
function val(id){ return document.getElementById(id).value; }
function num(id){ const v = val(id); return v === '' ? null : Number(v); }
function selectedPack() {
  const v = val('packSelect');
  if (!v) return {};
  const [kind, id] = v.split(':',2);
  if (kind === 'league') return {league:id, competition:null};
  if (kind === 'competition') return {competition:id, league:null};
  return {};
}
function basePayload() {
  const p = selectedPack();
  return { ...p, teams_csv: val('teamsCsv')||null, players_csv: val('playersCsv')||null, matches_csv: val('matchesCsv')||null, model: val('modelPath')||null, state: val('statePath')||null, seed: num('seed'), elo_weight: num('eloWeight') ?? 0.25 };
}
async function api(path, body) {
  const res = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || 'Request failed');
  return data;
}
function setError(msg=''){ document.getElementById('error').textContent = msg; }
function esc(s){ return String(s ?? '').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'); }
function pct(x){ return (x*100).toFixed(1) + '%'; }
function crest(url, size=22){
  if (!url) return `<span style="display:inline-block;width:${size}px;height:${size}px;border-radius:6px;background:#1b2542;border:1px solid #36436f;vertical-align:middle"></span>`;
  return `<img src="${esc(url)}" alt="" loading="lazy" style="width:${size}px;height:${size}px;object-fit:contain;background:#fff;border-radius:6px;padding:2px;vertical-align:middle" onerror="this.style.visibility='hidden'">`;
}
function teamCell(name, logo){ return `<div style="display:flex;align-items:center;gap:8px">${crest(logo)}<span>${esc(name)}</span></div>`; }
const LOGOS = {};
function rememberLogos(items){ for (const t of (items||[])) { if (t && t.name && t.logo) LOGOS[t.name]=t.logo; } }
function logoFor(name, fallback){ return (fallback && fallback[name]) || LOGOS[name] || null; }
function fillSelects() {
  const ids = ['homeTeam','awayTeam','playHome','playAway'];
  for (const id of ids) {
    const sel = document.getElementById(id);
    sel.innerHTML = teams.map((t,i)=>`<option value="${esc(t.name)}">${esc(t.name)}</option>`).join('');
  }
  if (teams[1]) { document.getElementById('awayTeam').value = teams[1].name; document.getElementById('playAway').value = teams[1].name; }
}
async function loadPacks() {
  setError('');
  try {
    const data = await api('/api/packs', {});
    const sel = document.getElementById('packSelect');
    const opts = ['<option value="">Custom / demo</option>'];
    for (const l of (data.leagues||[])) opts.push(`<option value="league:${esc(l.id)}">League: ${esc(l.name)} (${esc(l.country||'')}${l.level?` L${l.level}`:''}, ${l.teams} teams)</option>`);
    for (const c of (data.competitions||[])) opts.push(`<option value="competition:${esc(c.id)}">Competition: ${esc(c.name)} (${c.teams} teams)</option>`);
    sel.innerHTML = opts.join('');
    document.getElementById('teamStatus').textContent = `Loaded ${(data.leagues||[]).length} league packs and ${(data.competitions||[]).length} competitions.`;
  } catch(e) { setError(e.message); }
}
async function usePack() {
  document.getElementById('teamsCsv').value = '';
  document.getElementById('playersCsv').value = '';
  await loadPacks(); loadTeams();
}
async function loadTeams() {
  setError('');
  try {
    const data = await api('/api/teams', basePayload());
    teams = data.teams;
    rememberLogos(teams);
    fillSelects();
    const p = selectedPack();
    const label = p.league ? `league ${p.league}` : (p.competition ? `competition ${p.competition}` : 'custom/demo');
    document.getElementById('teamStatus').textContent = `Loaded ${teams.length} teams (${label}).`;
    renderTeams(data.teams);
  } catch(e) { setError(e.message); }
}
function renderTeams(list) {
  const rows = list.map(t=>`<tr><td>${teamCell(t.name, t.logo)}</td><td>${Number(t.attack).toFixed(2)}</td><td>${Number(t.defense).toFixed(2)}</td><td>${Math.round(t.elo)}</td><td>${t.squad_size}</td></tr>`).join('');
  document.getElementById('output').innerHTML = `<div class="cards"><div class="card"><div class="k">Teams</div><div class="v">${list.length}</div></div></div><table><thead><tr><th>Team</th><th>Attack</th><th>Defense</th><th>Elo</th><th>Squad</th></tr></thead><tbody>${rows}</tbody></table>`;
}
async function runMatch(){
  setError('');
  try {
    const body = {...basePayload(), home: val('homeTeam'), away: val('awayTeam'), sims: num('sims') ?? 2000};
    const data = await api('/api/match', body);
    const f = data.forecast;
    const top = f.top_scorelines.map(s=>`<tr><td>${esc(s.score)}</td><td>${pct(s.probability)}</td></tr>`).join('');
    const mc = data.monte_carlo;
    document.getElementById('output').innerHTML = `
      <div class="cards">
        <div class="card"><div class="k">Home win</div><div class="v">${pct(f.home_win)}</div></div>
        <div class="card"><div class="k">Draw</div><div class="v">${pct(f.draw)}</div></div>
        <div class="card"><div class="k">Away win</div><div class="v">${pct(f.away_win)}</div></div>
        <div class="card"><div class="k">Expected goals</div><div class="v">${f.expected_home_goals.toFixed(2)} - ${f.expected_away_goals.toFixed(2)}</div></div>
      </div>
      <div class="two">
        <div><h3>Most likely scorelines</h3><table><thead><tr><th>Score</th><th>Prob</th></tr></thead><tbody>${top}</tbody></table></div>
        <div><h3>Summary</h3>
          <p><span class="pill">Over 2.5</span> ${pct(f.over_2_5)}</p>
          <p><span class="pill">BTTS</span> ${pct(f.both_teams_score)}</p>
          ${mc ? `<p class="muted">Monte Carlo (${mc.simulations}): ${pct(mc.home_win)} / ${pct(mc.draw)} / ${pct(mc.away_win)} | avg goals ${mc.average_home_goals.toFixed(2)}-${mc.average_away_goals.toFixed(2)}</p>` : ''}
        </div>
      </div>`;
  } catch(e){ setError(e.message); }
}
function renderEvents(events, allEvents){
  const interesting = new Set(['goal','red_card','yellow_card','half_time','full_time','injury','substitution','stoppage_time']);
  const list = (events||[]).filter(e => allEvents || interesting.has(e.kind) || (e.kind==='shot' && e.detail==='Big chance'));
  return `<div class="events">${list.map(e=>`<div class="event"><div class="minute">${e.minute}'</div><div><strong>${esc(e.kind)}</strong> <span class="muted">${esc(e.team||'')}</span> ${e.player?`<span>${esc(e.player)}</span>`:''} ${e.detail?`<span class="muted">— ${esc(e.detail)}</span>`:''} ${e.xg!=null && e.kind==='goal'?`<span class="muted">(xG ${Number(e.xg).toFixed(2)})</span>`:''}</div></div>`).join('') || '<div class="event"><div>No events</div></div>'}</div>`;
}
async function runPlay(){
  setError('');
  try {
    const body = {...basePayload(), home: val('playHome'), away: val('playAway')};
    const data = await api('/api/play', body);
    const r = data.result;
    const s = r.stats || {};
    const home = r.home, away = r.away;
    const statRows = [
      ['Possession', `${s.possession?.[home] ?? 0}%`, `${s.possession?.[away] ?? 0}%`],
      ['Shots', s.shots?.[home]??0, s.shots?.[away]??0],
      ['On target', s.shots_on_target?.[home]??0, s.shots_on_target?.[away]??0],
      ['xG', Number(s.xg?.[home]??0).toFixed(2), Number(s.xg?.[away]??0).toFixed(2)],
      ['Corners', s.corners?.[home]??0, s.corners?.[away]??0],
      ['Yellow/Red', `${s.yellow_cards?.[home]??0}/${s.red_cards?.[home]??0}`, `${s.yellow_cards?.[away]??0}/${s.red_cards?.[away]??0}`],
      ['Subs', s.substitutions?.[home]??0, s.substitutions?.[away]??0],
      ['Injuries', s.injuries?.[home]??0, s.injuries?.[away]??0],
    ].map(rw=>`<tr><td>${esc(rw[0])}</td><td>${esc(rw[1])}</td><td>${esc(rw[2])}</td></tr>`).join('');
    const motm = s.man_of_the_match;
    const playerBlock = [home, away].map(team => {
      const players = (s.players?.[team] || []).slice(0,8);
      const rows = players.map(p=>`<tr><td>${esc(p.name)}</td><td>${esc(p.position)}</td><td>${p.minutes}</td><td>${p.goals}</td><td>${p.assists}</td><td>${p.yellow_cards}</td><td>${p.red_cards}</td><td>${Number(p.rating).toFixed(1)}</td></tr>`).join('');
      return `<div><h3>${esc(team)} notable players</h3><table><thead><tr><th>Name</th><th>Pos</th><th>Min</th><th>G</th><th>A</th><th>YC</th><th>RC</th><th>Rat</th></tr></thead><tbody>${rows || '<tr><td colspan="8" class="muted">No player stats</td></tr>'}</tbody></table></div>`;
    }).join('');
    document.getElementById('output').innerHTML = `
      <div class="cards">
        <div class="card"><div class="k">Score</div><div class="v">${esc(home)} ${r.home_goals}-${r.away_goals} ${esc(away)}</div></div>
        <div class="card"><div class="k">Man of the match</div><div class="v" style="font-size:18px">${motm ? `${esc(motm.name)} <span class="muted">(${esc(motm.team)})</span>` : '—'}</div></div>
      </div>
      <div class="two">
        <div><h3>Match stats</h3><table><thead><tr><th>Stat</th><th>${esc(home)}</th><th>${esc(away)}</th></tr></thead><tbody>${statRows}</tbody></table></div>
        <div><h3>Key events</h3>${renderEvents(r.events, document.getElementById('allEvents').checked)}</div>
      </div>
      <div class="two" style="margin-top:12px;">${playerBlock}</div>`;
  } catch(e){ setError(e.message); }
}
async function runSeason(){
  setError('');
  try {
    const body = {...basePayload(), sims: num('seasonSims') ?? 500, top_n: num('topN') ?? 4, relegation_n: num('relN') ?? 3, fast: val('seasonMode')==='fast', save_state: val('saveState')||null};
    const data = await api('/api/season', body);
    const season = data.sample_season;
    const logos = data.logos || {};
    const tableRows = (season.table||[]).map((r,i)=>`<tr><td>${i+1}</td><td>${teamCell(r.team, logoFor(r.team, logos))}</td><td>${r.played}</td><td>${r.won}</td><td>${r.drawn}</td><td>${r.lost}</td><td>${r.goals_for}</td><td>${r.goals_against}</td><td>${r.goal_difference}</td><td>${r.points}</td><td>${esc(r.form||'')}</td></tr>`).join('');
    const projRows = (data.projections||[]).map((p,i)=>`<tr><td>${i+1}</td><td>${teamCell(p.team, logoFor(p.team, logos))}</td><td>${pct(p.title_probability)}</td><td>${pct(p.top_n_probability)}</td><td>${pct(p.relegation_probability)}</td><td>${p.average_points.toFixed(1)}</td><td>${p.average_position.toFixed(1)}</td></tr>`).join('');
    const leaders = (season.player_stats||[]).filter(p=>p.goals>0 || p.assists>0).sort((a,b)=>b.goals-a.goals || b.assists-a.assists).slice(0,10);
    const leaderRows = leaders.map(p=>`<tr><td>${esc(p.name)}</td><td>${teamCell(p.team, logoFor(p.team, logos))}</td><td>${p.goals}</td><td>${p.assists}</td><td>${Number(p.average_rating||0).toFixed(2)}</td><td>${Number(p.form||0).toFixed(2)}</td><td>${Number(p.fitness||0).toFixed(2)}</td></tr>`).join('');
    document.getElementById('output').innerHTML = `
      <div class="cards">
        <div class="card"><div class="k">Champion (sample)</div><div class="v" style="font-size:20px">${esc(season.champion||'—')}</div></div>
        <div class="card"><div class="k">Projection sims</div><div class="v">${data.simulations||0}</div></div>
        <div class="card"><div class="k">Saved state</div><div class="v" style="font-size:16px">${esc(data.saved_state || 'no')}</div></div>
      </div>
      <h3>League table</h3>
      <table><thead><tr><th>#</th><th>Team</th><th>P</th><th>W</th><th>D</th><th>L</th><th>GF</th><th>GA</th><th>GD</th><th>Pts</th><th>Form</th></tr></thead><tbody>${tableRows}</tbody></table>
      <h3 style="margin-top:14px;">Projections</h3>
      <table><thead><tr><th>#</th><th>Team</th><th>Title</th><th>Top N</th><th>Releg</th><th>Avg pts</th><th>Avg pos</th></tr></thead><tbody>${projRows || '<tr><td colspan="7" class="muted">No projections (sims=0)</td></tr>'}</tbody></table>
      <h3 style="margin-top:14px;">Player leaders (progression)</h3>
      <table><thead><tr><th>Player</th><th>Team</th><th>G</th><th>A</th><th>Avg rat</th><th>Form</th><th>Fit</th></tr></thead><tbody>${leaderRows || '<tr><td colspan="7" class="muted">No player progression stats (fast mode or no players)</td></tr>'}</tbody></table>`;
  } catch(e){ setError(e.message); }
}
async function runCup(){
  setError('');
  try {
    const teamList = val('cupTeams').split(',').map(s=>s.trim()).filter(Boolean);
    const body = {...basePayload(), teams: teamList.length?teamList:null, sims: num('cupSims') ?? 500, seeded: val('cupSeeded')==='seeded'};
    const data = await api('/api/cup', body);
    const rounds = (data.tournament.rounds||[]).map(r=>`<div style="margin-bottom:10px;"><h3>${esc(r.name)}</h3>${(r.ties||[]).map(t=>`<div class="event"><div class="minute"></div><div>${esc(t.scoreline)} <span class="muted">→ ${esc(t.winner)}</span></div></div>`).join('')}</div>`).join('');
    const probs = (data.champion_probabilities||[]).slice(0,12).map(p=>`<tr><td>${esc(p.team)}</td><td>${pct(p.champion_probability)}</td><td>${p.wins}</td></tr>`).join('');
    document.getElementById('output').innerHTML = `
      <div class="cards"><div class="card"><div class="k">Champion (sample)</div><div class="v" style="font-size:20px">${esc(data.tournament.champion||'—')}</div></div></div>
      <div class="two"><div>${rounds}</div><div><h3>Champion probabilities</h3><table><thead><tr><th>Team</th><th>Prob</th><th>Wins</th></tr></thead><tbody>${probs || '<tr><td colspan="3" class="muted">No sims</td></tr>'}</tbody></table></div></div>`;
  } catch(e){ setError(e.message); }
}
function careerPayload(action, extra={}) {
  const countries = val('careerCountries').split(',').map(s=>s.trim()).filter(Boolean);
  return { action, seed: num('seed'), countries, ...extra };
}
async function startCareer(){
  setError('');
  try {
    const data = await api('/api/career', careerPayload('start'));
    renderCareer(data);
  } catch(e){ setError(e.message); }
}
async function advanceCareer(){
  setError('');
  try {
    const body = careerPayload('advance', {
      seasons: num('careerSeasons') ?? 1,
      transfers: document.getElementById('careerTransfers').checked,
      transfer_activity: num('careerActivity') ?? 0.1,
    });
    const data = await api('/api/career', body);
    renderCareer(data);
  } catch(e){ setError(e.message); }
}
function renderCareer(data){
  const w = data.world;
  let html = '';
  if (w) {
    html += `<div class="cards">
      <div class="card"><div class="k">Career season</div><div class="v" style="font-size:20px">${esc(w.season)}</div></div>
      <div class="card"><div class="k">Leagues</div><div class="v">${w.leagues.length}</div></div>
      <div class="card"><div class="k">Clubs</div><div class="v">${w.teams}</div></div>
      <div class="card"><div class="k">Countries</div><div class="v">${w.countries.length}</div></div>
    </div>`;
  }
  for (const s of (data.seasons||[])) {
    const rows = (s.leagues||[]).map(l=>{
      const top = l.table && l.table[0];
      const champ = l.champion || '';
      const champLogo = (l.logos && l.logos[champ]) || logoFor(champ);
      return `<tr><td>${esc(l.country)}</td><td>${l.level}</td><td>${esc(l.name)}</td><td>${teamCell(champ, champLogo)}</td><td>${top?top.points:''}</td></tr>`;
    }).join('');
    const moves = (s.promotions||[]).map(m=>`<div class="event"><div class="minute">${esc(m.country)}</div><div>${esc(m.lower_name)} → ${esc(m.upper_name)}: <strong>up</strong> ${esc(m.promoted.join(', '))}${m.playoff_winner?` <span class="muted">(play-off ${esc(m.playoff_winner)})</span>`:''}<br/><span class="muted"><strong>down</strong> ${esc(m.relegated.join(', '))}</span></div></div>`).join('');
    const transfers = s.transfers||[];
    const firstTransfer = transfers[0];
    const transferExample = firstTransfer
      ? ` — e.g. ${esc(firstTransfer.player)}: ${esc(firstTransfer.from)} → ${esc(firstTransfer.to)}${firstTransfer.elo_change != null ? ` (${firstTransfer.elo_change > 0 ? '+' : ''}${Number(firstTransfer.elo_change).toFixed(1)} Elo)` : ''}`
      : '';
    html += `<h3 style="margin-top:14px">Season ${esc(s.season)}</h3>
      <table><thead><tr><th>Country</th><th>Lvl</th><th>League</th><th>Champion</th><th>Pts</th></tr></thead><tbody>${rows}</tbody></table>`;
    if (moves) html += `<h3 style="margin-top:14px">Promotion &amp; relegation</h3><div class="events">${moves}</div>`;
    html += `<p class="muted" style="margin-top:8px">${transfers.length} temporary transfers${transferExample}</p>`;
  }
  document.getElementById('output').innerHTML = html || '<div class="muted">Career ready. Advance a season.</div>';
}
loadPacks(); loadTeams();
</script>
</body>
</html>
"""


def create_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        # HTTP/1.1 enables keep-alive, so a page and its follow-up API calls
        # reuse one connection instead of reconnecting per request.
        protocol_version = "HTTP/1.1"
        # Drop idle keep-alive connections instead of holding a thread forever.
        timeout = 60

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path in {"/", "/index.html"}:
                _write_body(
                    self,
                    200,
                    HTML.encode("utf-8"),
                    "text/html; charset=utf-8",
                    cache_control="no-store",
                )
                return
            if parsed.path == "/api/health":
                _json(self, 200, {"ok": True, "version": __version__, "module": __file__})
                return
            if parsed.path.startswith("/assets/"):
                if _serve_logo_asset(self, parsed.path):
                    return
            _json(self, 404, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            try:
                payload = _read_json(self)
                if parsed.path == "/api/packs":
                    from .data.packs import load_index
                    idx = load_index(payload.get("data_dir"))
                    _json(self, 200, idx)
                    return
                if parsed.path == "/api/teams":
                    teams = _load_teams_payload(payload)
                    _json(self, 200, {"teams": [_team_payload(t) for t in teams]})
                    return
                if parsed.path == "/api/match":
                    teams = _load_teams_payload(payload)
                    model = _build_model_payload(payload, teams)
                    sim = MatchSimulator(model, rng=make_rng(payload.get("seed")))
                    home = payload["home"]
                    away = payload["away"]
                    forecast = sim.forecast(home, away)
                    sims = int(payload.get("sims") or 0)
                    summary = sim.simulate_many(home, away, sims) if sims > 0 else None
                    out = {"forecast": forecast.as_dict()}
                    if summary:
                        out["monte_carlo"] = summary.as_dict()
                    _json(self, 200, out)
                    return
                if parsed.path == "/api/play":
                    teams = _load_teams_payload(payload)
                    model = _build_model_payload(payload, teams)
                    team_map = {t.name: t for t in teams}
                    for name in getattr(model, "teams", []):
                        team_map.setdefault(name, Team(name=name))
                    home = payload["home"]
                    away = payload["away"]
                    result = PlayByPlaySimulator(model, team_map, rng=make_rng(payload.get("seed"))).simulate(home, away)
                    _json(self, 200, {"result": _match_result_dict(result)})
                    return
                if parsed.path == "/api/season":
                    teams = _load_teams_payload(payload)
                    model = _build_model_payload(payload, teams)
                    sims = int(payload.get("sims") or 0)
                    sim = SeasonSimulator(model, teams, rng=make_rng(payload.get("seed")), double=True)
                    season = sim.simulate(include_results=False, use_playbyplay=not bool(payload.get("fast")))
                    projections = sim.monte_carlo(sims, top_n=int(payload.get("top_n", 4)), relegation_n=int(payload.get("relegation_n", 3))) if sims > 0 else []
                    saved_state = payload.get("save_state")
                    if saved_state:
                        from .cli import _save_season_state
                        _save_season_state(saved_state, season)
                    logos = _logos_for_names([r.team for r in season.table])
                    _json(self, 200, {"sample_season": season.as_dict(), "projections": [p.as_dict() for p in projections], "simulations": sims, "saved_state": saved_state, "logos": logos})
                    return
                if parsed.path == "/api/cup":
                    teams = _load_teams_payload(payload)
                    model = _build_model_payload(payload, teams)
                    names = payload.get("teams") or [t.name for t in teams]
                    sims = int(payload.get("sims") or 0)
                    cup = KnockoutSimulator(model, rng=make_rng(payload.get("seed")))
                    result = cup.simulate(names, randomize=not bool(payload.get("seeded")))
                    probs = cup.champion_probabilities(names, sims, randomize=not bool(payload.get("seeded"))) if sims > 0 else []
                    _json(self, 200, {"tournament": result.as_dict(), "champion_probabilities": probs})
                    return
                if parsed.path == "/api/career":
                    from .sim.career import Career

                    action = str(payload.get("action") or "advance")
                    server = self.server
                    with server.career_lock:  # type: ignore[attr-defined]
                        if action == "start":
                            countries = payload.get("countries") or None
                            if isinstance(countries, str):
                                countries = [c.strip() for c in countries.split(",") if c.strip()]
                            career = Career.from_packs(
                                countries=countries,
                                data_dir=payload.get("data_dir"),
                                rng=make_rng(payload.get("seed")),
                            )
                            server.career = career  # type: ignore[attr-defined]
                            _json(self, 200, {"world": career.summary(), "seasons": []})
                            return
                        if action == "reset":
                            server.career = None  # type: ignore[attr-defined]
                            _json(self, 200, {"world": None, "seasons": []})
                            return
                        career = getattr(server, "career", None)
                        if career is None:
                            raise ValueError("start a career first")
                        if action == "save":
                            path = payload.get("path")
                            if not path:
                                raise ValueError("a save path is required")
                            career.save(path)
                            _json(self, 200, {"world": career.summary(), "seasons": [], "saved_state": path})
                            return
                        seasons = max(1, int(payload.get("seasons") or 1))
                        activity = float(payload.get("transfer_activity", 0.10))
                        records = [
                            career.play_season(
                                transfers=bool(payload.get("transfers")),
                                transfer_activity=activity,
                            )
                            for _ in range(seasons)
                        ]
                        saved_state = payload.get("save")
                        if saved_state:
                            career.save(saved_state)
                        for rec in records:
                            logos = {}
                            for lg in rec.get("leagues", []):
                                champ = lg.get("champion")
                                if champ:
                                    logos[champ] = _crest_url(champ)
                            rec["logos"] = logos
                        _json(self, 200, {"world": career.summary(), "seasons": records, "saved_state": saved_state})
                        return
                _json(self, 404, {"error": "Not found"})
            except Exception as exc:  # noqa: BLE001
                _json(self, 400, {"error": str(exc)})

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            return

    server = ThreadingHTTPServer((host, port), Handler)
    # The optional career world lives in memory only; it is never written to
    # the bundled data packs.  A lock keeps concurrent requests consistent.
    server.career = None  # type: ignore[attr-defined]
    server.career_lock = threading.Lock()  # type: ignore[attr-defined]
    return server


def _match_result_dict(result: Any) -> dict[str, Any]:
    return {
        "home": result.home,
        "away": result.away,
        "home_goals": result.home_goals,
        "away_goals": result.away_goals,
        "events": [
            {
                "minute": event.minute,
                "team": event.team,
                "kind": event.kind,
                "player": event.player,
                "detail": event.detail,
                "xg": event.xg,
            }
            for event in result.events
        ],
        "stats": result.stats,
    }


def open_url(url: str) -> None:
    """Open a URL in the user's browser (Android-friendly)."""
    xdg_open = shutil.which("xdg-open")
    if xdg_open:
        try:
            subprocess.Popen(
                [xdg_open, url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


def serve(host: str = "127.0.0.1", port: int = 8000, open_browser: bool = False) -> None:
    try:
        server = create_server(host, port)
    except OSError as exc:
        print(
            f"Could not start on http://{host}:{port}/ ({exc}). "
            "Another server may already be using that port; pass --port to choose another."
        )
        return
    url = f"http://{host}:{port}/"
    print(f"Football Sim UI running at {url}")
    print(f"Version {__version__} ({__file__})")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.3, lambda: open_url(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
