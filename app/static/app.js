/* AION PH Cockpit — browser client.
 * Holds no credentials: the server keeps the GAC session; this page has only an
 * HttpOnly cookie it cannot read and a CSRF token kept in memory.
 * Nothing here sends a vehicle command except a user's explicit click (and a
 * confirmation dialog for consequential actions). Status reads auto-refresh
 * only while the page is visible.
 */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const state = { csrf: null, session: null, status: null, caps: null, vehicle: null, temp: 24.0,
                  timer: null, busy: false, cmdTimer: null };
  const AUTO_REFRESH_MS = 120000;

  // ---------- helpers ----------
  function show(view) {
    document.querySelectorAll(".view").forEach((v) => v.classList.add("hidden"));
    $(view).classList.remove("hidden");
    $("toast").classList.add("hidden");
    $("btn-logout").classList.toggle("hidden", !(state.session && state.session.authenticated));
    window.scrollTo(0, 0);
  }
  let toastTimer = null;
  function toast(text, ok = false) {
    const t = $("toast");
    t.textContent = text;
    t.classList.toggle("ok", ok);
    t.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.add("hidden"), 6000);
  }
  function conn(text, kind) {
    const c = $("conn");
    c.textContent = text;
    c.className = "pill pill-" + kind;
  }
  class ApiError extends Error {
    constructor(status, body) {
      const e = (body && body.error) || {};
      super(e.message || "Request failed (" + status + ")");
      this.status = status; this.code = e.code; this.retryAfter = e.retry_after; this.body = body;
    }
  }
  async function api(path, { method = "GET", body } = {}) {
    const headers = { accept: "application/json" };
    if (method !== "GET") {
      headers["content-type"] = "application/json";
      if (state.csrf) headers["x-csrf-token"] = state.csrf;
    }
    let r;
    try {
      r = await fetch(path, { method, headers, credentials: "same-origin", cache: "no-store",
                              body: body === undefined ? undefined : JSON.stringify(body) });
    } catch (e) {
      throw new ApiError(0, { error: { code: "network", message: navigator.onLine ? "Could not reach the server." : "You are offline." } });
    }
    let data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    if (!r.ok) {
      const err = new ApiError(r.status, data);
      if (r.status === 401 && ["not_signed_in", "gac_session_expired", "no_session"].includes(err.code)) {
        setTimeout(boot, 50);
      }
      throw err;
    }
    return data;
  }
  const na = (text = "Unavailable") => `<span class="na">${text}</span>`;
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  function fmt(v, unit = "", digits = 0) {
    if (v === null || v === undefined || Number.isNaN(v)) return na();
    if (typeof v === "number") return esc(v.toFixed(digits)) + (unit ? " " + unit : "");
    return esc(v) + (unit ? " " + unit : "");
  }
  function yesno(v, yes, no) { return v === true ? yes : v === false ? no : na(); }
  function kv(el, rows) {
    el.innerHTML = rows.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${v}</dd></div>`).join("");
  }
  function ago(ms) {
    if (!ms) return "never";
    const s = Math.max(0, Math.round((Date.now() - ms) / 1000));
    if (s < 60) return s + " s ago";
    if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return new Date(ms).toLocaleString();
  }

  // ---------- boot ----------
  async function boot() {
    show("view-loading");
    conn("Connecting…", "muted");
    try {
      const s = await api("/api/session");
      state.session = s;
      state.csrf = s.csrf;
      fillRegions(s);
      api("/api/version").then((v) => { $("version").textContent = "v" + v.app + " · library " + v.gac_connect_library; }).catch(() => {});
      if (!s.authenticated) {
        conn("Signed out", "muted");
        if (s.step === "captcha") { show("view-start"); }
        else if (s.step === "code") { show("view-code"); }
        else show("view-start");
        return;
      }
      if (!s.vehicle_selected) { renderVehicles(s.vehicles); show("view-vehicles"); conn("Signed in", "ok"); return; }
      enterDashboard(s.vehicles.find((v) => v.selected));
    } catch (e) {
      conn("Offline", "bad");
      $("view-loading").querySelector("p").textContent = e.message + " Retrying…";
      setTimeout(boot, 5000);
    }
  }

  function fillRegions(s) {
    const sel = $("region");
    sel.innerHTML = s.regions.map((r) => `<option value="${esc(r.code)}" data-cc="${esc(r.calling_code)}">${esc(r.name)} (${esc(r.calling_code)})</option>`).join("");
    sel.value = s.default_region;
    $("calling-code").textContent = sel.selectedOptions[0] ? sel.selectedOptions[0].dataset.cc : "";
    sel.onchange = () => { $("calling-code").textContent = sel.selectedOptions[0].dataset.cc; };
  }

  // ---------- sign-in ----------
  $("form-start").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (!$("ack").checked) { toast("Please confirm you understand the official GAC app may be signed out."); return; }
    const btn = $("btn-start");
    btn.disabled = true;
    try {
      const r = await api("/api/auth/start", { method: "POST", body: {
        region: $("region").value, mobile: $("mobile").value, acknowledge_session_conflict: true } });
      $("phone-display").textContent = r.phone_display;
      $("mobile").value = "";
      showPuzzle(r.captcha, "");
      show("view-captcha");
    } catch (e) { toast(e.message); }
    finally { btn.disabled = false; }
  });

  function showPuzzle(c, message) {
    $("puzzle-bg").src = "data:image/png;base64," + c.background;
    $("puzzle-piece").src = "data:image/png;base64," + c.piece;
    const slider = $("puzzle-slider");
    slider.max = c.max_x; slider.value = 0;
    $("puzzle-piece").style.left = "0px";
    $("puzzle-msg").textContent = message || "Puzzle ready.";
    $("puzzle-msg").className = "msg";
  }
  $("puzzle-slider").addEventListener("input", (ev) => { $("puzzle-piece").style.left = ev.target.value + "px"; });
  $("btn-puzzle").addEventListener("click", async () => {
    const btn = $("btn-puzzle");
    btn.disabled = true;
    $("puzzle-msg").textContent = "Checking…";
    try {
      const r = await api("/api/auth/puzzle", { method: "POST", body: { x: parseInt($("puzzle-slider").value, 10) } });
      if (r.step === "code") { show("view-code"); $("code").focus(); $("code-msg").textContent = r.message; }
      else { showPuzzle(r.captcha, r.message); $("puzzle-msg").className = "msg bad"; }
    } catch (e) {
      $("puzzle-msg").textContent = e.message; $("puzzle-msg").className = "msg bad";
      if (["no_login_in_progress", "login_expired", "sms_refused"].includes(e.code)) setTimeout(() => show("view-start"), 2500);
    } finally { btn.disabled = false; }
  });
  $("btn-puzzle-new").addEventListener("click", async () => {
    try { const r = await api("/api/auth/puzzle/new", { method: "POST", body: {} }); showPuzzle(r.captcha, "New puzzle."); }
    catch (e) { toast(e.message); }
  });
  document.querySelectorAll(".js-cancel").forEach((b) => b.addEventListener("click", async () => {
    try { await api("/api/auth/cancel", { method: "POST", body: {} }); } catch (e) { /* ignore */ }
    show("view-start");
  }));
  $("form-code").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = $("btn-code");
    const code = $("code").value.trim();
    if (!/^[0-9]{4,8}$/.test(code)) { $("code-msg").textContent = "Enter the numeric code from the SMS."; $("code-msg").className = "msg bad"; return; }
    btn.disabled = true;
    $("code-msg").textContent = "Signing in…"; $("code-msg").className = "msg";
    try {
      const r = await api("/api/auth/verify", { method: "POST", body: { code } });
      $("code").value = "";
      state.session = Object.assign(state.session || {}, { authenticated: true });
      const sel = r.vehicles.find((v) => v.selected);
      if (sel) enterDashboard(sel); else { renderVehicles(r.vehicles); show("view-vehicles"); }
      conn("Signed in", "ok");
    } catch (e) {
      $("code-msg").textContent = e.message; $("code-msg").className = "msg bad";
      if (["too_many_attempts", "no_login_in_progress", "login_expired"].includes(e.code)) setTimeout(() => show("view-start"), 2500);
    } finally { btn.disabled = false; }
  });

  // ---------- vehicles ----------
  function renderVehicles(list) {
    const el = $("vehicle-list");
    $("vehicles-empty").classList.toggle("hidden", list.length > 0);
    el.innerHTML = "";
    list.forEach((v) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "vehicle-item";
      b.innerHTML = `<span>${esc(v.model || "GAC vehicle")}<small>${esc(v.plate || "")} ${esc(v.vin_masked)}</small></span><span aria-hidden="true">›</span>`;
      b.addEventListener("click", async () => {
        b.disabled = true;
        try { const r = await api("/api/vehicles/select", { method: "POST", body: { vehicle_id: v.id } }); enterDashboard(r.vehicle); }
        catch (e) { toast(e.message); b.disabled = false; }
      });
      el.appendChild(b);
    });
    $("btn-switch").classList.toggle("hidden", list.length < 2);
  }
  $("btn-vehicles-refresh").addEventListener("click", async () => {
    try { const r = await api("/api/vehicles?refresh=true"); renderVehicles(r.vehicles); } catch (e) { toast(e.message); }
  });
  $("btn-switch").addEventListener("click", async () => {
    try { const r = await api("/api/vehicles"); renderVehicles(r.vehicles); show("view-vehicles"); stopTimer(); } catch (e) { toast(e.message); }
  });

  // ---------- dashboard ----------
  async function enterDashboard(vehicle) {
    state.vehicle = vehicle || state.vehicle;
    $("veh-name").textContent = (state.vehicle && state.vehicle.model) || "Your AION";
    $("veh-sub").textContent = state.vehicle ? [state.vehicle.plate, state.vehicle.vin_masked].filter(Boolean).join(" · ") : "";
    show("view-dashboard");
    try {
      const all = await api("/api/vehicles");
      $("btn-switch").classList.toggle("hidden", all.vehicles.length < 2);
    } catch (e) { /* not fatal */ }
    await loadCaps();
    await refresh(true);
    startTimer();
  }
  async function loadCaps() {
    try { state.caps = await api("/api/vehicle/capabilities"); }
    catch (e) { state.caps = null; }
    renderControls();
  }
  async function refresh(force) {
    if (state.busy) return;
    state.busy = true;
    $("btn-refresh").disabled = true;
    try {
      const st = await api("/api/vehicle/status" + (force ? "?refresh=true" : ""));
      state.status = st;
      renderStatus(st);
      conn(st.stale_error ? "Connection issue" : st.source === "live" ? "Live" : "Cached", st.stale_error ? "warn" : "ok");
    } catch (e) {
      conn("Error", "bad");
      toast(e.message);
    } finally {
      state.busy = false;
      $("btn-refresh").disabled = false;
      loadDiag();
    }
  }
  function startTimer() { stopTimer(); state.timer = setInterval(() => { if (document.visibilityState === "visible") refresh(true); }, AUTO_REFRESH_MS); }
  function stopTimer() { if (state.timer) clearInterval(state.timer); state.timer = null; }
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && !$("view-dashboard").classList.contains("hidden")) refresh(true);
  });
  $("btn-refresh").addEventListener("click", () => refresh(true));
  $("btn-reconnect").addEventListener("click", async () => {
    $("btn-reconnect").disabled = true;
    try { const r = await api("/api/reconnect", { method: "POST", body: {} }); state.status = r.status; renderStatus(r.status); renderDiag(r.diagnostics); conn("Live", "ok"); await loadCaps(); }
    catch (e) { toast(e.message); conn("Error", "bad"); }
    finally { $("btn-reconnect").disabled = false; }
  });

  // GAC numbers tyres 1–4; which corner each number is has not been verified, so no corner names.
  function tyreText(t) {
    if (t.pressure_kpa === null && t.temperature_c === null) return na();
    const parts = [];
    if (t.pressure_kpa !== null) parts.push(esc((t.pressure_kpa * 0.145038).toFixed(1) + " psi (" + Math.round(t.pressure_kpa) + " kPa)"));
    if (t.temperature_c !== null) parts.push(esc(Math.round(t.temperature_c) + " °C"));
    return parts.join(" · ");
  }
  const CHARGE_TEXT = { charging: "Charging", plugged_in_not_charging: "Plugged in, not charging", not_plugged_in: "Not plugged in", not_charging: "Not charging" };
  function renderStatus(st) {
    const b = st.battery, c = st.charging, body = st.body, cl = st.climate;
    const g = $("gauge");
    if (b.soc_percent === null) { g.classList.add("unknown"); $("soc").innerHTML = "—"; g.setAttribute("aria-label", "Battery unavailable"); }
    else { g.classList.remove("unknown"); g.style.setProperty("--pct", b.soc_percent); $("soc").textContent = Math.round(b.soc_percent) + "%"; g.setAttribute("aria-label", "Battery " + Math.round(b.soc_percent) + " percent"); }
    $("range").innerHTML = fmt(b.range_km, "km");
    $("charge-state").innerHTML = c.state ? esc(CHARGE_TEXT[c.state] || c.state) : na();
    $("lock-state").innerHTML = yesno(body.locked, "Locked", "Unlocked");
    $("online").innerHTML = yesno(st.online, "Yes", "No");
    const when = st.vehicle_updated_at ? "car reported " + ago(st.vehicle_updated_at) : "car report time unavailable";
    $("updated").innerHTML = `<span class="${st.source === "cached" ? "badge-cached" : ""}">${st.source === "live" ? "Live" : "Cached"}</span> · read ${esc(ago(st.fetched_at))} · ${esc(when)}`;
    $("header-sync").textContent = ago(st.fetched_at);
    $("stale").classList.toggle("hidden", !st.stale_error);
    $("stale").textContent = st.stale_error ? "Showing last known data. " + st.stale_error : "";

    kv($("kv-battery"), [
      ["State of charge", fmt(b.soc_percent, "%")], ["Estimated range", fmt(b.range_km, "km")],
      ["Charging", c.state ? esc(CHARGE_TEXT[c.state] || c.state) : na()], ["Plugged in", yesno(c.plugged_in, "Yes", "No")],
      ["Charge power", fmt(c.power_kw, "kW", 1)], ["Current", fmt(c.current_a, "A", 1)],
      ["Voltage", fmt(c.voltage_v, "V")], ["Time to full", c.estimated_minutes_remaining ? fmt(c.estimated_minutes_remaining, "min") : na()],
      ["Charge window", c.window_start ? esc(c.window_start + (c.window_stop ? "–" + c.window_stop : "")) : na("Not set / unavailable")],
      ["12 V battery", fmt(b.aux_voltage_v, "V", 1)], ["High-voltage battery temp", fmt(b.battery_temp_c, "°C", 1)],
      ["Battery health (SOH)", na("Not reported by GAC")], ["Odometer", fmt(b.odometer_km, "km")],
      ["Consumption", fmt(b.trip_consumption_kwh_100km, "kWh/100 km", 1)],
    ]);
    if (cl.target_temp_c !== null && !state.tempTouched) state.temp = cl.target_temp_c;
    $("temp-value").textContent = state.temp.toFixed(1) + " °C";
    $("metric-aux").textContent = fmt(b.aux_voltage_v, "V", 1);
    $("metric-ambient").textContent = fmt(cl.outside_temp_c, "°C", 1);
    $("metric-btemp").textContent = fmt(b.battery_temp_c, "°C", 1);
    $("metric-odo").textContent = fmt(b.odometer_km, "km");
    $("range-large").textContent = b.range_km === null ? "—" : fmt(b.range_km, "km");
    $("charge-pill").textContent = c.state ? (CHARGE_TEXT[c.state] || c.state) : "Status unavailable";
    $("charge-power").textContent = fmt(c.power_kw, "kW", 1);
    $("charge-voltage").textContent = fmt(c.voltage_v, "V", 0);
    $("charge-current").textContent = fmt(c.current_a, "A", 1);
    $("climate-pill").textContent = cl.supported === "unsupported" ? "Unsupported" : (cl.ac_on ? "A/C ON" : "A/C OFF");
    $("pm25-value").textContent = cl.pm25 === null || cl.pm25 === undefined ? "—" : fmt(cl.pm25, "", 0);
    $("air-quality-status").textContent = cl.pm25 === null || cl.pm25 === undefined ? "UNAVAILABLE" : (cl.pm25 === 0 ? "REPORTED ZERO" : "REPORTED");
    $("tpms-status").textContent = st.tyres.supported === "unsupported" ? "UNSUPPORTED" : (st.tyres.items.length ? "DATA AVAILABLE" : "NO READINGS");
    kv($("kv-tyres"), st.tyres.items.length ? st.tyres.items.map((t) => ["Tyre " + t.position, tyreText(t)]) : [["TPMS", na(st.tyres.supported === "unsupported" ? "Not supported by vehicle equipment" : "No readings reported")]]);
    kv($("kv-charge-extra"), [["Plugged in", yesno(c.plugged_in, "Yes", "No")], ["Requested current", na("Not exposed")], ["Charge window", c.window_start ? esc(c.window_start + (c.window_stop ? "–" + c.window_stop : "")) : na("Not reported")], ["Time remaining", c.estimated_minutes_remaining ? fmt(c.estimated_minutes_remaining, "min") : na()]]);
    kv($("kv-trips"), [["Trip consumption", fmt(b.trip_consumption_kwh_100km, "kWh/100 km", 1)], ["Trip distance", na("Not exposed by current API")]]);
    kv($("kv-climate"), cl.supported === "unsupported" ? [["Climate", na("Not supported")]] : [
      ["A/C", yesno(cl.ac_on, "On", "Off")], ["Target", fmt(cl.target_temp_c, "°C", 1)],
      ["Cabin", fmt(cl.cabin_temp_c, "°C", 1)], ["Outside", fmt(cl.outside_temp_c, "°C", 1)],
      ["Fan", fmt(cl.fan_strength)], ["Auto", yesno(cl.auto, "On", "Off")],
    ]);
    const doorsOpen = Object.entries(body.doors).filter(([, v]) => v === true).map(([k]) => k.replace("_", " "));
    const winOpen = Object.entries(body.windows).filter(([, v]) => v === true).map(([k]) => k.replace("_", " "));
    kv($("kv-body"), [
      ["Lock", yesno(body.locked, "Locked", "Unlocked")],
      ["Doors", body.doors_open === null ? na() : body.doors_open ? "Open: " + esc(doorsOpen.join(", ") || "yes") : "All closed"],
      ["Windows", body.windows_open === null ? na() : body.windows_open ? "Open: " + esc(winOpen.join(", ") || "yes") : "All closed"],
      ["Tailgate", yesno(body.tailgate_open, "Open", "Closed")], ["Bonnet", yesno(body.hood_open, "Open", "Closed")],
      ["Sunroof", body.sunroof_supported === "unsupported" ? na("Not supported") : yesno(body.sunroof_open, "Open", "Closed")],
    ]);
    const loc = st.location;
    const rows = [];
    if (loc.available) {
      const q = loc.latitude.toFixed(5) + "," + loc.longitude.toFixed(5);
      rows.push(["Coordinates", esc(loc.latitude.toFixed(5) + ", " + loc.longitude.toFixed(5))]);
      rows.push(["Open in", `<a href="https://maps.google.com/?q=${encodeURIComponent(q)}" target="_blank" rel="noopener noreferrer">Google Maps</a> · <a href="https://maps.apple.com/?q=${encodeURIComponent(q)}" target="_blank" rel="noopener noreferrer">Apple Maps</a>`]);
    } else rows.push(["Location", na()]);
    if (st.tyres.items.length) st.tyres.items.forEach((t) => rows.push(["Tyre " + esc(t.position), tyreText(t)]));
    else rows.push(["Tyre pressure", na(st.tyres.supported === "unsupported" ? "Not supported" : "Unavailable")]);
    kv($("kv-location"), rows);
  }

  // ---------- read-only API terminal ----------
  const terminalHistory = [];
  const terminalCache = {};
  const SECRET_KEY = /(vin|phone|mobile|token|cookie|secret|password|authorization|latitude|longitude|gps|coordinate|address)/i;
  function terminalRedact(value, key = "") {
    if (SECRET_KEY.test(key)) return "[REDACTED]";
    if (Array.isArray(value)) return value.map((v) => terminalRedact(v));
    if (value && typeof value === "object") {
      return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, terminalRedact(v, k)]));
    }
    return value;
  }
  function terminalPrint(text, kind = "") {
    const out = $("terminal-output");
    const line = document.createElement("div");
    line.className = "terminal-line" + (kind ? " " + kind : "");
    line.textContent = text;
    out.appendChild(line);
    out.scrollTop = out.scrollHeight;
  }
  const TERMINAL_HELP = [
    "Available commands (all read-only):",
    "  help                 Show this command list",
    "  status               Read vehicle status (cached when available)",
    "  status --raw         Read status and print sanitized JSON",
    "  capabilities         Read vehicle capability list",
    "  charging             Show charging-related status fields",
    "  battery              Show battery-related status fields",
    "  climate              Show climate / cabin-air status fields",
    "  tyres                Show tyre pressure and temperature fields",
    "  diagnostics          Read cockpit connection diagnostics",
    "  export               Download the sanitized probe report",
    "  clear                Clear terminal output",
    "",
    "Safety: commands are allowlisted GET requests. No shell, Python, login,",
    "remote controls, or vehicle commands are available in this console."
  ].join("\n");
  async function terminalRun(raw) {
    const command = raw.trim();
    if (!command) return;
    terminalPrint("gac-probe@aion-ph:~$ " + command, "terminal-command");
    const [name, ...args] = command.toLowerCase().split(/\s+/);
    if (name === "help" && !args.length) { TERMINAL_HELP.split("\n").forEach((x) => terminalPrint(x, "terminal-help")); return; }
    if (name === "clear" && !args.length) { $("terminal-output").textContent = ""; return; }
    if (name === "export" && !args.length) { terminalExport(); return; }
    const endpoints = {
      status: ["/api/vehicle/status", "status"],
      capabilities: ["/api/vehicle/capabilities", "capabilities"],
      diagnostics: ["/api/diagnostics", "diagnostics"]
    };
    let key = name;
    if (["charging", "battery", "climate", "tyres"].includes(name)) key = "status";
    if (!endpoints[key] || (name !== "status" && args.length)) {
      terminalPrint("Unknown command or arguments. Type help.", "terminal-error"); return;
    }
    try {
      terminalPrint("Reading " + key + "…", "terminal-muted");
      const result = await api(endpoints[key][0]);
      terminalCache[key] = terminalRedact(result);
      if (name === "status" && args.includes("--raw")) {
        terminalPrint(JSON.stringify(terminalCache.status, null, 2), "terminal-json"); return;
      }
      if (["charging", "battery", "climate", "tyres"].includes(name)) {
        const patterns = {
          charging: /(charg|power|current|voltage|energy|soc|range|reservation)/i,
          battery: /(battery|soc|range|voltage|temperature|health|soh|odometer|consumption)/i,
          climate: /(climate|cabin|outside|temperature|fan|air|pm.?25|steril|antivirus|purif)/i,
          tyres: /(tyre|tire|pressure|temperature)/i
        };
        const matches = {};
        function collect(obj, path = "") {
          if (!obj || typeof obj !== "object") return;
          for (const [k, v] of Object.entries(obj)) {
            const p = path ? path + "." + k : k;
            if (patterns[name].test(k)) matches[p] = v;
            if (v && typeof v === "object") collect(v, p);
          }
        }
        collect(terminalCache.status);
        terminalPrint(Object.keys(matches).length ? JSON.stringify(matches, null, 2) : "No matching fields were returned in the current status response.", "terminal-json");
      } else terminalPrint(JSON.stringify(terminalCache[key], null, 2), "terminal-json");
    } catch (e) { terminalPrint(e.message, "terminal-error"); }
  }
  $("terminal-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const input = $("terminal-input");
    const value = input.value;
    input.value = "";
    terminalHistory.push(value);
    await terminalRun(value);
  });
  $("terminal-clear").addEventListener("click", () => { $("terminal-output").textContent = ""; });
  $("terminal-expand").addEventListener("click", () => {
    const panel = $("api-terminal");
    const expanded = panel.classList.toggle("expanded");
    $("terminal-expand").textContent = expanded ? "Collapse" : "Expand";
    $("terminal-expand").setAttribute("aria-expanded", String(expanded));
  });
  function terminalExport() {
    const report = { generated_at: new Date().toISOString(), mode: "READ_ONLY",
      note: "Sanitized cockpit API output. Sensitive identifiers and location fields are redacted.",
      results: terminalCache };
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url; link.download = "aion-ph-probe-report.json"; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    terminalPrint("Exported sanitized report.", "terminal-success");
  }
  $("terminal-export").addEventListener("click", terminalExport);
  document.querySelectorAll("[data-terminal-command]").forEach((button) => {
    button.addEventListener("click", () => {
      const input = $("terminal-input");
      input.value = button.dataset.terminalCommand;
      $("terminal-form").requestSubmit();
    });
  });
  document.querySelectorAll(".dashboard-nav a").forEach((link) => {
    link.addEventListener("click", () => {
      document.querySelectorAll(".dashboard-nav a").forEach((item) => item.classList.remove("active"));
      link.classList.add("active");
    });
  });

  async function loadDiag() { try { renderDiag(await api("/api/diagnostics")); } catch (e) { /* ignore */ } }
  function renderDiag(d) {
    kv($("kv-conn"), [
      ["GAC account", d.signed_in ? "Signed in" : "Signed out"],
      ["API session", d.gac_session.access_token_valid ? "Active" : d.gac_session.refresh_token_valid ? "Will renew" : na("Expired")],
      ["Last success", esc(ago(d.last_ok_at))], ["Last error", d.last_error ? esc(d.last_error) : "None"],
      ["Capability list", d.capability_source === "vehicle_list" ? "Read from vehicle" : na("Unavailable")],
      ["Restored after restart", d.restored_from_vault ? "Yes" : "No"],
    ]);
  }

  // ---------- controls ----------
  function cmdButton(container, action, text, extraParams) {
    const info = state.caps && state.caps.actions && state.caps.actions[action];
    if (!info || info.state !== "available") return info ? info.reason : "Capability list unavailable.";
    const b = document.createElement("button");
    b.type = "button"; b.textContent = text;
    if (info.confirm) b.classList.add("consequential");
    b.addEventListener("click", () => sendCommand(action, info, extraParams ? extraParams() : undefined));
    container.appendChild(b);
    return null;
  }
  function renderControls() {
    const climate = $("climate-buttons"), body = $("body-buttons");
    climate.innerHTML = ""; body.innerHTML = "";
    const reasons = [];
    const climateParams = () => ({ temperature: state.temp, minutes: parseInt($("climate-minutes").value, 10) });
    [["climate_on", "Start A/C (Auto)", climateParams], ["climate_off", "Stop A/C"],
     ["climate_temperature", "Apply temperature", () => ({ temperature: state.temp })],
     ["climate_fan", "Start with fan speed", () => Object.assign(climateParams(), { fan_speed: parseInt($("fan-speed").value, 10) })]]
      .forEach(([a, t, p]) => { const r = cmdButton(climate, a, t, p); if (r) reasons.push(r); });
    const ranges = (state.caps && state.caps.ranges) || {};
    const speeds = ranges.fan_speeds || [];
    $("fan-speed").innerHTML = speeds.map((s) => `<option value="${s}">${s}</option>`).join("");
    $("fan-speed").classList.toggle("hidden", !speeds.length);
    $("fan-label").classList.toggle("hidden", !speeds.length);
    const anyClimate = climate.children.length > 0;
    $("climate-controls").querySelectorAll(".temp-row, label, select").forEach((el) => {
      if (el.id !== "fan-speed" && el.id !== "fan-label") el.classList.toggle("hidden", !anyClimate);
    });
    if (!anyClimate) addNote(climate, reasons[0] || "Remote climate is not available for this vehicle.");
    const bodyReasons = [];
    [["lock", "Lock"], ["unlock", "Unlock"], ["windows_close", "Close windows"], ["windows_open", "Open windows"]]
      .forEach(([a, t]) => { const r = cmdButton(body, a, t); if (r) bodyReasons.push(r); });
    if (!body.children.length) addNote(body, bodyReasons[0] || "Remote door and window control is not available.");
    state.tempRange = ranges.ac_temperature_range || [18, 32];
  }
  function addNote(el, text) { const p = document.createElement("p"); p.className = "unavail"; p.textContent = text; el.appendChild(p); }
  $("temp-down").addEventListener("click", () => { state.tempTouched = true; state.temp = Math.max(state.tempRange ? state.tempRange[0] : 18, state.temp - 0.5); $("temp-value").textContent = state.temp.toFixed(1) + " °C"; });
  $("temp-up").addEventListener("click", () => { state.tempTouched = true; state.temp = Math.min(state.tempRange ? state.tempRange[1] : 32, state.temp + 0.5); $("temp-value").textContent = state.temp.toFixed(1) + " °C"; });

  function confirmDialog(info, params) {
    return new Promise((resolve) => {
      const d = $("confirm-dialog");
      $("confirm-title").textContent = info.label + "?";
      let text = "This sends a remote command to your car now.";
      if (params && params.temperature !== undefined) text += ` Temperature ${params.temperature.toFixed(1)} °C` + (params.minutes ? `, ${params.minutes} minutes` : "") + (params.fan_speed ? `, fan ${params.fan_speed}` : "") + ".";
      $("confirm-text").textContent = text;
      $("confirm-warning").textContent = info.warning || "";
      $("confirm-warning").classList.toggle("hidden", !info.warning);
      d.returnValue = "";
      d.onclose = () => resolve(d.returnValue === "ok");
      if (typeof d.showModal === "function") d.showModal(); else resolve(window.confirm(info.label + "? " + text));
    });
  }
  async function sendCommand(action, info, params) {
    if (state.cmdTimer) { toast("Another command is still in progress."); return; }
    if (info.confirm) { const ok = await confirmDialog(info, params); if (!ok) return; }
    const box = $("cmd-status");
    box.classList.remove("hidden");
    box.textContent = info.label + ": sending…";
    try {
      const r = await api("/api/vehicle/commands", { method: "POST", body: { action, params, confirmed: info.confirm ? true : false } });
      box.textContent = info.label + ": " + r.message;
      if (r.can_poll) pollCommand(r.command_id, info.label, 0);
      else { setTimeout(() => refresh(true), 8000); }
    } catch (e) {
      box.textContent = info.label + ": " + e.message;
      setTimeout(() => box.classList.add("hidden"), 10000);
    }
  }
  function pollCommand(id, label, n) {
    state.cmdTimer = setTimeout(async () => {
      try {
        const r = await api("/api/vehicle/commands/" + encodeURIComponent(id));
        const box = $("cmd-status");
        if (r.state === "executing" || r.state === "accepted") {
          box.textContent = label + ": the vehicle is executing…";
          if (n < 15) { pollCommand(id, label, n + 1); return; }
        }
        box.textContent = label + ": " + (r.detail || r.state);
        state.cmdTimer = null;
        if (r.state === "succeeded") toast(label + " confirmed by the vehicle.", true);
        setTimeout(() => refresh(true), 3000);
        setTimeout(() => box.classList.add("hidden"), 15000);
      } catch (e) {
        state.cmdTimer = null;
        $("cmd-status").textContent = label + ": " + e.message;
      }
    }, 6000);   // ~10 polls a minute at most, well inside GAC's 20-per-minute budget
  }

  // ---------- logout, offline, SW ----------
  $("btn-logout").addEventListener("click", async () => {
    try { await api("/api/auth/logout", { method: "POST", body: {} }); } catch (e) { /* ignore */ }
    stopTimer(); state.session = null; state.status = null; state.caps = null;
    boot();
  });
  function onlineState() { $("offline-banner").classList.toggle("hidden", navigator.onLine); }
  window.addEventListener("online", () => { onlineState(); if (!$("view-dashboard").classList.contains("hidden")) refresh(true); });
  window.addEventListener("offline", onlineState);
  onlineState();
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {}));
  }
  boot();
})();
