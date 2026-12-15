/* Backyard Golf web app: plain JS, no build step. All URLs are relative so the
 * page works both directly (http://pi:8099/) and through Home Assistant ingress. */
"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const toPar = (v) => (v === 0 ? "E" : v > 0 ? `+${v}` : `${v}`);
const parCls = (v) => (v < 0 ? "under" : v > 0 ? "over" : "");

const ORDER_LABELS = [["fixed", "Same order every hole"], ["rotate", "Rotate who starts"],
  ["honors", "Best on last hole starts"]];
let S = null;               // latest server snapshot
let me = JSON.parse(localStorage.getItem("bg_player") || "null");
let pin = localStorage.getItem("bg_pin") || "";
let isAdmin = false;
let showScoreFor = false;   // let a spectator enter a score for the current player
let tab = "play";
let lastTurnKey = "";
let settingsLoaded = false;

// ------------------------------------------------------------------ network
async function api(path, data, opts = {}) {
  const res = await fetch(path, {
    method: data === undefined && !opts.post ? "GET" : "POST",
    headers: { "Content-Type": "application/json", "X-Admin-Pin": pin },
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  let body = {};
  try { body = await res.json(); } catch (e) { /* not json */ }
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
const holeName = (n) => (S.settings.holes.find((h) => h.number === n) || {}).name || `Hole ${n}`;
const myPlayer = () => me && game().players.find((p) => p.id === me.id);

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
  return `<div class="qr"><img alt="QR code" src="qr.svg?data=${encodeURIComponent(url)}">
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
  const cur = game().current;
  const key = cur ? `${game().id}:${cur.step}:${cur.player_id}` : "";
  if (key && key !== lastTurnKey && me && cur.player_id === me.id && navigator.vibrate) {
    navigator.vibrate([200, 100, 200]);
  }
  if (key !== lastTurnKey) showScoreFor = false;
  lastTurnKey = key;
}

function nowCard(cur, big = false) {
  const mine = !big && me && cur.player_id === me.id;
  const next = game().players.find((p) => p.id === cur.next_player_id);
  return `<div class="card now ${mine ? "mine" : ""}">
    ${mine ? `<div class="yourturn">It's your turn!</div>` : `<div class="label">Now putting</div>`}
    <div class="who">${esc(cur.player)}</div>
    <div class="where">${esc(holeName(cur.hole))} · Par ${cur.par}</div>
    <div class="muted small">Hole ${cur.step + 1} of ${cur.steps} · ${esc(game().course.name)}</div>
    ${courseStrip(cur)}
    ${!big && next ? `<div class="muted small" style="margin-top:10px">Up next: <b>${esc(next.name)}</b></div>` : ""}
  </div>`;
}

function courseStrip(cur) {
  const seq = game().course.sequence;
  return `<div class="course-strip">${seq.map((h, i) =>
    `<span class="chip ${i < cur.step ? "done" : ""} ${i === cur.step ? "cur" : ""}">${h}</span>`).join("")}</div>`;
}

function scoreButtons(cur) {
  const max = S.settings.max_strokes;
  let html = `<div class="strokes">`;
  for (let i = 1; i <= max; i++) {
    html += `<button class="${i === 1 ? "ace" : ""}" data-strokes="${i}">${i}${i === max ? "+" : ""}</button>`;
  }
  return html + `</div>`;
}

function renderPlay() {
  const el = $("#view-play");
  const g = game();
  const p = myPlayer();
  let html = "";

  if (g.status === "lobby") {
    if (!p) {
      html += `<div class="card"><h2>Join the competition</h2>
        <div class="row"><input id="join-name" class="grow" maxlength="20" placeholder="Your name"
          autocomplete="nickname" value="${esc(me?.name || "")}">
        <button id="join-btn">Join</button></div></div>`;
    } else {
      html += `<div class="card center"><h2>You're in, ${esc(p.name)}! 🎉</h2>
        <p class="muted">Waiting for the host to start the game.</p>
        <button class="secondary small" id="leave-btn">Leave</button></div>`;
    }
    html += `<div class="card"><h2>Players (${g.players.length})</h2>${playerList(g.players)}</div>`;
    html += `<div class="card">${qrBlock()}</div>`;
  } else if (g.status === "playing") {
    const cur = g.current;
    const mine = me && cur.player_id === me.id;
    html += nowCard(cur);
    html += `<div class="card">`;
    if (mine || showScoreFor) {
      html += `<h2 class="center">How many putts${mine ? "" : ` for ${esc(cur.player)}`}?</h2>${scoreButtons(cur)}`;
    } else {
      html += `<div class="row"><button class="secondary grow" id="score-for">Enter score for ${esc(cur.player)}</button></div>`;
    }
    html += `<div class="row" style="margin-top:12px">
      <button class="secondary small" id="repeat-btn">🔊 Repeat announcement</button></div></div>`;
    html += `<div class="card"><h2>Leaderboard</h2>${boardTable(g.leaderboard, cur)}</div>`;
  } else {
    const winners = g.leaderboard.filter((r) => r.pos === 1 && r.thru);
    html += `<div class="card"><div class="banner">🏆 ${winners.map((w) => esc(w.name)).join(" & ") || "Game over"}</div>
      <p class="center muted">${esc(g.course?.name || "")}</p></div>`;
    html += `<div class="card"><h2>Final results</h2>${boardTable(g.leaderboard)}</div>`;
    html += `<div class="card"><h2>Scorecard</h2>${scorecard()}</div>`;
  }
  el.innerHTML = html;

  $("#join-btn", el)?.addEventListener("click", join);
  $("#join-name", el)?.addEventListener("keydown", (e) => e.key === "Enter" && join());
  $("#leave-btn", el)?.addEventListener("click", leave);
  $("#score-for", el)?.addEventListener("click", () => { showScoreFor = true; renderPlay(); });
  $("#repeat-btn", el)?.addEventListener("click", () => act("api/announce", {}, "Announcing…"));
  el.querySelectorAll("[data-strokes]").forEach((b) =>
    b.addEventListener("click", () => submitScore(+b.dataset.strokes)));
}

function playerList(players, admin = false) {
  if (!players.length) return `<p class="muted">Nobody yet. Scan the QR code to join!</p>`;
  return `<ul class="players">${players.map((p, i) => `<li>
    <span class="dot" style="background:${p.color}"></span>
    <span class="grow">${esc(p.name)}${me && p.id === me.id ? " <span class='muted small'>(you)</span>" : ""}</span>
    ${admin ? `<span class="spacer"></span>
      ${game().status === "lobby" ? `<button class="secondary small" data-up="${i}" ${i ? "" : "disabled"}>▲</button>
      <button class="secondary small" data-down="${i}" ${i < players.length - 1 ? "" : "disabled"}>▼</button>` : ""}
      <button class="danger small" data-remove="${p.id}">✕</button>` : ""}
  </li>`).join("")}</ul>`;
}

function boardTable(rows, cur) {
  if (!rows.length) return `<p class="muted">No players yet.</p>`;
  const total = game().course ? game().course.sequence.length : 0;
  return `<table><thead><tr><th>#</th><th>Player</th><th class="num">Thru</th>
    <th class="num">Putts</th><th class="num">Par</th><th class="num">Aces</th></tr></thead><tbody>
    ${rows.map((r) => `<tr class="${cur && cur.player_id === r.id ? "cur" : ""}">
      <td class="pos">${r.thru ? (r.tied ? "T" : "") + r.pos : "–"}</td>
      <td><span class="dot" style="display:inline-block;background:${r.color}"></span> ${esc(r.name)}</td>
      <td class="num">${total && r.thru === total ? "F" : r.thru}</td>
      <td class="num">${r.strokes}</td>
      <td class="num ${parCls(r.to_par)}">${r.thru ? toPar(r.to_par) : "–"}</td>
      <td class="num">${r.aces || ""}</td></tr>`).join("")}
  </tbody></table>`;
}

function scorecard() {
  const g = game();
  if (!g.course) return "";
  const seq = g.course.sequence, pars = g.course.pars;
  const cur = g.current;
  let html = `<div class="scorecard"><table><thead><tr><th>Hole</th>
    ${seq.map((h) => `<th>${h}</th>`).join("")}<th>Tot</th></tr>
    <tr><th class="muted">Par</th>${pars.map((p) => `<th class="muted">${p}</th>`).join("")}
    <th class="muted">${pars.reduce((a, b) => a + b, 0)}</th></tr></thead><tbody>`;
  for (const r of g.leaderboard) {
    html += `<tr><td>${esc(r.name)}</td>${r.scores.map((s, i) => {
      let cls = "";
      if (s === 1) cls = "sc-ace";
      else if (s != null && s < pars[i]) cls = "sc-under";
      else if (s != null && s > pars[i]) cls = "sc-over";
      if (cur && cur.step === i && cur.player_id === r.id) cls += " sc-cur";
      return `<td><span class="${cls}" style="padding:2px 5px">${s ?? "·"}</span></td>`;
    }).join("")}<td><b>${r.strokes}</b></td></tr>`;
  }
  return html + `</tbody></table></div>`;
}

function renderBoard(el) {
  const g = game();
  let html = "";
  if (g.status === "playing") html += nowCard(g.current);
  html += `<div class="card"><h2>${g.status === "finished" ? "Final results" : "Leaderboard"}</h2>
    ${boardTable(g.leaderboard, g.current)}</div>`;
  if (g.course) html += `<div class="card"><h2>Scorecard</h2>${scorecard()}</div>`;
  html += `<div class="card">${qrBlock()}
    <p class="small muted">Big screen? Open <a href="#tv">TV mode</a>.
    Image for Home Assistant: <a href="leaderboard.png" target="_blank">leaderboard.png</a></p></div>`;
  el.innerHTML = html;
}

function renderTV() {
  const g = game();
  let left = "";
  if (g.status === "playing") left += nowCard(g.current, true);
  else if (g.status === "finished") {
    const winners = g.leaderboard.filter((r) => r.pos === 1 && r.thru);
    left += `<div class="card"><div class="banner">🏆 ${winners.map((w) => esc(w.name)).join(" & ")}</div></div>`;
  } else left += `<div class="card now"><div class="who">Join the game!</div>
    <div class="where">${g.players.length} player(s) ready</div></div>`;
  left += `<div class="card">${boardTable(g.leaderboard, g.current)}</div>`;
  $("#view-tv").innerHTML = `<div class="tv-grid"><div>${left}</div>
    <div><div class="card">${qrBlock()}</div>
    ${g.course ? `<div class="card"><h2>${esc(g.course.name)}</h2>${scorecard()}</div>` : ""}
    <p class="small muted"><a href="#play">Exit TV mode</a></p></div></div>`;
}

// ------------------------------------------------------------------ actions
async function join() {
  const name = $("#join-name").value.trim();
  if (!name) return toast("Please enter your name", true);
  const r = await act("api/join", { name });
  if (r) {
    me = { id: r.player_id, token: r.token, name: r.name };
    localStorage.setItem("bg_player", JSON.stringify(me));
    toast(`Welcome, ${r.name}!`);
  }
}

async function leave() {
  if (!me) return;
  await act("api/leave", { player_id: me.id, token: me.token }, "You left the game");
  me = { name: me.name };
  localStorage.setItem("bg_player", JSON.stringify(me));
}

async function submitScore(strokes) {
  const cur = game().current;
  const r = await act("api/score", { strokes, player_id: cur.player_id, step: cur.step });
  if (r) toast(`${cur.player}: ${strokes} ${strokes === 1 ? "putt — ACE! 🎉" : "putts"}`);
}

async function loadStats() {
  const el = $("#view-stats");
  let data;
  try { data = await api("api/stats"); } catch (e) { el.innerHTML = `<div class="card">${esc(e.message)}</div>`; return; }
  const rows = data.players;
  el.innerHTML = `<div class="card"><h2>All-time</h2>${rows.length ? `<table><thead><tr>
      <th>Player</th><th class="num">Games</th><th class="num">Wins</th><th class="num">Avg putts</th>
      <th class="num">Avg vs par</th><th class="num">Best</th><th class="num">Aces</th></tr></thead><tbody>
      ${rows.map((r) => `<tr><td>${esc(r.name)}</td><td class="num">${r.games}</td><td class="num">${r.wins}</td>
      <td class="num">${r.avg.toFixed(2)}</td>
      <td class="num ${parCls(r.avg_to_par)}">${r.avg_to_par > 0 ? "+" : ""}${r.avg_to_par.toFixed(2)}</td>
      <td class="num">${r.best_to_par == null ? "–" : toPar(r.best_to_par)}</td>
      <td class="num">${r.aces}</td></tr>`).join("")}</tbody></table>`
      : `<p class="muted">Finish a game to start the record book.</p>`}</div>
    <div class="card"><h2>Recent games</h2>${data.games.length ? data.games.map((g) => `
      <div style="margin-bottom:10px"><b>${esc(g.course)}</b>
      <span class="muted small">· ${g.holes} holes · ${new Date(g.finished_at * 1000).toLocaleString()}</span>
      <div class="small">${g.results.map((r) => `${r.pos}. ${esc(r.name)} ${r.strokes} (${toPar(r.to_par)})`).join(" · ")}</div></div>`).join("")
      : `<p class="muted">No games yet.</p>`}</div>`;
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

  if (g.status === "lobby") {
    html += `<div class="card"><h2>Start a game</h2>
      <label>Course</label><select id="g-course">${st.courses.map((c) =>
        `<option value="${esc(c.id)}" ${c.id === st.default_course ? "selected" : ""}>${esc(c.name)} — ${c.holes.join(" → ")}</option>`).join("")}</select>
      <div class="row"><div class="grow"><label>Laps</label>
        <input id="g-laps" type="number" min="1" max="9" value="${st.default_laps}"></div>
        <div class="grow"><label>Turn order</label><select id="g-order">
          ${ORDER_LABELS.map(([v, l]) => `<option value="${v}" ${v === st.default_order ? "selected" : ""}>${l}</option>`).join("")}
        </select></div></div>
      <label class="check"><input type="checkbox" id="g-shuffle"> Shuffle player order</label>
      <button class="big" id="g-start" style="margin-top:12px" ${g.players.length ? "" : "disabled"}>
        Start game (${g.players.length} player${g.players.length === 1 ? "" : "s"})</button></div>`;
  } else if (g.status === "playing") {
    html += nowCard(g.current);
    html += `<div class="card"><h2>Game controls</h2>
      <h3>Score for ${esc(g.current.player)}</h3>${scoreButtons(g.current)}
      <div class="row" style="margin-top:12px">
      <button class="secondary" data-g="undo" ${g.can_undo ? "" : "disabled"}>↶ Undo</button>
      <button class="secondary" data-g="skip">Skip ${esc(g.current.player)} for now</button>
      <button class="secondary" id="h-repeat">🔊 Repeat</button>
      <button class="danger" data-g="end">End game</button></div>
      ${S.last_message ? `<p class="small muted">Last announcement: “${esc(S.last_message)}”</p>` : ""}</div>`;
  } else {
    html += `<div class="card"><h2>Game finished</h2><div class="row">
      <button data-g="new">New game, same players</button>
      <button class="secondary" data-g="undo" ${g.can_undo ? "" : "disabled"}>↶ Undo last score</button>
      </div></div>`;
  }

  html += `<div class="card"><h2>Players</h2>${playerList(g.players, true)}
    ${g.status === "lobby" ? `<div class="row" style="margin-top:10px">
      <input id="add-name" class="grow" maxlength="20" placeholder="Add a player without a phone">
      <button id="add-btn" class="secondary">Add</button></div>` : ""}
    <div class="row" style="margin-top:10px">
      ${g.status !== "playing" ? `<button class="danger small" data-g="reset">Remove everyone</button>` : ""}</div></div>`;
  el.innerHTML = html;

  $("#g-start", el)?.addEventListener("click", () => act("api/admin/start", {
    course_id: $("#g-course").value, laps: +$("#g-laps").value,
    order_mode: $("#g-order").value, shuffle: $("#g-shuffle").checked }));
  el.querySelectorAll("[data-g]").forEach((b) => b.addEventListener("click", () => {
    const a = b.dataset.g;
    if ((a === "end" || a === "reset") && !confirmTwice(b)) return;
    act(`api/admin/game/${a}`);
  }));
  $("#h-repeat", el)?.addEventListener("click", () => act("api/announce", {}, "Announcing…"));
  el.querySelectorAll("[data-strokes]").forEach((b) => b.addEventListener("click", () => submitScore(+b.dataset.strokes)));
  el.querySelectorAll("[data-remove]").forEach((b) => b.addEventListener("click", () => {
    if (confirmTwice(b)) act("api/admin/remove_player", { player_id: b.dataset.remove });
  }));
  const ids = g.players.map((p) => p.id);
  const move = (i, j) => { [ids[i], ids[j]] = [ids[j], ids[i]]; act("api/admin/reorder", { order: ids }); };
  el.querySelectorAll("[data-up]").forEach((b) => b.addEventListener("click", () => move(+b.dataset.up, +b.dataset.up - 1)));
  el.querySelectorAll("[data-down]").forEach((b) => b.addEventListener("click", () => move(+b.dataset.down, +b.dataset.down + 1)));
  const add = async () => {
    const r = await act("api/admin/add_player", { name: $("#add-name").value });
    if (r) $("#add-name").value = "";
  };
  $("#add-btn", el)?.addEventListener("click", add);
  $("#add-name", el)?.addEventListener("keydown", (e) => e.key === "Enter" && add());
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
  <div class="card"><h2>Holes and lights</h2>
    ${cfg.holes.map((h) => `<div style="margin-bottom:14px"><h3>Hole ${h.number}</h3>
      <div class="hole-cfg"><input data-hole-name="${h.number}" value="${esc(h.name)}" placeholder="Name">
      <input data-hole-par="${h.number}" type="number" min="1" max="9" value="${h.par}" title="Par"></div>
      <div class="row" style="margin-top:8px"><select class="grow" data-hole-light="${h.number}">${opts(ents.lights, h.light, "— no light —")}</select>
      <button class="secondary small" data-test-light="${h.number}">Test</button></div></div>`).join("")}
    ${chk("s-lights", cfg.lights_enabled, "Light up the hole being played")}
    ${chk("s-idle", cfg.lights_off_when_idle, "Turn all hole lights off when no game is running")}
    ${chk("s-celebrate", cfg.celebrate, "Flash all lights when the game ends")}
  </div>

  <div class="card"><h2>Announcements</h2>
    ${chk("s-announce", cfg.announce_enabled, "Announce each turn")}
    <label>Speaker (media player)</label><select id="s-mp">${opts(ents.media_players, cfg.media_player)}</select>
    <label>Text-to-speech engine</label><select id="s-tts">${opts(ents.tts, cfg.tts_entity)}</select>
    <label>Language (optional, e.g. en-US)</label><input id="s-lang" value="${esc(cfg.tts_language)}">
    <label>Turn announcement</label><input id="s-tpl" value="${esc(cfg.announce_template)}">
    <label>Extra line when moving to a new hole (optional)</label><input id="s-tpl-hole" value="${esc(cfg.next_hole_template)}">
    <label>End of game</label><input id="s-tpl-end" value="${esc(cfg.finish_template)}">
    <p class="small muted">Placeholders: {player} {hole} {hole_name} {par} {step} {steps} {next_player} {course}.
      End of game: {winner} {wins} {strokes} {to_par} {to_par_text}.</p>
    <button class="secondary small" id="test-voice">🔊 Test speaker</button>
  </div>

  <div class="card"><h2>Courses</h2>
    <p class="small muted">A course is the order the four holes are played in. Write it as hole numbers, e.g. 3,1,4,2.
      The game repeats it for each lap.</p>
    <div id="courses">${cfg.courses.map(courseRow).join("")}</div>
    <div class="row"><button class="secondary small" id="add-course">+ Add course</button></div>
  </div>

  <div class="card"><h2>General</h2>
    <div class="row">
      <div class="grow"><label>Default course</label><select id="s-dcourse">${cfg.courses.map((c) =>
        `<option value="${esc(c.id)}" ${c.id === cfg.default_course ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></div>
      <div class="grow"><label>Default laps</label><input id="s-dlaps" type="number" min="1" max="9" value="${cfg.default_laps}"></div>
    </div>
    <div class="row">
      <div class="grow"><label>Default turn order</label><select id="s-dorder">
        ${ORDER_LABELS.map(([v, l]) => `<option value="${v}" ${v === cfg.default_order ? "selected" : ""}>${l}</option>`).join("")}</select></div>
      <div class="grow"><label>Most putts on one hole</label><input id="s-max" type="number" min="1" max="12" value="${cfg.max_strokes}"></div>
    </div>
    <label>Guest link for the QR code (leave empty to detect)</label>
    <input id="s-url" placeholder="http://192.168.1.20:8099/" value="${esc(cfg.public_url)}">
  </div>

  <div class="card"><button class="big" id="save-settings">Save settings</button>
    <div class="row" style="margin-top:12px"><button class="danger small" id="clear-stats">Clear all-time stats</button></div></div>`;

  el.querySelectorAll("[data-test-light]").forEach((b) => b.addEventListener("click", async () => {
    await saveSettings(true);
    act("api/admin/test_light", { hole: +b.dataset.testLight }, `Hole ${b.dataset.testLight} light on`);
  }));
  $("#test-voice").onclick = async () => { await saveSettings(true); act("api/admin/test_voice", {}, "Sent to speaker"); };
  $("#add-course").onclick = () => $("#courses").insertAdjacentHTML("beforeend",
    courseRow({ id: "", name: "", holes: [] }));
  $("#courses").addEventListener("click", (e) => {
    if (e.target.dataset.delCourse !== undefined) e.target.closest(".course-row").remove();
  });
  $("#save-settings").onclick = () => saveSettings(false);
  $("#clear-stats").onclick = (e) => confirmTwice(e.target) && act("api/admin/clear_stats", {}, "Stats cleared");
}

function courseRow(c) {
  return `<div class="course-row" data-course-id="${esc(c.id)}">
    <input data-c-name value="${esc(c.name)}" placeholder="Course name">
    <input data-c-holes value="${esc(c.holes.join(","))}" placeholder="1,2,3,4" inputmode="numeric">
    <button class="danger small" data-del-course>✕</button></div>`;
}

async function saveSettings(quiet) {
  const v = (id) => $(id).value;
  const holes = [1, 2, 3, 4].map((n) => ({
    number: n,
    name: $(`[data-hole-name="${n}"]`).value,
    par: +$(`[data-hole-par="${n}"]`).value,
    light: $(`[data-hole-light="${n}"]`).value,
  }));
  const courses = [...document.querySelectorAll(".course-row")].map((row, i) => ({
    id: row.dataset.courseId || `custom${Date.now().toString(36)}${i}`,
    name: $("[data-c-name]", row).value.trim(),
    holes: $("[data-c-holes]", row).value.split(/[^0-9]+/).filter(Boolean).map(Number),
  })).filter((c) => c.holes.length);
  const data = {
    holes, courses,
    lights_enabled: $("#s-lights").checked,
    lights_off_when_idle: $("#s-idle").checked,
    celebrate: $("#s-celebrate").checked,
    announce_enabled: $("#s-announce").checked,
    media_player: v("#s-mp"), tts_entity: v("#s-tts"), tts_language: v("#s-lang").trim(),
    announce_template: v("#s-tpl"), next_hole_template: v("#s-tpl-hole"), finish_template: v("#s-tpl-end"),
    default_course: v("#s-dcourse"), default_laps: +v("#s-dlaps"), default_order: v("#s-dorder"),
    max_strokes: +v("#s-max"), public_url: v("#s-url").trim(),
  };
  const r = await act("api/admin/settings", data, quiet ? null : "Settings saved");
  if (r && !quiet) loadSettings();
}

// ------------------------------------------------------------------ boot
window.addEventListener("hashchange", routeFromHash);
routeFromHash();
connect();
