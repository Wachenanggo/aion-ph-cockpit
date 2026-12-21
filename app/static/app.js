/* AION PH Cockpit — browser client.
 * Holds no credentials: the server keeps the GAC session; this page has only an
 * HttpOnly cookie it cannot read and a CSRF token kept in memory.
 *
 * Layout of this file:
 *   1. API layer      — every request to the server, nothing else.
 *   2. Formatting     — turns values into text; null becomes "Unavailable".
 *   3. Rendering      — writes the dashboard from the server's normalised payload.
 *   4. Terminal       — allowlisted read-only commands, shared by typed and quick commands.
 *   5. Commands       — vehicle actions, each behind a confirmation when the server requires it.
 * Nothing here sends a vehicle command except a user's explicit click (and a confirmation
 * dialog for consequential actions). Status reads refresh only while the page is visible.
 */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const AUTO_REFRESH_MS = 120000;   // server also refuses reads closer than its own minimum interval
  const CLOCK_MS = 30000;           // relabels "read X ago" without contacting the server
  const REQUEST_TIMEOUT_MS = 15000;
  const NA = "Unavailable";
  const RANGE_MIN_POINTS = 2;

  const state = {
    csrf: null, session: null, status: null, caps: null, diag: null, vehicle: null,
    temp: 24.0, tempTouched: false, tempRange: [18, 32],
    timer: null, clock: null, busy: false, cmdTimer: null, cmdBoxTimer: null,
    rangeMode: "WLTP", revealCoords: false, wired: false, booted: false,
  };

  /* ==================================================================
   * 1. API layer
   * ================================================================== */
  class ApiError extends Error {
    constructor(status, body, code) {
      const e = (body && body.error) || {};
      super(e.message || "Request failed (" + status + ")");
      this.status = status;
      this.code = code || e.code;
      this.retryAfter = e.retry_after;
    }
  }

  async function api(path, { method = "GET", body, timeout = REQUEST_TIMEOUT_MS } = {}) {
    const headers = { accept: "application/json" };
    if (method !== "GET") {
      headers["content-type"] = "application/json";
      if (state.csrf) headers["x-csrf-token"] = state.csrf;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    let r;
    try {
      r = await fetch(path, {
        method, headers, credentials: "same-origin", cache: "no-store", signal: controller.signal,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (e) {
      if (e && e.name === "AbortError") {
        throw new ApiError(0, { error: { message: "The request timed out. The vehicle or GAC may be slow." } }, "timeout");
      }
      throw new ApiError(0, { error: { message: navigator.onLine ? "Could not reach the server." : "You are offline." } }, "network");
    } finally {
      clearTimeout(timer);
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

  /* ==================================================================
   * 2. Formatting helpers (no HTML strings: all text goes through textContent)
   * ================================================================== */
  function put(el, text) {
    if (text === null || text === undefined || text === "") {
      el.textContent = NA;
      el.classList.add("na");
    } else {
      el.textContent = text;
      el.classList.remove("na");
    }
  }
  function num(v, unit = "", digits = 0) {
    if (typeof v !== "number" || !Number.isFinite(v)) return null;
    return v.toFixed(digits) + (unit ? " " + unit : "");
  }
  function yn(v, yes, no) {
    return v === true ? yes : v === false ? no : null;
  }
  function ago(ms) {
    if (!ms) return null;
    const s = Math.max(0, Math.round((Date.now() - ms) / 1000));
    if (s < 60) return s + " s ago";
    if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return new Date(ms).toLocaleString();
  }
  function clock(ms) {
    if (!ms) return "—";
    return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
  function minutesText(m) {
    if (typeof m !== "number" || m <= 0) return null;
    const h = Math.floor(m / 60), mm = m % 60;
    return h ? `${h} h ${mm} min` : `${mm} min`;
  }
  function kvRows(el, rows) {
    el.replaceChildren(...rows.map(([label, text]) => {
      const row = document.createElement("div");
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      put(dd, text);
      row.append(dt, dd);
      return row;
    }));
  }
  function setPill(el, text, kind) {
    el.textContent = text;
    el.className = "pill " + (kind ? "pill-" + kind : "pill-muted");
  }

  const CHARGE_TEXT = {
    charging: "Charging", plugged_in_not_charging: "Plugged in, not charging",
    not_plugged_in: "Not plugged in", not_charging: "Not charging",
  };
  const MODE_TEXT = {
    free: "Free (charges when plugged in)", scheduled: "Scheduled", loop: "Repeating schedule",
  };

  /* ==================================================================
   * Connection model: derived only from what the server returned
   * ================================================================== */
  function setConn(kind, text, level) {
    const c = $("conn");
    c.className = "conn conn-" + kind;
    $("conn-text").textContent = text;
    const sig = $("signal");
    sig.className = "signal lvl-" + level;
    sig.setAttribute("aria-label", "Connection: " + text);
    $("set-conn").textContent = text;
  }
  function connectionFromStatus(st) {
    if (st.stale_error) return { kind: "warn", text: "Last known data", level: 2 };
    if (st.source === "live") return { kind: "ok", text: "Live · GAC connected", level: 4 };
    return { kind: "ok", text: "Cached reading", level: 2 };
  }

  /* ==================================================================
   * Views
   * ================================================================== */
  function show(view) {
    document.querySelectorAll(".view").forEach((v) => v.classList.add("hidden"));
    $(view).classList.remove("hidden");
    $("toast").classList.add("hidden");
    $("btn-logout").classList.toggle("hidden", !(state.session && state.session.authenticated));
    if (view !== "view-dashboard") window.scrollTo(0, 0);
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
  function cmdBox(text) {
    const box = $("cmd-status");
    clearTimeout(state.cmdBoxTimer);
    if (!text) { box.classList.add("hidden"); box.textContent = ""; return; }
    box.textContent = text;
    box.classList.remove("hidden");
  }

  /* ==================================================================
   * Boot and sign-in (flow unchanged from the earlier release)
   * ================================================================== */
  async function boot() {
    show("view-loading");
    setConn("muted", "Connecting…", 0);
    try {
      const s = await api("/api/session");
      state.session = s;
      state.csrf = s.csrf;
      fillRegions(s);
      api("/api/version").then((v) => {
        const text = "v" + v.app + " · library " + v.gac_connect_library;
        $("version").textContent = text;
        $("version-foot").textContent = text;
      }).catch(() => {});
      if (!s.authenticated) {
        setConn("muted", "Signed out", 0);
        if (s.step === "code") show("view-code");
        else if (s.step === "captcha") show("view-start");
        else show("view-start");
        return;
      }
      if (!s.vehicle_selected) {
        renderVehicles(s.vehicles);
        show("view-vehicles");
        setConn("ok", "Signed in", 0);
        return;
      }
      enterDashboard(s.vehicles.find((v) => v.selected));
    } catch (e) {
      setConn("bad", "Offline", 0);
      $("view-loading").querySelector("p").textContent = e.message + " Retrying…";
      setTimeout(boot, 5000);
    }
  }

  function fillRegions(s) {
    const sel = $("region");
    sel.replaceChildren(...s.regions.map((r) => {
      const o = document.createElement("option");
      o.value = r.code;
      o.dataset.cc = r.calling_code;
      o.textContent = r.name + " (" + r.calling_code + ")";
      return o;
    }));
    sel.value = s.default_region;
    $("calling-code").textContent = sel.selectedOptions[0] ? sel.selectedOptions[0].dataset.cc : "";
  }

  function wireSignIn() {
    $("region").addEventListener("change", (ev) => {
      const o = ev.target.selectedOptions[0];
      $("calling-code").textContent = o ? o.dataset.cc : "";
    });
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
        setConn("ok", "Signed in", 0);
      } catch (e) {
        $("code-msg").textContent = e.message; $("code-msg").className = "msg bad";
        if (["too_many_attempts", "no_login_in_progress", "login_expired"].includes(e.code)) setTimeout(() => show("view-start"), 2500);
      } finally { btn.disabled = false; }
    });
    $("btn-vehicles-refresh").addEventListener("click", async () => {
      try { const r = await api("/api/vehicles?refresh=true"); renderVehicles(r.vehicles); } catch (e) { toast(e.message); }
    });
  }

  function showPuzzle(c, message) {
    $("puzzle-bg").src = "data:image/png;base64," + c.background;
    $("puzzle-piece").src = "data:image/png;base64," + c.piece;
    const slider = $("puzzle-slider");
    slider.max = c.max_x; slider.value = 0;
    $("puzzle-piece").style.left = "0px";
    $("puzzle-msg").textContent = message || "Puzzle ready.";
    $("puzzle-msg").className = "msg";
  }

  function renderVehicles(list) {
    const el = $("vehicle-list");
    $("vehicles-empty").classList.toggle("hidden", list.length > 0);
    el.replaceChildren();
    list.forEach((v) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "vehicle-item";
      const label = document.createElement("span");
      label.textContent = v.model || "GAC vehicle";
      const small = document.createElement("small");
      small.textContent = [v.plate, v.vin_masked].filter(Boolean).join(" ");
      label.appendChild(small);
      const arrow = document.createElement("span");
      arrow.setAttribute("aria-hidden", "true");
      arrow.textContent = "›";
      b.append(label, arrow);
      b.addEventListener("click", async () => {
        b.disabled = true;
        try { const r = await api("/api/vehicles/select", { method: "POST", body: { vehicle_id: v.id } }); enterDashboard(r.vehicle); }
        catch (e) { toast(e.message); b.disabled = false; }
      });
      el.appendChild(b);
    });
    $("btn-switch").classList.toggle("hidden", list.length < 2);
  }

  /* ==================================================================
   * Dashboard lifecycle
   * ================================================================== */
  async function enterDashboard(vehicle) {
    state.vehicle = vehicle || state.vehicle;
    const model = (state.vehicle && state.vehicle.model) || "Your AION";
    $("veh-name").textContent = model;
    $("rail-model").textContent = model;
    const plate = state.vehicle ? [state.vehicle.plate, state.vehicle.vin_masked].filter(Boolean).join(" · ") : "";
    $("veh-sub").textContent = plate || "Waiting for vehicle data";
    $("rail-plate").textContent = plate || "No vehicle selected";
    show("view-dashboard");
    wireDashboard();
    try {
      const all = await api("/api/vehicles");
      $("btn-switch").classList.toggle("hidden", all.vehicles.length < 2);
    } catch (e) { /* not fatal */ }
    await loadCaps();
    await refresh(true);
    startTimers();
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
      const c = connectionFromStatus(st);
      setConn(c.kind, c.text, c.level);
      $("stale-banner").classList.toggle("hidden", !st.stale_error);
      $("stale-banner").textContent = st.stale_error ? "Showing last known data. " + st.stale_error : "";
    } catch (e) {
      setConn("bad", e.code === "timeout" ? "Timed out" : "GAC unreachable", 0);
      toast(e.message);
    } finally {
      state.busy = false;
      $("btn-refresh").disabled = false;
      loadDiag();
    }
  }

  function startTimers() {
    stopTimers();
    state.timer = setInterval(() => { if (document.visibilityState === "visible") refresh(true); }, AUTO_REFRESH_MS);
    state.clock = setInterval(relabelSync, CLOCK_MS);
  }
  function stopTimers() {
    if (state.timer) clearInterval(state.timer);
    if (state.clock) clearInterval(state.clock);
    state.timer = null; state.clock = null;
  }
  function relabelSync() {
    if (state.status) $("header-sync").textContent = ago(state.status.fetched_at) || "—";
    if (state.diag) renderDiagRows(state.diag);
  }

  /* ==================================================================
   * 3. Rendering: the dashboard, from the server's normalised payload
   * ================================================================== */
  function renderStatus(st) {
    const b = st.battery, c = st.charging, body = st.body, cl = st.climate;

    // Hero: state of charge ring. The arc is driven by an SVG attribute, not inline CSS.
    const C = 2 * Math.PI * 52;
    const hasSoc = typeof b.soc_percent === "number";
    $("soc-arc").setAttribute("stroke-dashoffset", String(hasSoc ? C * (1 - Math.max(0, Math.min(100, b.soc_percent)) / 100) : C));
    $("soc-label").parentElement.classList.toggle("unknown", !hasSoc);
    $("soc").textContent = hasSoc ? Math.round(b.soc_percent) + "%" : "—";
    $("metric-aux").textContent = num(b.aux_voltage_v, "V", 1) || NA;
    $("metric-ambient").textContent = num(cl.outside_temp_c, "°C", 1) || NA;
    $("metric-btemp").textContent = num(b.battery_temp_c, "°C", 1) || NA;
    $("metric-odo").textContent = num(b.odometer_km, "km") || NA;
    const online = st.online;
    const vehicleText = online === true ? "Vehicle reports online" : online === false ? "Vehicle reports offline" : "Vehicle status unknown";
    setPill($("vehicle-online"), st.source === "cached" ? vehicleText + " · last read" : vehicleText,
      online === true ? "ok" : online === false ? "warn" : null);
    $("header-sync").textContent = ago(st.fetched_at) || "—";

    renderRange(st);

    // Charging (monitor only)
    const chargeText = c.state ? (CHARGE_TEXT[c.state] || c.state) : null;
    setPill($("charge-pill"), chargeText || "Status unavailable", c.state === "charging" ? "ok" : null);
    put($("charge-power"), num(c.power_kw, "kW", 1));
    put($("charge-voltage"), num(c.voltage_v, "V", 0));
    put($("charge-current"), num(c.current_a, "A", 1));
    put($("charge-type"), "Not reported");
    put($("charge-eta"), minutesText(c.estimated_minutes_remaining));
    put($("charge-connector"), yn(c.connector_locked, "Locked", "Unlocked"));
    put($("charge-mode"), MODE_TEXT[c.mode] || null);

    // Battery. SOH is never estimated: GAC does not report it.
    kvRows($("kv-battery"), [
      ["State of charge", num(b.soc_percent, "%")],
      ["Traction battery temperature", num(b.battery_temp_c, "°C", 1)],
      ["Battery health (SOH)", "Not reported by GAC"],
      ["12 V battery", num(b.aux_voltage_v, "V", 1)],
      ["Charging status", chargeText],
      ["Battery conditioning", yn(b.conditioning_on, "On", "Off")],
    ]);

    // Tyres: GAC numbers the sensors 1–4 but does not confirm which corner is which, so no corner names.
    const tyres = st.tyres;
    setPill($("tpms-status"),
      tyres.supported === "unsupported" ? "Not supported" : tyres.items.length ? "Readings" : "No readings",
      tyres.items.length ? "ok" : null);
    if (tyres.items.length) {
      kvRows($("kv-tyres"), tyres.items.map((t) => [
        "Sensor " + t.position,
        [num(t.pressure_kpa !== null && t.pressure_kpa !== undefined ? t.pressure_kpa * 0.145038 : null, "psi", 1),
          num(t.temperature_c, "°C", 0)].filter(Boolean).join(" · ") || null,
      ]));
    } else {
      kvRows($("kv-tyres"), [[
        "Tyre pressure",
        tyres.supported === "unsupported" ? "Not reported for this model" : null,
      ]]);
    }

    // Trips
    put($("trip-consumption"), num(st.trips.trip_consumption_kwh_100km, "kWh/100 km", 1));
    put($("eff-avg"), num(st.trips.trip_consumption_kwh_100km, "kWh/100 km", 1));

    // Climate
    renderClimate(st);

    // Access
    renderAccess(st);

    // Location
    renderLocation(st);

  }

  function renderRange(st) {
    const km = st.range.reported_km;
    $("range-big").textContent = typeof km === "number" ? String(Math.round(km)) : "—";
    const pts = (st.history.points || []).filter((p) => typeof p.range_km === "number");
    const readTime = ago(st.fetched_at);
    $("range-source").textContent = typeof km === "number"
      ? "Reported by the car" + (readTime ? " · read " + readTime : "") + "."
      : "The car did not report a range in this reading.";
    drawChart(pts.map((p) => p.range_km));
    const min = pts.length ? Math.min(...pts.map((p) => p.range_km)) : null;
    const max = pts.length ? Math.max(...pts.map((p) => p.range_km)) : null;
    $("range-chart-note").textContent = pts.length >= RANGE_MIN_POINTS
      ? `${pts.length} readings this session: ${Math.round(min)}–${Math.round(max)} km. Kept only for this signed-in session.`
      : "The chart needs at least two live readings. Readings are kept only for this signed-in session.";
  }

  function drawChart(values) {
    const svg = $("range-chart");
    const empty = $("range-chart-empty");
    if (values.length < RANGE_MIN_POINTS) {
      svg.classList.add("hidden");
      svg.replaceChildren();
      empty.classList.remove("hidden");
      empty.textContent = "Insufficient history · " + values.length + " of " + RANGE_MIN_POINTS + " readings";
      return;
    }
    empty.classList.add("hidden");
    svg.classList.remove("hidden");
    const lo = Math.min(...values), hi = Math.max(...values);
    const span = hi - lo || 1;
    const pts = values.map((v, i) => {
      const x = values.length === 1 ? 0 : (i / (values.length - 1)) * 400;
      const y = hi === lo ? 70 : 130 - ((v - lo) / span) * 110;
      return x.toFixed(1) + "," + y.toFixed(1);
    }).join(" ");
    const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    line.setAttribute("points", pts);
    svg.replaceChildren(line);
  }

  function renderClimate(st) {
    const cl = st.climate;
    const supported = cl.supported !== "unsupported";
    setPill($("climate-pill"), !supported ? "Unsupported" : yn(cl.ac_on, "A/C on", "A/C off") || "A/C unknown",
      cl.ac_on === true ? "ok" : null);
    put($("cl-cabin"), num(cl.cabin_temp_c, "°C", 1));
    put($("cl-target"), num(cl.target_temp_c, "°C", 1));
    put($("cl-outside"), num(cl.outside_temp_c, "°C", 1));
    if (cl.target_temp_c !== null && cl.target_temp_c !== undefined && !state.tempTouched) state.temp = cl.target_temp_c;
    $("temp-value").textContent = state.temp.toFixed(1) + " °C";
    kvRows($("kv-climate"), supported ? [
      ["A/C", yn(cl.ac_on, "On", "Off")],
      ["Auto", yn(cl.auto, "On", "Off")],
      ["Fan strength", num(cl.fan_strength)],
      ["Air quality PM2.5", num(cl.pm25, "µg/m³", 0)],
    ] : [["Climate", "Not supported by this vehicle"]]);
  }

  function renderAccess(st) {
    const body = st.body;
    // feature(icon, label, text, ok, exposed): exposed=false means GAC does not expose the feature at all.
    const feature = (icon, label, text, ok, exposed = true) => {
      const f = document.createElement("div");
      f.className = "feature" + (!exposed ? " off" : ok ? " ok" : "");
      const svgEl = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svgEl.setAttribute("class", "ico");
      svgEl.setAttribute("aria-hidden", "true");
      const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
      use.setAttribute("href", "#i-" + icon);
      svgEl.appendChild(use);
      const name = document.createElement("span");
      name.textContent = label;
      const small = document.createElement("small");
      small.textContent = !exposed ? "Not exposed" : text === null ? "Unavailable" : text;
      f.append(svgEl, name, small);
      return f;
    };
    const doorsOpen = Object.values(body.doors).filter((v) => v === true).length;
    const winsOpen = Object.values(body.windows).filter((v) => v === true).length;
    $("feature-grid").replaceChildren(
      feature("lock", "Lock", yn(body.locked, "Locked", "Unlocked"), body.locked === true),
      feature("car", "Doors", body.doors_open === null ? null : body.doors_open ? doorsOpen + " open" : "All closed", body.doors_open === false),
      feature("window", "Windows", body.windows_open === null ? null : body.windows_open ? winsOpen + " open" : "All closed", body.windows_open === false),
      feature("tailgate", "Tailgate", yn(body.tailgate_open, "Open", "Closed"), body.tailgate_open === false),
      feature("sunroof", "Sunroof", body.sunroof_supported === "unsupported" ? null : yn(body.sunroof_open, "Open", "Closed"), body.sunroof_open === false),
      feature("lights", "Lights", yn(body.lights_on, "On", "Off"), false),
      feature("horn", "Horn", null, false, false),
      feature("alert", "Flash", null, false, false),
    );
    kvRows($("kv-body"), [
      ["Bonnet", yn(body.hood_open, "Open", "Closed")],
    ]);
  }

  function renderLocation(st) {
    const loc = st.location;
    const reveal = $("btn-loc-reveal");
    reveal.disabled = !loc.available;
    reveal.setAttribute("aria-expanded", String(state.revealCoords && loc.available));
    reveal.textContent = state.revealCoords && loc.available ? "Hide coordinates" : "Show coordinates";
    $("loc-summary").textContent = loc.available
      ? "Position reported" + (ago(st.fetched_at) ? " · read " + ago(st.fetched_at) : "") + "."
      : "The car did not report a position.";
    const rows = [];
    if (loc.available && state.revealCoords) {
      rows.push(["Latitude", loc.latitude.toFixed(5)]);
      rows.push(["Longitude", loc.longitude.toFixed(5)]);
    } else {
      rows.push(["Coordinates", loc.available ? "Hidden for privacy" : null]);
    }
    kvRows($("kv-location"), rows);
    $("location").querySelectorAll("p.map-links").forEach((n) => n.remove());
    if (loc.available && state.revealCoords) {
      const q = loc.latitude.toFixed(5) + "," + loc.longitude.toFixed(5);
      const links = document.createElement("p");
      links.className = "note map-links";
      const a = document.createElement("a");
      a.href = "https://maps.google.com/?q=" + encodeURIComponent(q);
      a.target = "_blank"; a.rel = "noopener noreferrer"; a.textContent = "Open in Google Maps";
      links.append(a);
      $("kv-location").after(links);
    }
  }

  function loadDiag() {
    api("/api/diagnostics").then((d) => {
      state.diag = d;
      renderDiagRows(d);
    }).catch(() => {});
  }
  function renderDiagRows(d) {
    const apiStatus = d.gac_session.access_token_valid ? "Active"
      : d.gac_session.refresh_token_valid ? "Renews on next read" : "Expired";
    const healthy = d.signed_in && d.last_error === null;
    setPill($("diag-pill"), healthy ? "Healthy" : d.signed_in ? "Check connection" : "Signed out",
      healthy ? "ok" : d.signed_in ? "warn" : null);
    kvRows($("kv-conn"), [
      ["GAC account", d.signed_in ? "Signed in" : "Signed out"],
      ["API session", apiStatus],
      ["Last successful sync", ago(d.last_ok_at)],
      ["Last vehicle read", ago(d.last_status_at)],
      ["Last error", d.last_error || "None"],
      ["Capability list", d.capability_source === "vehicle_list" ? "Read from vehicle" : null],
      ["Restored after restart", d.restored_from_vault ? "Yes" : "No"],
    ]);
  }
  function renderDiag(d) {
    state.diag = d;
    renderDiagRows(d);
  }

  /* ==================================================================
   * Dashboard navigation and wiring (bound once)
   * ================================================================== */
  const NAV_SECTIONS = ["home", "charging", "climate", "access", "trips", "location", "reports",
    "diagnostics", "terminal", "settings"];

  function setActiveNav(id) {
    document.querySelectorAll("[data-nav]").forEach((a) => {
      if (a.dataset.nav === id) a.setAttribute("aria-current", "true");
      else a.removeAttribute("aria-current");
    });
  }

  function wireDashboard() {
    if (state.wired) return;
    state.wired = true;

    // Highlight the last section whose top has reached the header line (or the page end).
    const updateActiveNav = () => {
      let current = NAV_SECTIONS[0];
      const nearEnd = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4;
      if (nearEnd) current = NAV_SECTIONS[NAV_SECTIONS.length - 1];
      else {
        NAV_SECTIONS.forEach((id) => {
          const el = $(id);
          if (el && el.getBoundingClientRect().top <= 140) current = id;
        });
      }
      setActiveNav(current);
    };
    window.addEventListener("scroll", updateActiveNav, { passive: true });
    updateActiveNav();
    document.querySelectorAll("[data-nav]").forEach((a) => {
      a.addEventListener("click", () => setActiveNav(a.dataset.nav));
    });

    $("btn-refresh").addEventListener("click", () => refresh(true));
    $("vehicle-switch").addEventListener("click", openVehicleChooser);
    $("btn-switch").addEventListener("click", openVehicleChooser);
    $("btn-reconnect").addEventListener("click", async () => {
      $("btn-reconnect").disabled = true;
      try {
        const r = await api("/api/reconnect", { method: "POST", body: {} });
        state.status = r.status;
        renderStatus(r.status);
        const c = connectionFromStatus(r.status);
        setConn(c.kind, c.text, c.level);
        renderDiag(r.diagnostics);
        await loadCaps();
      } catch (e) {
        toast(e.message);
        setConn("bad", "GAC unreachable", 0);
      } finally { $("btn-reconnect").disabled = false; }
    });
    $("btn-loc-reveal").addEventListener("click", () => {
      state.revealCoords = !state.revealCoords;
      if (state.status) renderLocation(state.status);
    });
    document.querySelectorAll("[data-range-mode]").forEach((btn) => {
      btn.addEventListener("click", () => setRangeMode(btn.dataset.rangeMode));
    });
    setRangeMode(state.rangeMode);

    $("temp-down").addEventListener("click", () => {
      state.tempTouched = true;
      state.temp = Math.max(state.tempRange[0], state.temp - 0.5);
      $("temp-value").textContent = state.temp.toFixed(1) + " °C";
    });
    $("temp-up").addEventListener("click", () => {
      state.tempTouched = true;
      state.temp = Math.min(state.tempRange[1], state.temp + 0.5);
      $("temp-value").textContent = state.temp.toFixed(1) + " °C";
    });

    wireTerminal();
    $("btn-logout").addEventListener("click", async () => {
      try { await api("/api/auth/logout", { method: "POST", body: {} }); } catch (e) { /* ignore */ }
      stopTimers(); state.session = null; state.status = null; state.caps = null;
      boot();
    });
  }

  function setRangeMode(mode) {
    state.rangeMode = mode;
    document.querySelectorAll("[data-range-mode]").forEach((btn) => {
      btn.setAttribute("aria-checked", String(btn.dataset.rangeMode === mode));
    });
  }

  async function openVehicleChooser() {
    try {
      const r = await api("/api/vehicles");
      renderVehicles(r.vehicles);
      stopTimers();
      show("view-vehicles");
    } catch (e) { toast(e.message); }
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && !$("view-dashboard").classList.contains("hidden")) refresh(true);
  });
  function onlineState() { $("offline-banner").classList.toggle("hidden", navigator.onLine); }
  window.addEventListener("online", () => {
    onlineState();
    if (!$("view-dashboard").classList.contains("hidden")) refresh(true);
  });
  window.addEventListener("offline", () => {
    onlineState();
    if (!$("view-dashboard").classList.contains("hidden")) setConn("bad", "Offline", 0);
  });

  /* ==================================================================
   * Controls: capability-driven. Only actions the server lists as available get a button.
   * ================================================================== */
  function addNote(el, text) {
    const p = document.createElement("p");
    p.className = "unavail";
    p.textContent = text;
    el.appendChild(p);
  }
  function cmdButton(container, action, text, extraParams) {
    const info = state.caps && state.caps.actions && state.caps.actions[action];
    if (!info || info.state !== "available") return info ? info.reason : "Capability list unavailable.";
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    if (info.confirm) b.classList.add("consequential");
    b.addEventListener("click", () => sendCommand(action, info, extraParams ? extraParams() : undefined));
    container.appendChild(b);
    return null;
  }

  function renderControls() {
    const climate = $("climate-buttons"), body = $("body-buttons");
    climate.replaceChildren();
    body.replaceChildren();
    const ranges = (state.caps && state.caps.ranges) || {};
    const speeds = ranges.fan_speeds || [];
    const climateParams = () => ({ temperature: state.temp, minutes: parseInt($("climate-minutes").value, 10) });
    const reasons = [];
    [["climate_on", "Start A/C (Auto)", climateParams], ["climate_off", "Stop A/C"],
     ["climate_temperature", "Apply temperature", () => ({ temperature: state.temp })],
     ["climate_fan", "Start with fan speed", () => Object.assign(climateParams(), { fan_speed: parseInt($("fan-speed").value, 10) })]]
      .forEach(([a, t, p]) => { const r = cmdButton(climate, a, t, p); if (r) reasons.push(r); });
    $("fan-speed").replaceChildren(...speeds.map((s) => {
      const o = document.createElement("option");
      o.value = String(s); o.textContent = String(s);
      return o;
    }));
    const hasFan = speeds.length > 0;
    $("fan-speed").closest("div").classList.toggle("hidden", !hasFan);
    if (!climate.children.length) addNote(climate, reasons[0] || "Remote climate is not available for this vehicle.");
    const bodyReasons = [];
    [["lock", "Lock doors"], ["unlock", "Unlock doors"], ["windows_close", "Close windows"], ["windows_open", "Open windows"]]
      .forEach(([a, t]) => { const r = cmdButton(body, a, t); if (r) bodyReasons.push(r); });
    if (!body.children.length) addNote(body, bodyReasons[0] || "Remote door and window control is not available.");
    addNote(body, "Horn, flash, tailgate, sunroof and light controls are not exposed by the GAC integration.");
    state.tempRange = ranges.ac_temperature_range || [18, 32];
  }

  function confirmDialog(info, params) {
    return new Promise((resolve) => {
      const d = $("confirm-dialog");
      $("confirm-title").textContent = info.label + "?";
      let text = "This sends a remote command to your car now.";
      if (params && params.temperature !== undefined) {
        text += ` Temperature ${params.temperature.toFixed(1)} °C` + (params.minutes ? `, ${params.minutes} minutes` : "") +
          (params.fan_speed ? `, fan ${params.fan_speed}` : "") + ".";
      }
      $("confirm-text").textContent = text;
      $("confirm-warning").textContent = info.warning || "";
      $("confirm-warning").classList.toggle("hidden", !info.warning);
      d.returnValue = "";
      d.onclose = () => resolve(d.returnValue === "ok");
      if (typeof d.showModal === "function") d.showModal();
      else resolve(window.confirm(info.label + "? " + text));
    });
  }

  async function sendCommand(action, info, params) {
    if (state.cmdTimer) { toast("Another command is still in progress."); return; }
    if (info.confirm) { const ok = await confirmDialog(info, params); if (!ok) return; }
    cmdBox(info.label + ": sending to GAC…");
    try {
      const r = await api("/api/vehicle/commands", { method: "POST", body: { action, params, confirmed: info.confirm ? true : false } });
      cmdBox(info.label + ": " + r.message);
      if (r.can_poll) pollCommand(r.command_id, info.label, 0);
      else setTimeout(() => refresh(true), 8000);
    } catch (e) {
      cmdBox(info.label + ": " + e.message);
      state.cmdBoxTimer = setTimeout(() => cmdBox(""), 10000);
    }
  }

  function pollCommand(id, label, n) {
    state.cmdTimer = setTimeout(async () => {
      try {
        const r = await api("/api/vehicle/commands/" + encodeURIComponent(id));
        if (r.state === "executing" || r.state === "accepted") {
          cmdBox(label + ": the vehicle is executing…");
          if (n < 15) { pollCommand(id, label, n + 1); return; }
        }
        state.cmdTimer = null;
        cmdBox(label + ": " + (r.detail || r.state));
        if (r.state === "succeeded") toast(label + " confirmed by the vehicle.", true);
        setTimeout(() => refresh(true), 3000);
        state.cmdBoxTimer = setTimeout(() => cmdBox(""), 15000);
      } catch (e) {
        state.cmdTimer = null;
        cmdBox(label + ": " + e.message);
      }
    }, 6000);   // at most ~10 polls a minute, inside GAC's request budget
  }

  /* ==================================================================
   * 4. API terminal: read-only, allowlisted GET endpoints only.
   * Typed commands and quick commands both call runCommand(), so they behave identically.
   * ================================================================== */
  const SECRET_KEY = /(vin|phone|mobile|token|cookie|secret|password|authorization|latitude|longitude|gps|coordinate|address|location)/i;
  const terminalHistory = [];
  let historyIndex = -1;

  function redact(value, key = "") {
    if (SECRET_KEY.test(key)) return "[REDACTED]";
    if (Array.isArray(value)) return value.map((v) => redact(v));
    if (value && typeof value === "object") {
      return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, redact(v, k)]));
    }
    return value;
  }

  function out(node) {
    const el = $("terminal-output");
    el.appendChild(node);
    el.scrollTop = el.scrollHeight;
  }
  function stamp() {
    return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  }
  function line(text, cls = "") {
    const p = document.createElement("p");
    p.className = "term-line " + cls;
    const t = document.createElement("span");
    t.className = "term-time";
    t.textContent = "[" + stamp() + "]";
    p.append(t, document.createTextNode(" " + text));
    out(p);
  }
  function tableOut(rows) {
    const dl = document.createElement("dl");
    dl.className = "term-table";
    rows.forEach(([k, v]) => {
      const dt = document.createElement("dt");
      dt.textContent = k;
      const dd = document.createElement("dd");
      const isNa = v === null || v === undefined || v === "";
      dd.textContent = isNa ? "unavailable" : String(v);
      if (isNa) dd.className = "term-na";
      dl.append(dt, dd);
    });
    out(dl);
  }
  function jsonOut(value) {
    const pre = document.createElement("pre");
    pre.className = "term-json";
    pre.textContent = JSON.stringify(value, null, 2);
    out(pre);
  }
  function helpOut() {
    const rows = [
      ["help", "Show this command list"],
      ["status", "Read vehicle status (cached when recent)"],
      ["status --raw", "Read status and print sanitized JSON"],
      ["capabilities", "Read the vehicle capability list"],
      ["charging", "Charging state, power, voltage, current"],
      ["battery", "State of charge, temperatures, 12 V, odometer"],
      ["climate", "Cabin, target, outside temperature and A/C"],
      ["tyres", "Tyre sensor readings, if the car reports them"],
      ["diagnostics", "Connection health and last sync"],
      ["export", "Download a sanitized probe report"],
      ["clear", "Clear terminal output"],
    ];
    const dl = document.createElement("dl");
    dl.className = "term-help";
    rows.forEach(([c, d]) => {
      const wrap = document.createElement("div");
      const dt = document.createElement("dt"); dt.textContent = c;
      const dd = document.createElement("dd"); dd.textContent = d;
      wrap.append(dt, dd);
      dl.appendChild(wrap);
    });
    out(dl);
    const note = document.createElement("p");
    note.className = "term-line term-muted";
    note.textContent = "Commands are allowlisted GET requests. No shell, no URLs, no login, no vehicle controls.";
    out(note);
  }

  const READ_FIELDS = {
    charging: [
      ["State", (s) => s.charging.state && (CHARGE_TEXT[s.charging.state] || s.charging.state)],
      ["Power", (s) => num(s.charging.power_kw, "kW", 1)],
      ["Voltage", (s) => num(s.charging.voltage_v, "V", 0)],
      ["Current", (s) => num(s.charging.current_a, "A", 1)],
      ["Time remaining", (s) => minutesText(s.charging.estimated_minutes_remaining)],
      ["Plugged in", (s) => yn(s.charging.plugged_in, "yes", "no")],
      ["Charge type (AC/DC)", () => null],
      ["Charge history", () => null],
    ],
    battery: [
      ["State of charge", (s) => num(s.battery.soc_percent, "%")],
      ["Range (reported)", (s) => num(s.range.reported_km, "km")],
      ["Traction battery", (s) => num(s.battery.battery_temp_c, "°C", 1)],
      ["12 V battery", (s) => num(s.battery.aux_voltage_v, "V", 1)],
      ["Odometer", (s) => num(s.battery.odometer_km, "km")],
      ["Battery health (SOH)", () => null],
      ["Conditioning", (s) => yn(s.battery.conditioning_on, "on", "off")],
      ["Car consumption", (s) => num(s.trips.trip_consumption_kwh_100km, "kWh/100 km", 1)],
    ],
    climate: [
      ["Cabin", (s) => num(s.climate.cabin_temp_c, "°C", 1)],
      ["Target", (s) => num(s.climate.target_temp_c, "°C", 1)],
      ["Outside", (s) => num(s.climate.outside_temp_c, "°C", 1)],
      ["A/C", (s) => yn(s.climate.ac_on, "on", "off")],
      ["Fan strength", (s) => num(s.climate.fan_strength)],
      ["PM2.5", (s) => num(s.climate.pm25, "µg/m³", 0)],
      ["Recirculation", () => null],
      ["Defogging", () => null],
    ],
    tyres: null,
  };

  async function runCommand(raw) {
    const command = String(raw || "").trim();
    if (!command) return;
    const parts = command.toLowerCase().split(/\s+/);
    const name = parts[0];
    const args = parts.slice(1);
    if (name === "clear" && !args.length) { $("terminal-output").replaceChildren(); return; }
    line("gac-probe@aion-ph:~$ " + command, "term-cmd");
    if (name === "help" && !args.length) { helpOut(); return; }
    if (name === "export" && !args.length) { await exportReport(); return; }

    const raw_ = args.includes("--raw");
    const known = {
      status: "/api/vehicle/status",
      charging: "/api/vehicle/status", battery: "/api/vehicle/status",
      climate: "/api/vehicle/status", tyres: "/api/vehicle/status",
      capabilities: "/api/vehicle/capabilities", diagnostics: "/api/diagnostics",
    };
    const okArgs = name === "status" ? (args.length === 0 || (args.length === 1 && raw_))
      : args.length === 0;
    if (!known[name] || !okArgs) {
      line("Unknown command or arguments. Type help.", "term-err");
      return;
    }
    line("Reading " + name + "…", "term-muted");
    try {
      const data = await api(known[name]);
      if (name === "status") {
        if (raw_) { line("status --raw · sanitized JSON", "term-ok"); jsonOut(redact(data)); return; }
        summarise("status", data);
      } else if (name === "capabilities") {
        line("Capability list read.", "term-ok");
        jsonOut(redact(data));
      } else if (name === "diagnostics") {
        line("Connection diagnostics read.", "term-ok");
        tableOut([
          ["GAC account", data.signed_in ? "signed in" : "signed out"],
          ["API session", data.gac_session.access_token_valid ? "active" : null],
          ["Last successful sync", ago(data.last_ok_at)],
          ["Last error", data.last_error],
          ["Capability list", data.capability_source],
        ]);
      } else {
        summarise(name, data);
      }
    } catch (e) {
      line("Failed: " + e.message, "term-err");
    }
  }

  function summarise(name, data) {
    const st = data;
    if (name === "tyres") {
      if (st.tyres.supported === "unsupported") {
        line("Tyre readings are not reported for this model.", "term-na");
        return;
      }
      if (!st.tyres.items.length) {
        line("No tyre readings in this response.", "term-na");
        return;
      }
      tableOut(st.tyres.items.map((t) => [
        "Sensor " + t.position,
        [num(t.pressure_kpa !== null && t.pressure_kpa !== undefined ? t.pressure_kpa * 0.145038 : null, "psi", 1),
          num(t.temperature_c, "°C", 0)].filter(Boolean).join(" · ") || null,
      ]));
      line("Sensor numbers only: GAC does not confirm which wheel is which.", "term-muted");
      return;
    }
    const fields = name === "status"
      ? [
          ["State of charge", num(st.battery.soc_percent, "%")],
          ["Range (reported)", num(st.range.reported_km, "km")],
          ["Charging", st.charging.state && (CHARGE_TEXT[st.charging.state] || st.charging.state)],
          ["Locked", yn(st.body.locked, "yes", "no")],
          ["A/C", yn(st.climate.ac_on, "on", "off")],
          ["Position", st.location.available ? "reported (hidden)" : null],
          ["Tyre pressure", st.tyres.supported === "unsupported" ? "not reported for this model" : null],
        ]
      : READ_FIELDS[name].map(([k, f]) => [k, f(st)]);
    line(name + " · " + (st.source === "live" ? "live read" : "cached read") +
      (st.stale_error ? " · " + st.stale_error : ""), st.stale_error ? "term-na" : "term-ok");
    tableOut(fields);
  }

  async function exportReport() {
    line("Preparing sanitized report…", "term-muted");
    const results = {};
    try {
      results.status = redact(await api("/api/vehicle/status"));
      results.capabilities = redact(await api("/api/vehicle/capabilities"));
      results.diagnostics = redact(await api("/api/diagnostics"));
    } catch (e) {
      line("Export stopped: " + e.message, "term-err");
      return;
    }
    const report = {
      generated_at: new Date().toISOString(),
      mode: "READ_ONLY",
      note: "Sanitized probe output. Vehicle identifiers, tokens, phone numbers and location fields are redacted.",
      results,
    };
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url; link.download = "aion-ph-probe-report.json"; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    line("Exported sanitized report (" + Math.round(blob.size / 1024) + " KB).", "term-ok");
  }

  function wireTerminal() {
    $("terminal-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      const input = $("terminal-input");
      const value = input.value;
      input.value = "";
      if (value.trim()) terminalHistory.push(value);
      historyIndex = -1;
      runCommand(value);
    });
    $("terminal-input").addEventListener("keydown", (ev) => {
      if (ev.key !== "ArrowUp" && ev.key !== "ArrowDown") return;
      if (!terminalHistory.length) return;
      ev.preventDefault();
      if (ev.key === "ArrowUp") historyIndex = historyIndex < 0 ? terminalHistory.length - 1 : Math.max(0, historyIndex - 1);
      else historyIndex = historyIndex < 0 ? -1 : historyIndex + 1;
      $("terminal-input").value = historyIndex < 0 || historyIndex >= terminalHistory.length ? "" : terminalHistory[historyIndex];
    });
    $("terminal-clear").addEventListener("click", () => $("terminal-output").replaceChildren());
    $("terminal-expand").addEventListener("click", () => {
      const expanded = $("terminal").classList.toggle("expanded");
      $("terminal-expand").textContent = expanded ? "Collapse" : "Expand";
      $("terminal-expand").setAttribute("aria-expanded", String(expanded));
    });
    document.querySelectorAll("[data-cmd]").forEach((button) => {
      button.addEventListener("click", () => runCommand(button.dataset.cmd));
    });
  }

  /* ==================================================================
   * Start
   * ================================================================== */
  wireSignIn();
  onlineState();
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {}));
  }
  boot();
})();
