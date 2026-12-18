"use strict";
/* PyMedia web client */
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = t => { t = Math.max(0, Math.floor(t || 0)); const h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = t % 60; return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0"); };
const ICON = { movies: "🎬", shows: "📺", music: "🎵", photos: "🖼️" };

const S = { token: localStorage.getItem("pm_token"), user: null, libs: [] };

async function api(path, opts = {}) {
  const o = { method: opts.method || "GET", headers: {} };
  if (S.token) o.headers.Authorization = "Bearer " + S.token;
  if (opts.body !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(opts.body); }
  const r = await fetch(path, o);
  if (r.status === 401 && !path.startsWith("/api/auth")) { logoutLocal(); throw new Error("Signed out"); }
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(data?.detail || r.statusText);
  return data;
}
const url = (p, params = {}) => {
  const extra = /\/(poster|backdrop|cover)$/.test(p) && S.artV ? { v: S.artV } : {};
  const q = new URLSearchParams({ ...params, ...extra, token: S.token }); return p + (p.includes("?") ? "&" : "?") + q;
};
// shared info lines for movies and shows
function infoBlock(x) {
  let h = "";
  if (x.tagline) h += `<p class="tagline">${esc(x.tagline)}</p>`;
  h += `<p>${esc(x.overview || "")}</p>`;
  const rows = [];
  if (x.genres?.length) rows.push(["Genre", x.genres.join(", ")]);
  if (x.director) rows.push(["Director", x.director]);
  if (x.network) rows.push(["Network", x.network + (x.status ? ` · ${x.status}` : "")]);
  if (x.cast?.length) rows.push(["Starring", x.cast.slice(0, 8).join(", ")]);
  if (rows.length) h += `<dl class="facts">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`;
  const src = { tmdb: ["TMDB", "https://www.themoviedb.org"], tvmaze: ["TVmaze", "https://www.tvmaze.com"], itunes: ["Apple iTunes", "https://www.apple.com/itunes/"] }[x.meta_source];
  if (src) h += `<p class="credit">Information from <a href="${src[1]}" target="_blank" rel="noopener">${src[0]}</a></p>`;
  return h;
}
// admin buttons for artwork and matching
function adminArt(target, id, opts = {}) {
  if (!S.user.is_admin) return "";
  return `<div class="actions admin-art">
    <button class="btn small" data-art="${target}:${id}:${target === "album" ? "cover" : "poster"}">${target === "album" ? "Change cover…" : "Change poster…"}</button>
    ${opts.backdrop ? `<button class="btn small" data-art="${target}:${id}:backdrop">Change background…</button>` : ""}
    ${opts.match ? `<button class="btn small" data-match="${target}:${id}">Fix match…</button>` : ""}
    <button class="btn small" data-refresh="${target}:${id}">Refresh info</button></div>`;
}
function bindAdminArt(root) {
  root.querySelectorAll("[data-art]").forEach(b => b.onclick = () => { const [t, i, ty] = b.dataset.art.split(":"); artPicker(t, +i, ty); });
  root.querySelectorAll("[data-match]").forEach(b => b.onclick = () => { const [t, i] = b.dataset.match.split(":"); matchDialog(t, +i); });
  root.querySelectorAll("[data-refresh]").forEach(b => b.onclick = async () => {
    const [t, i] = b.dataset.refresh.split(":"); b.disabled = true; b.textContent = "Refreshing…";
    try { await api(`/api/refresh/${t}/${i}`, { method: "POST" }); S.artV = Date.now(); toast("Info refreshed"); route(true); }
    catch (e) { toast(e.message); b.disabled = false; b.textContent = "Refresh info"; }
  });
}
function artChanged() { S.artV = Date.now(); closeModal(); route(true); }

async function artPicker(target, id, type) {
  const what = type === "backdrop" ? "background" : (type === "cover" ? "cover" : "poster");
  const box = modal(`<h3>Choose a ${what}</h3><p class="muted">Click a picture to use it. Pictures you choose stay until you click “Use automatic”.</p>
    <div class="toolbar"><label class="btn">Upload an image…<input type="file" id="apFile" accept="image/*" hidden></label>
    <button class="btn" id="apAuto">Use automatic</button><span class="grow"></span><button class="btn" id="apClose">Close</button></div>
    <div id="apGrid" class="art-grid ${type === "backdrop" ? "wide" : (type === "cover" ? "square" : "")}"><span class="muted">Looking for pictures…</span></div>`);
  $("#apClose", box).onclick = closeModal;
  $("#apAuto", box).onclick = async () => { try { await api(`/api/art/${target}/${id}?type=${type}`, { method: "DELETE" }); artChanged(); toast("Back to automatic artwork"); } catch (e) { toast(e.message); } };
  $("#apFile", box).onchange = async e => {
    const f = e.target.files[0]; if (!f) return;
    const fd = new FormData(); fd.append("file", f);
    const r = await fetch(`/api/art/${target}/${id}/upload?type=${type}`, { method: "POST", headers: { Authorization: "Bearer " + S.token }, body: fd });
    if (r.ok) { artChanged(); toast("Image uploaded"); } else toast((await r.json()).detail || "Upload failed");
  };
  try {
    const d = await api(`/api/art/${target}/${id}/candidates?type=${type}`);
    const grid = $("#apGrid", box);
    grid.innerHTML = d.errors.map(e => `<p class="err">${esc(e)}</p>`).join("") + (d.candidates.length
      ? d.candidates.map((c, i) => `<div class="art-cand" data-i="${i}"><img loading="lazy" src="${url(c.preview)}" alt=""><span>${esc(c.source)}</span></div>`).join("")
      : `<span class="muted">No pictures found online. You can upload your own.</span>`);
    grid.querySelectorAll(".art-cand").forEach(el => el.onclick = async () => {
      el.classList.add("busy");
      try { await api(`/api/art/${target}/${id}`, { method: "POST", body: { url: d.candidates[+el.dataset.i].url, type } }); artChanged(); toast(`New ${what} saved`); }
      catch (e) { el.classList.remove("busy"); toast(e.message); }
    });
  } catch (e) { $("#apGrid", box).innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}

async function matchDialog(target, id) {
  const box = modal(`<h3>Fix match</h3><p class="muted">Search for the right ${target === "show" ? "show" : "movie"} and pick it. Its poster and information replace the current ones.</p>
    <div class="toolbar"><input id="mQ" class="grow" placeholder="Title"><input id="mY" type="number" placeholder="Year" style="width:90px"><button class="btn primary" id="mGo">Search</button><button class="btn" id="mClose2">Close</button></div>
    <div id="mRes" class="results"></div>`);
  $("#mClose2", box).onclick = closeModal;
  const go = async first => {
    $("#mRes", box).innerHTML = `<span class="muted">Searching…</span>`;
    try {
      const qs = first ? "" : `?q=${encodeURIComponent($("#mQ", box).value)}${$("#mY", box).value ? "&year=" + $("#mY", box).value : ""}`;
      const d = await api(`/api/match/${target}/${id}${qs}`);
      if (first) $("#mQ", box).value = d.query;
      $("#mRes", box).innerHTML = d.errors.map(e => `<p class="err">${esc(e)}</p>`).join("") + (d.results.length ? d.results.map((r, i) => `<div class="match-row">
        <img src="${r.preview ? url(r.preview) : "/static/icon.svg"}" alt="" onerror="this.src='/static/icon.svg'">
        <span class="name"><b>${esc(r.title)}</b> ${r.year ? `(${r.year})` : ""} <small class="muted">· ${esc(r.source_label)}${r.current ? " · current match" : ""}</small><br><small class="muted">${esc((r.overview || "").slice(0, 180))}</small></span>
        <button class="btn small ${r.current ? "" : "primary"}" data-i="${i}">${r.current ? "Current" : "Choose"}</button></div>`).join("") : `<span class="muted">Nothing found. Try a shorter title or remove the year.</span>`);
      box.querySelectorAll("[data-i]").forEach(b => b.onclick = async () => {
        b.disabled = true; b.textContent = "Loading…";
        const r = d.results[+b.dataset.i];
        try { await api(`/api/match/${target}/${id}`, { method: "POST", body: { source: r.source, id: r.id } }); artChanged(); toast(`Matched to ${r.title}`); }
        catch (e) { b.disabled = false; b.textContent = "Choose"; toast(e.message); }
      });
    } catch (e) { $("#mRes", box).innerHTML = `<p class="err">${esc(e.message)}</p>`; }
  };
  $("#mGo", box).onclick = () => go(false);
  $("#mQ", box).onkeydown = e => { if (e.key === "Enter") go(false); };
  go(true);
}
function toast(msg, ms = 3500) { const t = $("#toast"); t.textContent = msg; t.classList.remove("hidden"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), ms); }

/* ---------------------------------------------------------------- auth */
async function boot() {
  const st = await api("/api/status");
  if (S.token) {
    try { S.user = await api("/api/me"); return start(); } catch { /* fall through */ }
  }
  showAuth(st.needs_setup);
}
function showAuth(setup) {
  $("#app").classList.add("hidden"); $("#auth").classList.remove("hidden");
  $("#authHint").textContent = setup ? "Welcome! Create the admin account to get started." : "Sign in to continue.";
  $("#authBtn").textContent = setup ? "Create admin account" : "Sign in";
  $("#authForm").onsubmit = async e => {
    e.preventDefault(); $("#authErr").textContent = "";
    try {
      const r = await api(setup ? "/api/auth/setup" : "/api/auth/login", { method: "POST", body: { username: $("#authUser").value, password: $("#authPass").value } });
      S.token = r.token; S.user = r.user; localStorage.setItem("pm_token", r.token);
      start(setup);
    } catch (err) { $("#authErr").textContent = err.message; }
  };
}
function logoutLocal() { if (!S.token && !$("#auth").classList.contains("hidden")) return; S.token = null; localStorage.removeItem("pm_token"); closePlayer(); showAuth(false); }

async function start(firstRun) {
  $("#auth").classList.add("hidden"); $("#app").classList.remove("hidden");
  $("#userName").textContent = S.user.username;
  await loadLibs();
  window.onhashchange = route;
  if (firstRun) location.hash = "#/settings";
  route();
  pollStatus();
}
$("#logoutBtn").onclick = async () => { try { await api("/api/auth/logout", { method: "POST" }); } catch { } logoutLocal(); };
$("#menuBtn").onclick = () => $("#side").classList.toggle("open");

async function loadLibs() {
  S.libs = await api("/api/libraries");
  let h = `<a href="#/" data-r="home">🏠 Home</a><h4>Libraries</h4>`;
  for (const l of S.libs) h += `<a href="#/library/${l.id}" data-r="library/${l.id}">${ICON[l.kind]} ${esc(l.name)}</a>`;
  if (!S.libs.length) h += `<p class="muted" style="padding:0 12px;font-size:13px">No libraries yet.</p>`;
  if (S.user.is_admin) h += `<h4>Server</h4><a href="#/settings" data-r="settings">⚙️ Settings</a>`;
  h += `<a href="#/account" data-r="account">👤 Account</a>`;
  $("#side").innerHTML = h;
}

let statusTimer;
async function pollStatus() {
  clearTimeout(statusTimer);
  try {
    const st = await api("/api/scan/status");
    let msg = "";
    if (st.scan.running) msg = `Scanning ${st.scan.library || ""}: ${st.scan.done}/${st.scan.total} — ${st.scan.message}`;
    else if (st.subtitles.running) msg = `Finding subtitles: ${st.subtitles.done}/${st.subtitles.queued} ${st.subtitles.current ? "— " + st.subtitles.current : ""}`;
    const was = $("#scanStatus").dataset.running === "1";
    $("#scanStatus").textContent = msg; $("#scanStatus").dataset.running = st.scan.running ? "1" : "0";
    if (was && !st.scan.running) { await loadLibs(); if (!$("#player").classList.contains("hidden")) { } else route(true); }
  } catch { }
  statusTimer = setTimeout(pollStatus, $("#scanStatus").textContent ? 2000 : 8000);
}

/* ---------------------------------------------------------------- routing */
let searchTimer;
$("#search").oninput = e => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { const q = e.target.value.trim(); location.hash = q ? "#/search/" + encodeURIComponent(q) : "#/"; }, 300); };

async function route(soft) {
  const h = location.hash.replace(/^#\/?/, "");
  const [view, a, b] = h.split("/");
  document.querySelectorAll(".side a").forEach(x => x.classList.toggle("active", x.dataset.r === (view ? (a ? view + "/" + a : view) : "home")));
  $("#side").classList.remove("open");
  closeModal();
  const main = $("#main");
  if (!soft) main.innerHTML = `<div class="p-center" style="position:relative;height:200px"><div class="spinner"></div></div>`;
  try {
    if (!view) await viewHome(main);
    else if (view === "library") await viewLibrary(main, +a, b);
    else if (view === "show") await viewShow(main, +a, b);
    else if (view === "album") await viewAlbum(main, +a);
    else if (view === "item") await viewItem(main, +a);
    else if (view === "search") await viewSearch(main, decodeURIComponent(a || ""));
    else if (view === "settings") await viewSettings(main);
    else if (view === "account") await viewAccount(main);
    else main.innerHTML = "<p>Not found</p>";
  } catch (e) { main.innerHTML = `<p class="err">${esc(e.message)}</p>`; }
  if (!soft) window.scrollTo(0, 0);
}

/* ---------------------------------------------------------------- cards */
function card(x, type) {
  if (type === "shows") return `<a class="card" href="#/show/${x.id}"><div class="art" style="background-image:url('${url(`/api/shows/${x.id}/poster`)}')"><div class="ph">📺</div>${x.episodes && x.watched_count >= x.episodes ? "" : (x.episodes ? `<span class="badge">${x.episodes - (x.watched_count || 0)}</span>` : "")}</div><div class="t">${esc(x.title)}</div><div class="s">${x.year || ""}</div></a>`;
  if (type === "albums") return `<a class="card square" href="#/album/${x.id}"><div class="art" style="background-image:url('${url(`/api/albums/${x.id}/cover`)}')"><div class="ph">🎵</div></div><div class="t">${esc(x.title)}</div><div class="s">${esc(x.artist)}</div></a>`;
  if (type === "photos") return `<div class="card square" data-photo="${x.id}"><div class="art" style="background-image:url('${url(`/api/items/${x.id}/poster`)}')"></div></div>`;
  const pct = x.position && x.duration ? Math.min(100, x.position / x.duration * 100) : 0;
  const wide = x.kind === "episode";
  const sub = x.kind === "episode" ? `${esc(x.show_name || "")} · S${x.season}E${x.episode}` : (x.year || "");
  return `<a class="card" href="#/item/${x.id}"><div class="art" style="background-image:url('${url(`/api/items/${x.id}/poster`)}')">${wide ? "" : ""}${pct ? `<div class="bar" style="width:${pct}%"></div>` : ""}${x.watched ? `<span class="badge">✓</span>` : ""}</div><div class="t">${esc(x.title)}</div><div class="s">${sub}</div></a>`;
}
function bindPhotos(root, list) {
  root.querySelectorAll("[data-photo]").forEach(el => el.onclick = () => openLightbox(list, list.findIndex(p => p.id == el.dataset.photo)));
}
// hide the placeholder icon once artwork has loaded
function artLoaded(root) {
  root.querySelectorAll(".art").forEach(a => {
    const m = /url\('([^']+)'\)/.exec(a.getAttribute("style") || ""); if (!m) return;
    const i = new Image(); i.onload = () => a.querySelector(".ph")?.remove(); i.src = m[1];
  });
}

/* ---------------------------------------------------------------- views */
async function viewHome(main) {
  const d = await api("/api/home");
  let h = "";
  if (!S.libs.length) {
    h = `<h2>Welcome to PyMedia</h2><p class="muted">No libraries yet.</p>` + (S.user.is_admin ? `<a class="btn primary" href="#/settings">Add a library</a>` : `<p class="muted">Ask the server admin to add some.</p>`);
  }
  if (d.continue.length) h += `<h3>Continue Watching</h3><div class="row wide">${d.continue.map(x => card(x)).join("")}</div>`;
  for (const r of d.recent) {
    const wide = r.type === "movies" && r.library.kind === "shows";
    h += `<h3><a href="#/library/${r.library.id}">Recently added in ${esc(r.library.name)} ›</a></h3><div class="row ${wide ? "wide" : ""}">${r.items.map(x => card(x, r.type)).join("")}</div>`;
  }
  main.innerHTML = h; artLoaded(main);
  d.recent.filter(r => r.type === "photos").forEach(r => bindPhotos(main, r.items));
}

async function viewLibrary(main, id, sort = "title") {
  const d = await api(`/api/libraries/${id}/items?sort=${sort}`);
  const sorts = d.type === "photos" ? "" : `<select id="sort">${[["title", "Title"], ["added", "Recently added"], ["year", "Year"]].map(([v, t]) => `<option value="${v}" ${v === sort ? "selected" : ""}>${t}</option>`).join("")}</select>`;
  let h = `<div class="toolbar"><h2>${ICON[d.library.kind]} ${esc(d.library.name)} <span class="muted" style="font-size:15px">${d.items.length}</span></h2>${sorts}`;
  if (S.user.is_admin) h += `<button class="btn" id="metaBtn" title="Look up posters and info again">Refresh info</button><button class="btn" id="scanBtn">Scan</button>`;
  h += `</div>`;
  if (!d.items.length) h += `<p class="muted">Nothing here yet. ${S.user.is_admin ? "Check the folders in Settings, then scan." : ""}</p>`;
  if (d.type === "photos") {
    const groups = {};
    d.items.forEach(p => (groups[(p.taken_at || "").slice(0, 7) || "Unknown"] ||= []).push(p));
    for (const [k, list] of Object.entries(groups)) {
      const label = k === "Unknown" ? k : new Date(k + "-01T00:00").toLocaleDateString(undefined, { year: "numeric", month: "long" });
      h += `<h3>${label}</h3><div class="grid">${list.map(x => card(x, "photos")).join("")}</div>`;
    }
  } else h += `<div class="grid">${d.items.map(x => card(x, d.type)).join("")}</div>`;
  main.innerHTML = h; artLoaded(main);
  if (d.type === "photos") bindPhotos(main, d.items);
  $("#sort") && ($("#sort").onchange = e => location.hash = `#/library/${id}/${e.target.value}`);
  $("#metaBtn") && ($("#metaBtn").onclick = async () => { await api(`/api/libraries/${id}/refresh-metadata`, { method: "POST" }); toast("Looking up posters and info…"); pollStatus(); });
  $("#scanBtn") && ($("#scanBtn").onclick = async () => { await api(`/api/libraries/${id}/scan`, { method: "POST" }); toast("Scan started"); pollStatus(); });
}

async function viewAlbum(main, id) {
  const d = await api(`/api/albums/${id}`);
  const a = d.album;
  const total = d.tracks.reduce((s, t) => s + (t.duration || 0), 0);
  let h = `<div class="detail"><div class="poster" style="aspect-ratio:1;background-image:url('${url(`/api/albums/${id}/cover`)}')"></div><div class="info">
    <h1>${esc(a.title)}</h1><div class="meta"><span>${esc(a.artist)}</span>${a.year ? `<span>${a.year}</span>` : ""}<span>${d.tracks.length} tracks · ${fmt(total)}</span></div>
    <div class="actions"><button class="btn primary" id="playAll">▶ Play</button><button class="btn" id="shuffle">Shuffle</button><button class="btn" id="enqueue">Add to queue</button></div>${adminArt("album", id)}</div></div>
    <table class="tracks"><tbody>${d.tracks.map((t, i) => `<tr data-i="${i}" data-id="${t.id}"><td class="n">${t.track_no || i + 1}</td><td>${esc(t.title)}${t.artist && t.artist !== a.artist ? ` <span class="muted">— ${esc(t.artist)}</span>` : ""}</td><td class="d">${fmt(t.duration)}</td></tr>`).join("")}</tbody></table>`;
  main.innerHTML = h;
  const tracks = d.tracks.map(t => ({ ...t, album: a.title, album_artist: a.artist }));
  main.querySelectorAll(".tracks tr").forEach(tr => tr.onclick = () => Music.play(tracks, +tr.dataset.i));
  $("#playAll").onclick = () => Music.play(tracks, 0);
  $("#shuffle").onclick = () => Music.play([...tracks].sort(() => Math.random() - .5), 0);
  $("#enqueue").onclick = () => { Music.enqueue(tracks); toast(`Added ${tracks.length} tracks to the queue`); };
  bindAdminArt(main);
  Music.highlight();
}

/* ---------- Plex/IMDb-style detail pages ---------- */
const fmtDate = d => { if (!d) return ""; const t = new Date(d + "T00:00"); return isNaN(t) ? d : t.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }); };
const runtimeText = m => m ? (m >= 60 ? `${Math.floor(m / 60)} h ${m % 60 ? (m % 60) + " min" : ""}` : `${m} min`).trim() : "";
function chips(list) { return list?.length ? `<div class="chips">${list.map(g => `<span class="chip">${esc(g)}</span>`).join("")}</div>` : ""; }
function linksRow(x) {
  const l = [];
  if (x.imdb_id) l.push(`<a class="btn small" target="_blank" rel="noopener" href="https://www.imdb.com/title/${esc(x.imdb_id)}/">IMDb ↗</a>`);
  const names = { tmdb: "TMDB", tvmaze: "TVmaze", itunes: "Apple TV", wikipedia: "Wikipedia" };
  if (x.web_url && names[x.meta_source]) l.push(`<a class="btn small" target="_blank" rel="noopener" href="${esc(x.web_url)}">${names[x.meta_source]} ↗</a>`);
  return l.join("");
}
function castRow(target, id, cast) {
  if (!cast?.length) return "";
  return `<h3>Cast</h3><div class="cast-row">${cast.map((c, i) => `<div class="person">
    <div class="face" ${c.has_photo ? `style="background-image:url('${url(`/api/cast/${target}/${id}/${i}`)}')"` : ""}>${c.has_photo ? "" : esc((c.name || "?").split(" ").map(w => w[0]).slice(0, 2).join(""))}</div>
    <b>${esc(c.name)}</b>${c.character ? `<small>${esc(c.character)}</small>` : ""}</div>`).join("")}</div>`;
}
function metaWarning(x) {
  if (!S.user.is_admin || x.meta_source || !x.meta_error) return "";
  return `<p class="warn">PyMedia couldn't find this online (${esc(x.meta_error)}). Use <b>Fix match…</b> to search by hand, or check the folder/file name.</p>`;
}
function hero(bg, inner) {
  return `<section class="hero">${bg ? `<div class="hero-bg" style="background-image:url('${bg}')"></div>` : ""}<div class="hero-inner">${inner}</div></section>`;
}

async function viewShow(main, id, season) {
  const d = await api(`/api/shows/${id}`);
  const s = d.show;
  const cur = d.seasons.find(x => x.season == season) || d.seasons.find(x => x.episodes.some(e => e.id === d.next_episode?.id)) || d.seasons[0];
  const years = s.premiered ? (s.premiered.slice(0, 4) + (s.ended ? "–" + s.ended.slice(0, 4) : (s.status === "Running" ? "–" : ""))) : (s.year || "");
  const facts = [];
  if (s.creators?.length) facts.push(["Created by", s.creators.join(", ")]);
  if (s.network) facts.push(["Network", s.network]);
  if (s.status) facts.push(["Status", s.status]);
  if (s.premiered) facts.push(["First aired", fmtDate(s.premiered)]);
  let h = hero(s.has_backdrop ? url(`/api/shows/${id}/backdrop`) : "", `
    <div class="poster big" style="background-image:url('${url(`/api/shows/${id}/poster`)}')"></div>
    <div class="info">
      <h1>${esc(s.name)} ${years ? `<span class="yr">(${years})</span>` : ""}</h1>
      <div class="meta">${s.rating ? `<span class="star">★ ${(+s.rating).toFixed(1)}<small>/10</small></span>` : ""}<span>TV series</span>${s.runtime ? `<span>${runtimeText(s.runtime)}</span>` : ""}<span>${d.seasons.length} season${d.seasons.length > 1 ? "s" : ""} · ${s.episode_count} episode${s.episode_count === 1 ? "" : "s"}</span></div>
      ${chips(s.genres)}
      <p class="overview">${esc(s.overview || "No summary yet.")}</p>
      ${facts.length ? `<dl class="facts">${facts.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>` : ""}
      <div class="actions">${d.next_episode ? `<button class="btn primary" id="playNext">▶ ${d.next_episode.position ? "Resume" : "Play"} S${d.next_episode.season} · E${d.next_episode.episode}</button>` : ""}${linksRow(s)}</div>
      ${metaWarning(s)}
      ${adminArt("show", id, { backdrop: true, match: true })}
      ${creditLine(s.meta_source)}
    </div>`);
  h += castRow("show", id, s.cast);
  h += `<h3>Seasons</h3><div class="season-row">${d.seasons.map(x => `<a class="season-card ${x === cur ? "on" : ""}" href="#/show/${id}/${x.season}">
      <div class="art" style="background-image:url('${url(`/api/shows/${id}/seasons/${x.season}/poster`)}')">${x.watched === x.episodes.length ? `<span class="badge">✓</span>` : ""}</div>
      <b>${esc(x.name)}</b><small>${x.episodes.length} episode${x.episodes.length > 1 ? "s" : ""}${x.year ? " · " + x.year : ""}</small></a>`).join("")}</div>`;
  h += `<div class="season-head"><h3>${esc(cur.name)}</h3>${cur.overview ? `<p class="muted">${esc(cur.overview)}</p>` : ""}</div><div class="episodes">`;
  for (const e of cur.episodes) {
    const pct = e.position && e.duration ? e.position / e.duration * 100 : 0;
    const bits = [e.airdate ? "Aired " + fmtDate(e.airdate) : "", runtimeText(e.runtime || (e.duration ? Math.round(e.duration / 60) : 0)), e.rating ? `★ ${(+e.rating).toFixed(1)}` : ""].filter(Boolean);
    h += `<div class="ep" data-id="${e.id}"><div class="art" style="background-image:url('${url(`/api/items/${e.id}/poster`)}')"><span class="play-ov" data-play="${e.id}">▶</span>${pct ? `<div class="bar" style="width:${pct}%"></div>` : ""}${e.watched ? `<span class="badge">✓</span>` : ""}</div>
      <div class="grow"><div class="ep-title"><b>${e.episode}. ${esc(e.title)}</b></div><div class="num">${bits.join(" · ")}</div><p class="syn">${esc(e.overview || "No synopsis yet.")}</p></div></div>`;
  }
  main.innerHTML = h + "</div>";
  main.querySelectorAll(".ep").forEach(el => el.onclick = e => { if (e.target.dataset.play) playVideo(+e.target.dataset.play); else location.hash = `#/item/${el.dataset.id}`; });
  $("#playNext") && ($("#playNext").onclick = () => playVideo(d.next_episode.id));
  bindAdminArt(main);
}

function creditLine(src) {
  const s = { tmdb: ["TMDB", "https://www.themoviedb.org"], tvmaze: ["TVmaze", "https://www.tvmaze.com"], itunes: ["Apple iTunes", "https://www.apple.com/itunes/"], wikipedia: ["Wikipedia", "https://en.wikipedia.org"] }[src];
  return s ? `<p class="credit">Information from <a href="${s[1]}" target="_blank" rel="noopener">${s[0]}</a></p>` : "";
}

async function viewItem(main, id) {
  const d = await api(`/api/items/${id}`);
  const ep = d.kind === "episode";
  const len = d.runtime || (d.duration ? Math.round(d.duration / 60) : 0);
  const meta = [d.content_rating ? `<span class="pill">${esc(d.content_rating)}</span>` : "", len ? `<span>${runtimeText(len)}</span>` : "",
    d.rating ? `<span class="star">★ ${(+d.rating).toFixed(1)}<small>/10</small></span>` : "", ep && d.airdate ? `<span>Aired ${fmtDate(d.airdate)}</span>` : "",
    d.height ? `<span>${d.height}p</span>` : ""].join("");
  const facts = [];
  if (d.director) facts.push(["Director", d.director]);
  const inner = `
    <div class="poster ${ep ? "wide" : "big"}" style="background-image:url('${url(`/api/items/${id}/poster`)}')"></div>
    <div class="info">
      ${ep ? `<a href="#/show/${d.show_id}/${d.season}" class="show-link">${esc(d.show_name)}</a><div class="muted">Season ${d.season} · Episode ${d.episode}</div>` : ""}
      <h1>${esc(d.title)} ${!ep && d.year ? `<span class="yr">(${d.year})</span>` : ""}</h1>
      <div class="meta">${meta}</div>
      ${chips(d.genres)}
      ${d.tagline ? `<p class="tagline">${esc(d.tagline)}</p>` : ""}
      <h4 class="label">${ep ? "Episode synopsis" : "Synopsis"}</h4>
      <p class="overview">${esc(d.overview || "No synopsis yet.")}</p>
      ${facts.length ? `<dl class="facts">${facts.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>` : ""}
      <div class="actions">
        ${d.position ? `<button class="btn primary" id="resume">▶ Resume from ${fmt(d.position)}</button><button class="btn" id="restart">Play from start</button>` : `<button class="btn primary" id="restart">▶ Play</button>`}
        <button class="btn" id="watched">${d.watched ? "✓ Watched" : "Mark watched"}</button>
        ${ep && d.prev_id ? `<a class="btn" href="#/item/${d.prev_id}">‹ Previous</a>` : ""}${ep && d.next_id ? `<a class="btn" href="#/item/${d.next_id}">Next ›</a>` : ""}
        ${linksRow(d)}
      </div>
      ${metaWarning(d)}
      ${adminArt("item", id, { backdrop: !ep, match: !ep })}
      ${creditLine(d.meta_source)}
    </div>`;
  let h = hero(d.has_backdrop ? url(`/api/items/${id}/backdrop`) : "", inner);
  if (!ep) h += castRow("item", id, d.cast);
  h += `<div class="panel-row"><div><h3>Subtitles</h3><div class="sublist" id="subs"></div>
    <div class="actions"><button class="btn" id="findSubs">Find subtitles online…</button><button class="btn" id="autoSubs">Auto-download missing</button></div></div>
    <div><h3>File</h3><p class="muted small">${d.direct_play ? "Plays directly in the browser" : "Converted for the browser while playing"}${d.vcodec ? ` · ${esc((d.vcodec || "").toUpperCase())}${d.acodec ? "/" + esc(d.acodec.toUpperCase()) : ""}` : ""}</p>
    <a class="btn small" href="${url(`/api/items/${id}/file`)}" download>Download file</a>
    ${S.user.is_admin ? `<p class="muted small" style="overflow-wrap:anywhere">${esc(d.path)}</p>` : ""}</div></div>`;
  main.innerHTML = h;
  const renderSubs = list => {
    $("#subs").innerHTML = list.length ? list.map(s => `<div><span>${esc(s.label)}${s.text_based ? "" : ' <span class="muted">(picture-based, desktop app only)</span>'}</span>${S.user.is_admin && s.source !== "embedded" ? `<button class="btn small" data-del="${s.id}">Remove</button>` : ""}</div>`).join("") : `<span class="muted">No subtitles yet.</span>`;
    $("#subs").querySelectorAll("[data-del]").forEach(b => b.onclick = async () => { await api(`/api/subtitles/${b.dataset.del}`, { method: "DELETE" }); renderSubs(await api(`/api/items/${id}/subtitles`)); });
  };
  renderSubs(d.subtitles);
  bindAdminArt(main);
  $("#resume") && ($("#resume").onclick = () => playVideo(id, d.position));
  $("#restart").onclick = () => playVideo(id, 0);
  $("#watched").onclick = async () => { await api(`/api/items/${id}/watched`, { method: "POST", body: { watched: !d.watched } }); route(true); };
  $("#findSubs").onclick = () => subtitleSearch(id, list => renderSubs(list));
  $("#autoSubs").onclick = async e => {
    e.target.disabled = true; e.target.textContent = "Searching…";
    try { const r = await api(`/api/items/${id}/subtitles/auto`, { method: "POST" }); renderSubs(r.subtitles); toast(r.downloaded.length ? `Downloaded: ${r.downloaded.join(", ")}` : (r.errors[0] || (r.missing.length ? "Nothing found for: " + r.missing.join(", ") : "All your languages are already there"))); }
    catch (err) { toast(err.message); }
    e.target.disabled = false; e.target.textContent = "Auto-download missing";
  };
}

async function viewSearch(main, q) {
  const d = await api(`/api/search?q=${encodeURIComponent(q)}`);
  let h = `<h2>Results for “${esc(q)}”</h2>`;
  if (d.movies.length) h += `<h3>Movies</h3><div class="grid">${d.movies.map(x => card(x)).join("")}</div>`;
  if (d.shows.length) h += `<h3>TV shows</h3><div class="grid">${d.shows.map(x => card(x, "shows")).join("")}</div>`;
  if (d.episodes.length) h += `<h3>Episodes</h3><div class="grid wide">${d.episodes.map(x => card(x)).join("")}</div>`;
  if (d.albums.length) h += `<h3>Albums</h3><div class="grid">${d.albums.map(x => card(x, "albums")).join("")}</div>`;
  if (d.tracks.length) h += `<h3>Songs</h3><table class="tracks"><tbody>${d.tracks.map((t, i) => `<tr data-i="${i}"><td>${esc(t.title)} <span class="muted">— ${esc(t.artist || "")}</span></td><td class="d">${fmt(t.duration)}</td></tr>`).join("")}</tbody></table>`;
  if (h.indexOf("<h3>") < 0) h += `<p class="muted">Nothing found.</p>`;
  main.innerHTML = h; artLoaded(main);
  main.querySelectorAll(".tracks tr").forEach(tr => tr.onclick = () => Music.play(d.tracks, +tr.dataset.i));
}

/* ---------------------------------------------------------------- subtitles search dialog */
function modal(html) { $("#modalBox").innerHTML = html; $("#modal").classList.remove("hidden"); return $("#modalBox"); }
function closeModal() { $("#modal").classList.add("hidden"); }
$("#modal").onclick = e => { if (e.target.id === "modal") closeModal(); };

async function subtitleSearch(id, done) {
  const langs = (S.settings?.subtitle_languages || ["en"]).join(", ");
  const box = modal(`<h3>Find subtitles</h3><div class="toolbar"><input id="ssLang" value="${esc(langs)}" title="Language codes, e.g. en, es"><button class="btn primary" id="ssGo">Search</button><button class="btn" id="ssClose">Close</button></div><div class="results" id="ssRes"><span class="muted">Searching…</span></div>`);
  const go = async () => {
    $("#ssRes", box).innerHTML = `<span class="muted">Searching…</span>`;
    try {
      const r = await api(`/api/items/${id}/subtitles/search`, { method: "POST", body: { languages: $("#ssLang", box).value.split(/[,\s]+/).filter(Boolean) } });
      let h = r.errors.map(e => `<p class="err">${esc(e)}</p>`).join("");
      h += r.results.length ? r.results.map((x, i) => `<div><b>${esc(x.lang.toUpperCase())}</b><span class="name">${esc(x.name)}<br><small class="muted">${x.provider === "opensubtitles" ? "OpenSubtitles" : "Podnapisi"}${x.hash_match ? " · exact file match" : ""}${x.hearing_impaired ? " · SDH" : ""} · ${x.downloads} downloads</small></span><button class="btn small" data-i="${i}">Download</button></div>`).join("") : (r.errors.length ? "" : `<span class="muted">No subtitles found.</span>`);
      $("#ssRes", box).innerHTML = h;
      box.querySelectorAll("[data-i]").forEach(b => b.onclick = async () => {
        b.disabled = true; b.textContent = "…";
        try { const res = await api(`/api/items/${id}/subtitles/download`, { method: "POST", body: r.results[+b.dataset.i] }); b.textContent = "✓ Added"; done && done(res.subtitles, res.id); }
        catch (e) { b.textContent = "Failed"; toast(e.message); }
      });
    } catch (e) { $("#ssRes", box).innerHTML = `<p class="err">${esc(e.message)}</p>`; }
  };
  $("#ssGo", box).onclick = go; $("#ssClose", box).onclick = closeModal; go();
}

/* ---------------------------------------------------------------- video player */
const P = { item: null, offset: 0, direct: true, quality: localStorage.getItem("pm_quality") || "original", lastSave: 0, sub: localStorage.getItem("pm_sub_lang") || "" };
const video = $("#video");

async function playVideo(id, startAt) {
  Music.pause();
  const it = await api(`/api/items/${id}`);
  P.item = it; P.direct = it.direct_play;
  if (startAt === undefined) startAt = it.position || 0;
  $("#player").classList.remove("hidden");
  $("#pTitle").textContent = it.kind === "episode" ? `${it.show_name} · S${it.season}E${it.episode} · ${it.title}` : it.title;
  $("#pNext").classList.toggle("hidden", !it.next_id);
  $("#pQuality").value = P.quality;
  buildSubMenu(it.subtitles);
  load(startAt);
  document.documentElement.requestFullscreen?.().catch(() => { });
  idle();
}
function curTime() { return P.direct ? video.currentTime : P.offset + video.currentTime; }
function duration() { return P.item?.duration || video.duration || 0; }
function load(at) {
  at = Math.max(0, Math.min(at, Math.max(0, duration() - 1)));
  $("#pSpinner").classList.remove("hidden");
  const transcode = !P.direct || P.quality !== "original";
  if (!transcode) { P.offset = 0; P.mode = "direct"; video.src = url(`/api/items/${P.item.id}/file`); video.currentTime = at; }
  else { P.offset = at; P.mode = "stream"; video.src = url(`/api/items/${P.item.id}/stream`, { start: at.toFixed(2), quality: P.quality }); }
  P.direct = !transcode;
  applySub();
  video.play().catch(() => { });
}
function seekTo(t) {
  if (P.direct) video.currentTime = Math.max(0, Math.min(t, duration()));
  else load(t);
}
function buildSubMenu(list) {
  const sel = $("#pSubs");
  const usable = list.filter(s => s.text_based);
  sel.innerHTML = `<option value="">Subtitles off</option>` + usable.map(s => `<option value="${s.id}">${esc(s.label)}</option>`).join("") + `<option value="find">Find online…</option>`;
  const pref = usable.find(s => s.lang === P.sub && !s.forced) || usable.find(s => s.forced && (S.settings?.subtitle_languages || ["en"]).includes(s.lang));
  sel.value = P.sub && pref ? pref.id : (pref && pref.forced ? pref.id : "");
}
function applySub() {
  [...video.querySelectorAll("track")].forEach(t => t.remove());
  const id = $("#pSubs").value;
  if (!id || id === "find") return;
  const tr = document.createElement("track");
  tr.kind = "subtitles"; tr.default = true; tr.srclang = "xx";
  tr.src = url(`/api/subtitles/${id}.vtt`, { offset: P.direct ? 0 : P.offset.toFixed(2) });
  video.appendChild(tr);
  tr.addEventListener("load", () => {
    tr.track.mode = "showing";
    // keep subtitles above the control bar
    for (const c of tr.track.cues || []) { c.snapToLines = false; c.line = 84; }
  });
  tr.track.mode = "showing";
}
$("#pSubs").onchange = e => {
  if (e.target.value === "find") {
    e.target.value = "";
    video.pause();
    subtitleSearch(P.item.id, (list, newId) => { P.item.subtitles = list; buildSubMenu(list); if (newId) { $("#pSubs").value = newId; applySub(); } });
    return;
  }
  const s = P.item.subtitles.find(x => x.id == e.target.value);
  P.sub = s ? s.lang : ""; localStorage.setItem("pm_sub_lang", P.sub);
  applySub();
};
$("#pQuality").onchange = e => { P.quality = e.target.value; localStorage.setItem("pm_quality", P.quality); const t = curTime(); P.direct = P.item.direct_play; load(t); };
$("#pPlay").onclick = () => video.paused ? video.play() : video.pause();
$("#pBack").onclick = () => seekTo(curTime() - 10);
$("#pFwd").onclick = () => seekTo(curTime() + 30);
$("#pVol").oninput = e => video.volume = e.target.value;
$("#pFull").onclick = () => document.fullscreenElement ? document.exitFullscreen() : $("#player").requestFullscreen();
$("#pNext").onclick = () => { saveProgress(true); if (P.item.next_id) playVideo(P.item.next_id, 0); };
$("#pClose").onclick = closePlayer;
video.onclick = () => $("#pPlay").click();
video.ondblclick = () => $("#pFull").click();
video.onplay = () => $("#pPlay").innerHTML = "&#10074;&#10074;";
video.onpause = () => { $("#pPlay").innerHTML = "&#9654;"; saveProgress(true); };
video.onwaiting = () => $("#pSpinner").classList.remove("hidden");
video.onplaying = video.oncanplay = () => $("#pSpinner").classList.add("hidden");
video.onerror = () => {
  if (P.item && P.mode === "direct") { P.direct = false; load(curTime()); toast("Switching to converted playback"); }
  else if (P.item) { $("#pSpinner").classList.add("hidden"); toast("This file can't be played. Is FFmpeg installed on the server?"); }
};
video.onended = () => { saveProgress(true); if (P.item?.next_id) playVideo(P.item.next_id, 0); };
video.ontimeupdate = () => {
  const t = curTime(), d = duration();
  $("#pFill").style.width = (d ? t / d * 100 : 0) + "%";
  if (!P.direct && d) { $("#pBuf").style.left = (P.offset / d * 100) + "%"; $("#pBuf").style.width = (video.buffered.length ? video.buffered.end(video.buffered.length - 1) / d * 100 : 0) + "%"; }
  else if (video.buffered.length && d) { $("#pBuf").style.left = "0"; $("#pBuf").style.width = video.buffered.end(video.buffered.length - 1) / d * 100 + "%"; }
  $("#pTime").textContent = `${fmt(t)} / ${fmt(d)}`;
  if (Date.now() - P.lastSave > 10000) saveProgress();
};
const seekBar = $("#pSeek");
seekBar.onclick = e => { const r = seekBar.getBoundingClientRect(); seekTo((e.clientX - r.left) / r.width * duration()); };
seekBar.onmousemove = e => { const r = seekBar.getBoundingClientRect(); const x = e.clientX - r.left; $("#pHover").style.left = x + "px"; $("#pHover").textContent = fmt(x / r.width * duration()); };
function saveProgress(force) {
  if (!P.item || (!force && video.paused)) return;
  P.lastSave = Date.now();
  const body = JSON.stringify({ item_id: P.item.id, position: curTime(), duration: duration() });
  fetch("/api/progress", { method: "POST", headers: { "Content-Type": "application/json", Authorization: "Bearer " + S.token }, body, keepalive: true }).catch(() => { });
}
function closePlayer() {
  if (!P.item) { $("#player").classList.add("hidden"); return; }
  saveProgress(true);
  video.pause(); video.removeAttribute("src"); video.load();
  P.item = null;
  $("#player").classList.add("hidden");
  if (document.fullscreenElement) document.exitFullscreen().catch(() => { });
  if (location.hash.startsWith("#/item") || location.hash.startsWith("#/show") || !location.hash || location.hash === "#/") route(true);
}
let idleT;
function idle() { $("#player").classList.remove("idle"); clearTimeout(idleT); idleT = setTimeout(() => { if (!video.paused) $("#player").classList.add("idle"); }, 3000); }
$("#player").onmousemove = idle; $("#player").ontouchstart = idle;
document.addEventListener("keydown", e => {
  if (e.target.matches("input, select, textarea")) return;
  if (!$("#lightbox").classList.contains("hidden")) {
    if (e.key === "ArrowRight") LB.step(1); else if (e.key === "ArrowLeft") LB.step(-1); else if (e.key === "Escape") LB.close();
    return;
  }
  if ($("#player").classList.contains("hidden")) { if (e.key === " " && Music.audio.src) { e.preventDefault(); Music.toggle(); } return; }
  idle();
  if (e.key === " " || e.key === "k") { e.preventDefault(); $("#pPlay").click(); }
  else if (e.key === "ArrowRight") seekTo(curTime() + 10);
  else if (e.key === "ArrowLeft") seekTo(curTime() - 10);
  else if (e.key === "f") $("#pFull").click();
  else if (e.key === "Escape" && !document.fullscreenElement) closePlayer();
});
window.addEventListener("beforeunload", () => saveProgress(true));

/* ---------------------------------------------------------------- music */
const Music = {
  audio: $("#audio"), queue: [], i: -1, offset: 0, transcoded: false,
  play(list, i) { this.queue = [...list]; this.i = i; this.load(); },
  enqueue(list) { if (!this.queue.length) return this.play(list, 0); this.queue.push(...list); this.renderQueue(); },
  cur() { return this.queue[this.i]; },
  load(at = 0) {
    const t = this.cur(); if (!t) return;
    $("#musicBar").classList.remove("hidden");
    $("#mTitle").textContent = t.title; $("#mArtist").textContent = [t.artist, t.album].filter(Boolean).join(" — ");
    $("#mCover").src = t.album_id ? url(`/api/albums/${t.album_id}/cover`) : "/static/icon.svg";
    $("#mCover").onerror = () => { $("#mCover").src = "/static/icon.svg"; };
    const direct = t.direct_play ?? !/\.(wma|ape|wv|aiff?|alac|mka)$/i.test(t.filename || "");
    this.transcoded = !direct;
    this.offset = direct ? 0 : at;
    this.audio.src = direct ? url(`/api/items/${t.id}/file`) : url(`/api/items/${t.id}/stream`, { start: at });
    if (direct && at) this.audio.currentTime = at;
    this.audio.play().catch(() => { });
    this.renderQueue(); this.highlight();
    if ("mediaSession" in navigator) navigator.mediaSession.metadata = new MediaMetadata({ title: t.title, artist: t.artist || "", album: t.album || "" });
  },
  time() { return this.offset + this.audio.currentTime; },
  dur() { return this.cur()?.duration || this.audio.duration || 0; },
  toggle() { this.audio.paused ? this.audio.play() : this.audio.pause(); },
  pause() { this.audio.pause(); },
  next() { if (this.i < this.queue.length - 1) { this.i++; this.load(); } },
  prev() { if (this.time() > 4) this.seek(0); else if (this.i > 0) { this.i--; this.load(); } },
  seek(t) { if (this.transcoded) this.load(t); else this.audio.currentTime = t; },
  highlight() { document.querySelectorAll(".tracks tr[data-id]").forEach(tr => tr.classList.toggle("playing", +tr.dataset.id === this.cur()?.id)); },
  renderQueue() { $("#mQueue").innerHTML = this.queue.map((t, i) => `<div class="${i === this.i ? "on" : ""}" data-i="${i}">${i + 1}. ${esc(t.title)} <span class="muted">${esc(t.artist || "")}</span></div>`).join(""); $("#mQueue").querySelectorAll("div").forEach(d => d.onclick = () => { this.i = +d.dataset.i; this.load(); }); },
  close() { this.audio.pause(); this.audio.removeAttribute("src"); this.queue = []; this.i = -1; $("#musicBar").classList.add("hidden"); this.highlight(); },
};
Music.audio.onplay = () => $("#mPlay").innerHTML = "&#10074;&#10074;";
Music.audio.onpause = () => $("#mPlay").innerHTML = "&#9654;";
Music.audio.onended = () => Music.next();
Music.audio.ontimeupdate = () => { const t = Music.time(), d = Music.dur(); $("#mTime").textContent = fmt(t); $("#mDur").textContent = fmt(d); if (!Music.dragging) $("#mSeek").value = d ? t / d * 100 : 0; };
$("#mSeek").oninput = () => Music.dragging = true;
$("#mSeek").onchange = e => { Music.dragging = false; Music.seek(e.target.value / 100 * Music.dur()); };
$("#mPlay").onclick = () => Music.toggle(); $("#mNext").onclick = () => Music.next(); $("#mPrev").onclick = () => Music.prev();
$("#mClose").onclick = () => Music.close(); $("#mQueueBtn").onclick = () => $("#mQueue").classList.toggle("hidden");
if ("mediaSession" in navigator) { navigator.mediaSession.setActionHandler("nexttrack", () => Music.next()); navigator.mediaSession.setActionHandler("previoustrack", () => Music.prev()); }

/* ---------------------------------------------------------------- photos */
const LB = {
  list: [], i: 0,
  show() { const p = this.list[this.i]; $("#lbImg").src = url(`/api/items/${p.id}/image`, { size: 2560 }); $("#lbCap").textContent = `${p.title} · ${p.taken_at || ""} · ${this.i + 1}/${this.list.length}`; },
  step(d) { this.i = (this.i + d + this.list.length) % this.list.length; this.show(); },
  close() { $("#lightbox").classList.add("hidden"); },
};
function openLightbox(list, i) { LB.list = list; LB.i = Math.max(0, i); $("#lightbox").classList.remove("hidden"); LB.show(); }
$("#lbPrev").onclick = () => LB.step(-1); $("#lbNext").onclick = () => LB.step(1); $("#lbClose").onclick = () => LB.close();
$("#lightbox").onclick = e => { if (e.target.id === "lightbox") LB.close(); };
let touchX = null;
$("#lightbox").ontouchstart = e => touchX = e.touches[0].clientX;
$("#lightbox").ontouchend = e => { if (touchX === null) return; const dx = e.changedTouches[0].clientX - touchX; if (Math.abs(dx) > 50) LB.step(dx < 0 ? 1 : -1); touchX = null; };

/* ---------------------------------------------------------------- settings */
async function viewSettings(main) {
  if (!S.user.is_admin) { main.innerHTML = "<p>Admins only.</p>"; return; }
  const [cfg, users] = await Promise.all([api("/api/settings"), api("/api/users")]);
  S.settings = cfg;
  const libsHtml = S.libs.map(l => `<div class="lib-row"><span style="font-size:22px">${ICON[l.kind]}</span><div class="grow"><b>${esc(l.name)}</b> <span class="muted">${l.count} items</span><small>${l.paths.map(esc).join(" · ")}</small></div>
    <button class="btn small" data-scan="${l.id}">Scan</button><button class="btn small" data-edit="${l.id}">Edit</button><button class="btn small danger" data-del="${l.id}">Remove</button></div>`).join("") || `<p class="muted">No libraries yet. Add one to get started.</p>`;
  main.innerHTML = `<h2>Settings</h2>
  <div class="panel"><div class="toolbar"><h3 style="margin:0;flex:1">Libraries</h3><button class="btn" id="scanAll">Scan all</button><button class="btn primary" id="addLib">+ Add library</button></div>${libsHtml}</div>
  <div class="panel"><h3>Subtitles</h3><div class="form">
    <label>Languages</label><input id="s_langs" value="${esc(cfg.subtitle_languages.join(", "))}">
    <div class="help">Two-letter codes, most important first, e.g. <code>en, es</code>.</div>
    <label>Download automatically</label><label><input type="checkbox" id="s_auto" ${cfg.auto_download_subtitles ? "checked" : ""}> Fetch missing subtitles for every video added</label>
    <label>Where to save</label><label><input type="checkbox" id="s_next" ${cfg.save_subtitles_next_to_video ? "checked" : ""}> Next to the video file (otherwise in PyMedia's data folder)</label>
    <label>OpenSubtitles.com API key</label><input id="s_oskey" value="${esc(cfg.opensubtitles_api_key)}" placeholder="Create a free one at opensubtitles.com → API consumers">
    <label>OpenSubtitles username</label><input id="s_osuser" value="${esc(cfg.opensubtitles_username)}" autocomplete="off">
    <label>OpenSubtitles password</label><input id="s_ospass" type="password" value="${esc(cfg.opensubtitles_password)}" autocomplete="new-password">
    <div class="help">Optional, but an account raises the daily download limit (about 5 a day without one, 20 with a free account).</div>
    <label>Podnapisi.net</label><label><input type="checkbox" id="s_pod" ${cfg.podnapisi_enabled ? "checked" : ""}> Also search Podnapisi (no key needed)</label>
    <label></label><div><button class="btn" id="subRun">Look for missing subtitles now</button> <span class="muted" id="subStat"></span></div>
  </div></div>
  <div class="panel"><h3>Sharing with TVs and other devices (DLNA)</h3><div class="form">
    <label>Share on my network</label><label><input type="checkbox" id="s_dlna" ${cfg.dlna_enabled ? "checked" : ""}> Let smart TVs, game consoles, VLC and other UPnP/DLNA apps find PyMedia</label>
    <label>Name shown on TVs</label><input id="s_dlnaname" value="${esc(cfg.dlna_name)}" placeholder="PyMedia on this computer">
    <div class="help">Only devices on your home network can use it. On the TV, look under Sources / Media / “Media servers”. Files the TV can't play are converted automatically.</div>
  </div></div>
  <div class="panel"><h3>Metadata & playback</h3><div class="form">
    <label>TMDB API key</label><input id="s_tmdb" value="${esc(cfg.tmdb_api_key)}" placeholder="themoviedb.org → Settings → API">
    <div class="help">Optional. Posters and info already come from TVmaze (TV) and iTunes (movies) without a key; a free TMDB key adds better movie info, cast and many more posters to choose from.</div>
    <label>Hardware conversion</label><select id="s_hw">${[["none", "Off (CPU)"], ["vaapi", "Intel / AMD (VA-API)"], ["nvenc", "NVIDIA (NVENC)"], ["qsv", "Intel Quick Sync"]].map(([v, t]) => `<option value="${v}" ${cfg.hwaccel === v ? "selected" : ""}>${t}</option>`).join("")}</select>
    <label>Rescan every (minutes)</label><input id="s_rescan" type="number" min="0" value="${cfg.rescan_interval_minutes}">
    <label>Port</label><input id="s_port" type="number" value="${cfg.port}"><div class="help">Takes effect after the server restarts.</div>
  </div><div class="actions"><button class="btn primary" id="saveCfg">Save settings</button></div></div>
  <div class="panel"><div class="toolbar"><h3 style="margin:0;flex:1">Users</h3><button class="btn" id="addUser">+ Add user</button></div>
    ${users.map(u => `<div class="lib-row"><div class="grow"><b>${esc(u.username)}</b> ${u.is_admin ? '<span class="muted">admin</span>' : ""}</div>${u.id !== S.user.id ? `<button class="btn small danger" data-deluser="${u.id}">Remove</button>` : ""}</div>`).join("")}
  </div>`;
  const st = await api("/api/scan/status");
  $("#subStat").textContent = st.subtitles.last_error ? "Last problem: " + st.subtitles.last_error : "";
  main.querySelectorAll("[data-scan]").forEach(b => b.onclick = async () => { await api(`/api/libraries/${b.dataset.scan}/scan`, { method: "POST" }); toast("Scan started"); pollStatus(); });
  main.querySelectorAll("[data-edit]").forEach(b => b.onclick = () => libraryDialog(S.libs.find(l => l.id == b.dataset.edit)));
  main.querySelectorAll("[data-del]").forEach(b => b.onclick = async () => { if (!confirm("Remove this library from PyMedia? Your files are not deleted.")) return; await api(`/api/libraries/${b.dataset.del}`, { method: "DELETE" }); await loadLibs(); route(); });
  main.querySelectorAll("[data-deluser]").forEach(b => b.onclick = async () => { if (!confirm("Remove this user?")) return; await api(`/api/users/${b.dataset.deluser}`, { method: "DELETE" }); route(); });
  $("#addLib").onclick = () => libraryDialog();
  $("#scanAll").onclick = async () => { await api("/api/scan", { method: "POST" }); toast("Scan started"); pollStatus(); };
  $("#subRun").onclick = async () => { await api("/api/subtitles/run", { method: "POST" }); toast("Looking for missing subtitles in the background"); pollStatus(); };
  $("#addUser").onclick = () => {
    const box = modal(`<h3>Add user</h3><div class="form"><label>Username</label><input id="nuName"><label>Password</label><input id="nuPass" type="password"><label>Admin</label><label><input type="checkbox" id="nuAdmin"> Can manage libraries and settings</label></div><p class="err" id="nuErr"></p><div class="actions"><button class="btn primary" id="nuOk">Add</button><button class="btn" id="nuCancel">Cancel</button></div>`);
    $("#nuCancel", box).onclick = closeModal;
    $("#nuOk", box).onclick = async () => { try { await api("/api/users", { method: "POST", body: { username: $("#nuName").value, password: $("#nuPass").value, is_admin: $("#nuAdmin").checked } }); closeModal(); route(); } catch (e) { $("#nuErr").textContent = e.message; } };
  };
  $("#saveCfg").onclick = async () => {
    try {
      S.settings = await api("/api/settings", { method: "PUT", body: {
        subtitle_languages: $("#s_langs").value, auto_download_subtitles: $("#s_auto").checked, save_subtitles_next_to_video: $("#s_next").checked,
        opensubtitles_api_key: $("#s_oskey").value.trim(), opensubtitles_username: $("#s_osuser").value.trim(), opensubtitles_password: $("#s_ospass").value,
        podnapisi_enabled: $("#s_pod").checked, tmdb_api_key: $("#s_tmdb").value.trim(), hwaccel: $("#s_hw").value,
        rescan_interval_minutes: +$("#s_rescan").value, port: +$("#s_port").value,
        dlna_enabled: $("#s_dlna").checked, dlna_name: $("#s_dlnaname").value.trim() } });
      toast("Settings saved");
    } catch (e) { toast(e.message); }
  };
}

function libraryDialog(lib) {
  const paths = lib ? [...lib.paths] : [];
  const box = modal(`<h3>${lib ? "Edit library" : "Add library"}</h3><div class="form">
    <label>Type</label><select id="lType" ${lib ? "disabled" : ""}>${[["movies", "Movies"], ["shows", "TV shows"], ["music", "Music"], ["photos", "Photos"]].map(([v, t]) => `<option value="${v}" ${lib?.kind === v ? "selected" : ""}>${t}</option>`).join("")}</select>
    <label>Name</label><input id="lName" value="${esc(lib?.name || "Movies")}">
    <label>Folders</label><div id="lPaths"></div></div>
    <h4 style="margin:14px 0 4px">Browse the server's folders</h4>
    <div class="toolbar"><input id="lCur" class="grow"><button class="btn small" id="lUp">Up</button><button class="btn small primary" id="lAdd">Add this folder</button></div>
    <div class="browser" id="lBrowse"></div><p class="err" id="lErr"></p>
    <div class="actions"><button class="btn primary" id="lSave">${lib ? "Save" : "Add library"}</button><button class="btn" id="lCancel">Cancel</button></div>`);
  const renderPaths = () => { $("#lPaths", box).innerHTML = paths.length ? paths.map((p, i) => `<div class="lib-row" style="padding:4px 0"><span class="grow" style="overflow-wrap:anywhere">${esc(p)}</span><button class="btn small" data-rm="${i}">✕</button></div>`).join("") : `<span class="muted">Pick a folder below and click “Add this folder”.</span>`; box.querySelectorAll("[data-rm]").forEach(b => b.onclick = () => { paths.splice(+b.dataset.rm, 1); renderPaths(); }); };
  let parent = null;
  const browse = async p => {
    try { const d = await api(`/api/browse?path=${encodeURIComponent(p)}`); parent = d.parent; $("#lCur", box).value = d.path;
      $("#lBrowse", box).innerHTML = d.dirs.map(n => `<div data-n="${esc(n)}">📁 ${esc(n)}</div>`).join("") || `<div class="muted">No subfolders</div>`;
      box.querySelectorAll("[data-n]").forEach(el => el.onclick = () => browse(d.path.replace(/\/$/, "") + "/" + el.dataset.n)); $("#lErr", box).textContent = ""; }
    catch (e) { $("#lErr", box).textContent = e.message; }
  };
  $("#lType", box).onchange = e => { const n = $("#lName", box); if (["Movies", "TV Shows", "Music", "Photos", ""].includes(n.value)) n.value = { movies: "Movies", shows: "TV Shows", music: "Music", photos: "Photos" }[e.target.value]; };
  $("#lUp", box).onclick = () => parent && browse(parent);
  $("#lCur", box).onkeydown = e => { if (e.key === "Enter") browse(e.target.value); };
  $("#lAdd", box).onclick = () => { const v = $("#lCur", box).value.trim(); if (v && !paths.includes(v)) paths.push(v); renderPaths(); };
  $("#lCancel", box).onclick = closeModal;
  $("#lSave", box).onclick = async () => {
    try {
      const body = { name: $("#lName", box).value, kind: $("#lType", box).value, paths };
      await api(lib ? `/api/libraries/${lib.id}` : "/api/libraries", { method: lib ? "PUT" : "POST", body });
      closeModal(); await loadLibs(); toast("Scanning the library…"); pollStatus(); route();
    } catch (e) { $("#lErr", box).textContent = e.message; }
  };
  renderPaths(); browse(paths[0] || "~");
}

async function viewAccount(main) {
  main.innerHTML = `<h2>Account</h2><div class="panel"><h3>Change password</h3><div class="form"><label>Current password</label><input type="password" id="pwOld"><label>New password</label><input type="password" id="pwNew"></div><div class="actions"><button class="btn primary" id="pwSave">Change password</button></div><p class="err" id="pwErr"></p></div>`;
  $("#pwSave").onclick = async () => { try { await api("/api/me/password", { method: "POST", body: { old: $("#pwOld").value, new: $("#pwNew").value } }); toast("Password changed"); $("#pwOld").value = $("#pwNew").value = ""; } catch (e) { $("#pwErr").textContent = e.message; } };
}

// settings are needed by the subtitle dialog for all users; non-admins fall back to English
async function loadSettingsQuietly() { if (!S.token) return; try { const me = await api("/api/me"); S.settings = { ...(S.settings || {}), subtitle_languages: me.subtitle_languages }; } catch { } }
boot().then(loadSettingsQuietly);
