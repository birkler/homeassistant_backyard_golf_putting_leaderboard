/* Backyard Golf web app: plain JS, no build step. All URLs are relative so the
 * page works both directly (http://pi:8099/) and through Home Assistant ingress. */
"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let S = null;               // latest server snapshot
let me = JSON.parse(localStorage.getItem("bg_player") || "null");
let pin = localStorage.getItem("bg_pin") || "";
let isAdmin = false;
let tab = "play";
let lastTurnKey = "";
let settingsLoaded = false;

// ------------------------------------------------------------------ network
// The join code arrives in the QR link (?code=…). Keep it for this tab only.
(function takeJoinCode() {
  const q = new URLSearchParams(location.search);
  if (q.get("code")) {
    sessionStorage.setItem("bg_code", q.get("code"));
    q.delete("code");
    const rest = q.toString();
    history.replaceState(null, "", location.pathname + (rest ? `?${rest}` : "") + location.hash);
  }
})();

async function api(path, data, opts = {}) {
  const headers = { "Content-Type": "application/json", "X-Admin-Pin": pin };
  if (me?.token) headers["X-Session"] = me.token;
  const res = await fetch(path, {
    method: data === undefined && !opts.post ? "GET" : "POST",
    headers,
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  let body = {};
  try { body = await res.json(); } catch (e) { /* not json */ }
  if (body.session === "expired" && me) {
    me = { name: me.name };
    localStorage.setItem("bg_player", JSON.stringify(me));
    render();
  }
  if (!res.ok) throw new Error(body.error || `Request failed (${res.status})`);
  return body;
}

function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (err ? " err" : "");
  t.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => (t.hidden = true), err ? 4000 : 2200);
}

async function act(path, data, okMsg) {
  try {
    const r = await api(path, data ?? {}, { post: true });
    if (okMsg) toast(okMsg);
    return r;
  } catch (e) {
    toast(e.message, true);
    return null;
  }
}

function connect() {
  const url = new URL("ws", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(url);
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.type === "state") { S = msg; $("#offline").hidden = true; render(); }
  };
  ws.onclose = () => { $("#offline").hidden = false; setTimeout(connect, 2000); };
}

// ------------------------------------------------------------------ helpers
const game = () => S.game;
const FLAG_CSS = { red: "#ef4444", white: "#f5f5f5", yellow: "#facc15", blue: "#3b82f6" };
const holeOf = (n) => S.settings.holes.find((h) => h.number === n) || { name: `Flag ${n}`, color: "white" };
const holeName = (n) => holeOf(n).name;
const flagC = (c) => `<span class="flag" style="background:${FLAG_CSS[c]}"></span>`;
const flag = (n) => `<span class="flag" style="background:${FLAG_CSS[holeOf(n).color] || "#fff"}"></span>`;
const legHtml = (a, b) => `${flag(a)}${esc(holeName(a))} → ${flag(b)}${esc(holeName(b))}`;
const tour = () => S.tournament;
const pairKey = (c1, c2) => [c1, c2].sort().join("-");
function distanceText(a, b) {
  const ca = holeOf(a).color, cb = holeOf(b).color;
  const m = ca === cb ? null : S.settings.distances[pairKey(ca, cb)];
  if (m == null) return "";
  const inches = Math.round(m / 0.0254);
  const metric = `${m} m`, imperial = `${Math.floor(inches / 12)}′${inches % 12}″`;
  return { metric, imperial }[S.settings.units] || `${metric} · ${imperial}`;
}
const tourRunning = () => tour() && tour().status === "playing";
const lobbyPlayers = () => S.lobby || [];
const myPlayer = () => me && lobbyPlayers().find((p) => p.id === me.id);

function routeFromHash() {
  const h = (location.hash || "#play").slice(1);
  tab = ["play", "board", "stats", "host", "tv"].includes(h) ? h : "play";
  document.body.classList.toggle("tvmode", tab === "tv");
  for (const v of ["play", "board", "stats", "host", "tv"]) $(`#view-${v}`).hidden = v !== tab;
  document.querySelectorAll(".tabs a").forEach((a) =>
    a.classList.toggle("active", a.dataset.tab === tab));
  if (tab === "stats") loadStats();
  if (tab === "host") checkAdmin();
  if (S) render();
}

function joinUrl() {
  if (S.join_url) return S.join_url;
  if (!location.pathname.includes("hassio_ingress")) return location.origin + location.pathname;
  return "";
}

function qrBlock() {
  const url = joinUrl();
  if (!url) {
    return `<p class="muted small">Set the guest link in Host → General so a QR code can be shown.</p>`;
  }
  // The QR code holds today's join code: joined phones and the host can show it.
  const auth = me?.token ? `s=${encodeURIComponent(me.token)}` : pin ? `pin=${encodeURIComponent(pin)}` : "";
  if (!me?.token && !isAdmin) {
    return `<div class="qr"><div><b>Join from your phone</b>
      <div class="muted small">Scan the QR code by the green, or ask a player to show theirs.</div></div></div>`;
  }
  return `<div class="qr"><img alt="QR code" src="qr.svg?${auth}&v=${Math.floor(S.code_expires)}">
    <div><b>Join from your phone</b><div class="url muted small">${esc(url)}</div></div></div>`;
}

// ------------------------------------------------------------------ render
function render() {
  if (!S) return;
  const p = myPlayer();
  $("#me").innerHTML = p
    ? `<span class="dot" style="display:inline-block;background:${p.color}"></span> <b>${esc(p.name)}</b>`
    : "";
  // Keep whatever someone is typing when a live update redraws the page.
  const a = document.activeElement;
  const keep = a && a.id && a.tagName === "INPUT" ? { id: a.id, v: a.value } : null;
  const keepVals = ["join-name", "add-name"].map((id) => [id, $("#" + id)?.value]);
  if (tab === "play") renderPlay();
  if (tab === "board") renderBoard($("#view-board"));
  if (tab === "host") renderHostGame();
  if (tab === "tv") renderTV();
  for (const [id, v] of keepVals) if (v && $("#" + id)) $("#" + id).value = v;
  if (keep && $("#" + keep.id)) { const el = $("#" + keep.id); el.value = keep.v; el.focus(); }
  notifyTurn();
}

function notifyTurn() {
  const g = game();
  const cur = g.current;
  const key = cur ? `${g.id}:${cur.step}` : "";
  const mine = cur && me && g.players.some((p) => p.id === me.id);
  if (key && key !== lastTurnKey && mine && navigator.vibrate) {
    try { navigator.vibrate([200, 100, 200]); } catch (e) { /* not allowed yet */ }
  }
  if (key !== lastTurnKey) openEntry = new Set();
  lastTurnKey = key;
}

const sideColor = (id) => {
  const ps = game().players;
  return id === ps[0]?.id ? SIDE[0] : id === ps[1]?.id ? SIDE[1] : "#4b5563";
};

// Players in putting order: whoever has the honor first.
function honorOrder(cur) {
  const ps = game().players;
  if (!cur.order) return ps;
  return cur.order.map((id) => ps.find((p) => p.id === id)).filter(Boolean);
}

function nowCard(cur, big = false) {
  const g = game();
  const mine = !big && me && g.players.some((p) => p.id === me.id);
  return `<div class="card now ${mine ? "mine" : ""}">
    ${mine ? `<div class="yourturn">You're up!</div>` : `<div class="label">Now playing</div>`}
    <div class="who-two">${honorOrder(cur).map((p) =>
      `<span class="side-pill" style="background:${sideColor(p.id)}">${esc(p.name)}</span>`).join(`<span class="amp">&amp;</span>`)}</div>
    ${cur.honor ? `<div class="honor">⛳ <b>${esc(cur.honor)}</b> has the honor and putts first${cur.coin_toss && cur.step === 0 ? " (coin toss)" : ""}</div>` : ""}
    <div class="where">${legHtml(cur.from_hole, cur.hole)}</div>
    ${distanceText(cur.from_hole, cur.hole) ? `<div class="dist">${distanceText(cur.from_hole, cur.hole)}</div>` : ""}
    <div class="muted small">Hole ${cur.step + 1} of ${cur.steps}${cur.step >= cur.regulation ? " · sudden death" : ""}</div>
    <div class="entered-row">${honorOrder(cur).map((p) => `<span class="ent ${cur.entered[p.id] ? "yes" : ""}">
      ${esc(p.name)}: ${cur.entered[p.id] ? "✓ entered" : "putting…"}</span>`).join("")}</div>
  </div>`;
}

// One entry panel per player: putt count buttons and "Concede hole".
function entryPanel(p, cur, open) {
  const done = cur.entered[p.id];
  if (!open) {
    return `<button class="secondary entry-open" data-open="${p.id}" style="border-left:6px solid ${sideColor(p.id)}">
      Enter putts for ${esc(p.name)}${done ? " ✓" : ""}</button>`;
  }
  const max = cur.max_putts || S.settings.max_strokes;
  let btns = "";
  for (let i = 1; i <= max; i++) btns += `<button data-pid="${p.id}" data-n="${i}" class="${i === 1 ? "ace" : ""}">${i}</button>`;
  return `<div class="entry" style="border-color:${sideColor(p.id)}">
    <div class="entry-head" style="background:${sideColor(p.id)}">${esc(p.name)}
      <span>${done ? "✓ entered, tap to change" : "how many putts?"}</span></div>
    <div class="strokes">${btns}</div>
    <button class="concede" data-concede="${p.id}">🏳️ ${esc(p.name)} concedes hole</button>
  </div>`;
}

let openEntry = new Set();

function entryCard(cur, all = false) {
  const g = game();
  const mineIn = me && g.players.some((p) => p.id === me.id);
  const panels = honorOrder(cur).map((p) =>
    entryPanel(p, cur, all || openEntry.has(p.id) || (mineIn && p.id === me.id))).join("");
  return `<div class="card"><div class="entries">${panels}</div>
    <div class="row" style="margin-top:12px">
    <button class="secondary small" data-repeat>🔊 Repeat announcement</button></div></div>`;
}

function bindEntry(el) {
  el.querySelectorAll("[data-open]").forEach((b) => b.addEventListener("click", () => {
    openEntry.add(b.dataset.open); render();
  }));
  el.querySelectorAll("[data-n]").forEach((b) => b.addEventListener("click", () =>
    submitPutts(b.dataset.pid, +b.dataset.n)));
  el.querySelectorAll("[data-concede]").forEach((b) => b.addEventListener("click", () => {
    if (confirmTwice(b)) concedeLeg(b.dataset.concede);
  }));
  el.querySelectorAll("[data-repeat]").forEach((b) =>
    b.addEventListener("click", () => act("api/announce", {}, "Announcing…")));
}

// Ryder Cup look: the first putter of a match plays in blue, the other in red.
const SIDE = ["#1d4ed8", "#c8102e"];

function matchHeader() {
  const t = tour();
  const g = game();
  const r = g.result;
  if (!r || g.players.length !== 2) return "";
  const [a, b] = g.players;
  const sideOf = (id) => (id === a.id ? SIDE[0] : id === b.id ? SIDE[1] : null);
  const statusColor = sideOf(r.leader) || "#4b5563";
  const final = g.status === "finished";
  const sub = final ? (r.detail || "Final") : r.dormie ? "DORMIE" : r.thru ? `Thru ${r.thru}` : "1st hole";
  const seq = g.course.sequence;
  const cells = seq.map(([fa, fb], i) => {
    const run = r.running[i];
    const head = `<div class="rc-leg">${i + 1}<br>${flag(fa)}${flag(fb)}</div>`;
    if (!run) return `<div class="rc-col">${head}<div class="rc-cell empty"></div></div>`;
    const bg = sideOf(run.leader) || "#4b5563";
    return `<div class="rc-col">${head}<div class="rc-cell" style="background:${bg}">${run.leader ? run.lead : "AS"}</div></div>`;
  }).join("");
  return `<div class="card rc"><div class="label">${esc(t.current_round)}</div>
    <div class="rc-row">
      <div class="rc-name" style="background:${SIDE[0]}">${esc(a.name)}</div>
      <div class="rc-status" style="background:${statusColor}">${esc(r.text)}</div>
      <div class="rc-name right" style="background:${SIDE[1]}">${esc(b.name)}</div>
    </div>
    <div class="rc-sub ${r.dormie ? "dormie" : ""}">${esc(sub)}</div>
    <div class="rc-strip">${cells}</div>
    <div class="muted small" style="margin-top:6px">${esc(g.course.name)}</div></div>`;
}

function myTournamentStatus() {
  const t = tour();
  if (!me) return "";
  const inTour = t.players.some((p) => p.id === me.id);
  if (!inTour) return "";
  if (t.eliminated.includes(me.id)) {
    return `<div class="card center muted">You're out this time. Cheer on the others! 👏</div>`;
  }
  if (game().players.some((p) => p.id === me.id)) return "";
  // Find my next match.
  for (const rnd of t.rounds) {
    for (const m of rnd) {
      if (m.winner) continue;
      if (m.a === me.id || m.b === me.id) {
        const opp = m.a === me.id ? m.b_name : m.a_name;
        return `<div class="card center">Your next match: <b>${esc(t.round_names[m.round])}</b>
          ${opp ? `against <b>${esc(opp)}</b>` : "(opponent not decided yet)"}</div>`;
      }
    }
  }
  return "";
}

function championBanner() {
  const t = tour();
  if (t.champion_name) {
    return `<div class="card"><div class="banner">🏆 ${esc(t.champion_name)}</div>
      <p class="center muted">Champion · beat ${esc(t.runner_up_name)} in the final</p></div>`;
  }
  return `<div class="card center muted">The tournament was ended early.</div>`;
}

function bracket() {
  const t = tour();
  return `<div class="bracket">${t.rounds.map((rnd, r) => `<div class="b-round">
    <div class="b-title">${esc(t.round_names[r])}</div>
    <div class="b-matches">${rnd.map((m) => `<div class="b-match ${m.current ? "cur" : ""}">
      ${[[m.a, m.a_name], [m.b, m.b_name]].map(([id, name], k) => {
        const cls = !id ? "empty" : m.winner ? (m.winner === id ? "win" : "lose") : "";
        const label = name || (m.bye && k === 1 ? "bye" : "—");
        return `<div class="b-p ${cls} ${me && id === me.id ? "me" : ""}">${esc(label)}</div>`;
      }).join("")}
      ${m.result && m.result !== "bye" ? `<div class="b-res">${esc(m.result)}</div>` : ""}
    </div>`).join("")}</div></div>`).join("")}</div>`;
}

function renderPlay() {
  const el = $("#view-play");
  const g = game();
  const t = tour();
  const p = myPlayer();
  let html = "";

  if (t && !me?.token) {
    html += `<div class="card"><h2>Join or rejoin</h2>
      <p class="small muted">Already in the tournament? Type the same name to pick up where you left off.</p>
      <div class="row"><input id="join-name" class="grow" maxlength="20" placeholder="Your name"
        autocomplete="nickname" value="${esc(me?.name || "")}">
      <button id="join-btn">Join</button></div></div>`;
  }
  if (t && t.status === "playing") {
    html += matchHeader();
    html += myTournamentStatus();
    const cur = g.current;
    if (cur) {
      html += nowCard(cur);
      html += entryCard(cur);
    }
    html += `<div class="card"><h2>Scorecard</h2>${scorecard()}</div>`;
    html += `<div class="card"><h2>Bracket</h2>${bracket()}</div>`;
  } else if (t) {
    html += championBanner();
    html += `<div class="card"><h2>Bracket</h2>${bracket()}</div>`;
    html += `<div class="card"><h2>Standings</h2>${standingsTable()}</div>`;
  } else {
    if (!p || !me?.token) {
      html += `<div class="card"><h2>Join the tournament</h2>
        <div class="row"><input id="join-name" class="grow" maxlength="20" placeholder="Your name"
          autocomplete="nickname" value="${esc(me?.name || "")}">
        <button id="join-btn">Join</button></div></div>`;
    } else {
      html += `<div class="card center"><h2>You're in, ${esc(p.name)}! 🎉</h2>
        <p class="muted">Waiting for the host to draw the bracket.</p>
        <button class="secondary small" id="leave-btn">Leave</button></div>`;
    }
    html += `<div class="card"><h2>Players (${lobbyPlayers().length})</h2>${playerList(lobbyPlayers())}</div>`;
    html += `<div class="card">${qrBlock()}</div>`;
  }
  el.innerHTML = html;

  $("#join-btn", el)?.addEventListener("click", join);
  $("#join-name", el)?.addEventListener("keydown", (e) => e.key === "Enter" && join());
  $("#leave-btn", el)?.addEventListener("click", leave);
  bindEntry(el);
}

function playerList(players, admin = false) {
  if (!players.length) return `<p class="muted">Nobody yet. Scan the QR code to join!</p>`;
  return `<ul class="players">${players.map((p, i) => `<li>
    <span class="dot" style="background:${p.color}"></span>
    <span class="grow">${esc(p.name)}${me && p.id === me.id ? " <span class='muted small'>(you)</span>" : ""}</span>
    ${admin ? `<span class="spacer"></span>
      <button class="danger small" data-remove="${p.id}">✕</button>` : ""}
  </li>`).join("")}</ul>`;
}

// How far everyone got in this tournament, match-play numbers only.
function standingsTable() {
  const rows = tour().standings;
  return `<table class="standings"><thead><tr><th>Player</th><th class="num">Matches<br>W–L</th>
    <th class="num">Holes<br>W–H–L</th><th class="num">Aces</th></tr></thead><tbody>
    ${rows.map((r) => `<tr class="${r.out ? "out" : ""}">
      <td><span class="dot" style="display:inline-block;background:${r.color}"></span> <b>${esc(r.name)}</b>
        <div class="small ${r.status === "Champion" ? "champ" : "muted"}">${esc(r.status)}</div></td>
      <td class="num">${r.wins}–${r.losses}</td>
      <td class="num">${r.legs_won}–${r.legs_halved}–${r.legs_lost}</td>
      <td class="num">${r.aces || ""}</td></tr>`).join("")}
  </tbody></table>`;
}

// Match scorecard: putts per hole; the hole winner's cell takes their side color.
function scorecard() {
  const g = game();
  if (!g.course || g.players.length !== 2) return "";
  const seq = g.course.sequence;
  const cur = g.current;
  const [a, b] = g.players;
  const run = g.result?.running || [];
  const row = (p) => `<tr><td><span class="lp-name" style="background:${sideColor(p.id)}">${esc(p.name)}</span></td>
    ${seq.map((_, i) => {
      const v = g.scores[p.id][i];
      const won = run[i] && run[i].won === p.id;
      const live = cur && cur.step === i && cur.entered[p.id] ? "✓" : "";
      const conceded = run[i] && run[i].conceded_by === p.id;
      const style = won ? `background:${sideColor(p.id)};color:#fff` : "";
      return `<td><span class="sc ${cur && cur.step === i ? "sc-cur" : ""}" style="${style}">${conceded ? "🏳️" : v ?? (live || (run[i] ? "–" : "·"))}</span></td>`;
    }).join("")}</tr>`;
  return `<div class="scorecard"><table><thead><tr><th>Hole</th>
    ${seq.map(([fa, fb], i) => `<th>${i + 1}<br>${flag(fa)}${flag(fb)}</th>`).join("")}</tr></thead>
    <tbody>${row(a)}${row(b)}
    <tr><td class="muted small">Match</td>${seq.map((_, i) => {
      const r = run[i];
      if (!r) return "<td></td>";
      return `<td><span class="sc" style="background:${r.leader ? sideColor(r.leader) : "#4b5563"};color:#fff">${r.leader ? r.lead : "AS"}</span></td>`;
    }).join("")}</tr></tbody></table></div>`;
}

function renderBoard(el) {
  const g = game();
  const t = tour();
  let html = "";
  if (!t) {
    html += `<div class="card"><h2>Waiting for the draw</h2>${playerList(lobbyPlayers())}</div>`;
  } else {
    if (t.status === "playing") {
      html += matchHeader();
      if (g.current) html += nowCard(g.current);
    } else html += championBanner();
    html += `<div class="card"><h2>Bracket</h2>${bracket()}</div>`;
    html += `<div class="card"><h2>Standings</h2>${standingsTable()}</div>`;
    if (t.status === "playing" && g.course) html += `<div class="card"><h2>Scorecard</h2>${scorecard()}</div>`;
  }
  html += `<div class="card">${qrBlock()}
    <p class="small muted">Big screen? Open <a href="#tv">TV mode</a>.
    Image for Home Assistant: <a href="leaderboard.png" target="_blank">leaderboard.png</a></p></div>`;
  el.innerHTML = html;
}

function renderTV() {
  const g = game();
  const t = tour();
  let left = "";
  let right = `<div class="card">${qrBlock()}</div>`;
  if (!t) {
    left += `<div class="card now"><div class="who">Join the tournament!</div>
      <div class="where">${lobbyPlayers().length} player(s) signed up</div></div>
      <div class="card">${playerList(lobbyPlayers())}</div>`;
  } else {
    if (t.status === "playing") {
      left += matchHeader();
      if (g.current) left += nowCard(g.current, true);
      right += `<div class="card"><h2>Scorecard</h2>${scorecard()}</div>`;
    } else left += championBanner();
    left += `<div class="card">${bracket()}</div>`;
    right += `<div class="card"><h2>Standings</h2>${standingsTable()}</div>`;
  }
  $("#view-tv").innerHTML = `<div class="tv-grid"><div>${left}</div>
    <div>${right}<p class="small muted"><a href="#play">Exit TV mode</a></p></div></div>`;
}

// ------------------------------------------------------------------ actions
async function join() {
  const name = $("#join-name").value.trim();
  if (!name) return toast("Please enter your name", true);
  const r = await act("api/join", { name, code: sessionStorage.getItem("bg_code") || "" });
  if (r) {
    me = { id: r.player_id, token: r.token, name: r.name };
    localStorage.setItem("bg_player", JSON.stringify(me));
    toast(r.rejoined ? `Welcome back, ${r.name}!` : `Welcome, ${r.name}!`);
    render();
  }
}

async function leave() {
  if (!me) return;
  await act("api/leave", {}, "You left the game");
  me = { name: me.name };
  localStorage.setItem("bg_player", JSON.stringify(me));
}

async function submitPutts(pid, n) {
  const cur = game().current;
  const p = game().players.find((x) => x.id === pid);
  const r = await act("api/putts", { player_id: pid, putts: n, step: cur.step });
  if (r) toast(`${p.name}: ${n} ${n === 1 ? "putt, ACE! 🎉" : "putts"}`);
}

async function concedeLeg(pid) {
  const cur = game().current;
  await act("api/concede", { player_id: pid, step: cur.step }, "Hole conceded");
}

async function loadStats() {
  const el = $("#view-stats");
  let data;
  try { data = await api("api/stats"); } catch (e) { el.innerHTML = `<div class="card">${esc(e.message)}</div>`; return; }
  const rows = data.players;
  el.innerHTML = `<div class="card"><h2>All-time match play</h2>${rows.length ? `<table><thead><tr>
      <th>Player</th><th class="num">🏆</th><th class="num">Finals</th><th class="num">Matches<br>W–L</th>
      <th class="num">Holes<br>W–H–L</th><th class="num">Aces</th></tr></thead><tbody>
      ${rows.map((r) => `<tr><td>${esc(r.name)}</td><td class="num">${r.titles || ""}</td>
      <td class="num">${r.finals || ""}</td><td class="num">${r.wins}–${r.losses}</td>
      <td class="num">${r.legs_won}–${r.legs_halved}–${r.legs_lost}</td>
      <td class="num">${r.aces || ""}</td></tr>`).join("")}</tbody></table>`
      : `<p class="muted">Finish a tournament to start the record book.</p>`}</div>
    <div class="card"><h2>Past champions</h2>${data.tournaments.length ? data.tournaments.map((t) => `
      <div style="margin-bottom:10px">🏆 <b>${esc(t.champion)}</b> beat ${esc(t.runner_up)} in the final
      <span class="muted small">· ${t.players.length} players · ${new Date(t.finished_at * 1000).toLocaleString()}</span></div>`).join("")
      : `<p class="muted">No tournaments yet.</p>`}</div>`;
}

// ------------------------------------------------------------------ host
async function checkAdmin() {
  try {
    await api("api/admin/check", {});
    isAdmin = true;
  } catch (e) {
    isAdmin = false;
  }
  render();
  if (isAdmin && !settingsLoaded) loadSettings();
  if (!isAdmin) $("#host-settings").innerHTML = "";
}

function renderHostGame() {
  const el = $("#host-game");
  if (!isAdmin) {
    el.innerHTML = `<div class="card"><h2>Host controls</h2>
      <p class="muted">Enter the host PIN (set in the add-on configuration).</p>
      <div class="row"><input id="pin" class="grow" type="password" inputmode="numeric" placeholder="PIN">
      <button id="pin-btn">Unlock</button></div></div>`;
    $("#pin-btn").onclick = () => { pin = $("#pin").value; localStorage.setItem("bg_pin", pin); checkAdmin(); };
    return;
  }
  const g = game();
  const st = S.settings;
  let html = "";
  if (!S.ha_connected) html += `<div class="warn">Not connected to Home Assistant: lights, announcements and sensors are off.</div>`;
  else if (S.ha_error) html += `<div class="warn">Home Assistant error: ${esc(S.ha_error)}</div>`;

  const t = tour();
  const n = lobbyPlayers().length;
  if (t && t.status !== "playing") {
    html += championBanner();
    html += `<div class="card"><h2>Tournament finished</h2><div class="row">
      <button data-g="new">New tournament, same players</button>
      <button class="secondary" data-g="undo" ${t.can_undo ? "" : "disabled"}>↶ Undo last putt</button>
      </div></div>`;
  } else if (!t) {
    html += `<div class="card"><h2>Start the tournament</h2>
      <label>Rounds (order of the flags)</label><select id="g-course">
        <option value="progressive" ${st.default_course === "progressive" ? "selected" : ""}>📈 Longer putts each round: short early, longest in the final</option>
        <option value="random" ${st.default_course === "random" ? "selected" : ""}>🎲 Random round for every match</option>
        ${st.courses.slice().sort((x, y) => x.length_m - y.length_m).map((c) =>
        `<option value="${esc(c.id)}" ${c.id === st.default_course ? "selected" : ""}>${esc(c.name)} (${c.length_m} m)</option>`).join("")}</select>
      <div class="row">
        <div class="grow"><label>Rounds per match</label><input id="g-mlaps" type="number" min="1" max="9" value="${st.match_laps}"></div>
        <div class="grow"><label>Rounds in the final</label><input id="g-flaps" type="number" min="1" max="9" value="${st.final_laps}"></div></div>
      <p class="small muted">Match play: the fewer putts wins the hole, the most holes wins the match.
        All square after the round goes to sudden death. The raffle draws the bracket; byes are random.</p>
      <button class="big" id="g-start" style="margin-top:6px" ${n >= 2 ? "" : "disabled"}>
        🎟️ Draw and start (${n} player${n === 1 ? "" : "s"})</button></div>`;
  } else if (g.current) {
    html += matchHeader();
    html += nowCard(g.current);
    html += `<div class="card"><h2>Match controls</h2>
      </div>${entryCard(g.current, true)}<div class="card">
      <div class="row">
      <button class="secondary" data-g="undo" ${t.can_undo ? "" : "disabled"}>↶ Undo</button>
      <button class="danger" data-g="end">End tournament</button></div>
      ${S.last_message ? `<p class="small muted">Last announcement: “${esc(S.last_message)}”</p>` : ""}</div>`;
  }

  if (t) html += `<div class="card"><h2>Bracket</h2>${bracket()}</div>`;
  html += `<div class="card"><h2>Join code</h2><div id="join-code" class="muted">…</div>
    <div class="row" style="margin-top:8px"><button class="secondary small" id="new-code">New code now</button></div>
    <p class="small muted">Guests need the code in the QR link to join. It changes by itself every 24 hours, and a
      phone's session lasts 24 hours.</p></div>`;
  const lobbyOpen = !t;
  html += `<div class="card"><h2>Players</h2>${playerList(lobbyPlayers(), !tourRunning())}
    ${lobbyOpen ? `<div class="row" style="margin-top:10px">
      <input id="add-name" class="grow" maxlength="20" placeholder="Add a player without a phone">
      <button id="add-btn" class="secondary">Add</button></div>` : ""}
    <div class="row" style="margin-top:10px">
      ${!tourRunning() ? `<button class="danger small" data-g="reset">Remove everyone</button>` : ""}</div></div>`;
  el.innerHTML = html;

  $("#g-start", el)?.addEventListener("click", () => act("api/admin/start", {
    course_id: $("#g-course").value, match_laps: +$("#g-mlaps").value, final_laps: +$("#g-flaps").value }));
  el.querySelectorAll("[data-g]").forEach((b) => b.addEventListener("click", () => {
    const a = b.dataset.g;
    if ((a === "end" || a === "reset") && !confirmTwice(b)) return;
    act(`api/admin/game/${a}`);
  }));
  bindEntry(el);
  showJoinCode(false);
  $("#new-code", el)?.addEventListener("click", (e) => confirmTwice(e.target) && showJoinCode(true));
  el.querySelectorAll("[data-remove]").forEach((b) => b.addEventListener("click", () => {
    if (confirmTwice(b)) act("api/admin/remove_player", { player_id: b.dataset.remove });
  }));
  const add = async () => {
    const r = await act("api/admin/add_player", { name: $("#add-name").value });
    if (r) $("#add-name").value = "";
  };
  $("#add-btn", el)?.addEventListener("click", add);
  $("#add-name", el)?.addEventListener("keydown", (e) => e.key === "Enter" && add());
}

let joinCodeCache = null;
async function showJoinCode(fresh) {
  if (fresh || !joinCodeCache || joinCodeCache.expires * 1000 < Date.now()) {
    try { joinCodeCache = await api("api/admin/join_code", { new: fresh }); } catch (e) { return; }
    if (fresh) toast("New join code. Old QR codes no longer work.");
  }
  const el = $("#join-code");
  if (el) el.innerHTML = `<b style="font-size:1.4rem;letter-spacing:.15em;color:var(--text)">${esc(joinCodeCache.code)}</b>
    · valid until ${new Date(joinCodeCache.expires * 1000).toLocaleString()}
    <div class="small" style="word-break:break-all">${esc(joinCodeCache.link)}</div>`;
}

// Two taps instead of confirm() dialogs, which some kiosk browsers block.
function confirmTwice(btn) {
  if (btn.dataset.armed) return true;
  btn.dataset.armed = "1";
  const old = btn.textContent;
  btn.textContent = "Tap again to confirm";
  setTimeout(() => { delete btn.dataset.armed; btn.textContent = old; }, 3000);
  return false;
}

async function loadSettings() {
  const el = $("#host-settings");
  el.innerHTML = `<div class="card muted">Loading settings…</div>`;
  let cfg, ents;
  try {
    [cfg, ents] = await Promise.all([api("api/admin/get_settings", {}), api("api/admin/entities", {})]);
  } catch (e) {
    el.innerHTML = `<div class="card warn">${esc(e.message)}</div>`;
    return;
  }
  settingsLoaded = true;
  const opts = (list, val, empty = "— none —") => {
    let has = !val;
    const o = list.map((e) => {
      if (e.entity_id === val) has = true;
      return `<option value="${esc(e.entity_id)}" ${e.entity_id === val ? "selected" : ""}>${esc(e.name)} (${esc(e.entity_id)})</option>`;
    }).join("");
    return `<option value="">${empty}</option>${has ? "" : `<option selected value="${esc(val)}">${esc(val)} (not found)</option>`}${o}`;
  };
  const chk = (id, v, label) => `<label class="check"><input type="checkbox" id="${id}" ${v ? "checked" : ""}> ${label}</label>`;

  el.innerHTML = `
  ${ents.error ? `<div class="warn">${esc(ents.error)}: dropdowns are empty.</div>` : ""}
  <div class="card"><h2>Flags and lights</h2>
    <p class="small muted">Each of the four cups has a flag color. Name is what gets announced; par is for a hole that ends at this flag.</p>
    ${cfg.holes.map((h) => `<div style="margin-bottom:14px"><h3>Flag ${h.number}</h3>
      <div class="hole-cfg3"><select data-hole-color="${h.number}">${["red", "white", "yellow", "blue"].map((c) =>
        `<option ${c === h.color ? "selected" : ""}>${c}</option>`).join("")}</select>
      <input data-hole-name="${h.number}" value="${esc(h.name)}" placeholder="Name">
      <input data-hole-par="${h.number}" type="number" min="1" max="9" value="${h.par}" title="Par"></div>
      <div class="row" style="margin-top:8px"><select class="grow" data-hole-light="${h.number}">${opts(ents.lights, h.light, "— no light —")}</select>
      <button class="secondary small" data-test-light="${h.number}">Test</button></div></div>`).join("")}
    <h3>Distances between flags (meters)</h3>
    <div class="dist-grid">${[["red", "white"], ["blue", "white"], ["white", "yellow"], ["blue", "yellow"],
      ["red", "yellow"], ["blue", "red"]].map(([a, b]) => `<label>${flagC(a)}${a} ↔ ${flagC(b)}${b}
      <input data-dist="${pairKey(a, b)}" type="number" step="0.1" min="0" value="${cfg.distances[pairKey(a, b)] ?? ""}"></label>`).join("")}</div>
    <label>Show distances as</label><select id="s-units">${[["both", "Meters and feet"], ["metric", "Meters"], ["imperial", "Feet and inches"]]
      .map(([v, l]) => `<option value="${v}" ${v === cfg.units ? "selected" : ""}>${l}</option>`).join("")}</select>
    ${chk("s-lights", cfg.lights_enabled, "Light up the flag being played to")}
    ${chk("s-idle", cfg.lights_off_when_idle, "Turn all flag lights off when no match is running")}
    ${chk("s-celebrate", cfg.celebrate, "Flash all lights when the game ends")}
  </div>

  <div class="card"><h2>Announcements</h2>
    ${chk("s-announce", cfg.announce_enabled, "Announce each turn")}
    <label>Speaker (media player)</label><select id="s-mp">${opts(ents.media_players, cfg.media_player)}</select>
    <label>Text-to-speech engine</label><select id="s-tts">${opts(ents.tts, cfg.tts_entity)}</select>
    <label>Language (optional, e.g. en-US)</label><input id="s-lang" value="${esc(cfg.tts_language)}">
    <label>Start of each hole</label><input id="s-tpl" value="${esc(cfg.announce_template)}">
    <label>After each hole (empty: say nothing)</label>
    <input id="s-tpl-leg" value="${esc(cfg.leg_template)}">
    <p class="small muted">{hole_result} {status}</p>
    <label>Extra line before a new hole (optional)</label><input id="s-tpl-hole" value="${esc(cfg.next_hole_template)}">
    <label>Honor, first hole (empty: say nothing)</label><input id="s-tpl-toss" value="${esc(cfg.toss_template)}">
    <label>Honor, later holes (empty: say nothing)</label><input id="s-tpl-honor" value="${esc(cfg.honor_template)}">
    <p class="small muted">{player} {honor} {from} {to} {distance} {from_color} {to_color} {par} {hole} {holes} {course}</p>
    <label>Next match (tournament)</label><input id="s-tpl-match" value="${esc(cfg.match_template)}">
    <label>Match result (tournament)</label><input id="s-tpl-mres" value="${esc(cfg.match_result_template)}">
    <label>Champion (tournament)</label><input id="s-tpl-champ" value="${esc(cfg.champion_template)}">
    <p class="small muted">{round} {a} {b} · {winner} {loser} {result} · {champion} {runner_up}</p>

    <button class="secondary small" id="test-voice">🔊 Test speaker</button>
  </div>

  <div class="card"><h2>Rounds</h2>
    <p class="small muted">A round is a list of holes, each from a start flag to a target flag. Write holes as
      start-target, by flag number or color letter, e.g. <code>R-W, W-Y, Y-B, B-R</code>.
      The 24 built-in rounds are every order of the four flags.</p>
    <div id="courses">${cfg.courses.map(courseRow).join("")}</div>
    <div class="row"><button class="secondary small" id="add-course">+ Add course</button></div>
  </div>

  <div class="card"><h2>General</h2>
    <div class="row">
      <div class="grow"><label>Default round</label><select id="s-dcourse">
        <option value="progressive" ${cfg.default_course === "progressive" ? "selected" : ""}>📈 Longer each round</option>
        <option value="random" ${cfg.default_course === "random" ? "selected" : ""}>🎲 Random</option>${cfg.courses.map((c) =>
        `<option value="${esc(c.id)}" ${c.id === cfg.default_course ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></div>
      <div class="grow"><label>Putt limit per hole (then pick up)</label><input id="s-max" type="number" min="1" max="12" value="${cfg.max_strokes}"></div>
    </div>
    <label>Guest link in the QR code</label>
    <select id="s-glink">
      <option value="external" ${cfg.guest_link === "external" ? "selected" : ""}>Home Assistant's public address + path</option>
      <option value="local" ${cfg.guest_link === "local" ? "selected" : ""}>Local network address (http://pi:8099/)</option></select>
    <label>Path on the public address</label>
    <input id="s-path" value="${esc(cfg.public_path)}" placeholder="golftournament">
    <label>Or a custom link (overrides the above)</label>
    <input id="s-url" placeholder="https://golf.example.com/" value="${esc(cfg.public_url)}">
    <p class="small muted">Now: ${esc(S.join_url || "not detected")}</p>
  </div>

  <div class="card"><button class="big" id="save-settings">Save settings</button>
    <div class="row" style="margin-top:12px"><button class="danger small" id="clear-stats">Clear all-time stats</button></div></div>`;

  el.querySelectorAll("[data-test-light]").forEach((b) => b.addEventListener("click", async () => {
    await saveSettings(true);
    act("api/admin/test_light", { hole: +b.dataset.testLight }, `Flag ${b.dataset.testLight} light on`);
  }));
  $("#test-voice").onclick = async () => { await saveSettings(true); act("api/admin/test_voice", {}, "Sent to speaker"); };
  $("#add-course").onclick = () => $("#courses").insertAdjacentHTML("beforeend",
    courseRow({ id: "", name: "", legs: [] }));
  $("#courses").addEventListener("click", (e) => {
    if (e.target.dataset.delCourse !== undefined) e.target.closest(".course-row").remove();
  });
  $("#save-settings").onclick = () => saveSettings(false);
  $("#clear-stats").onclick = (e) => confirmTwice(e.target) && act("api/admin/clear_stats", {}, "Stats cleared");
}

const COLOR_LETTER = { red: "R", white: "W", yellow: "Y", blue: "B" };
const legText = (legs) => legs.map(([a, b]) =>
  `${COLOR_LETTER[holeOf(a).color] || a}-${COLOR_LETTER[holeOf(b).color] || b}`).join(", ");

function parseLegs(text) {
  const byLetter = {};
  for (const h of S.settings.holes) byLetter[COLOR_LETTER[h.color]] = h.number;
  const tok = (x) => (/^\d$/.test(x) ? +x : byLetter[x.toUpperCase()[0]]);
  return text.split(/[,;]+/).map((leg) => leg.trim().split(/\s*(?:-|>|→|\s)\s*/).filter(Boolean).map(tok))
    .filter((l) => l.length === 2 && l.every((n) => n >= 1 && n <= 4));
}

function courseRow(c) {
  return `<div class="course-row" data-course-id="${esc(c.id)}">
    <input data-c-name value="${esc(c.name)}" placeholder="Round name">
    <input data-c-legs value="${esc(legText(c.legs || []))}" placeholder="R-W, W-Y, Y-B, B-R">
    <button class="danger small" data-del-course>✕</button></div>`;
}

async function saveSettings(quiet) {
  const v = (id) => $(id).value;
  const holes = [1, 2, 3, 4].map((n) => ({
    number: n,
    color: $(`[data-hole-color="${n}"]`).value,
    name: $(`[data-hole-name="${n}"]`).value,
    par: +$(`[data-hole-par="${n}"]`).value,
    light: $(`[data-hole-light="${n}"]`).value,
  }));
  const courses = [...document.querySelectorAll(".course-row")].map((row, i) => ({
    id: row.dataset.courseId || `custom${Date.now().toString(36)}${i}`,
    name: $("[data-c-name]", row).value.trim(),
    legs: parseLegs($("[data-c-legs]", row).value),
  })).filter((c) => c.legs.length);
  const data = {
    holes, courses,
    lights_enabled: $("#s-lights").checked,
    lights_off_when_idle: $("#s-idle").checked,
    celebrate: $("#s-celebrate").checked,
    announce_enabled: $("#s-announce").checked,
    media_player: v("#s-mp"), tts_entity: v("#s-tts"), tts_language: v("#s-lang").trim(),
    announce_template: v("#s-tpl"), next_hole_template: v("#s-tpl-hole"), toss_template: v("#s-tpl-toss"), honor_template: v("#s-tpl-honor"), leg_template: v("#s-tpl-leg"),
    distances: Object.fromEntries([...document.querySelectorAll("[data-dist]")].map((i) => [i.dataset.dist, +i.value])),
    units: v("#s-units"),
    match_template: v("#s-tpl-match"), match_result_template: v("#s-tpl-mres"), champion_template: v("#s-tpl-champ"),
    default_course: v("#s-dcourse"),
    max_strokes: +v("#s-max"), public_url: v("#s-url").trim(),
    guest_link: v("#s-glink"), public_path: v("#s-path").trim(),
  };
  const r = await act("api/admin/settings", data, quiet ? null : "Settings saved");
  if (r && !quiet) loadSettings();
}

// ------------------------------------------------------------------ boot
window.addEventListener("hashchange", routeFromHash);
routeFromHash();
connect();
