/* GT7 Crew Chief portal: single-page app. */
(function () {
  "use strict";
  const { TraceStack, TrackMap, PointChart, rampColor, divergingColor, BLUE_RAMP, tooltip, ttRows } = window.Charts;
  const app = document.getElementById("app");
  let charts = [];
  let liveTimer = null;
  const cache = {};

  // ------------------------------------------------------------------ helpers
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  async function api(path, opts = {}) {
    const res = await fetch("/api" + path, {
      method: opts.method || "GET", headers: { "Content-Type": "application/json" },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || res.statusText);
    return res.json();
  }
  const fmtLap = (ms) => {
    if (ms == null || ms <= 0) return "–";
    const m = Math.floor(ms / 60000), s = (ms % 60000) / 1000;
    return `${m}:${s.toFixed(3).padStart(6, "0")}`;
  };
  const fmtSec = (ms) => (ms / 1000).toFixed(3);
  const fmtDelta = (ms, dp = 3) => (ms == null ? "–" : (ms > 0 ? "+" : ms < 0 ? "−" : "±") + (Math.abs(ms) / 1000).toFixed(dp));
  const deltaClass = (ms) => (ms > 0 ? "delta-pos" : ms < 0 ? "delta-neg" : "");
  const fmtDate = (ts) => new Date(ts * 1000).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const flagText = (f) => (f ? f.split(",").map((x) => `<span class="pill">${esc(x)}</span>`).join(" ") : "");
  function destroyCharts() { charts.forEach((c) => c.destroy && c.destroy()); charts = []; tooltip.hide(); }
  function setNav(name) { document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === name)); }
  function status(kind, text) {
    const ico = { good: "✓", warning: "!", serious: "!", critical: "×" }[kind] || "i";
    return `<span class="status ${kind}"><span class="ico" aria-hidden="true">${ico}</span>${esc(text)}</span>`;
  }
  function locateFn(track) {
    return (s) => {
      const c = (track.corners || []).find((c) => s >= c.start - 30 && s <= c.end + 40);
      return c ? c.name : "";
    };
  }
  function segments(track) { // one segment per corner, boundaries halfway between apexes
    const cs = track.corners || [];
    return cs.map((c, i) => ({
      name: c.name,
      a: i === 0 ? 0 : (cs[i - 1].apex + c.apex) / 2,
      b: i === cs.length - 1 ? track.length : (c.apex + cs[i + 1].apex) / 2,
    }));
  }
  async function getSession(id) { return api(`/sessions/${id}`); }

  // ------------------------------------------------------------------ router
  async function route() {
    destroyCharts();
    if (liveTimer) { clearInterval(liveTimer); liveTimer = null; }
    const hash = location.hash.slice(1) || "/";
    const [path, qs] = hash.split("?");
    const q = Object.fromEntries(new URLSearchParams(qs || ""));
    const parts = path.split("/").filter(Boolean);
    try {
      if (!parts.length) { setNav("home"); return await viewHome(); }
      if (parts[0] === "session") { setNav("home"); return await viewSession(+parts[1], q.tab || "laps"); }
      if (parts[0] === "lap") { setNav("home"); return await viewLap(+parts[1], q.ref ? +q.ref : null); }
      if (parts[0] === "tracks") { setNav("tracks"); return await viewTracks(); }
      if (parts[0] === "track") { setNav("tracks"); return await viewTrack(+parts[1]); }
      if (parts[0] === "setups") { setNav("setups"); return await viewSetups(); }
      if (parts[0] === "setup") { setNav("setups"); return await viewSetupEdit(parts[1] === "new" ? null : +parts[1], q); }
      if (parts[0] === "live") { setNav("live"); return await viewLive(); }
      app.innerHTML = `<div class="empty"><h2>Page not found</h2><a href="#/">Back to sessions</a></div>`;
    } catch (err) {
      console.error(err);
      app.innerHTML = `<div class="empty"><h2>Something went wrong</h2><p>${esc(err.message)}</p><a href="#/">Back to sessions</a></div>`;
    }
  }
  window.addEventListener("hashchange", route);

  // ------------------------------------------------------------------ home
  async function viewHome() {
    const d = await api("/overview");
    if (!d.sessions.length) {
      app.innerHTML = `<div class="empty card"><h2>No laps yet</h2>
        <p>Drive with the crew chief running and the portal open:</p>
        <p><code class="cmd">gt7crewchief run --ps-ip &lt;your PS5 IP&gt; --portal</code></p>
        <p>Or load the Mount Panorama demo data: <code class="cmd">gt7crewchief demo</code></p></div>`;
      return;
    }
    const t = d.totals;
    app.innerHTML = `
      <div class="page-head"><div><h1>Sessions</h1><div class="muted">Every lap you drive is saved with full telemetry.</div></div></div>
      <div class="tiles">
        <div class="tile"><div class="label">Sessions</div><div class="value">${t.sessions}</div></div>
        <div class="tile"><div class="label">Laps</div><div class="value">${t.laps}</div></div>
        <div class="tile"><div class="label">Distance</div><div class="value">${t.km.toLocaleString()} km</div></div>
        <div class="tile"><div class="label">Tracks</div><div class="value">${t.tracks}</div></div>
      </div>
      <div class="stack">
        <div class="card"><h2>Personal bests</h2>
          <table class="data"><thead><tr><th>Track</th><th class="num">Best lap</th><th class="num">Clean laps</th></tr></thead><tbody>
          ${d.best.map((b) => `<tr class="clickable" data-href="#/lap/${b.lap_id}"><td>${esc(b.track)}</td><td class="num"><b>${fmtLap(b.lap_time_ms)}</b></td><td class="num">${b.laps}</td></tr>`).join("")}
          </tbody></table></div>
        <div class="card"><h2>All sessions</h2><div class="table-scroll">
          <table class="data"><thead><tr><th>Date</th><th>Track</th><th>Car</th><th>Setup</th><th class="num">Laps</th><th class="num">Best lap</th></tr></thead><tbody>
          ${d.sessions.map((s) => `<tr class="clickable" data-href="#/session/${s.id}">
            <td>${fmtDate(s.started_at)}</td><td>${esc(s.track_name || "Identifying…")}</td><td>${esc(s.car_name || (s.car_code ? "Car #" + s.car_code : "–"))}</td>
            <td>${esc(s.setup_name || "–")}</td><td class="num">${s.lap_count}</td><td class="num"><b>${fmtLap(s.best_lap_ms)}</b></td></tr>`).join("")}
          </tbody></table></div></div>
      </div>`;
    bindRowLinks();
  }
  function bindRowLinks(root = app) {
    root.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", (e) => {
      if (e.target.closest("input,select,button,a")) return; location.hash = tr.dataset.href;
    }));
  }

  // ------------------------------------------------------------------ session
  async function viewSession(id, tab) {
    const [ov, setups] = await Promise.all([getSession(id), api("/setups")]);
    const s = ov.session;
    if (!s) throw new Error("Session not found");
    const tabLink = (k, label) => `<a href="#/session/${id}?tab=${k}" class="${tab === k ? "active" : ""}">${label}</a>`;
    app.innerHTML = `
      <div class="crumbs"><a href="#/">Sessions</a> / ${esc(fmtDate(s.started_at))}</div>
      <div class="page-head">
        <div><h1>${esc(s.track_name || "Unidentified track")} · ${esc(s.kind || "Session")}</h1>
          <div class="muted">${esc(s.car_name || "Car #" + s.car_code)} · ${ov.laps.length} laps${s.notes ? " · " + esc(s.notes) : ""}</div></div>
        <label class="field">Setup used
          <select id="setupSel"><option value="">No setup recorded</option>
          ${setups.map((u) => `<option value="${u.id}" ${u.id === s.setup_id ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</select></label>
      </div>
      <div class="tiles">
        <div class="tile"><div class="label">Best lap</div><div class="value">${fmtLap(ov.best_lap_ms)}</div></div>
        <div class="tile"><div class="label">Theoretical best</div><div class="value">${fmtLap(ov.theoretical_best_ms)}</div><div class="sub">Best sectors combined</div></div>
        <div class="tile"><div class="label">Ideal lap</div><div class="value">${fmtLap(ov.ideal_lap_ms)}</div><div class="sub">Best of every corner combined</div></div>
        <div class="tile"><div class="label">Average</div><div class="value">${fmtLap(ov.average_ms)}</div></div>
        <div class="tile"><div class="label">Consistency</div><div class="value">±${ov.stdev_ms != null ? (ov.stdev_ms / 1000).toFixed(2) : "–"}s</div><div class="sub">Standard deviation, clean laps</div></div>
      </div>
      <nav class="tabs">${tabLink("laps", "Laps")}${tabLink("coaching", "Coaching")}${tabLink("car", "Car &amp; setup")}</nav>
      <div id="tab"></div>`;
    document.getElementById("setupSel").addEventListener("change", async (e) => {
      await api(`/sessions/${id}`, { method: "PATCH", body: { setup_id: e.target.value ? +e.target.value : null } });
      route();
    });
    const el = document.getElementById("tab");
    if (tab === "coaching") return renderCoaching(el, id, ov);
    if (tab === "car") return renderCar(el, id, ov);
    return renderLaps(el, ov);
  }

  function renderLaps(el, ov) {
    const laps = ov.laps, nsec = ov.best_sectors ? ov.best_sectors.length : 0;
    const best = ov.best_lap_id;
    el.innerHTML = `
      <div class="card"><div class="page-head" style="margin-bottom:8px"><h2 style="margin:0">Lap times</h2>
        <div class="legend"><span><span class="dot" style="background:var(--series-1)"></span>Clean lap</span>
        <span><span class="dot" style="border:2px solid #777;width:9px;height:9px"></span>Out / pit / incomplete</span>
        <span class="chart-hint">Click a lap to analyse it</span></div></div>
        <div id="lapChart"></div></div>
      <div class="card"><div class="page-head" style="margin-bottom:8px"><h2 style="margin:0">Laps</h2>
        <div class="btn-row"><span class="muted small">Pick a lap (blue) and a reference (orange), then</span><button class="btn primary" id="cmpBtn">Compare laps</button></div></div>
        <div class="table-scroll"><table class="data" id="lapTable"><thead><tr><th>Lap</th><th>Ref</th><th>#</th><th class="num">Time</th><th class="num">Gap to best</th>
        ${Array.from({ length: nsec }, (_, i) => `<th class="num">S${i + 1}</th>`).join("")}
        <th class="num">Top speed</th><th class="num">Fuel used</th><th></th></tr></thead><tbody>
        ${laps.map((l) => `<tr class="clickable ${l.id === best ? "selected" : ""}" data-id="${l.id}">
          <td><input type="radio" name="lapPick" value="${l.id}" ${l.id === (laps[laps.length - 1] || {}).id ? "checked" : ""} aria-label="Analyse lap ${l.lap_number}"></td>
          <td><input type="radio" name="refPick" value="${l.id}" ${l.id === best ? "checked" : ""} aria-label="Reference lap ${l.lap_number}"></td>
          <td>${l.lap_number}${l.id === best ? ' <span class="pill">Best</span>' : ""}</td>
          <td class="num"><b>${fmtLap(l.lap_time_ms)}</b></td>
          <td class="num ${deltaClass(l.lap_time_ms - ov.best_lap_ms)}">${l.id === best || !ov.best_lap_ms ? "–" : fmtDelta(l.lap_time_ms - ov.best_lap_ms)}</td>
          ${(l.sectors || []).map((v, i) => `<td class="num"><span class="${v === ov.best_sectors[i] && !l.flags ? "cell-best" : ""}" style="padding:1px 4px">${fmtSec(v)}</span></td>`).join("")}
          <td class="num">${l.max_speed ? l.max_speed.toFixed(0) + " km/h" : "–"}</td>
          <td class="num">${l.fuel_used != null ? l.fuel_used.toFixed(2) + " L" : "–"}</td>
          <td>${flagText(l.flags)} <a href="#/lap/${l.id}${best && best !== l.id ? "?ref=" + best : ""}">Analyse</a></td></tr>`).join("")}
        </tbody></table></div>
        <p class="muted small">Outlined sector times are the best of the session. Theoretical best = all the outlined sectors added together.</p></div>`;
    const pts = laps.filter((l) => l.lap_time_ms).map((l) => ({
      x: l.lap_number, y: l.lap_time_ms / 1000, color: l.flags ? "#777" : "#338ced", hollow: !!l.flags, id: l.id,
      label: l.id === best ? "Best" : "",
      html: ttRows(`Lap ${l.lap_number}${l.flags ? " · " + l.flags : ""}`, [{ name: "Time", value: fmtLap(l.lap_time_ms) },
        { name: "Gap to best", value: ov.best_lap_ms ? fmtDelta(l.lap_time_ms - ov.best_lap_ms) : "–" }]),
    }));
    if (pts.length) charts.push(new PointChart(document.getElementById("lapChart"), {
      points: pts, line: true, height: 220, xTicks: pts.map((p) => p.x), xFormat: (v) => "Lap " + v,
      yFormat: (v) => fmtLap(v * 1000).replace(/\.\d+$/, (m) => m.slice(0, 2)),
      onClick: (p) => (location.hash = `#/lap/${p.id}${best && best !== p.id ? "?ref=" + best : ""}`),
    }));
    el.querySelector("#cmpBtn").addEventListener("click", () => {
      const lap = el.querySelector("input[name=lapPick]:checked"), ref = el.querySelector("input[name=refPick]:checked");
      if (lap) location.hash = `#/lap/${lap.value}${ref && ref.value !== lap.value ? "?ref=" + ref.value : ""}`;
    });
    bindRowLinks(el);
    el.querySelectorAll("#lapTable tbody tr").forEach((tr) => tr.addEventListener("click", (e) => {
      if (e.target.closest("input,a")) return; location.hash = `#/lap/${tr.dataset.id}${best && best !== +tr.dataset.id ? "?ref=" + best : ""}`;
    }));
  }

  async function renderCoaching(el, id, ov) {
    el.innerHTML = `<p class="muted">Analysing your laps…</p>`;
    const c = await api(`/sessions/${id}/coaching`);
    if (!c.available) { el.innerHTML = `<div class="empty card">${esc(c.reason)}</div>`; return; }
    const maxLoss = Math.max(...c.potential.map((p) => p.avg_loss_ms), 1);
    el.innerHTML = `
      <div class="card"><h2>Crew chief debrief</h2><ul class="tip-list">${c.messages.map((m) => `<li>${esc(m)}</li>`).join("")}</ul></div>
      <div class="split" style="margin-top:16px">
        <div class="card"><h2>Where the time is</h2>
          <p class="muted small">Average time lost per lap in each corner, compared with your best time through that corner this session.</p>
          <div id="coachMap"></div>
          <div class="legend" style="margin-top:6px"><span>Less time lost</span><span class="ramp" style="background:linear-gradient(90deg,#454545,#eb6263)"></span><span>More time lost</span></div>
        </div>
        <div class="stack">
          <div class="card"><h2>Time to find, by corner</h2><div class="bars">
            ${c.potential.map((p) => `<div class="bar-row"><span>${esc(p.name)}</span>
              <div class="bar-track"><div class="bar-fill" style="width:${(p.avg_loss_ms / maxLoss * 100).toFixed(1)}%"></div></div>
              <span class="num">${(p.avg_loss_ms / 1000).toFixed(3)}s</span></div>`).join("")}</div></div>
          <div class="card"><h2>Recurring habits</h2>
            ${c.habits.length ? c.habits.map((hb) => `<div class="rec"><div class="rec-head"><span class="rec-title">${esc(hb.corner)}</span>
              <span class="pill">${hb.laps} of ${hb.of} laps</span></div>
              <div class="why">${esc(hb.advice)}</div><div class="small muted">e.g. “${esc(hb.example)}” (compared with lap ${hb.ref_lap}, your best through here)</div></div>`).join("")
              : `<p class="muted">No recurring habits found. Nice and consistent.</p>`}
          </div>
        </div>
      </div>`;
    if (ov.track) {
      const segs = segments(ov.track), loss = {};
      c.potential.forEach((p) => (loss[p.name] = p.avg_loss_ms));
      const P = ov.track.path, L = ov.track.length;
      const vals = P.map((_, i) => { const s = i / P.length * L; const seg = segs.find((g) => s >= g.a && s < g.b); return seg ? loss[seg.name] || 0 : 0; });
      const m = new TrackMap(document.getElementById("coachMap"), {
        track: ov.track, height: 480,
        hoverText: (s) => { const seg = segs.find((g) => s >= g.a && s < g.b); return seg ? ttRows(seg.name, [{ name: "Avg. time lost", value: ((loss[seg.name] || 0) / 1000).toFixed(3) + "s" }]) : ""; },
      });
      m.setColoring({ x: P.map((p) => p[0]), z: P.map((p) => p[1]), values: vals, color: (v) => divergingColor(v, maxLoss) });
      charts.push(m);
    }
  }

  function gauge(label, value, verdict) {
    // -20 (oversteer) .. 40 (understeer) deg/g
    const pos = value == null ? null : Math.max(0, Math.min(100, (value + 20) / 60 * 100));
    return `<div class="gauge"><div style="display:flex;justify-content:space-between"><b>${esc(label)}</b>
      <span>${value == null ? "–" : value.toFixed(0) + "°/g"} · <span class="muted">${esc(verdict || "not enough data")}</span></span></div>
      <div class="gauge-bar">${pos == null ? "" : `<div class="gauge-mark" style="left:${pos}%"></div>`}</div>
      <div class="gauge-scale"><span>Oversteer</span><span>Balanced</span><span>Understeer</span></div></div>`;
  }

  async function renderCar(el, id, ov) {
    el.innerHTML = `<p class="muted">Analysing the car…</p>`;
    const a = await api(`/sessions/${id}/car`);
    if (!a.available) { el.innerHTML = `<div class="empty card">${esc(a.reason)}</div>`; return; }
    const b = a.balance, tr = a.traction, ge = a.gearing, ride = a.ride, ty = a.tyres;
    const prio = { 1: ["serious", "High impact"], 2: ["warning", "Worth trying"], 3: ["", "Minor"] };
    const recHtml = a.recommendations.map((r) => `<div class="rec">
      <div class="rec-head"><span class="rec-title">${esc(r.title)}</span>
        <span>${prio[r.priority][0] ? status(prio[r.priority][0], prio[r.priority][1]) : `<span class="pill">${prio[r.priority][1]}</span>`} <span class="pill">${esc(r.area)}</span></span></div>
      <div class="why">${esc(r.why)}</div>
      ${r.changes.map((c) => `<span class="change">${esc(c.label)}: ${c.from != null ? `<b>${c.from}</b><span class="arrow">→</span><b>${c.to}</b>` : `<b>${c.delta > 0 ? "+" : ""}${c.delta}</b>`} ${esc(c.unit)}</span>`).join("")}
      ${r.note ? `<div class="small muted">${esc(r.note)}</div>` : ""}</div>`).join("");
    const allChanges = a.recommendations.flatMap((r) => r.changes.slice(0, 1)).filter((c) => c.to != null);
    el.innerHTML = `
      <div class="split">
        <div class="stack">
          <div class="card"><h2>Setup</h2>
            ${a.setup ? `<p><b>${esc(a.setup.name)}</b>${a.setup.notes ? ` <span class="muted">· ${esc(a.setup.notes)}</span>` : ""}</p>
              <div class="btn-row"><a class="btn" href="#/setup/${a.setup.id}">View / edit setup</a>
              ${allChanges.length ? `<button class="btn primary" id="applyBtn">New setup with the top suggestions</button>` : ""}</div>`
              : `<p class="muted">No setup recorded for this session. Pick one at the top of the page, or <a href="#/setup/new">enter your GT7 tuning sheet</a> so suggestions can show exact values.</p>`}
          </div>
          <div class="card"><h2>Handling balance</h2>
            ${b.available ? `<div class="stack">${gauge("Slow corners (<130 km/h)", b.bands.low, b.verdicts.low)}
              ${gauge("Medium (130–175 km/h)", b.bands.medium, b.verdicts.medium)}${gauge("Fast corners (>175 km/h)", b.bands.high, b.verdicts.high)}</div>
              <h3 style="margin-top:18px">By phase of the corner</h3>
              <div class="stack">${gauge("Braking / turn-in", b.bands.entry, b.verdicts.entry)}${gauge("Mid-corner", b.bands.mid, b.verdicts.mid)}${gauge("On the throttle", b.bands.exit, b.verdicts.exit)}</div>
              <p class="muted small" style="margin-top:12px">Measured as the extra steering (steering-wheel degrees per g of cornering) you need compared with a perfectly neutral car on the same line. Most GT3 cars feel best around 10–20°/g.</p>`
              : `<p class="muted">${esc(b.reason)}</p>`}
          </div>
          <div class="card"><h2>Tyres</h2><div style="display:flex;gap:24px;align-items:center;flex-wrap:wrap">
            <div class="tyres">${["tfl", "tfr", "trl", "trr"].map((k, i) => `<div class="tyre"><div class="t">${ty[k].avg.toFixed(0)}°</div>
              <div class="l">${["Front left", "Front right", "Rear left", "Rear right"][i]} · max ${ty[k].max.toFixed(0)}°</div></div>`).join("")}</div>
            <div class="small muted">Fronts are <b style="color:var(--text-primary)">${Math.abs(ty.front_minus_rear).toFixed(1)}°C ${ty.front_minus_rear >= 0 ? "hotter" : "cooler"}</b> than the rears on average.<br>
            Left side is ${Math.abs(ty.left_minus_right).toFixed(1)}°C ${ty.left_minus_right >= 0 ? "hotter" : "cooler"} than the right.</div></div></div>
        </div>
        <div class="stack">
          <div class="card"><h2>Tuning suggestions</h2>${recHtml}</div>
          ${b.available ? `<div class="card"><h2>Balance by speed</h2>
            <div class="legend" style="margin-bottom:8px"><span><span class="dot" style="background:var(--series-1)"></span>Braking</span>
            <span><span class="dot" style="background:var(--series-2)"></span>Mid-corner</span><span><span class="dot" style="background:var(--series-3)"></span>On throttle</span></div>
            <div id="balScatter"></div></div>` : ""}
        </div>
      </div>
      <div class="grid g2" style="margin-top:16px">
        ${b.available ? `<div class="card"><h2>Balance by corner</h2><table class="data"><thead><tr><th>Corner</th><th class="num">Speed</th><th class="num">°/g</th><th>Verdict</th></tr></thead><tbody>
          ${b.corners.map((c) => `<tr><td>${esc(c.name)}</td><td class="num">${c.speed} km/h</td><td class="num">${c.gradient.toFixed(0)}</td><td>${esc(c.verdict)}</td></tr>`).join("")}</tbody></table></div>` : ""}
        <div class="card"><h2>Traction &amp; braking</h2>
          <p>${tr.wheelspin_per_lap.toFixed(1)} wheelspin moments per lap (${esc(tr.driven_axle)}-wheel drive) · ${tr.front_lockups_per_lap.toFixed(1)} front and ${tr.rear_lockups_per_lap.toFixed(1)} rear lock-ups per lap</p>
          <table class="data"><thead><tr><th>Wheelspin at</th><th class="num">Per lap</th><th class="num">Peak slip</th></tr></thead><tbody>
          ${tr.wheelspin.slice(0, 6).map((e) => `<tr><td>${esc(e.where)}</td><td class="num">${e.per_lap.toFixed(1)}</td><td class="num">${e.peak}%</td></tr>`).join("") || `<tr><td colspan="3" class="muted">None</td></tr>`}</tbody></table>
          ${tr.lockups.length ? `<table class="data" style="margin-top:12px"><thead><tr><th>Lock-up at</th><th>Axle</th><th class="num">Count</th></tr></thead><tbody>
          ${tr.lockups.slice(0, 6).map((e) => `<tr><td>${esc(e.where)}</td><td>${e.axle}</td><td class="num">${e.count}</td></tr>`).join("")}</tbody></table>` : ""}
        </div>
        <div class="card"><h2>Gearing &amp; top speed</h2>
          <div class="tiles" style="margin-bottom:0">
            <div class="tile"><div class="label">Top speed</div><div class="value">${ge.max_speed.toFixed(0)} <span class="small muted">km/h</span></div></div>
            <div class="tile"><div class="label">On the limiter</div><div class="value">${ge.limiter_s_per_lap.toFixed(1)}s</div><div class="sub">per lap, top gear</div></div>
            <div class="tile"><div class="label">Top gear peak</div><div class="value">${ge.top_gear_peak_rpm_pct ?? "–"}%</div><div class="sub">of rev limit</div></div></div>
          ${ge.limiter_where.length ? `<p class="muted small">Limiter: ${ge.limiter_where.map((w) => `${esc(w.where)} (${w.s_per_lap}s)`).join(", ")}</p>` : ""}</div>
        <div class="card"><h2>Ride height</h2>
          ${ride.bottoming.length ? `<p>${status("serious", "Bottoming out")}</p><table class="data"><thead><tr><th>Where</th><th class="num">Per lap</th><th class="num">Speed</th></tr></thead><tbody>
            ${ride.bottoming.map((e) => `<tr><td>${esc(e.where)}</td><td class="num">${e.per_lap.toFixed(1)}</td><td class="num">${e.speed.toFixed(0)} km/h</td></tr>`).join("")}</tbody></table>`
            : `<p>${status("good", "No bottoming detected")}</p>`}
          <p class="muted small">Lowest body height ${ride.min_body_mm} mm · typical at speed ${ride.median_body_mm ?? "–"} mm</p></div>
      </div>`;
    if (b.available) {
      const col = { entry: "#338ced", mid: "#e76624", exit: "#00a888" }, name = { entry: "Braking", mid: "Mid-corner", exit: "On throttle" };
      charts.push(new PointChart(document.getElementById("balScatter"), {
        points: b.scatter.map(([spd, g, ph]) => ({ x: spd, y: g, color: col[ph], html: ttRows(name[ph], [{ name: "Speed", value: spd + " km/h" }, { name: "Balance", value: g.toFixed(0) + "°/g" }]) })),
        height: 300, r: 3, ring: false, xLabel: "Corner speed (km/h)", yFormat: (v) => v + "°", yMin: -20, yMax: 50,
        bands: [{ y0: 25, y1: 50, label: "Strong understeer", fill: "rgba(51,140,237,0.07)" }, { y0: -20, y1: -4, label: "Oversteer", fill: "rgba(235,98,99,0.07)" }],
      }));
    }
    const btn = document.getElementById("applyBtn");
    if (btn) btn.addEventListener("click", async () => {
      const params = Object.assign({}, a.setup.params);
      allChanges.forEach((c) => (params[c.key] = c.to));
      const created = await api("/setups", { method: "POST", body: { name: a.setup.name + " + crew chief tweaks", params, car_name: a.setup.car_name,
        notes: "Changes: " + allChanges.map((c) => `${c.label} ${c.from}→${c.to}`).join(", ") } });
      location.hash = `#/setup/${created.id}`;
    });
  }

  // ------------------------------------------------------------------ lap analysis
  async function viewLap(id, refId) {
    const lapD = await api(`/laps/${id}`);
    if (!lapD.analysis) { app.innerHTML = `<div class="empty card">This lap's track hasn't been identified yet.</div>`; return; }
    const sess = await getSession(lapD.lap.session_id);
    const track = sess.track;
    const [refD, cmp, trackLaps] = await Promise.all([
      refId ? api(`/laps/${refId}`) : null,
      refId ? api(`/compare?lap=${id}&ref=${refId}`) : null,
      api(`/tracks/${track.id}/laps`),
    ]);
    const A = lapD.analysis.trace, R = refD ? refD.analysis.trace : null;
    const lapMs = lapD.lap.lap_time_ms, refMs = refD ? refD.lap.lap_time_ms : null;
    const kA = lapMs / 1000 / A.t[A.t.length - 1], kR = R ? refMs / 1000 / R.t[R.t.length - 1] : 1;
    const n = Math.min(A.s.length, R ? R.s.length : Infinity);
    const delta = R ? A.t.slice(0, n).map((t, i) => +(t * kA - R.t[i] * kR).toFixed(3)) : null;
    const lapLabel = (l) => `S${l.session_id} · Lap ${l.lap_number} · ${fmtLap(l.lap_time_ms)}${l.setup_name ? " · " + l.setup_name : ""}${l.flags ? " · " + l.flags : ""}`;
    app.innerHTML = `
      <div class="crumbs"><a href="#/">Sessions</a> / <a href="#/session/${sess.session.id}">${esc(track.name)} · ${esc(fmtDate(sess.session.started_at))}</a> / Lap ${lapD.lap.lap_number}</div>
      <div class="page-head">
        <div><h1>Lap ${lapD.lap.lap_number} · ${fmtLap(lapMs)}</h1>
          <div class="muted">${refD ? `vs reference ${fmtLap(refMs)} · <b class="${deltaClass(lapMs - refMs)}">${fmtDelta(lapMs - refMs)}s</b>` : "No reference lap selected"}${lapD.lap.flags ? " · " + flagText(lapD.lap.flags) : ""}</div></div>
        <div class="btn-row">
          <label class="field">Reference lap<select id="refSel"><option value="">None</option>
            ${trackLaps.filter((l) => l.id !== id && l.lap_time_ms).sort((p, q) => p.lap_time_ms - q.lap_time_ms).map((l) => `<option value="${l.id}" ${l.id === refId ? "selected" : ""}>${esc(lapLabel(l))}</option>`).join("")}
          </select></label>
          <label class="field">Map colour<select id="colSel">${R ? `<option value="delta">Time gained / lost</option>` : ""}<option value="speed">Speed</option></select></label>
        </div>
      </div>
      ${cmp ? `<div class="card" style="margin-bottom:16px"><h2>${esc(cmp.summary)}</h2>
        ${cmp.tips.length ? `<div class="grid g3">${cmp.tips.slice(0, 3).map((t) => `<div><h3>${esc(t.corner)} <span class="delta-pos">${fmtDelta(t.delta_ms)}s</span></h3><ul class="tip-list small">${t.notes.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`).join("")}</div>`
          : `<p class="muted">No corner lost more than 0.04s. Very close to the reference.</p>`}</div>` : ""}
      <div class="split">
        <div class="stack">
          <div class="card"><div id="lapMap"></div><div class="legend" id="mapLegend" style="margin-top:6px"></div></div>
          <div class="card"><h2>Sectors</h2><table class="data"><thead><tr><th>Sector</th><th class="num">This lap</th>${R ? `<th class="num">Reference</th><th class="num">Delta</th>` : ""}</tr></thead><tbody>
            ${lapD.analysis.sectors.map((v, i) => `<tr><td>S${i + 1}</td><td class="num">${fmtSec(v)}</td>${R ? `<td class="num">${fmtSec(refD.analysis.sectors[i])}</td><td class="num ${deltaClass(v - refD.analysis.sectors[i])}">${fmtDelta(v - refD.analysis.sectors[i])}</td>` : ""}</tr>`).join("")}
          </tbody></table></div>
        </div>
        <div class="card"><div class="page-head" style="margin-bottom:6px">
          <div class="legend"><span><span class="sw" style="background:var(--series-1)"></span>This lap</span>${R ? `<span><span class="sw" style="background:var(--series-2)"></span>Reference</span>` : ""}</div>
          <div class="btn-row"><span class="chart-hint">Drag to zoom · double-click to reset</span><button class="btn" id="resetZoom">Full lap</button></div></div>
          <div id="traces"></div></div>
      </div>
      <div class="card" style="margin-top:16px"><h2>Corner by corner</h2><div class="table-scroll"><table class="data" id="cornerTable"><thead><tr>
        <th>Corner</th>${R ? `<th class="num">Time lost</th>` : `<th class="num">Time</th>`}<th class="num">Brake point</th><th class="num">Entry</th><th class="num">Min speed</th><th class="num">Full throttle at</th><th class="num">Exit</th>${R ? "<th>What changed</th>" : ""}</tr></thead><tbody>
        ${lapD.analysis.corners.map((c, i) => {
          const r = R ? refD.analysis.corners[i] : null, row = cmp ? cmp.corners[i] : null;
          const pair = (a, b, unit = "", fmt = (v) => v.toFixed(0)) => a == null ? "–" : `${fmt(a)}${unit}${b != null ? ` <span class="muted">/ ${fmt(b)}</span>` : ""}`;
          return `<tr class="clickable" data-i="${i}"><td><b>${esc(c.name)}</b></td>
            <td class="num ${row ? deltaClass(row.delta_ms) : ""}">${row ? fmtDelta(row.delta_ms) : fmtSec(c.time_ms)}</td>
            <td class="num">${pair(c.brake_point, r && r.brake_point, " m")}</td>
            <td class="num">${pair(c.entry_speed, r && r.entry_speed)}</td>
            <td class="num">${pair(c.min_speed, r && r.min_speed)}</td>
            <td class="num">${pair(c.throttle_point, r && r.throttle_point, " m")}</td>
            <td class="num">${pair(c.exit_speed, r && r.exit_speed)}</td>
            ${R ? `<td class="wrap small">${row && row.notes.length ? row.notes.map(esc).join(" ") : '<span class="muted">–</span>'}</td>` : ""}</tr>`;
        }).join("")}</tbody></table></div>
        <p class="muted small">${R ? "Values shown as this lap / reference. Speeds in km/h, distances from the start line." : "Speeds in km/h, distances from the start line."} Click a corner to zoom in.</p></div>`;

    // traces
    const blue = "#338ced", orange = "#e76624";
    const two = (key, f = (v) => v) => [{ name: "This lap", color: blue, data: A[key].slice(0, n).map(f) }]
      .concat(R ? [{ name: "Reference", color: orange, data: R[key].slice(0, n).map(f) }] : []);
    const panels = [];
    if (delta) panels.push({ title: "Time delta", short: "Delta", unit: "s", series: [{ name: "Delta", color: "#efefef", data: delta, fillDiverging: true }], symmetric: true, zeroLine: true, height: 120, decimals: 3, format: (v) => (v > 0 ? "+" : "") + v.toFixed(3) });
    panels.push({ title: "Speed", unit: "km/h", series: two("speed"), height: 170, ticks: 4 });
    panels.push({ title: "Throttle", unit: "%", series: two("throttle"), yMin: 0, yMax: 100, height: 90 });
    panels.push({ title: "Brake", unit: "%", series: two("brake"), yMin: 0, yMax: 100, height: 90 });
    panels.push({ title: "Gear", series: two("gear"), step: true, height: 80, ticks: 3 });
    if (A.steer) panels.push({ title: "Steering", unit: "°", series: two("steer"), zeroLine: true, symmetric: true, height: 100, decimals: 0 });
    panels.push({ title: "Lateral g", short: "Lat g", series: two("lat_g", (v) => Math.abs(v)), height: 90, decimals: 2, yMin: 0 });
    const markers = (track.corners || []).map((c) => ({ name: c.name, at: c.apex }));
    const mapEl = document.getElementById("lapMap");
    const map = new TrackMap(mapEl, { track, height: 460, onHover: (s) => stack.setHover(s),
      onClick: (s) => { const seg = segments(track).find((g) => s >= g.a && s < g.b); if (seg) zoomTo(seg); } });
    const stack = new TraceStack(document.getElementById("traces"), {
      x: A.s.slice(0, n), panels, markers, locate: locateFn(track), onHover: (s) => map.setMarker(s),
      onZoom: (a, b) => map.setHighlight(b - a < track.length * 0.95 ? a : null, b),
    });
    charts.push(map, stack);
    function zoomTo(seg) { stack.setRange(seg.a, seg.b); map.setHighlight(seg.a, seg.b); }
    function colorMap(mode) {
      const legend = document.getElementById("mapLegend");
      if (mode === "delta" && delta) {
        const w = 10, rate = delta.map((_, i) => delta[Math.min(n - 1, i + w)] - delta[Math.max(0, i - w)]);
        const sorted = rate.map(Math.abs).sort((p, q) => p - q), mx = sorted[Math.floor(sorted.length * 0.95)] || 0.05;
        map.setColoring({ x: A.x, z: A.z, s: A.s, values: rate, color: (v) => divergingColor(v, mx) });
        legend.innerHTML = `<span>Gaining time</span><span class="ramp" style="background:linear-gradient(90deg,#338ced,#454545,#eb6263)"></span><span>Losing time</span>`;
      } else {
        const lo = Math.min(...A.speed), hi = Math.max(...A.speed);
        map.setColoring({ x: A.x, z: A.z, s: A.s, values: A.speed, color: (v) => rampColor(BLUE_RAMP, (v - lo) / (hi - lo)) });
        legend.innerHTML = `<span>${lo.toFixed(0)} km/h</span><span class="ramp" style="background:linear-gradient(90deg,${BLUE_RAMP[0]},${BLUE_RAMP[6]},${BLUE_RAMP[12]})"></span><span>${hi.toFixed(0)} km/h</span>`;
      }
    }
    colorMap(R ? "delta" : "speed");
    document.getElementById("colSel").addEventListener("change", (e) => colorMap(e.target.value));
    document.getElementById("refSel").addEventListener("change", (e) => (location.hash = `#/lap/${id}${e.target.value ? "?ref=" + e.target.value : ""}`));
    document.getElementById("resetZoom").addEventListener("click", () => { stack.reset(); map.setHighlight(null); });
    const segs = segments(track);
    document.querySelectorAll("#cornerTable tbody tr").forEach((tr) => tr.addEventListener("click", () => zoomTo(segs[+tr.dataset.i])));
  }

  // ------------------------------------------------------------------ tracks
  async function viewTracks() {
    const tracks = await api("/tracks");
    app.innerHTML = `<div class="page-head"><div><h1>Tracks</h1><div class="muted">GT7 doesn't say which circuit you're on, so each track is learned from your first clean lap there. Rename them here.</div></div></div>
      ${tracks.length ? `<div class="card"><table class="data"><thead><tr><th>Track</th><th class="num">Length</th><th class="num">Sessions</th><th class="num">Laps</th></tr></thead><tbody>
      ${tracks.map((t) => `<tr class="clickable" data-href="#/track/${t.id}"><td>${esc(t.name)}</td><td class="num">${(t.length_m / 1000).toFixed(3)} km</td><td class="num">${t.sessions}</td><td class="num">${t.laps}</td></tr>`).join("")}
      </tbody></table></div>` : `<div class="empty card">No tracks yet. Drive a clean lap and it will appear here.</div>`}`;
    bindRowLinks();
  }

  async function viewTrack(id) {
    const [d, comp, laps] = await Promise.all([api(`/tracks/${id}`), api(`/tracks/${id}/setups`), api(`/tracks/${id}/laps`)]);
    const t = d.track;
    const best = laps.filter((l) => !l.flags && l.lap_time_ms).sort((p, q) => p.lap_time_ms - q.lap_time_ms).slice(0, 10);
    app.innerHTML = `
      <div class="crumbs"><a href="#/tracks">Tracks</a> / ${esc(t.name)}</div>
      <div class="page-head"><div><h1>${esc(t.name)}</h1><div class="muted">${(t.length / 1000).toFixed(3)} km · ${t.corners.length} corners · ${t.sectors.length + 1} sectors</div></div></div>
      <div class="split">
        <div class="card"><div id="trackMap"></div></div>
        <div class="stack">
          <div class="card"><h2>Setups compared at this track</h2>
            ${comp.length ? `<div class="table-scroll"><table class="data"><thead><tr><th>Setup</th><th class="num">Laps</th><th class="num">Best</th><th class="num">Top-3 avg</th>
              <th class="num">Slow °/g</th><th class="num">Fast °/g</th><th class="num">Spin/lap</th><th class="num">Limiter</th><th class="num">Bottoming</th><th class="num">Top speed</th></tr></thead><tbody>
              ${comp.map((c, i) => `<tr ${c.setup_id ? `class="clickable" data-href="#/setup/${c.setup_id}"` : ""}><td>${esc(c.setup_name)}${i === 0 ? ' <span class="pill">Fastest</span>' : ""}</td><td class="num">${c.laps}</td><td class="num"><b>${fmtLap(c.best_ms)}</b></td>
                <td class="num">${fmtLap(c.top3_ms)}</td><td class="num">${c.balance_low ?? "–"}</td><td class="num">${c.balance_high ?? "–"}</td><td class="num">${c.wheelspin_per_lap.toFixed(1)}</td>
                <td class="num">${c.limiter_s_per_lap.toFixed(1)}s</td><td class="num">${c.bottoming_per_lap.toFixed(1)}</td><td class="num">${c.max_speed.toFixed(0)}</td></tr>`).join("")}
              </tbody></table></div><p class="muted small">°/g = extra steering needed per g of cornering (higher = more understeer). Limiter = seconds per lap on the rev limiter.</p>`
              : `<p class="muted">Record which setup you used in each session to compare them here.</p>`}</div>
          <div class="card"><h2>Fastest laps</h2><table class="data"><thead><tr><th>#</th><th class="num">Time</th><th>Setup</th><th>Date</th></tr></thead><tbody>
            ${best.map((l, i) => `<tr class="clickable" data-href="#/lap/${l.id}${best[0].id !== l.id ? "?ref=" + best[0].id : ""}"><td>${i + 1}</td><td class="num"><b>${fmtLap(l.lap_time_ms)}</b></td><td>${esc(l.setup_name || "–")}</td><td>${fmtDate(l.session_started)} · lap ${l.lap_number}</td></tr>`).join("")}
          </tbody></table></div>
          <div class="card"><h2>Names</h2>
            <label class="field">Track name<input type="text" id="tName" value="${esc(t.name)}"></label>
            <div class="form-grid" style="margin-top:12px">${t.corners.map((c, i) => `<label class="field">Corner ${i + 1} · ${c.direction} · ${Math.round(c.apex)} m<input type="text" data-corner="${i}" value="${esc(c.name)}"></label>`).join("")}</div>
            <div class="btn-row" style="margin-top:12px"><button class="btn primary" id="saveTrack">Save names</button><span class="muted small" id="saveMsg"></span></div></div>
        </div>
      </div>`;
    charts.push(new TrackMap(document.getElementById("trackMap"), { track: t, height: 620 }));
    bindRowLinks();
    document.getElementById("saveTrack").addEventListener("click", async () => {
      const corners = t.corners.map((c, i) => Object.assign({}, c, { name: document.querySelector(`[data-corner="${i}"]`).value || c.name }));
      await api(`/tracks/${id}`, { method: "PATCH", body: { name: document.getElementById("tName").value, corners } });
      route();
    });
  }

  // ------------------------------------------------------------------ setups
  async function viewSetups() {
    const setups = await api("/setups");
    app.innerHTML = `<div class="page-head"><div><h1>Setups</h1><div class="muted">Your GT7 tuning sheets. Attach one to a session so the crew chief can suggest exact changes.</div></div>
      <a class="btn primary" href="#/setup/new">New setup</a></div>
      ${setups.length ? `<div class="card"><table class="data"><thead><tr><th>Name</th><th>Car</th><th class="num">Sessions</th><th class="num">Downforce F/R</th><th class="num">ARB F/R</th><th class="num">Ride height F/R</th><th class="num">Top speed</th><th>Notes</th></tr></thead><tbody>
      ${setups.map((s) => { const p = s.params; return `<tr class="clickable" data-href="#/setup/${s.id}"><td><b>${esc(s.name)}</b></td><td>${esc(s.car_name || "–")}</td><td class="num">${s.sessions}</td>
        <td class="num">${p.downforce_f}/${p.downforce_r}</td><td class="num">${p.arb_f}/${p.arb_r}</td><td class="num">${p.ride_height_f}/${p.ride_height_r} mm</td><td class="num">${p.top_speed} km/h</td><td class="wrap small muted">${esc(s.notes)}</td></tr>`; }).join("")}
      </tbody></table></div>` : `<div class="empty card"><h2>No setups yet</h2><p>Copy your car's tuning sheet from GT7 into a new setup.</p></div>`}`;
    bindRowLinks();
  }

  async function viewSetupEdit(id, q) {
    const [schema, setup] = await Promise.all([api("/setup-schema"), id ? api(`/setups/${id}`) : null]);
    const params = setup ? setup.params : Object.fromEntries(schema.fields.map((f) => [f.key, f.default]));
    app.innerHTML = `
      <div class="crumbs"><a href="#/setups">Setups</a> / ${esc(setup ? setup.name : "New setup")}</div>
      <div class="page-head"><h1>${esc(setup ? setup.name : "New setup")}</h1>
        <div class="btn-row">${setup ? `<button class="btn danger" id="delSetup">Delete</button>` : ""}<button class="btn primary" id="saveSetup">Save setup</button></div></div>
      <div class="card"><div class="form-grid">
        <label class="field">Name<input type="text" id="sName" value="${esc(setup ? setup.name : "")}" placeholder="e.g. Bathurst race setup"></label>
        <label class="field">Car<input type="text" id="sCar" value="${esc(setup ? setup.car_name : "")}" placeholder="e.g. Porsche 911 GT3 R"></label></div>
        <label class="field" style="margin-top:12px">Notes<textarea id="sNotes">${esc(setup ? setup.notes : "")}</textarea></label></div>
      <div class="card">${schema.groups.map((g) => `<div class="form-group"><h3>${esc(g)}</h3><div class="form-grid">
        ${schema.fields.filter((f) => f.group === g).map((f) => `<label class="field" title="${esc(f.help)}">${esc(f.label)}${f.unit ? ` (${esc(f.unit)})` : ""}
          <span class="field-row"><input type="range" min="${f.min}" max="${f.max}" step="${f.step}" value="${params[f.key]}" data-key="${f.key}">
          <input type="number" min="${f.min}" max="${f.max}" step="${f.step}" value="${params[f.key]}" data-num="${f.key}"></span>
          ${f.help ? `<span class="small">${esc(f.help)}</span>` : ""}</label>`).join("")}</div></div>`).join("")}</div>`;
    app.querySelectorAll("input[data-key]").forEach((r) => r.addEventListener("input", () => (app.querySelector(`[data-num="${r.dataset.key}"]`).value = r.value)));
    app.querySelectorAll("input[data-num]").forEach((r) => r.addEventListener("input", () => (app.querySelector(`[data-key="${r.dataset.num}"]`).value = r.value)));
    document.getElementById("saveSetup").addEventListener("click", async () => {
      const p = {}; app.querySelectorAll("input[data-num]").forEach((i) => (p[i.dataset.num] = parseFloat(i.value)));
      const body = { name: document.getElementById("sName").value || "Setup", car_name: document.getElementById("sCar").value, notes: document.getElementById("sNotes").value, params: p };
      const saved = await api(id ? `/setups/${id}` : "/setups", { method: id ? "PUT" : "POST", body });
      location.hash = `#/setup/${saved.id}`; if (id) route();
    });
    const del = document.getElementById("delSetup");
    if (del) del.addEventListener("click", async () => {
      if (!confirm("Delete this setup? Sessions that used it will keep their laps.")) return;
      await api(`/setups/${id}`, { method: "DELETE" }); location.hash = "#/setups";
    });
  }

  // ------------------------------------------------------------------ live
  async function viewLive() {
    let d = await api("/live");
    if (!d.available) {
      app.innerHTML = `<div class="empty card"><h2>Live view</h2><p>Start the crew chief with the portal to see live telemetry here:</p>
        <p><code class="cmd">gt7crewchief run --ps-ip &lt;your PS5 IP&gt; --portal</code></p></div>`;
      return;
    }
    app.innerHTML = `<div class="page-head"><div><h1>Live</h1><div class="muted" id="liveState">Waiting for telemetry…</div></div></div>
      <div class="live-grid"><div class="card"><div id="liveMap"><p class="muted">The track map appears after your first clean lap here.</p></div></div>
      <div class="stack"><div class="card"><div style="display:flex;gap:28px;align-items:flex-end;flex-wrap:wrap">
        <div><div class="muted small">SPEED</div><div class="live-big" id="lvSpeed">–</div><div class="muted small">km/h</div></div>
        <div><div class="muted small">GEAR</div><div class="live-big" id="lvGear">–</div></div>
        <div style="display:flex;gap:8px"><div><div class="pedal"><div id="lvThr" style="background:var(--series-3);height:0"></div></div><div class="small muted">THR</div></div>
          <div><div class="pedal"><div id="lvBrk" style="background:var(--series-8, #eb6263);height:0"></div></div><div class="small muted">BRK</div></div></div></div></div>
        <div class="tiles" style="margin:0">
          <div class="tile"><div class="label">Lap</div><div class="value" id="lvLap">–</div></div>
          <div class="tile"><div class="label">Current lap</div><div class="value" id="lvTime">–</div></div>
          <div class="tile"><div class="label">Delta to best</div><div class="value" id="lvDelta">–</div></div>
          <div class="tile"><div class="label">Last lap</div><div class="value" id="lvLast">–</div></div>
          <div class="tile"><div class="label">Best lap</div><div class="value" id="lvBest">–</div></div>
          <div class="tile"><div class="label">Fuel</div><div class="value" id="lvFuel">–</div></div></div>
        <div class="card"><h3>Tyre temperatures</h3><div class="tyres" id="lvTyres"></div></div></div></div>`;
    let map = null, trackId = null;
    const set = (id, v) => (document.getElementById(id).textContent = v);
    async function tick() {
      try { d = await api("/live"); } catch (e) { return; }
      if (!document.getElementById("lvSpeed")) return;
      set("liveState", d.connected ? (d.state === "driving" ? "Receiving telemetry" : d.state === "paused" ? "Paused" : "In menus") : "Waiting for telemetry…");
      if (d.speed_kph == null) return;
      set("lvSpeed", d.speed_kph.toFixed(0)); set("lvGear", d.gear === 0 ? "N" : d.gear);
      document.getElementById("lvThr").style.height = d.throttle + "%"; document.getElementById("lvBrk").style.height = d.brake + "%";
      set("lvLap", d.total_laps ? `${d.lap}/${d.total_laps}` : d.lap); set("lvTime", fmtLap(d.lap_time * 1000));
      const dl = document.getElementById("lvDelta");
      dl.textContent = d.delta == null ? "–" : fmtDelta(d.delta * 1000, 2); dl.className = "value " + (d.delta == null ? "" : deltaClass(d.delta));
      set("lvLast", fmtLap(d.last_lap_ms)); set("lvBest", fmtLap(d.best_lap_ms)); set("lvFuel", d.fuel.toFixed(1) + " L");
      document.getElementById("lvTyres").innerHTML = d.tyres.map((t, i) => `<div class="tyre"><div class="t">${t.toFixed(0)}°</div><div class="l">${["FL", "FR", "RL", "RR"][i]}</div></div>`).join("");
      if (d.track_id && d.track_id !== trackId) {
        trackId = d.track_id; const td = await api(`/tracks/${trackId}`);
        map = new TrackMap(document.getElementById("liveMap"), { track: td.track, height: 560, car: [] }); charts.push(map);
      }
      if (map) { map.opts.car = [{ x: d.x, z: d.z, color: "#338ced" }]; map.draw(); }
    }
    liveTimer = setInterval(tick, 200); tick();
  }

  route();
})();
