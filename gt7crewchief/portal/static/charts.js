/* Small canvas chart toolkit for the portal: synced telemetry traces, track map,
   lap-time chart and scatter. No dependencies. */
(function () {
  "use strict";
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const COLORS = {
    get text() { return css("--text-primary"); }, get text2() { return css("--text-secondary"); },
    get grid() { return css("--grid"); }, get axis() { return css("--axis"); },
    get surface() { return css("--surface-1"); },
  };
  // Sequential blue ramp (dark surface: low = dark, high = light).
  const BLUE_RAMP = ["#0e3d7e", "#0f4a96", "#1757ac", "#1b64be", "#2370cd", "#257de0", "#338ced",
    "#519ced", "#6aabf1", "#84b9f3", "#9dc8f7", "#b6d5f8", "#cce3fd"];
  const FONT = '12px system-ui, -apple-system, "Segoe UI", sans-serif';

  function hexToRgb(h) { const n = parseInt(h.slice(1), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
  function mix(a, b, t) {
    const A = hexToRgb(a), B = hexToRgb(b);
    return `rgb(${A.map((v, i) => Math.round(v + (B[i] - v) * t)).join(",")})`;
  }
  function rampColor(ramp, t) {
    t = Math.max(0, Math.min(1, t));
    const x = t * (ramp.length - 1), i = Math.min(ramp.length - 2, Math.floor(x));
    return mix(ramp[i], ramp[i + 1], x - i);
  }
  // Diverging: gain (blue) <- neutral grey -> loss (red)
  function divergingColor(v, max) {
    const t = Math.max(-1, Math.min(1, v / max));
    return t < 0 ? mix("#454545", "#338ced", -t) : mix("#454545", "#eb6263", t);
  }

  function setupCanvas(canvas, w, h) {
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    canvas.style.width = w + "px"; canvas.style.height = h + "px";
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.font = FONT;
    return ctx;
  }

  function niceTicks(lo, hi, count) {
    const span = hi - lo || 1;
    const raw = span / count, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= count) || mag * 10;
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
    return out;
  }

  const tooltip = {
    el: null,
    show(x, y, html) {
      this.el = this.el || document.getElementById("tooltip");
      this.el.innerHTML = html; this.el.hidden = false;
      const r = this.el.getBoundingClientRect();
      let left = x + 16, top = y + 12;
      if (left + r.width > window.innerWidth - 8) left = x - r.width - 16;
      if (top + r.height > window.innerHeight - 8) top = y - r.height - 12;
      this.el.style.left = left + "px"; this.el.style.top = top + "px";
    },
    hide() { if (this.el) this.el.hidden = true; },
  };

  function ttRows(title, rows) {
    return `<div class="tt-title">${title}</div>` + rows.map((r) =>
      `<div class="tt-row"><span class="tt-key">${r.color ? `<span class="tt-sw" style="background:${r.color}"></span>` : ""}${r.name}</span><b>${r.value}</b></div>`).join("");
  }

  /* ------------------------------------------------------------------ TraceStack
     Several telemetry panels sharing one x axis (lap distance), with a synced
     crosshair, drag-to-zoom and corner markers. */
  class TraceStack {
    constructor(el, opts) {
      this.el = el; this.opts = opts; this.x = opts.x;
      this.x0 = this.x[0]; this.x1 = this.x[this.x.length - 1];
      this.hover = null; this.drag = null; this.band = null;
      this.ml = 58; this.mr = 14;
      this.el.innerHTML = ""; this.el.classList.add("chart-wrap");
      this.ruler = document.createElement("canvas");
      this.el.appendChild(this.ruler);
      this.panels = opts.panels.map((p) => {
        const wrap = document.createElement("div"); wrap.className = "trace-panel";
        const base = document.createElement("canvas"), over = document.createElement("canvas");
        over.className = "overlay"; wrap.append(base, over); this.el.appendChild(wrap);
        return Object.assign({ base, over, height: 110 }, p);
      });
      this.axisCanvas = document.createElement("canvas");
      this.el.appendChild(this.axisCanvas);
      this._bind();
      this.resize();
      this._ro = new ResizeObserver(() => this.resize()); this._ro.observe(this.el);
    }
    destroy() { this._ro.disconnect(); }
    get width() { return Math.max(300, this.el.clientWidth); }
    xToPx(v) { return this.ml + (v - this.x0) / (this.x1 - this.x0) * (this.width - this.ml - this.mr); }
    pxToX(px) { return this.x0 + (px - this.ml) / (this.width - this.ml - this.mr) * (this.x1 - this.x0); }
    setRange(a, b) { this.x0 = Math.max(this.x[0], a); this.x1 = Math.min(this.x[this.x.length - 1], b); this.draw(); this.opts.onZoom && this.opts.onZoom(this.x0, this.x1); }
    reset() { this.setRange(this.x[0], this.x[this.x.length - 1]); }
    setBand(a, b) { this.band = a == null ? null : [a, b]; this.draw(); }
    setHover(v) { this.hover = v; this._drawOverlays(); }
    resize() { this.draw(); }

    _bind() {
      const pos = (e) => e.clientX - this.el.getBoundingClientRect().left;
      this.el.addEventListener("mousemove", (e) => {
        const px = pos(e);
        if (px < this.ml) { this.hover = null; this._drawOverlays(); tooltip.hide(); return; }
        this.hover = this.pxToX(px);
        if (this.drag) this.drag[1] = this.hover;
        this._drawOverlays();
        this._tooltip(e);
        this.opts.onHover && this.opts.onHover(this.hover);
      });
      this.el.addEventListener("mouseleave", () => { this.hover = null; this._drawOverlays(); tooltip.hide(); this.opts.onHover && this.opts.onHover(null); });
      this.el.addEventListener("mousedown", (e) => { const v = this.pxToX(pos(e)); this.drag = [v, v]; });
      window.addEventListener("mouseup", () => {
        if (!this.drag) return;
        const [a, b] = this.drag.slice().sort((p, q) => p - q); this.drag = null;
        if (Math.abs(this.xToPx(b) - this.xToPx(a)) > 12) this.setRange(a, b); else this._drawOverlays();
      });
      this.el.addEventListener("dblclick", () => this.reset());
    }

    _index(v) { // nearest index in x (sorted, even spacing)
      const x = this.x, step = (x[x.length - 1] - x[0]) / (x.length - 1);
      return Math.max(0, Math.min(x.length - 1, Math.round((v - x[0]) / step)));
    }

    _tooltip(e) {
      if (this.hover == null) return;
      const i = this._index(this.hover);
      const rows = [];
      this.panels.forEach((p) => p.series.forEach((s) => {
        const v = s.data[i];
        if (v == null) return;
        rows.push({ name: `${p.short || p.title}${p.series.length > 1 ? " · " + s.name : ""}`, color: s.color,
          value: (p.format ? p.format(v) : v.toFixed(p.decimals ?? 0)) + (p.unit ? " " + p.unit : "") });
      }));
      const where = this.opts.locate ? this.opts.locate(this.x[i]) : "";
      tooltip.show(e.clientX, e.clientY, ttRows(`${Math.round(this.x[i])} m${where ? " · " + where : ""}`, rows));
    }

    _visible(data) {
      const a = this._index(this.x0), b = this._index(this.x1);
      let lo = Infinity, hi = -Infinity;
      for (let i = a; i <= b; i++) { const v = data[i]; if (v == null) continue; if (v < lo) lo = v; if (v > hi) hi = v; }
      return [lo, hi];
    }

    draw() {
      const w = this.width;
      // Corner ruler
      const rc = setupCanvas(this.ruler, w, 22);
      rc.fillStyle = COLORS.text2; rc.textBaseline = "middle"; rc.textAlign = "center";
      let lastRight = -Infinity;
      (this.opts.markers || []).forEach((m) => {
        if (m.at < this.x0 || m.at > this.x1) return;
        const px = this.xToPx(m.at);
        rc.fillStyle = COLORS.axis; rc.fillRect(px - 0.5, 14, 1, 8);
        const tw = rc.measureText(m.name).width;
        if (px - tw / 2 < lastRight + 8) return; // no room: tick only (zoom in to see the name)
        rc.fillStyle = COLORS.text2; rc.fillText(m.name, px, 7);
        lastRight = px + tw / 2;
      });
      this.panels.forEach((p) => this._drawPanel(p, w));
      // x axis
      const ac = setupCanvas(this.axisCanvas, w, 24);
      ac.fillStyle = COLORS.text2; ac.textAlign = "center"; ac.textBaseline = "top";
      niceTicks(this.x0, this.x1, Math.max(3, Math.floor(w / 110))).forEach((v) => {
        const px = this.xToPx(v);
        ac.fillText(v >= 1000 ? (v / 1000).toFixed(v % 1000 ? 1 : 0) + " km" : v + " m", px, 6);
      });
      this._drawOverlays();
    }

    _drawPanel(p, w) {
      const h = p.height;
      const ctx = setupCanvas(p.base, w, h);
      setupCanvas(p.over, w, h);
      const top = 18, bottom = h - 6;
      let lo, hi;
      if (p.yMin != null && p.yMax != null) { lo = p.yMin; hi = p.yMax; }
      else {
        lo = Infinity; hi = -Infinity;
        p.series.forEach((s) => { const [a, b] = this._visible(s.data); lo = Math.min(lo, a); hi = Math.max(hi, b); });
        if (!isFinite(lo)) { lo = 0; hi = 1; }
        if (p.symmetric) { const m = Math.max(Math.abs(lo), Math.abs(hi), p.minSpan || 0.1); lo = -m; hi = m; }
        const pad = (hi - lo) * 0.08 || 1; lo = p.yMin ?? lo - pad; hi = p.yMax ?? hi + pad;
      }
      const y = (v) => bottom - (v - lo) / (hi - lo) * (bottom - top);
      p._y = y; p._lo = lo; p._hi = hi;
      // band (highlighted corner)
      if (this.band) {
        ctx.fillStyle = "rgba(255,255,255,0.05)";
        const a = this.xToPx(this.band[0]), b = this.xToPx(this.band[1]);
        ctx.fillRect(a, top, b - a, bottom - top);
      }
      // grid + y labels
      ctx.strokeStyle = COLORS.grid; ctx.lineWidth = 1; ctx.fillStyle = COLORS.text2;
      ctx.textAlign = "right"; ctx.textBaseline = "middle";
      niceTicks(lo, hi, p.ticks || 3).forEach((v) => {
        const py = Math.round(y(v)) + 0.5;
        ctx.beginPath(); ctx.moveTo(this.ml, py); ctx.lineTo(w - this.mr, py); ctx.stroke();
        ctx.fillText(p.tickFormat ? p.tickFormat(v) : String(+v.toFixed(2)), this.ml - 8, py);
      });
      if (p.zeroLine) {
        ctx.strokeStyle = COLORS.axis; const py = Math.round(y(0)) + 0.5;
        ctx.beginPath(); ctx.moveTo(this.ml, py); ctx.lineTo(w - this.mr, py); ctx.stroke();
      }
      // title
      ctx.textAlign = "left"; ctx.textBaseline = "top"; ctx.fillStyle = COLORS.text;
      ctx.font = "600 12px system-ui, -apple-system, sans-serif";
      ctx.fillText(p.title + (p.unit ? ` (${p.unit})` : ""), this.ml, 1);
      ctx.font = FONT;
      // series
      ctx.save(); ctx.beginPath(); ctx.rect(this.ml, top - 2, w - this.ml - this.mr, bottom - top + 4); ctx.clip();
      const a = Math.max(0, this._index(this.x0) - 1), b = Math.min(this.x.length - 1, this._index(this.x1) + 1);
      p.series.forEach((s) => {
        if (s.fillDiverging) { // area fill: above zero = loss (red), below = gain (blue)
          for (const sign of [1, -1]) {
            ctx.beginPath(); ctx.moveTo(this.xToPx(this.x[a]), y(0));
            for (let i = a; i <= b; i++) { const v = s.data[i]; ctx.lineTo(this.xToPx(this.x[i]), y(sign > 0 ? Math.max(0, v) : Math.min(0, v))); }
            ctx.lineTo(this.xToPx(this.x[b]), y(0)); ctx.closePath();
            ctx.fillStyle = sign > 0 ? "rgba(235,98,99,0.22)" : "rgba(51,140,237,0.22)"; ctx.fill();
          }
        }
        ctx.strokeStyle = s.color; ctx.lineWidth = s.width || 2; ctx.lineJoin = "round";
        ctx.beginPath(); let pen = false, prevY = null;
        for (let i = a; i <= b; i++) {
          const v = s.data[i]; if (v == null) { pen = false; continue; }
          const px = this.xToPx(this.x[i]), py = y(v);
          if (!pen) { ctx.moveTo(px, py); pen = true; }
          else if (p.step) { ctx.lineTo(px, prevY); ctx.lineTo(px, py); }
          else ctx.lineTo(px, py);
          prevY = py;
        }
        ctx.stroke();
      });
      ctx.restore();
    }

    _drawOverlays() {
      const w = this.width;
      this.panels.forEach((p) => {
        const ctx = p.over.getContext("2d"); const dpr = window.devicePixelRatio || 1;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, p.height);
        if (this.drag) {
          const a = this.xToPx(Math.min(...this.drag)), b = this.xToPx(Math.max(...this.drag));
          ctx.fillStyle = "rgba(51,140,237,0.15)"; ctx.fillRect(a, 16, b - a, p.height - 20);
        }
        if (this.hover == null || this.hover < this.x0 || this.hover > this.x1) return;
        const i = this._index(this.hover), px = Math.round(this.xToPx(this.x[i])) + 0.5;
        ctx.strokeStyle = "rgba(239,239,239,0.55)"; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(px, 16); ctx.lineTo(px, p.height - 4); ctx.stroke();
        p.series.forEach((s) => {
          const v = s.data[i]; if (v == null || !p._y) return;
          ctx.beginPath(); ctx.arc(px, p._y(v), 4, 0, Math.PI * 2);
          ctx.fillStyle = s.color; ctx.fill(); ctx.lineWidth = 2; ctx.strokeStyle = COLORS.surface; ctx.stroke();
        });
      });
    }
  }

  /* ------------------------------------------------------------------ TrackMap */
  class TrackMap {
    constructor(el, opts) {
      this.el = el; this.opts = opts; this.track = opts.track;
      this.el.innerHTML = ""; this.el.classList.add("chart-wrap");
      this.canvas = document.createElement("canvas"); this.el.appendChild(this.canvas);
      this.marker = null; this.highlight = null; this.colors = null;
      this.canvas.addEventListener("mousemove", (e) => this._hover(e));
      this.canvas.addEventListener("mouseleave", () => { tooltip.hide(); this.opts.onHover && this.opts.onHover(null); });
      this.canvas.addEventListener("click", (e) => this.opts.onClick && this._nearest(e) && this.opts.onClick(this._nearest(e).s));
      this.draw();
      this._ro = new ResizeObserver(() => this.draw()); this._ro.observe(this.el);
    }
    destroy() { this._ro.disconnect(); }
    // coloured overlay: {x, z, s, values, color(v)}
    setColoring(c) { this.colors = c; this.draw(); }
    setMarker(s) { this.marker = s; this.draw(); }
    setHighlight(a, b) { this.highlight = a == null ? null : [a, b]; this.draw(); }

    _fit(w, h) {
      const P = this.track.path;
      let minX = Infinity, maxX = -Infinity, minZ = Infinity, maxZ = -Infinity;
      P.forEach(([x, z]) => { minX = Math.min(minX, x); maxX = Math.max(maxX, x); minZ = Math.min(minZ, z); maxZ = Math.max(maxZ, z); });
      const pad = 34, sc = Math.min((w - 2 * pad) / (maxX - minX || 1), (h - 2 * pad) / (maxZ - minZ || 1));
      const ox = (w - (maxX - minX) * sc) / 2, oz = (h - (maxZ - minZ) * sc) / 2;
      this.tx = (x) => ox + (x - minX) * sc;
      this.tz = (z) => h - (oz + (z - minZ) * sc);
    }
    _pointAt(s) {
      const P = this.track.path, L = this.track.length;
      const f = ((s % L) + L) % L / L * P.length, i = Math.floor(f) % P.length, j = (i + 1) % P.length, t = f - Math.floor(f);
      return [P[i][0] + (P[j][0] - P[i][0]) * t, P[i][1] + (P[j][1] - P[i][1]) * t];
    }
    draw() {
      const w = Math.max(240, this.el.clientWidth), h = this.opts.height || Math.round(w * 0.9);
      const ctx = setupCanvas(this.canvas, w, h); this._fit(w, h);
      const P = this.track.path;
      ctx.lineCap = "round"; ctx.lineJoin = "round";
      ctx.strokeStyle = "#2c2c2c"; ctx.lineWidth = 9;
      ctx.beginPath(); P.forEach(([x, z], i) => i ? ctx.lineTo(this.tx(x), this.tz(z)) : ctx.moveTo(this.tx(x), this.tz(z)));
      ctx.closePath(); ctx.stroke();
      if (this.colors) {
        const c = this.colors; ctx.lineWidth = 5;
        for (let i = 1; i < c.x.length; i++) {
          if (c.values[i] == null) continue;
          ctx.strokeStyle = c.color(c.values[i]);
          ctx.beginPath(); ctx.moveTo(this.tx(c.x[i - 1]), this.tz(c.z[i - 1])); ctx.lineTo(this.tx(c.x[i]), this.tz(c.z[i])); ctx.stroke();
        }
      } else {
        ctx.strokeStyle = "#5b5b5b"; ctx.lineWidth = 3;
        ctx.beginPath(); P.forEach(([x, z], i) => i ? ctx.lineTo(this.tx(x), this.tz(z)) : ctx.moveTo(this.tx(x), this.tz(z)));
        ctx.closePath(); ctx.stroke();
      }
      if (this.highlight) {
        ctx.strokeStyle = "rgba(239,239,239,0.9)"; ctx.lineWidth = 2;
        ctx.setLineDash([]); ctx.beginPath();
        for (let s = this.highlight[0]; s <= this.highlight[1]; s += 4) {
          const [x, z] = this._pointAt(s); s === this.highlight[0] ? ctx.moveTo(this.tx(x), this.tz(z)) : ctx.lineTo(this.tx(x), this.tz(z));
        }
        ctx.stroke();
      }
      // sectors
      (this.track.sectors || []).forEach((s, k) => {
        const [x, z] = this._pointAt(s);
        ctx.fillStyle = COLORS.surface; ctx.strokeStyle = COLORS.text2; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(this.tx(x), this.tz(z), 8, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        ctx.fillStyle = COLORS.text2; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.font = "600 10px system-ui";
        ctx.fillText("S" + (k + 2), this.tx(x), this.tz(z) + 0.5);
      });
      // start/finish
      const [sx, sz] = this._pointAt(0), [sx2, sz2] = this._pointAt(8);
      const ang = Math.atan2(this.tz(sz2) - this.tz(sz), this.tx(sx2) - this.tx(sx));
      ctx.save(); ctx.translate(this.tx(sx), this.tz(sz)); ctx.rotate(ang);
      for (let k = 0; k < 4; k++) { ctx.fillStyle = k % 2 ? "#efefef" : "#191919"; ctx.fillRect(-2, -8 + k * 4, 4, 4); }
      ctx.restore();
      // corner labels
      ctx.font = FONT;
      if (this.opts.labels !== false) this._labels(ctx, w, h);
      if (this.marker != null) {
        let x, z;
        if (this.colors && this.colors.s) {
          const s = this.colors.s, i = Math.max(0, Math.min(s.length - 1, Math.round(this.marker / (s[1] - s[0]))));
          x = this.colors.x[i]; z = this.colors.z[i];
        } else [x, z] = this._pointAt(this.marker);
        ctx.beginPath(); ctx.arc(this.tx(x), this.tz(z), 7, 0, Math.PI * 2);
        ctx.fillStyle = "#efefef"; ctx.fill(); ctx.lineWidth = 3; ctx.strokeStyle = "#191919"; ctx.stroke();
      }
      if (this.opts.car) { // live car position(s)
        this.opts.car.forEach((c) => {
          ctx.beginPath(); ctx.arc(this.tx(c.x), this.tz(c.z), 8, 0, Math.PI * 2);
          ctx.fillStyle = c.color; ctx.fill(); ctx.lineWidth = 3; ctx.strokeStyle = "#191919"; ctx.stroke();
        });
      }
    }
    _labels(ctx, w, h) {
      // Place corner names so they don't overlap each other or the track: try a few
      // spots around each apex (outside of the corner first) and skip if none fit.
      const P = this.track.path, pts = [];
      for (let i = 0; i < P.length; i += 2) pts.push([this.tx(P[i][0]), this.tz(P[i][1])]);
      const placed = [];
      const hits = (b) => placed.some((q) => b[0] < q[2] && b[2] > q[0] && b[1] < q[3] && b[3] > q[1])
        || pts.some(([x, y]) => x > b[0] - 5 && x < b[2] + 5 && y > b[1] - 5 && y < b[3] + 5)
        || b[0] < 2 || b[1] < 2 || b[2] > w - 2 || b[3] > h - 2;
      ctx.fillStyle = COLORS.text2; ctx.textBaseline = "middle"; ctx.textAlign = "left";
      (this.track.corners || []).forEach((c) => {
        const [x, z] = this._pointAt(c.apex), [x2, z2] = this._pointAt(c.apex + 6);
        const px = this.tx(x), pz = this.tz(z);
        let nx = -(this.tz(z2) - pz), nz = this.tx(x2) - px; const nl = Math.hypot(nx, nz) || 1; nx /= nl; nz /= nl;
        const side = c.direction === "left" ? -1 : 1, tw = ctx.measureText(c.name).width, th = 14;
        const cands = [];
        for (const sgn of [side, -side]) for (const d of [14, 26, 40]) for (const dy of [0, -12, 12]) {
          const ax = px + nx * d * sgn, ay = pz + nz * d * sgn + dy;
          const align = nx * sgn > 0.3 ? 0 : nx * sgn < -0.3 ? 1 : 0.5;
          cands.push([ax - tw * align, ay - th / 2, ax - tw * align + tw, ay + th / 2]);
        }
        const box = cands.find((b) => !hits(b));
        if (!box) return;
        placed.push(box);
        ctx.fillText(c.name, box[0], (box[1] + box[3]) / 2);
      });
    }
    _nearest(e) {
      const r = this.canvas.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
      const P = this.track.path; let best = null, bd = Infinity;
      for (let i = 0; i < P.length; i++) { const d = (this.tx(P[i][0]) - mx) ** 2 + (this.tz(P[i][1]) - my) ** 2; if (d < bd) { bd = d; best = i; } }
      if (bd > 400) return null;
      return { s: best / P.length * this.track.length };
    }
    _hover(e) {
      const n = this._nearest(e);
      if (!n) { tooltip.hide(); this.opts.onHover && this.opts.onHover(null); return; }
      this.opts.onHover && this.opts.onHover(n.s);
      if (this.opts.hoverText) tooltip.show(e.clientX, e.clientY, this.opts.hoverText(n.s));
    }
  }

  /* ------------------------------------------------------------------ PointChart (lap times, scatter) */
  class PointChart {
    // opts: {points:[{x,y,color,hollow,label,html}], xLabel, yLabel, yFormat, xFormat, line:bool, height, bands:[{y0,y1,label}], xTicks}
    constructor(el, opts) {
      this.el = el; this.opts = opts; this.el.innerHTML = ""; this.el.classList.add("chart-wrap");
      this.canvas = document.createElement("canvas"); this.el.appendChild(this.canvas);
      this.canvas.addEventListener("mousemove", (e) => this._hover(e));
      this.canvas.addEventListener("mouseleave", () => { tooltip.hide(); this.hi = null; this.draw(); });
      this.canvas.addEventListener("click", (e) => { const p = this._nearest(e); if (p && this.opts.onClick) this.opts.onClick(p); });
      this.draw(); this._ro = new ResizeObserver(() => this.draw()); this._ro.observe(this.el);
    }
    destroy() { this._ro.disconnect(); }
    draw() {
      const o = this.opts, w = Math.max(260, this.el.clientWidth), h = o.height || 240;
      const ctx = setupCanvas(this.canvas, w, h);
      const ml = 64, mr = 14, mt = 12, mb = 34;
      const pts = o.points;
      let x0 = o.xMin ?? Math.min(...pts.map((p) => p.x)), x1 = o.xMax ?? Math.max(...pts.map((p) => p.x));
      let y0 = o.yMin ?? Math.min(...pts.map((p) => p.y)), y1 = o.yMax ?? Math.max(...pts.map((p) => p.y));
      if (x0 === x1) { x0 -= 1; x1 += 1; } if (y0 === y1) { y0 -= 1; y1 += 1; }
      const yp = (y1 - y0) * 0.1; if (o.yMin == null) y0 -= yp; if (o.yMax == null) y1 += yp;
      const xp = o.xPad ?? (x1 - x0) * 0.04; x0 -= xp; x1 += xp;
      this.X = (v) => ml + (v - x0) / (x1 - x0) * (w - ml - mr);
      this.Y = (v) => h - mb - (v - y0) / (y1 - y0) * (h - mt - mb);
      (o.bands || []).forEach((b) => {
        const a = this.Y(Math.min(b.y1, y1)), c = this.Y(Math.max(b.y0, y0));
        ctx.fillStyle = b.fill || "rgba(255,255,255,0.04)"; ctx.fillRect(ml, a, w - ml - mr, c - a);
        if (b.label) { ctx.fillStyle = COLORS.text2; ctx.textAlign = "right"; ctx.textBaseline = "top"; ctx.fillText(b.label, w - mr - 6, a + 4); }
      });
      ctx.strokeStyle = COLORS.grid; ctx.fillStyle = COLORS.text2; ctx.lineWidth = 1;
      ctx.textAlign = "right"; ctx.textBaseline = "middle";
      niceTicks(y0, y1, 4).forEach((v) => {
        const py = Math.round(this.Y(v)) + 0.5;
        ctx.beginPath(); ctx.moveTo(ml, py); ctx.lineTo(w - mr, py); ctx.stroke();
        ctx.fillText(o.yFormat ? o.yFormat(v) : v, ml - 8, py);
      });
      ctx.textAlign = "center"; ctx.textBaseline = "top";
      const xt = o.xTicks || niceTicks(x0, x1, Math.max(3, Math.floor(w / 90)));
      xt.forEach((v) => ctx.fillText(o.xFormat ? o.xFormat(v) : v, this.X(v), h - mb + 8));
      ctx.strokeStyle = COLORS.axis; ctx.beginPath(); ctx.moveTo(ml, h - mb + 0.5); ctx.lineTo(w - mr, h - mb + 0.5); ctx.stroke();
      if (o.xLabel) { ctx.fillStyle = COLORS.text2; ctx.textAlign = "right"; ctx.fillText(o.xLabel, w - mr, h - 14); }
      if (o.line) {
        ctx.strokeStyle = o.lineColor || "#5b5b5b"; ctx.lineWidth = 2; ctx.beginPath();
        pts.forEach((p, i) => i ? ctx.lineTo(this.X(p.x), this.Y(p.y)) : ctx.moveTo(this.X(p.x), this.Y(p.y))); ctx.stroke();
      }
      pts.forEach((p) => {
        const r = p === this.hi ? (o.r || 5) + 2 : (o.r || 5);
        ctx.beginPath(); ctx.arc(this.X(p.x), this.Y(p.y), r, 0, Math.PI * 2);
        if (p.hollow) { ctx.lineWidth = 2; ctx.strokeStyle = p.color; ctx.stroke(); }
        else { ctx.fillStyle = p.color; ctx.fill(); if (o.ring !== false) { ctx.lineWidth = 2; ctx.strokeStyle = COLORS.surface; ctx.stroke(); } }
        if (p.label) { ctx.fillStyle = COLORS.text; ctx.textAlign = "center"; ctx.textBaseline = "bottom"; ctx.fillText(p.label, this.X(p.x), this.Y(p.y) - r - 4); }
      });
    }
    _nearest(e) {
      const r = this.canvas.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
      let best = null, bd = 24 * 24;
      this.opts.points.forEach((p) => { const d = (this.X(p.x) - mx) ** 2 + (this.Y(p.y) - my) ** 2; if (d < bd) { bd = d; best = p; } });
      return best;
    }
    _hover(e) {
      const p = this._nearest(e);
      if (p !== this.hi) { this.hi = p; this.draw(); }
      this.canvas.style.cursor = p && this.opts.onClick ? "pointer" : "default";
      if (p && p.html) tooltip.show(e.clientX, e.clientY, p.html); else tooltip.hide();
    }
  }

  window.Charts = { TraceStack, TrackMap, PointChart, rampColor, divergingColor, BLUE_RAMP, tooltip, ttRows };
})();
