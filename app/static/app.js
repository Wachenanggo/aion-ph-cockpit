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
    csrf: null, session: null, status: null, caps: null, diag: null, vehicle: null, alerts: null, raw: null,
    features: null,
    act: null, actTimer: null,   // the button whose command is in flight, and its phase
    signal: {}, cmdSeq: 0,   // horn/flash started from this page; newest command wins
    temp: 24.0, tempTouched: false, tempRange: [18, 32], fan: null, fanTouched: false, days: 0, schedTouched: false,
    timer: null, clock: null, busy: false, cmdTimer: null, cmdBoxTimer: null,
    chartMetric: "range_km", revealCoords: false, wired: false, booted: false,
  };

  /* ==================================================================
   * Appearance. The only thing this page keeps on the device is the theme choice
   * ("auto" | "light" | "dark"), never anything about the account or the car.
   * ================================================================== */
  const THEME_KEY = "aion-ph-theme";
  function storedTheme() {
    try { return window.localStorage.getItem(THEME_KEY) || "dark"; } catch (e) { return "dark"; }
  }
  function effectiveTheme(choice) {
    if (choice === "light" || choice === "dark") return choice;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  }
  function applyTheme(choice) {
    const root = document.documentElement;
    if (choice === "light" || choice === "dark") root.setAttribute("data-theme", choice);
    else root.removeAttribute("data-theme");
    const now = effectiveTheme(choice);
    const themeIcon = document.getElementById("theme-icon");
    if (themeIcon) themeIcon.setAttribute("href", now === "dark" ? "#i-sun" : "#i-moon");
    const btn = document.getElementById("btn-theme");
    if (btn) btn.setAttribute("aria-label", now === "dark" ? "Switch to light appearance" : "Switch to dark appearance");
    document.querySelectorAll("[data-theme-choice]").forEach((b) => {
      b.setAttribute("aria-checked", String(b.dataset.themeChoice === choice));
    });
  }
  function setTheme(choice) {
    try { window.localStorage.setItem(THEME_KEY, choice); } catch (e) { /* private mode: not remembered */ }
    applyTheme(choice);
  }
  applyTheme(storedTheme());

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
  // The release this script belongs to. If the server runs a newer one, this page is a leftover
  // copy: load the current page once. The ?r= marker stops a loop if the reload still lands here.
  const APP_VERSION = "1.5.0";
  function reloadIfOutdated(serverVersion) {
    const params = new URLSearchParams(window.location.search);
    if (!serverVersion || serverVersion === APP_VERSION) {
      if (params.has("r")) window.history.replaceState(null, "", window.location.pathname + window.location.hash);
      return false;
    }
    if (params.get("r") === serverVersion) return false;
    window.location.replace("/?r=" + encodeURIComponent(serverVersion) + window.location.hash);
    return true;
  }

  async function boot() {
    show("view-loading");
    setConn("muted", "Connecting…", 0);
    try {
      const s = await api("/api/session");
      state.session = s;
      state.csrf = s.csrf;
      fillRegions(s);
      api("/api/version").then((v) => {
        if (reloadIfOutdated(v.app)) return;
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
   * Vehicle profile choice. Stored on this device as { opaque vehicle id: profile id }:
   * the id is a server-side keyed hash, never the VIN, and the profile ids are public names.
   * ================================================================== */
  const PROFILE_KEY = "aion-ph-vehicle-profile";
  const PROFILE_ID_RE = /^[a-z0-9_]{1,40}$/;
  function storedProfiles() {
    try {
      const v = JSON.parse(window.localStorage.getItem(PROFILE_KEY) || "{}");
      return v && typeof v === "object" && !Array.isArray(v) ? v : {};
    } catch (e) { return {}; }
  }
  function storedProfile() {
    const id = state.vehicle && state.vehicle.id;
    const p = id ? storedProfiles()[id] : null;
    return typeof p === "string" && PROFILE_ID_RE.test(p) ? p : null;
  }
  function rememberProfile(profileId) {
    const id = state.vehicle && state.vehicle.id;
    if (!id) return;
    const all = storedProfiles();
    if (profileId) all[id] = profileId; else delete all[id];
    try { window.localStorage.setItem(PROFILE_KEY, JSON.stringify(all)); } catch (e) { /* private mode */ }
  }

  async function loadFeatures() {
    const choice = storedProfile();
    try {
      state.features = await api("/api/vehicle/features" + (choice ? "?profile=" + encodeURIComponent(choice) : ""));
    } catch (e) {
      if (e.code === "unknown_profile") { rememberProfile(null); return loadFeatures(); }
      state.features = null;
    }
    renderProfile();
    renderExtras();
  }

  /* ==================================================================
   * Dashboard lifecycle
   * ================================================================== */
  async function enterDashboard(vehicle) {
    state.signal = {}; state.fan = null; state.fanTouched = false;
    state.days = 0; state.schedTouched = false; $("sched-start").value = ""; $("sched-stop").value = ""; $("sched-end").value = "time";
    $("plans").replaceChildren();
    setAct(null, null);
    clearTimeout(state.cmdTimer); state.cmdTimer = null; state.cmdSeq += 1;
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
    await loadFeatures();
    await refresh(true);
    loadAlerts();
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
    if (state.status) {
      $("header-sync").textContent = ago(state.status.fetched_at) || "—";
      $("loc-updated").textContent = "Read " + (ago(state.status.fetched_at) || "—");
    }
    if (state.diag) renderDiagRows(state.diag);
  }

  /* ==================================================================
   * 3. Rendering: the dashboard, from the server's normalised payload
   * ================================================================== */
  function renderStatus(st) {
    const b = st.battery, c = st.charging, cl = st.climate;

    // Hero: state of charge ring. The arc is driven by an SVG attribute, not inline CSS.
    const C = 2 * Math.PI * 52;
    const hasSoc = typeof b.soc_percent === "number";
    const soc = hasSoc ? Math.max(0, Math.min(100, b.soc_percent)) : 0;
    $("soc-arc").setAttribute("stroke-dashoffset", String(C * (1 - soc / 100)));
    $("soc-label").parentElement.classList.toggle("unknown", !hasSoc);
    $("soc").textContent = hasSoc ? Math.round(b.soc_percent) + "%" : "—";
    $("soc-bar-fill").setAttribute("width", String(soc));
    put($("hero-range"), typeof st.range.reported_km === "number" ? String(Math.round(st.range.reported_km)) : null);
    put($("metric-aux"), num(b.aux_voltage_v, "V", 1));
    put($("metric-ambient"), num(cl.outside_temp_c, "°C", 1));
    put($("metric-btemp"), num(b.battery_temp_c, "°C", 1));
    put($("metric-odo"), typeof b.odometer_km === "number" ? Math.round(b.odometer_km).toLocaleString() + " km" : null);
    const online = st.online;
    const vehicleText = online === true ? "Online" : online === false ? "Asleep / offline" : "Status unknown";
    setPill($("vehicle-online"), vehicleText, online === true ? "ok" : online === false ? "warn" : null);
    $("header-sync").textContent = ago(st.fetched_at) || "—";

    renderRange(st);
    renderCharging(st);

    // Battery. SOH is never estimated: GAC does not report it.
    const chargeText = c.state ? (CHARGE_TEXT[c.state] || c.state) : null;
    kvRows($("kv-battery"), [
      ["State of charge", num(b.soc_percent, "%")],
      ["Traction battery", num(b.battery_temp_c, "°C", 1)],
      ["Battery health (SOH)", "Not reported"],
      ["12 V battery", num(b.aux_voltage_v, "V", 1)],
      ["Charging", chargeText],
      ["Conditioning", yn(b.conditioning_on, "On", "Off")],
    ]);

    // Tyres: sensors 1–4 are GAC's numbering; which wheel is which is not confirmed, so no corner names.
    const tyres = st.tyres;
    setPill($("tpms-status"),
      tyres.supported === "unsupported" ? "Not supported" : tyres.items.length ? "Reading" : "No readings",
      tyres.items.length ? "ok" : null);
    renderTyres(tyres);

    // Trips: the car's consumption figure plus what this session's own readings measured.
    const sum = (st.history && st.history.summary) || {};
    put($("trip-consumption"), num(st.trips.trip_consumption_kwh_100km, "kWh/100 km", 1));
    put($("trip-distance"), num(sum.distance_km, "km", 1));
    put($("trip-soc"), typeof sum.soc_change_percent === "number"
      ? (sum.soc_change_percent > 0 ? "+" : "") + sum.soc_change_percent.toFixed(1) + " %" : null);

    renderHistory(c.observed_sessions || []);
    renderCoverage(st);
    renderClimate(st);
    renderAir(st);
    renderAccess(st);
    renderLocation(st);
    renderExtras();
  }

  function renderCharging(st) {
    const c = st.charging;
    const chargeText = c.state ? (CHARGE_TEXT[c.state] || c.state) : null;
    setPill($("charge-pill"), chargeText || "Unavailable", c.state === "charging" ? "ok" : c.plugged_in ? "accent" : null);
    put($("charge-power"), num(c.power_kw, "kW", 1));
    put($("charge-voltage"), num(c.voltage_v, "V", 0));
    put($("charge-current"), num(c.current_a, "A", 1));
    put($("charge-eta"), minutesText(c.estimated_minutes_remaining));
    put($("charge-connector"), yn(c.connector_locked, "Locked", "Unlocked"));
    put($("charge-mode"), MODE_TEXT[c.mode] || null);
    // GAC does not say AC or DC, so neither half of the switch is lit.
    $("ct-ac").classList.remove("on");
    $("ct-dc").classList.remove("on");
  }

  const CHART_METRICS = {
    range_km: { label: "Reported range", unit: "km", digits: 0 },
    soc_percent: { label: "Battery", unit: "%", digits: 0 },
    trip_consumption_kwh_100km: { label: "Car consumption", unit: "kWh/100 km", digits: 1 },
  };

  function renderRange(st) {
    const km = st.range.reported_km;
    put($("range-big"), typeof km === "number" ? String(Math.round(km)) : null);
    const readTime = ago(st.fetched_at);
    $("range-source").textContent = typeof km === "number"
      ? "car reported" + (readTime ? ", " + readTime : "") : "not in this reading";
    const full = st.range.projected_full || {};
    put($("range-full"), typeof full.km === "number" ? "≈ " + full.km + " km" : null);
    drawChart(st.history.points || []);
  }

  function drawChart(points) {
    const metric = state.chartMetric;
    const meta = CHART_METRICS[metric];
    const svg = $("range-chart");
    const empty = $("range-chart-empty");
    const pts = points.filter((p) => typeof p[metric] === "number");
    const values = pts.map((p) => p[metric]);
    svg.setAttribute("aria-label", meta.label + " over this session's readings");
    if (values.length < RANGE_MIN_POINTS) {
      svg.classList.add("hidden");
      svg.replaceChildren();
      empty.classList.remove("hidden");
      empty.textContent = "Insufficient history · " + values.length + " of " + RANGE_MIN_POINTS + " readings";
      ["chart-max", "chart-min", "chart-start", "chart-end"].forEach((id) => { $(id).textContent = ""; });
      $("range-chart-note").textContent = "Builds from live readings while you're signed in. GAC does not expose older history.";
      return;
    }
    empty.classList.add("hidden");
    svg.classList.remove("hidden");
    let lo = Math.min(...values), hi = Math.max(...values);
    if (hi === lo) { lo -= 1; hi += 1; }
    const pad = (hi - lo) * 0.12;
    lo -= pad; hi += pad;
    const t0 = pts[0].fetched_at, t1 = pts[pts.length - 1].fetched_at;
    const xs = pts.map((p, i) => (t1 > t0 ? (p.fetched_at - t0) / (t1 - t0) : i / (pts.length - 1)) * 400);
    const ys = values.map((v) => 156 - ((v - lo) / (hi - lo)) * 148);
    const coords = xs.map((x, i) => x.toFixed(1) + "," + ys[i].toFixed(1));
    const NS = "http://www.w3.org/2000/svg";
    const area = document.createElementNS(NS, "path");
    area.setAttribute("class", "area");
    area.setAttribute("d", "M" + coords.join("L") + "L400,160L0,160Z");
    const trend = document.createElementNS(NS, "polyline");
    trend.setAttribute("class", "trend");
    trend.setAttribute("points", coords.join(" "));
    svg.replaceChildren(area, trend);
    $("chart-max").textContent = (hi - pad).toFixed(meta.digits);
    $("chart-min").textContent = (lo + pad).toFixed(meta.digits);
    $("chart-start").textContent = clockShort(t0);
    $("chart-end").textContent = clockShort(t1);
    $("range-chart-note").textContent = `${meta.label} (${meta.unit}), ${values.length} live readings this session.`;
  }

  function setChartMetric(metric) {
    state.chartMetric = metric;
    document.querySelectorAll("[data-metric]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.metric === metric)));
    if (state.status) drawChart(state.status.history.points || []);
  }

  function clockShort(ms) {
    return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function icon(name) {
    const svgEl = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svgEl.setAttribute("class", "ico");
    svgEl.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#i-" + name);
    svgEl.appendChild(use);
    return svgEl;
  }

  function renderTyres(tyres) {
    // Tiles keep GAC's sensor numbers; the car does not confirm which corner each one is.
    const byPos = {};
    tyres.items.forEach((t) => { byPos[t.position] = t; });
    [1, 2, 3, 4].forEach((n) => {
      const tile = $("tyre-" + n);
      const t = byPos[n];
      const label = document.createElement("b");
      label.textContent = "Sensor " + n;
      const p = document.createElement("span");
      const temp = document.createElement("span");
      if (t) {
        put(p, num(typeof t.pressure_kpa === "number" ? t.pressure_kpa * 0.145038 : null, "psi", 1));
        put(temp, num(t.temperature_c, "°C", 0));
      } else {
        put(p, null); temp.textContent = "";
      }
      tile.classList.toggle("ok", Boolean(t && typeof t.pressure_kpa === "number"));
      tile.replaceChildren(label, p, temp);
    });
    $("kv-tyres").textContent = tyres.supported === "unsupported"
      ? "This model does not report tyre pressure to GAC."
      : tyres.items.length ? "Sensor numbers are GAC's; which wheel is which is not confirmed."
        : "No tyre readings in the latest report.";
  }

  function renderHistory(sessions) {
    const list = $("history-body");
    if (!sessions.length) {
      const li = document.createElement("li");
      li.className = "empty";
      li.textContent = "No charging seen yet. Sessions appear here when the car reports charging while this cockpit is open.";
      list.replaceChildren(li);
      return;
    }
    list.replaceChildren(...sessions.slice(0, 5).map((s) => {
      const li = document.createElement("li");
      const when = document.createElement("span");
      when.textContent = new Date(s.started_at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
      const socs = document.createElement("span");
      socs.className = "soc";
      const a = typeof s.start_soc_percent === "number" ? Math.round(s.start_soc_percent) + "%" : "?";
      const z = typeof s.end_soc_percent === "number" ? Math.round(s.end_soc_percent) + "%" : "?";
      socs.textContent = a + " → " + z;
      const tag = document.createElement("span");
      tag.className = "tag";
      tag.textContent = s.ongoing ? "Now" : num(s.peak_power_kw, "kW", 1) || "Ended";
      li.append(icon("check"), when, socs, tag);
      return li;
    }));
  }

  function renderCoverage(st) {
    const has = (v) => v !== null && v !== undefined;
    const alerts = state.alerts;
    const rows = [
      ["Battery SOC", has(st.battery.soc_percent)],
      ["Reported range", has(st.range.reported_km)],
      ["Charging power", has(st.charging.power_kw)],
      ["Battery temperature", has(st.battery.battery_temp_c)],
      ["12 V battery", has(st.battery.aux_voltage_v)],
      ["Cabin temperature", has(st.climate.cabin_temp_c)],
      ["Air quality PM2.5", has(st.climate.pm25)],
      ["Recirculation", has(st.climate.recirculation)],
      ["Tyre pressure", st.tyres.items.length > 0],
      ["Location", st.location.available],
      ["Car consumption", has(st.trips.trip_consumption_kwh_100km)],
      ["Alerts", Boolean(alerts && alerts.available)],
      ["Battery health (SOH)", false],
      ["Trip A / B, energy, regen", false],
      ["AC / DC type, target SOC", false],
      ["Service schedule", false],
    ];
    $("coverage").replaceChildren(...rows.map(([label, ok]) => {
      const li = document.createElement("li");
      const a = document.createElement("span");
      a.textContent = label;
      const b = document.createElement("span");
      b.className = ok ? "yes" : "no";
      b.textContent = ok ? "In this report" : "Not available";
      li.append(a, b);
      return li;
    }));
  }

  function modeTile(id, text, on) {
    const tile = $(id);
    tile.classList.toggle("on", on === true);
    tile.querySelector("small").textContent = text;
  }

  // The fan speed to send with Start manually: starts at the car's reported speed, then follows − / +.
  function fanSpeeds() { return ((state.caps && state.caps.ranges) || {}).fan_speeds || []; }
  function renderFan() {
    const speeds = fanSpeeds();
    const reported = state.status && state.status.climate.fan_strength;
    if (!state.fanTouched && speeds.includes(reported)) state.fan = reported;
    if (!speeds.includes(state.fan)) state.fan = speeds.length ? speeds[0] : null;
    const i = speeds.indexOf(state.fan);
    $("fan-ctl").classList.toggle("hidden", speeds.length === 0);
    $("fan-value").textContent = state.fan === null ? "—" : String(state.fan);
    $("fan-down").disabled = i <= 0;
    $("fan-up").disabled = i < 0 || i === speeds.length - 1;
  }
  function stepFan(by) {
    const next = fanSpeeds()[fanSpeeds().indexOf(state.fan) + by];
    if (next === undefined) return;
    state.fan = next; state.fanTouched = true;
    renderFan();
  }

  // What each climate tile sends when pressed; null when the car does not list the command.
  function modeCommands() {
    const cl = state.status ? state.status.climate : {};
    const usable = (name) => { const i = action(name); return i && i.state === "available" ? i : null; };
    const manual = usable("climate_manual"), auto = usable("climate_on");
    const sources = ((state.caps && state.caps.ranges) || {}).cycling_modes || [];
    const target = cl.recirculation === "recirculate" ? 2 : 1;
    const running = cl.sterilisation_on === null || cl.sterilisation_on === undefined
      ? state.signal.sterilisation === true : cl.sterilisation_on;
    const sterile = running ? "sterilisation_off" : "sterilisation_on";
    return {
      recirc: manual && sources.includes(target) ? {
        action: "climate_manual", params: Object.assign(climateParams(), { cycling_mode: target, compressor: $("compressor-on").checked }),
        info: Object.assign({}, manual, { label: target === 1 ? "Recirculate cabin air" : "Use fresh air", actKey: "tile_recirc",
          warning: "This also switches the running A/C from Auto to manual and restarts its timer." }),
      } : null,
      auto: auto ? { action: "climate_on", params: climateParams(), info: Object.assign({}, auto, { actKey: "tile_auto" }) } : null,
      sterile: usable(sterile) ? { action: sterile, info: usable(sterile), running } : null,
    };
  }
  function renderModeTiles(cl) {
    const cmd = modeCommands();
    modeTile("mt-recirc", cl.recirculation === "recirculate" ? "On" : cl.recirculation === "fresh" ? "Fresh air" : "Not reported",
      cl.recirculation === "recirculate");
    modeTile("mt-auto", yn(cl.auto, "On", "Off") || "Not reported", cl.auto);
    modeTile("mt-sterile", !cmd.sterile ? "Not available" : cmd.sterile.running ? "Tap to stop" : "Tap to start",
      Boolean(cmd.sterile && cmd.sterile.running));
    [["mt-recirc", cmd.recirc], ["mt-auto", cmd.auto], ["mt-sterile", cmd.sterile]].forEach(([id, c]) => {
      $(id).disabled = !c;
      $(id).classList.toggle("off", !c);
      $(id).title = c ? c.info.label : "Not listed as a remote command for this car.";
    });
  }
  function pressModeTile(name) {
    const c = modeCommands()[name];
    if (!c) return;
    // The car applies the air source only while its A/C is running.
    if (name === "recirc" && state.status.climate.ac_on === false) {
      toast("Turn the A/C on first. The car changes the air source only while the A/C is running.");
      return;
    }
    sendCommand(c.action, c.info, c.params);
  }

  function renderClimate(st) {
    const cl = st.climate;
    const supported = cl.supported !== "unsupported";
    setPill($("climate-pill"), !supported ? "Unsupported" : yn(cl.ac_on, "A/C on", "A/C off") || "A/C unknown",
      cl.ac_on === true ? "ok" : null);
    put($("cl-cabin"), num(cl.cabin_temp_c, "°C", 1));
    put($("cl-target"), num(cl.target_temp_c, "°C", 1));
    put($("cl-outside"), num(cl.outside_temp_c, "°C", 1));
    put($("cl-fan"), num(cl.fan_strength));
    if (cl.target_temp_c !== null && cl.target_temp_c !== undefined && !state.tempTouched) state.temp = cl.target_temp_c;
    $("temp-value").textContent = state.temp.toFixed(1) + " °C";
    renderFan();
    renderModeTiles(cl);
    // The A/C button sends a command only when the vehicle lists remote climate as available.
    const acts = (state.caps && state.caps.actions) || {};
    const want = cl.ac_on === true ? "climate_off" : "climate_on";
    const info = acts[want];
    const btn = $("ac-toggle");
    btn.classList.toggle("on", cl.ac_on === true);
    $("ac-label").textContent = cl.ac_on === true ? "A/C On" : cl.ac_on === false ? "A/C Off" : "A/C";
    btn.disabled = !(info && info.state === "available");
    btn.title = info ? (info.state === "available" ? info.label : info.reason) : "Capability list unavailable.";
  }

  // PM2.5 bands (µg/m³): the colour scale the car's own screen uses.
  const AQ_BANDS = [[12, "Good", "ok"], [35, "Moderate", "warn"], [55, "Unhealthy", "bad"], [150, "Poor", "bad"], [Infinity, "Very poor", "bad"]];
  function renderAir(st) {
    const cl = st.climate;
    const v = cl.pm25;
    const marker = $("aq-marker");
    if (typeof v === "number") {
      $("aq-value").textContent = Math.round(v) + " µg/m³";
      $("aq-value").classList.remove("na");
      const idx = AQ_BANDS.findIndex(([max]) => v <= max);
      const [, name, kind] = AQ_BANDS[idx];
      setPill($("aq-cat"), name, kind);
      const lo = idx === 0 ? 0 : AQ_BANDS[idx - 1][0];
      const hi = idx === AQ_BANDS.length - 1 ? 300 : AQ_BANDS[idx][0];
      const frac = Math.max(0, Math.min(1, (v - lo) / (hi - lo)));
      marker.setAttribute("cx", String(Math.round(idx * 60 + frac * 60)));
      marker.classList.remove("hidden");
    } else {
      put($("aq-value"), null);
      setPill($("aq-cat"), "Not reported", null);
      marker.classList.add("hidden");
    }
    put($("aq-circ"), cl.recirculation === "recirculate" ? "Recirculating" : cl.recirculation === "fresh" ? "Fresh air" : null);
    put($("aq-cabin"), num(cl.cabin_temp_c, "°C", 1));
  }

  // accTile(icon, label, text, kind, action, reason): a tile is a button only when its action is available.
  function accTile(iconName, label, text, kind, action, reason) {
    const acts = (state.caps && state.caps.actions) || {};
    const info = action && acts[action];
    const usable = info && info.state === "available";
    const el = document.createElement(action || reason ? "button" : "div");
    el.className = "acc" + (kind === "warn" ? " warn" : kind === "ok" ? " state-ok" : "");
    if (el.tagName === "BUTTON") {
      el.type = "button";
      el.disabled = !usable;
      el.title = usable ? info.label : (info ? info.reason : reason || "Capability list unavailable.");
      if (usable) el.addEventListener("click", () => sendCommand(action, info));
    }
    const name = document.createElement("span");
    name.textContent = label;
    const small = document.createElement("small");
    small.textContent = text === null ? "Unavailable" : text;
    el.append(icon(iconName), name, small);
    if (usable) markAct(el, ...actPair(action));
    return el;
  }

  function renderAccess(st) {
    const body = st.body;
    const tile = accTile;
    const locked = body.locked;
    const NAMES = { front_left: "Front left", front_right: "Front right", rear_left: "Rear left", rear_right: "Rear right" };
    const openText = (parts) => {
      const open = Object.keys(NAMES).filter((k) => parts[k] === true).map((k) => NAMES[k]);
      return open.length ? open.join(", ") + " open" : "Open";
    };
    $("feature-grid").replaceChildren(
      tile("lock", "Lock", yn(locked, "Locked", "Unlocked"), locked === true ? "ok" : null, "lock"),
      tile("unlock", "Unlock", locked === false ? "Unlocked" : "Tap to unlock", locked === false ? "warn" : null, "unlock"),
      tile("window", "Windows", body.windows_open === null ? null : body.windows_open ? openText(body.windows) : "All closed",
        body.windows_open ? "warn" : body.windows_open === false ? "ok" : null, body.windows_open ? "windows_close" : "windows_open"),
      tile("car", "Doors", body.doors_open === null ? null : body.doors_open ? openText(body.doors) : "All closed",
        body.doors_open ? "warn" : body.doors_open === false ? "ok" : null),
      tile("car", "Hood", yn(body.hood_open, "Open", "Closed"), body.hood_open ? "warn" : body.hood_open === false ? "ok" : null),
      tile("bolt", "Car power", yn(st.power_on, "On", "Off"), null),
      tile("tailgate", "Tailgate", yn(body.tailgate_open, "Open", "Closed"), body.tailgate_open ? "warn" : null,
        body.tailgate_open ? "tailgate_close" : "tailgate_open"),
      tile("sunroof", "Sunroof", body.sunroof_supported === "unsupported" ? "Not fitted" : yn(body.sunroof_open, "Open", "Closed"),
        body.sunroof_open ? "warn" : null, body.sunroof_open ? "sunroof_close" : "sunroof_open"),
      tile("lights", "Lights", yn(body.headlights_on !== null && body.headlights_on !== undefined ? body.headlights_on : body.lights_on, "On", "Off"),
        null, null, null),
    );
    setPill($("lock-pill"), yn(locked, "Locked", "Unlocked") || "Lock unknown",
      locked === true ? "ok" : locked === false ? "warn" : null);
  }

  function renderLocation(st) {
    const loc = st.location;
    const reveal = $("btn-loc-reveal");
    reveal.disabled = !loc.available;
    reveal.setAttribute("aria-expanded", String(state.revealCoords && loc.available));
    reveal.textContent = state.revealCoords && loc.available ? "Hide coordinates" : "Show coordinates";
    $("map-pin").classList.toggle("hidden", !loc.available);
    $("loc-summary").textContent = loc.available ? "Position reported (hidden)" : "The car did not report a position.";
    $("loc-updated").textContent = "Read " + (ago(st.fetched_at) || "—");
    const rows = [];
    if (loc.available && state.revealCoords) {
      rows.push(["Latitude", loc.latitude.toFixed(5)]);
      rows.push(["Longitude", loc.longitude.toFixed(5)]);
    }
    kvRows($("kv-location"), rows);
    $("location").querySelectorAll("p.map-links").forEach((n) => n.remove());
    if (loc.available && state.revealCoords) {
      const q = loc.latitude.toFixed(5) + "," + loc.longitude.toFixed(5);
      const links = document.createElement("p");
      links.className = "micro map-links";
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
    $("term-live").classList.toggle("on", Boolean(healthy));
    setPill($("diag-pill"), healthy ? "Healthy" : d.signed_in ? "Check connection" : "Signed out",
      healthy ? "ok" : d.signed_in ? "warn" : null);
    $("dt-system").classList.toggle("ok", Boolean(healthy));
    $("diag-status").textContent = healthy ? "All good" : d.last_error ? "Last read failed" : d.signed_in ? "Waiting" : "Signed out";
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

  // The car's alert list, read at most every five minutes by the server.
  async function loadAlerts() {
    try { state.alerts = await api("/api/vehicle/alerts"); }
    catch (e) { state.alerts = { available: false, items: [], reason: e.message }; }
    renderAlerts(state.alerts);
    return state.alerts;
  }
  function renderAlerts(a) {
    const expired = a.state === "session_expired";
    $("auth-banner").classList.toggle("hidden", !expired);
    if (expired) $("auth-text").textContent = a.reason;
    if (expired) {
      $("alerts-count").textContent = "Session ended";
      $("alerts-sub").textContent = "Sign in again to read alerts";
      $("dt-alerts").classList.remove("has");
      $("bell-dot").classList.add("hidden");
      if (state.status) renderCoverage(state.status);
      return;
    }
    const n = a.items.length;
    $("alerts-count").textContent = a.available ? (n ? n + " Alert" + (n > 1 ? "s" : "") : "No alerts") : "Alerts";
    $("alerts-sub").textContent = a.available ? (n ? "Tap to read in the terminal" : "Car reports none") : "Not available";
    $("dt-alerts").classList.toggle("has", n > 0);
    $("bell-dot").classList.toggle("hidden", n === 0);
    $("btn-bell").setAttribute("aria-label", n ? n + " alerts" : "Alerts");
    if (state.status) renderCoverage(state.status);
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

    const updateActiveNav = () => {
      let current = NAV_SECTIONS[0];
      const nearEnd = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4;
      if (nearEnd) current = NAV_SECTIONS[NAV_SECTIONS.length - 1];
      else {
        // The section whose top is nearest above the header line; on a shared row the earlier one wins.
        let best = -Infinity;
        NAV_SECTIONS.forEach((id) => {
          const el = $(id);
          if (!el) return;
          const top = Math.round(el.getBoundingClientRect().top);
          if (top <= 140 && top > best) { best = top; current = id; }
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
        loadAlerts();
      } catch (e) {
        toast(e.message);
        setConn("bad", "GAC unreachable", 0);
      } finally { $("btn-reconnect").disabled = false; }
    });
    $("btn-loc-reveal").addEventListener("click", () => {
      state.revealCoords = !state.revealCoords;
      if (state.status) renderLocation(state.status);
    });
    document.querySelectorAll("[data-metric]").forEach((btn) => {
      btn.addEventListener("click", () => setChartMetric(btn.dataset.metric));
    });
    $("btn-theme").addEventListener("click", () => {
      setTheme(effectiveTheme(storedTheme()) === "dark" ? "light" : "dark");
    });
    document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
      btn.addEventListener("click", () => setTheme(btn.dataset.themeChoice));
    });
    const sheet = $("more-sheet"), more = $("btn-more");
    const closeSheet = () => { sheet.classList.add("hidden"); more.setAttribute("aria-expanded", "false"); };
    more.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const open = !sheet.classList.toggle("hidden");
      more.setAttribute("aria-expanded", String(open));
    });
    sheet.querySelectorAll("a").forEach((a) => a.addEventListener("click", closeSheet));
    document.addEventListener("click", (ev) => { if (!sheet.contains(ev.target)) closeSheet(); });
    document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closeSheet(); });

    $("fan-down").addEventListener("click", () => stepFan(-1));
    $("fan-up").addEventListener("click", () => stepFan(1));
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
    [["mt-recirc", "recirc", ["tile_recirc"]], ["mt-auto", "auto", ["tile_auto"]],
     ["mt-sterile", "sterile", ["sterilisation_on", "sterilisation_off"]]].forEach(([id, name, keys]) => {
      markAct($(id), ...keys);
      $(id).addEventListener("click", () => pressModeTile(name));
    });
    markAct($("ac-toggle"), "climate_on", "climate_off");
    $("ac-toggle").addEventListener("click", () => {
      const on = state.status && state.status.climate.ac_on === true;
      const action = on ? "climate_off" : "climate_on";
      const info = state.caps && state.caps.actions && state.caps.actions[action];
      if (!info || info.state !== "available") return;
      sendCommand(action, info, on ? undefined : climateParams());
    });
    // Panel shortcuts that open the probe terminal with a command already typed.
    document.querySelectorAll("[data-probe]").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("terminal").scrollIntoView({ behavior: "smooth", block: "start" });
        runCommand(btn.dataset.probe);
      });
    });

    wireTerminal();
    $("btn-profile").addEventListener("click", openProfileDialog);
    $("profile-auto").addEventListener("click", async () => {
      rememberProfile(null);
      $("profile-dialog").close();
      await loadFeatures();
    });
    bindSchedule();
    $("btn-plans").addEventListener("click", loadPlans);
    $("btn-auth-retry").addEventListener("click", () => loadAlerts());
    $("btn-auth-signin").addEventListener("click", async () => {
      try { await api("/api/auth/logout", { method: "POST", body: {} }); } catch (e) { /* ignore */ }
      signOutAndRestart();
    });
    $("btn-logout").addEventListener("click", async () => {
      try { await api("/api/auth/logout", { method: "POST", body: {} }); } catch (e) { /* ignore */ }
      signOutAndRestart();
    });
  }

  async function signOutAndRestart() {
    stopTimers(); state.session = null; state.status = null; state.caps = null; state.alerts = null; state.raw = null;
    state.features = null;
    $("auth-banner").classList.add("hidden");
    boot();
  }

  async function openVehicleChooser() {
    try {
      const r = await api("/api/vehicles");
      renderVehicles(r.vehicles);
      stopTimers();
      state.raw = null; state.alerts = null;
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
   * 5. Controls: capability-driven. Only actions the server lists as available get a button.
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
    markAct(b, action);
    b.addEventListener("click", () => {
      const params = extraParams ? extraParams() : undefined;
      if (params !== null) sendCommand(action, info, params);   // null: the form is not complete
    });
    container.appendChild(b);
    return null;
  }
  // Manual start: fan speed from the main picker; airflow, air source and compressor from More climate controls.
  function manualParams() {
    const p = climateParams();
    if (state.fan !== null) p.fan_speed = state.fan;
    if ($("airflow-mode").value) p.blowing_mode = parseInt($("airflow-mode").value, 10);
    if ($("circulation-mode").value) p.cycling_mode = parseInt($("circulation-mode").value, 10);
    p.compressor = $("compressor-on").checked;
    return p;
  }
  function climateParams() {
    return { temperature: state.temp, minutes: parseInt($("climate-minutes").value, 10) };
  }

  function renderControls() {
    const climate = $("climate-buttons"), body = $("body-buttons");
    climate.replaceChildren();
    body.replaceChildren();
    const ranges = (state.caps && state.caps.ranges) || {};
    const reasons = [];
    [["climate_temperature", "Apply temperature", () => ({ temperature: state.temp })],
     ["climate_manual", "Start manually", manualParams]]
      .forEach(([a, t, p]) => { const r = cmdButton(climate, a, t, p); if (r) reasons.push(r); });
    renderFan();
    if (!climate.children.length) addNote(climate, reasons[0] || "Remote climate is not available for this vehicle.");
    state.tempRange = ranges.ac_temperature_range || [18, 32];
    if (state.status) { renderClimate(state.status); renderAccess(state.status); }
    renderExtras();
  }

  // Charging schedule. The form starts from what the car reports and is sent only by its button.
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];   // bit 0 … bit 6
  // The car stores weekdays, so "every other day" is Mon, Wed, Fri, Sun (Sunday and Monday are both charged).
  const REPEATS = [["Once", 0], ["Every day", 127], ["Every other day", 85], ["Mon–Fri", 31]];
  function daysText(mask) {
    if (mask === 127) return "every day";
    return DAYS.filter((_, i) => mask & (1 << i)).join(", ");
  }
  function windowText(start, stop, untilSoc) {
    return start + (untilSoc ? " until the car's charge limit" : " to " + stop + (stop <= start ? " (next day)" : ""));
  }
  function savedSchedule(c) {
    if (!c.window_start || (!c.window_stop && !c.window_until_soc)) return null;
    const when = c.mode === "loop" && c.window_weekly ? ", " + daysText(c.window_weekly) : c.mode === "scheduled" ? ", once" : "";
    return windowText(c.window_start, c.window_stop, c.window_until_soc === true) + when +
      (c.mode === "free" ? " (not in use: the car charges whenever plugged in)" : "");
  }
  function scheduleParams() {
    const start = $("sched-start").value, stop = $("sched-stop").value, soc = $("sched-end").value === "soc";
    if (!start || (!soc && !stop)) { toast(soc ? "Choose a start time first." : "Choose a start and a stop time first."); return null; }
    if (!soc && start === stop) { toast("Start and stop must be different times."); return null; }
    const p = { start: start.slice(0, 5), weekly: state.days, until_soc: soc };
    if (!soc) p.stop = stop.slice(0, 5);
    return p;
  }
  function scheduleText(p) {
    return "Charge " + windowText(p.start, p.stop, p.until_soc) + ", " +
      (p.weekly ? "repeating " + daysText(p.weekly) : "one time only") + ". Philippine car time.";
  }
  function renderSchedule() {
    const c = state.status && state.status.charging;
    const saved = c ? savedSchedule(c) : null;
    $("sched-now").textContent = saved || "No saved times reported";
    if (saved && !state.schedTouched) {
      $("sched-start").value = c.window_start;
      $("sched-stop").value = c.window_until_soc ? "" : c.window_stop;
      $("sched-end").value = c.window_until_soc ? "soc" : "time";
      state.days = c.mode === "scheduled" ? 0 : c.window_weekly || 0;
    }
    const info = action("charge_schedule");
    $("sched-form").classList.toggle("hidden", !info || info.state !== "available");
    const box = $("sched-buttons");
    box.replaceChildren();
    const reason = cmdButton(box, "charge_schedule", "Save schedule to car", scheduleParams);
    if (reason) addNote(box, reason);
    renderScheduleForm();
  }
  function renderScheduleForm() {
    const soc = $("sched-end").value === "soc";
    $("sched-stop-label").classList.toggle("hidden", soc);
    $("sched-days").querySelectorAll("button").forEach((b, i) => b.setAttribute("aria-pressed", String(Boolean(state.days & (1 << i)))));
    $("sched-repeat").querySelectorAll("button").forEach((b, i) => b.setAttribute("aria-pressed", String(state.days === REPEATS[i][1])));
    const start = $("sched-start").value, stop = $("sched-stop").value;
    $("sched-summary").textContent = !start || (!soc && !stop) ? "Choose the times. Then choose how often it repeats."
      : scheduleText({ start, stop, until_soc: soc, weekly: state.days });
  }
  function bindSchedule() {
    const touched = () => { state.schedTouched = true; renderScheduleForm(); };
    ["sched-start", "sched-stop", "sched-end"].forEach((id) => {
      $(id).addEventListener("input", touched);
      $(id).addEventListener("change", touched);
    });
    $("sched-repeat").replaceChildren(...REPEATS.map(([text, mask]) => {
      const b = el("button", null, text);
      b.type = "button";
      b.addEventListener("click", () => { state.days = mask; touched(); });
      return b;
    }));
    $("sched-days").replaceChildren(...DAYS.map((d, i) => {
      const b = el("button", null, d);
      b.type = "button";
      b.addEventListener("click", () => { state.days ^= 1 << i; touched(); });
      return b;
    }));
  }

  // Departure plans saved in the GAC app: one read when asked, display only.
  async function loadPlans() {
    const box = $("plans"), btn = $("btn-plans");
    btn.disabled = true;
    box.replaceChildren(el("p", "micro", "Reading…"));
    try {
      const r = await api("/api/vehicle/departure-plans");
      if (!r.available) box.replaceChildren(el("p", "micro", "Not available: " + r.reason));
      else if (!r.items.length) box.replaceChildren(el("p", "micro", "GAC reports no saved departure plans."));
      else {
        const dl = el("dl", "kv compact");
        kvRows(dl, r.items.map((p) => [p.name || "Plan", [p.leave_time, p.repeats === null ? null : p.repeats ? "repeating" : "once",
          p.active === null ? null : p.active ? "on" : "off"].filter(Boolean).join(" · ") || null]));
        box.replaceChildren(dl, el("p", "micro", "View only. Change plans in the GAC app."));
      }
    } catch (e) { box.replaceChildren(el("p", "micro", "Not available: " + e.message)); }
    btn.disabled = false;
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
      if (params && params.start !== undefined) {
        text += " " + scheduleText(params) + (params.weekly || params.until_soc ? "" : " If it is already past the start time, charging starts within about a minute.");
      }
      if (params && params.level !== undefined) text += params.level === 0 ? " Ventilation off." : ` Ventilation level ${params.level}.`;
      if (params && params.blowing_mode !== undefined) text += ` Airflow ${params.blowing_mode}.`;
      if (params && params.cycling_mode !== undefined) text += " " + (CIRCULATION[params.cycling_mode] || "Air source " + params.cycling_mode) + ".";
      if (params && params.compressor === false) text += " Fan only (compressor off).";
      $("confirm-text").textContent = text;
      $("confirm-warning").textContent = info.warning || "";
      $("confirm-warning").classList.toggle("hidden", !info.warning);
      d.returnValue = "";
      d.onclose = () => resolve(d.returnValue === "ok");
      if (typeof d.showModal === "function") d.showModal();
      else resolve(window.confirm(info.label + "? " + text));
    });
  }

  // Button activity: sending -> waiting (car has not answered) -> done | failed, then back to normal.
  // Phases follow real answers only: "done" needs the vehicle's own confirmation. Kept in state because
  // tiles are rebuilt on every refresh.
  const ACT_PHASES = ["sending", "waiting", "done", "failed"];
  function paintAct(el) {
    const phase = state.act && el.dataset.act.split(" ").includes(state.act.key) ? state.act.phase : null;
    ACT_PHASES.forEach((p) => el.classList.toggle("act-" + p, p === phase));
    if (phase === "sending" || phase === "waiting") el.setAttribute("aria-busy", "true");
    else el.removeAttribute("aria-busy");
  }
  function markAct(el, ...keys) { el.dataset.act = keys.join(" "); paintAct(el); }
  function setAct(key, phase) {
    clearTimeout(state.actTimer);
    state.act = phase ? { key, phase } : null;
    document.querySelectorAll("[data-act]").forEach(paintAct);
    if (phase === "done" || phase === "failed") state.actTimer = setTimeout(() => setAct(null, null), 3000);
  }
  // A tile shows both directions of its command (open/close, on/off).
  function actPair(action) {
    const m = /^(.*)_(on|off|open|close)$/.exec(action);
    if (!m) return [action];
    return m[2] === "on" || m[2] === "off" ? [m[1] + "_on", m[1] + "_off"] : [m[1] + "_open", m[1] + "_close"];
  }

  // Every command's answer is printed in the terminal panel by itself: sent, then the vehicle's result.
  function logCommand(label, text, cls) { line("command · " + label + ": " + text, cls); }

  async function sendCommand(action, info, params) {
    const signal = SIGNAL_RE.exec(action);
    const stopping = signal !== null && signal[2] === "off";
    const key = info.actKey || (params && params.level !== undefined ? action + ":" + params.level : action);
    if (state.act && state.act.phase === "sending") return;   // double tap
    // A stop never waits for an earlier command's confirmation.
    if (state.cmdTimer && !stopping) { toast("Another command is still in progress."); return; }
    if (info.confirm) { const ok = await confirmDialog(info, params); if (!ok) return; }
    cmdBox(info.label + ": sending to GAC…");
    setAct(key, "sending");
    try {
      const r = await api("/api/vehicle/commands", { method: "POST", body: { action, params, confirmed: info.confirm ? true : false } });
      cmdBox(info.label + ": " + r.message);
      toast(info.label + ": sent. Waiting for the vehicle.", true);
      logCommand(info.label, "accepted by GAC, waiting for the vehicle");
      clearTimeout(state.cmdTimer); state.cmdTimer = null; state.cmdSeq += 1;
      setAct(key, r.can_poll ? "waiting" : null);
      setSignal(action, !stopping);
      if (r.can_poll) pollCommand(r.command_id, info.label, 0, action, state.cmdSeq);
      else setTimeout(() => refresh(true), 8000);
    } catch (e) {
      setAct(key, "failed");
      cmdBox(info.label + ": " + e.message);
      logCommand(info.label, "not sent · " + e.message + (e.code ? " (" + e.code + ")" : ""), "err");
      toast(info.label + ": " + e.message);   // the status box is at the top of the page, often out of view
      state.cmdBoxTimer = setTimeout(() => cmdBox(""), 10000);
    }
  }

  function pollCommand(id, label, n, action, seq) {
    state.cmdTimer = setTimeout(async () => {
      try {
        const r = await api("/api/vehicle/commands/" + encodeURIComponent(id));
        if (seq !== state.cmdSeq) return;   // a newer command took over
        if (r.state === "executing" || r.state === "accepted") {
          cmdBox(label + ": the vehicle is executing…");
          if (n < 15) { pollCommand(id, label, n + 1, action, seq); return; }
        }
        state.cmdTimer = null;
        if (state.act) setAct(state.act.key, r.state === "succeeded" ? "done" : r.state === "failed" ? "failed" : null);
        cmdBox(label + ": " + (r.detail || r.state));
        logCommand(label, r.state + (r.code ? " · code " + r.code : "") + (r.detail ? " · " + r.detail : ""),
          r.state === "succeeded" ? "ok" : "err");
        if (r.state === "succeeded" && action === "charge_schedule") state.schedTouched = false;   // show the car's own times again
        if (r.state === "succeeded") toast(label + " confirmed by the vehicle.", true);
        else toast(label + ": " + (r.detail || r.state));
        if (r.state === "failed") setSignal(action, action.endsWith("_off"));   // it did not take effect
        setTimeout(() => refresh(true), 3000);
        state.cmdBoxTimer = setTimeout(() => cmdBox(""), 15000);
      } catch (e) {
        if (seq !== state.cmdSeq) return;
        setAct(null, null);   // the result is unknown, not a refusal
        state.cmdTimer = null;
        cmdBox(label + ": " + e.message);
        logCommand(label, "result check failed · " + e.message, "err");
        toast(label + ": " + e.message);
      }
    }, 6000);   // at most ~10 polls a minute, inside GAC's request budget
  }


  /* ==================================================================
   * Vehicle profile, Quick Controls, Seats, extra climate, charging, battery, sensors, registry.
   * Each button exists only when the server lists its action as available for this car.
   * ================================================================== */
  const CIRCULATION = { 1: "Recirculate", 2: "Fresh air" };
  const REG_GROUPS = [["vehicle", "Vehicle"], ["climate", "Climate"], ["seats", "Seats"], ["charging", "Charging"],
    ["battery", "Battery"], ["security", "Security"], ["environment", "Environment"]];
  const STATE_TEXT = {
    control_available: "Control", read_only: "Read only", supported: "Fitted", unsupported: "Unsupported",
    specification_unverified: "Unverified", unknown: "Unknown",
  };
  function feature(id) { return (state.features && state.features.features && state.features.features[id]) || null; }
  function action(name) { return (state.caps && state.caps.actions && state.caps.actions[name]) || null; }
  function option(value, text) {
    const o = document.createElement("option");
    o.value = value; o.textContent = text;
    return o;
  }
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function renderProfile() {
    const f = state.features;
    const p = f && f.profile;
    const badge = $("profile-badge");
    const selection = f ? f.selection : "none";
    $("profile-name").textContent = p ? p.model + " · " + p.variant.replace(/\s*\(Philippines\)$/, "") : "Select vehicle";
    badge.textContent = selection === "detected" ? "Detected" : selection === "manual" ? "Manual" : "Choose";
    badge.className = "badge-mini " + selection;
    $("btn-profile").title = f ? (selection === "manual" ? "Chosen by you on this device." : f.detection.message)
      : "Vehicle profiles unavailable.";
    const img = $("veh-img"), fallback = $("car-fallback");
    if (p && p.image) {
      img.onerror = () => { img.classList.add("hidden"); fallback.classList.remove("hidden"); };
      img.onload = () => { img.classList.remove("hidden"); fallback.classList.add("hidden"); };
      img.alt = "Illustration of a " + p.model + " " + p.variant;
      if (img.getAttribute("src") !== p.image) img.src = p.image;
      else if (img.complete && img.naturalWidth) { img.classList.remove("hidden"); fallback.classList.add("hidden"); }
    } else {
      img.classList.add("hidden");
      fallback.classList.remove("hidden");
    }
    setPill($("equipment-pill"), p ? (selection === "manual" ? "Manual" : "Detected") : "Not identified",
      p ? "accent" : "warn");
    const unverified = p ? Object.values(p.equipment).filter((e) => e.fitted === null).length : 0;
    $("equipment-verification").textContent = !f ? "Vehicle profiles unavailable."
      : !p ? f.detection.message
      : p.verification + (unverified ? ` ${unverified} item${unverified > 1 ? "s" : ""}: specification verification required.` : "");
  }

  function openProfileDialog() {
    const f = state.features;
    if (!f) { toast("Vehicle profiles unavailable."); return; }
    const current = f.profile && f.profile.id;
    $("profile-detect").textContent = f.detection.message;
    $("profile-options").replaceChildren(...f.profiles.map((p) => {
      const b = el("button", "profile-option");
      b.type = "button";
      b.setAttribute("aria-pressed", String(p.id === current));
      const img = el("img");
      img.src = p.image; img.alt = ""; img.width = 112; img.height = 49;
      const text = el("span");
      text.append(el("b", null, p.model + " · " + p.variant), el("small", null,
        p.body + (f.detection.profile === p.id ? " · detected" : f.detection.candidates.includes(p.id) ? " · matches the reported model" : "")));
      b.append(img, text);
      b.addEventListener("click", async () => {
        rememberProfile(p.id);
        $("profile-dialog").close();
        await loadFeatures();
      });
      return b;
    }));
    $("profile-dialog").showModal();
  }

  function stateBadge(st) { return el("span", "st st-" + st, STATE_TEXT[st] || st); }

  function renderExtras() {
    renderQuick();
    renderSeats();
    renderClimateMore();
    renderChargeControls();
    renderPrecondition();
    renderEnvironment();
    renderRegistry();
  }

  // Horn and flash: once started here, the same tile sends the matching stop command.
  // The car does not report either state, so this follows the commands sent, not a reading.
  const SIGNAL_RE = /^(horn|flash|sterilisation)_(on|off)$/;
  function setSignal(name, on) {
    const m = SIGNAL_RE.exec(name);
    if (!m) return;
    state.signal[m[1]] = on;
    renderQuick();
    if (state.status) renderModeTiles(state.status.climate);
  }
  function signalTile(iconName, label, text, onAction, reason) {
    const started = state.signal[SIGNAL_RE.exec(onAction)[1]] === true;
    if (!started) return accTile(iconName, label, text, null, onAction, reason);
    const tile = accTile(iconName, label, "Tap to stop", "warn", onAction.replace("_on", "_off"), reason);
    tile.classList.add("started");
    return tile;
  }

  function renderQuick() {
    const st = state.status;
    const body = st ? st.body : {};
    const lights = body.headlights_on !== null && body.headlights_on !== undefined ? body.headlights_on : body.lights_on;
    const hazard = feature("hazard"), locator = feature("locator");
    $("quick-grid").replaceChildren(
      signalTile("horn", "Horn", "Tap to sound", "horn_on", "Horn is not listed for this car."),
      signalTile("flash", "Flash lights", "Tap to flash", "flash_on", "Flash lights are not listed for this car."),
      accTile("alert", "Hazard lights", body.hazards_or_indicator_on === true ? "Indicators on" : "No remote command", null, null,
        hazard ? hazard.note : "No hazard-light command exists in the API."),
      accTile("lights", "Headlights", yn(lights, "On (read only)", "Off (read only)") || "Not reported", null, null,
        feature("headlights") ? feature("headlights").note : "Read only."),
      accTile("pin", "Locate", "Use Horn, Flash or Location", null, null,
        locator ? locator.note : "No locator command in the API."),
      accTile("lock", "Anti-theft", st && st.security ? yn(st.security.anti_theft_on, "Armed", "Off") || "Not reported" : null, null),
    );
  }

  function renderSeats() {
    const list = $("seat-list");
    const ranges = (state.caps && state.caps.ranges) || {};
    const seats = (state.status && state.status.seats) || [];
    const names = { 1: "Driver seat", 2: "Front passenger", 3: "Rear left", 4: "Rear right" };
    const rows = [];
    const missing = [];
    [1, 2, 3, 4].forEach((n) => {
      const name = "seat_" + n + "_ventilation";
      const info = action(name);
      if (!info || info.state !== "available") { missing.push(names[n]); return; }
      const levels = [0, ...(ranges[name + "_levels"] || [])];
      const now = seats.find((x) => x.position === n);
      const level = now ? (now.ventilation_on === false ? 0 : now.ventilation_level) : null;
      const li = el("li");
      li.append(el("span", null, names[n] + " ventilation"));
      const seg = el("div", "segmented");
      seg.setAttribute("role", "group");
      seg.setAttribute("aria-label", names[n] + " ventilation level");
      levels.forEach((lv) => {
        const b = el("button", null, lv === 0 ? "Off" : String(lv));
        b.type = "button";
        b.setAttribute("aria-pressed", String(level === lv));
        markAct(b, name + ":" + lv);
        b.addEventListener("click", () => sendCommand(name, info, { level: lv }));
        seg.append(b);
      });
      li.append(seg, el("small", null, level === null || level === undefined ? "Current level not reported" : "Reported: " + (level === 0 ? "off" : "level " + level)));
      rows.push(li);
    });
    if (!rows.length) rows.push(el("li", "na", state.caps ? "No seat is listed as remotely controllable for this car." : "Capability list unavailable."));
    list.replaceChildren(...rows);
    const notes = [];
    if (missing.length && rows.length) notes.push(missing.join(", ") + ": not remotely controllable on this car.");
    const heat = feature("seat_1_heating"), massage = feature("massage");
    if (heat) notes.push("Seat heating: " + (STATE_TEXT[heat.state] || heat.state).toLowerCase() + " — " + heat.note);
    if (massage && massage.state !== "unsupported") notes.push("Massage: " + (STATE_TEXT[massage.state] || massage.state).toLowerCase() + " (no remote command).");
    $("seat-note").textContent = notes.join(" ") || "Only seats the car lists as remotely controllable get buttons.";
  }

  function renderClimateMore() {
    const ranges = (state.caps && state.caps.ranges) || {};
    const fill = (sel, codes, label) => {
      const keep = sel.value;
      sel.replaceChildren(option("", "Unchanged"), ...codes.map((c) => option(String(c), label(c))));
      if (codes.map(String).includes(keep)) sel.value = keep;
      sel.closest("label").classList.toggle("hidden", codes.length === 0);
    };
    fill($("airflow-mode"), ranges.blowing_modes || [], (c) => "Outlet " + c);
    fill($("circulation-mode"), ranges.cycling_modes || [], (c) => CIRCULATION[c] || "Mode " + c + " (no visible effect on UT)");
    const box = $("climate-more-buttons");
    box.replaceChildren();
    const reasons = [];
    [["ventilate_on", "Ventilate cabin"], ["ventilate_off", "Stop ventilating"]]
      .forEach(([a, t, p]) => { const r = cmdButton(box, a, t, p); if (r) reasons.push(r); });
    if (!box.children.length) addNote(box, reasons[0] || "No extra climate controls are listed for this car.");
  }

  function renderChargeControls() {
    const box = $("charge-buttons");
    box.replaceChildren();
    const reasons = [];
    [["charge_now", "Charge now"], ["charge_resume", "Resume schedule"], ["charger_unlock", "Unlock connector"]]
      .forEach(([a, t]) => { const r = cmdButton(box, a, t); if (r) reasons.push(r); });
    if (!box.children.length) addNote(box, reasons[0] || "No charging controls are listed for this car.");
    renderSchedule();
    const limit = feature("charge_current_limit");
    $("charge-limit-note").textContent = limit ? "Not available" : "Read-only";
    $("charge-limit-note").title = limit ? limit.note : "";
    const sched = feature("charge_schedule");
    $("charge-modes").textContent = (limit ? limit.note + " " : "") +
      (sched && sched.modes.length ? "Charging modes the car lists: " + sched.modes.join(", ") + "." : "");
  }

  function renderPrecondition() {
    const f = feature("precondition");
    const p = state.status && state.status.precondition;
    const MODE = { 0: "Cancelled", 1: "Start now", 2: "Once (scheduled)", 3: "Repeat (scheduled)" };
    kvRows($("kv-precondition"), [
      ["Supported", f ? STATE_TEXT[f.state] || f.state : null],
      ["Running", p ? yn(p.on, "Yes", "No") : null],
      ["Mode reported", p && p.mode !== null && p.mode !== undefined ? MODE[p.mode] || "Mode " + p.mode : null],
      ["Status code", p && p.status_code !== null && p.status_code !== undefined ? String(p.status_code) : "Not reported"],
      ["Modes the car lists", f && f.modes.length ? f.modes.map((m) => m.code + " " + m.label + (m.sendable ? "" : " (not sent)")).join(", ") : null],
    ]);
    const box = $("precondition-buttons");
    box.replaceChildren();
    const reasons = [];
    [["precondition_on", "Start preconditioning"], ["precondition_off", "Cancel"]]
      .forEach(([a, t]) => { const r = cmdButton(box, a, t); if (r) reasons.push(r); });
    if (!box.children.length) addNote(box, reasons[0] || "Battery preconditioning is not listed for this car.");
  }

  function renderEnvironment() {
    const sensors = (state.status && state.status.environment) || [];
    const pm = sensors.find((x) => x.id === "pm25");
    if (pm && pm.availability === "unsupported") {
      $("aq-value").textContent = "Unavailable";
      $("aq-value").classList.add("na");
      setPill($("aq-cat"), "No sensor", null);
      $("aq-marker").classList.add("hidden");
    }
    const purifier = feature("air_purifier");
    put($("aq-purifier"), purifier ? STATE_TEXT[purifier.state] || purifier.state : null);
    $("env-sensors").replaceChildren(...(sensors.length ? sensors.map((x) => {
      const li = el("li");
      const words = { fresh: "Fresh air", recirculate: "Recirculating" };
      const value = x.value === null || x.value === undefined ? null
        : typeof x.value === "boolean" ? (x.value ? "On" : "Off")
        : words[x.value] || String(x.value) + (x.unit ? " " + x.unit : "");
      li.append(el("span", null, x.label), el("span", "v" + (value ? "" : " na"),
        value || (x.availability === "unsupported" ? "Unavailable" : "Not reported")));
      li.append(el("small", null, x.error ? x.error : "Valid · " + (ago(x.updated_at) || "time unknown") + " · from the car's status report"));
      return li;
    }) : [el("li", "na", "No readings yet.")]));
  }

  function renderRegistry() {
    const f = state.features;
    const box = $("registry-groups");
    if (!f) { box.replaceChildren(el("p", "micro", "Capability registry unavailable.")); return; }
    const all = Object.entries(f.features);
    box.replaceChildren(...REG_GROUPS.map(([g, title]) => {
      const items = all.filter(([, x]) => x.group === g);
      const d = el("details");
      const sum = el("summary");
      sum.append(el("b", null, title));
      const n = items.filter(([, x]) => x.state === "control_available").length;
      sum.append(el("span", null, n ? n + " controllable" : items.length + " listed"));
      const ul = el("ul", "reg-list");
      items.forEach(([, x]) => {
        const li = el("li");
        li.append(el("span", null, x.label), stateBadge(x.state));
        const phys = x.physical.state === "not_applicable" ? "" :
          "Equipment: " + { fitted: "fitted", not_fitted: "not fitted", unverified: "specification verification required", unknown: "unknown" }[x.physical.state] +
          (x.physical.note ? " (" + x.physical.note + ")" : "") + ". ";
        const read = x.read.level === null ? "API read: not listed. " : "API read: " + x.read.state + ". ";
        li.append(el("small", null, phys + read + (x.note || "")));
        ul.append(li);
      });
      d.append(sum, ul);
      return d;
    }));
  }

  /* ==================================================================
   * 4. Probe terminal: read-only, allowlisted GET endpoints only.
   * Typed commands, quick commands and panel shortcuts all call runCommand().
   * The server already sanitizes the raw report; redact() is a second layer.
   * ================================================================== */
  const SECRET_KEY = /(vin|phone|mobile|token|cookie|secret|password|authorization|latitude|longitude|gps|coordinate|address|location)/i;
  const ARG_RE = /^[a-z0-9_.-]{1,40}$/i;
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
  const HELP = [
    ["help", "Show this command list"],
    ["status", "Vehicle status summary"],
    ["status --raw", "Normalised status as JSON"],
    ["raw", "The car's whole report, sanitized"],
    ["raw <accessor>", "One part of it, e.g. raw ev"],
    ["keys", "Accessors and the fields each holds"],
    ["find <text>", "Search the report, e.g. find trip"],
    ["charging", "State, power, voltage, current"],
    ["battery", "SOC, temperatures, 12 V, odometer"],
    ["climate", "Temperatures, A/C, fan, air"],
    ["tyres", "Tyre sensor readings"],
    ["alerts", "The car's alert list"],
    ["capabilities", "Remote actions and their state"],
    ["capabilities --raw", "The vehicle's own capability list"],
    ["diagnostics", "Connection health and last sync"],
    ["export", "Download a sanitized probe report"],
    ["clear", "Clear terminal output"],
  ];
  function helpOut() {
    const dl = document.createElement("dl");
    dl.className = "term-help";
    HELP.forEach(([c, d]) => {
      const wrap = document.createElement("div");
      const dt = document.createElement("dt"); dt.textContent = c;
      const dd = document.createElement("dd"); dd.textContent = d;
      wrap.append(dt, dd);
      dl.appendChild(wrap);
    });
    out(dl);
    line("Allowlisted GET requests only. No shell, no URLs, no login, no vehicle controls.", "term-muted");
  }

  const READ_FIELDS = {
    charging: [
      ["State", (s) => s.charging.state && (CHARGE_TEXT[s.charging.state] || s.charging.state)],
      ["Power", (s) => num(s.charging.power_kw, "kW", 1)],
      ["Voltage", (s) => num(s.charging.voltage_v, "V", 0)],
      ["Current", (s) => num(s.charging.current_a, "A", 1)],
      ["Time remaining", (s) => minutesText(s.charging.estimated_minutes_remaining)],
      ["Plugged in", (s) => yn(s.charging.plugged_in, "yes", "no")],
      ["Schedule mode", (s) => MODE_TEXT[s.charging.mode] || null],
      ["Saved times", (s) => savedSchedule(s.charging)],
      ["Charge type (AC/DC)", () => null],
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
      ["Auto", (s) => yn(s.climate.auto, "on", "off")],
      ["Fan strength", (s) => num(s.climate.fan_strength)],
      ["PM2.5", (s) => num(s.climate.pm25, "µg/m³", 0)],
      ["Air circulation", (s) => s.climate.recirculation],
      ["Blowing mode code", (s) => s.climate.blowing_mode_code],
    ],
  };

  async function getRaw() {
    state.raw = await api("/api/vehicle/raw");
    return state.raw;
  }

  // Walks the sanitized report and returns [path, value] pairs whose key or value contains needle.
  function findIn(value, needle, path, hits) {
    if (hits.length >= 60) return hits;
    if (Array.isArray(value)) {
      value.forEach((v, i) => findIn(v, needle, path + "[" + i + "]", hits));
    } else if (value && typeof value === "object") {
      Object.entries(value).forEach(([k, v]) => {
        const p = path ? path + "." + k : k;
        if (k.toLowerCase().includes(needle) && (v === null || typeof v !== "object")) hits.push([p, v]);
        else if (k.toLowerCase().includes(needle)) hits.push([p, Array.isArray(v) ? "[" + v.length + " items]" : "{…}"]);
        findIn(v, needle, p, hits);
      });
    } else if (value !== null && value !== undefined && String(value).toLowerCase().includes(needle)) {
      if (!hits.some(([p]) => p === path)) hits.push([path, value]);
    }
    return hits;
  }

  async function runCommand(raw) {
    const command = String(raw || "").trim();
    if (!command) return;
    const parts = command.split(/\s+/);
    const name = parts[0].toLowerCase();
    const args = parts.slice(1);
    if (name === "clear" && !args.length) { $("terminal-output").replaceChildren(); return; }
    line("gac-probe@aion-ph:~$ " + command, "term-cmd");
    if (args.length > 1 || (args.length === 1 && !ARG_RE.test(args[0]))) {
      line("Too many or invalid arguments. Type help.", "term-err");
      return;
    }
    const arg = args[0] ? args[0].toLowerCase() : null;
    try {
      switch (name) {
        case "help": if (arg) break; helpOut(); return;
        case "export": if (arg) break; await exportReport(); return;
        case "raw": await cmdRaw(arg); return;
        case "keys": if (arg) break; await cmdKeys(); return;
        case "find":
          if (!arg || arg.length < 2) { line("Usage: find <text> (two characters or more).", "term-err"); return; }
          await cmdFind(arg); return;
        case "alerts": if (arg) break; await cmdAlerts(); return;
        case "capabilities":
          if (arg && arg !== "--raw") break;
          await cmdCapabilities(arg === "--raw"); return;
        case "diagnostics": {
          if (arg) break;
          const data = await api("/api/diagnostics");
          line("Connection diagnostics read.", "term-ok");
          tableOut([
            ["GAC account", data.signed_in ? "signed in" : "signed out"],
            ["API session", data.gac_session.access_token_valid ? "active" : null],
            ["Last successful sync", ago(data.last_ok_at)],
            ["Last error", data.last_error],
            ["Capability list", data.capability_source],
          ]);
          return;
        }
        case "status":
          if (arg && arg !== "--raw") break;
          if (arg === "--raw") { line("status --raw · normalised JSON", "term-ok"); jsonOut(redact(await api("/api/vehicle/status"))); return; }
          summarise("status", await api("/api/vehicle/status")); return;
        case "charging": case "battery": case "climate": case "tyres":
          if (arg) break;
          summarise(name, await api("/api/vehicle/status")); return;
        default: break;
      }
      line("Unknown command or arguments. Type help.", "term-err");
    } catch (e) {
      line("Failed: " + e.message, "term-err");
    }
  }

  async function cmdRaw(arg) {
    line("Reading the car's last report…", "term-muted");
    const r = await getRaw();
    const report = r.report || {};
    if (!arg) {
      line("raw · " + Object.keys(report).length + " accessors · " + r.note, "term-ok");
      jsonOut(report);
      return;
    }
    const key = Object.keys(report).find((k) => k.toLowerCase() === arg)
      || Object.keys(report).find((k) => k.toLowerCase().startsWith(arg));
    if (!key) { line("No accessor named " + arg + ". Type keys for the list.", "term-err"); return; }
    line("raw " + key, "term-ok");
    jsonOut(report[key]);
  }

  async function cmdKeys() {
    const r = await getRaw();
    line("keys · " + r.outline.length + " accessors in the car's report (" + (r.model || "vehicle") + ")", "term-ok");
    tableOut(r.outline.map((o) => [o.accessor + (o.items > 1 ? " ×" + o.items : ""), o.fields.join(", ") || "(no fields)"]));
    line("Read one with raw <accessor>. Field names are GAC's own.", "term-muted");
  }

  async function cmdFind(needle) {
    const r = state.raw || await getRaw();
    const hits = findIn(r.report || {}, needle, "", []);
    if (!hits.length) { line("No key or value contains \"" + needle + "\" in this report.", "term-na"); return; }
    line("find " + needle + " · " + hits.length + (hits.length >= 60 ? "+" : "") + " matches", "term-ok");
    tableOut(hits.map(([p, v]) => [p, typeof v === "object" ? JSON.stringify(v) : v]));
  }

  async function cmdAlerts() {
    const a = await loadAlerts();
    if (!a.available) { line("Alert list unavailable: " + (a.reason || "no reply"), "term-na"); return; }
    if (!a.items.length) { line("The car reports no alerts.", "term-ok"); return; }
    line(a.items.length + " alerts (newest first)", "term-ok");
    tableOut(a.items.map((x) => [
      x.time ? new Date(x.time).toLocaleString() : "time unknown",
      [x.title, x.message, x.code].filter(Boolean).join(" · "),
    ]));
  }

  async function cmdCapabilities(raw) {
    if (raw) {
      const c = await api("/api/vehicle/raw/capabilities");
      if (!c.available) { line("The vehicle's capability list has not been read.", "term-na"); return; }
      line("capabilities --raw · the vehicle's own list, sanitized", "term-ok");
      jsonOut(c.capabilities);
      return;
    }
    const c = await api("/api/vehicle/capabilities");
    line("Remote actions this cockpit offers", "term-ok");
    tableOut(Object.entries(c.actions || {}).map(([k, v]) => [k, v.state + " · " + v.reason]));
    line("Features listed by the vehicle", "term-ok");
    tableOut(Object.entries(c.features || {}).map(([k, v]) => [k, typeof v === "object" ? JSON.stringify(v) : v]));
  }

  function summarise(name, data) {
    const st = data;
    if (name === "tyres") {
      if (st.tyres.supported === "unsupported") { line("Tyre readings are not reported for this model.", "term-na"); return; }
      if (!st.tyres.items.length) { line("No tyre readings in this response.", "term-na"); return; }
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
          ["Tyre pressure", st.tyres.supported === "unsupported" ? "not reported for this model" : st.tyres.items.length ? "reported" : null],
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
      results.raw_report = redact(await getRaw());
      results.raw_capabilities = redact(await api("/api/vehicle/raw/capabilities"));
      results.alerts = redact(await loadAlerts());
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
      $("expand-icon").setAttribute("href", expanded ? "#i-collapse" : "#i-expand");
      $("terminal-expand").setAttribute("aria-label", expanded ? "Collapse terminal" : "Expand terminal");
      $("terminal-expand").setAttribute("aria-expanded", String(expanded));
    });
    document.querySelectorAll("[data-cmd]").forEach((button) => {
      button.addEventListener("click", () => runCommand(button.dataset.cmd));
    });
    line("Probe ready. Type help, or try keys then find trip.", "term-muted");
  }

  /* ==================================================================
   * Start
   * ================================================================== */
  wireSignIn();
  onlineState();
  if (window.matchMedia) {
    const mq = window.matchMedia("(prefers-color-scheme: light)");
    if (mq.addEventListener) mq.addEventListener("change", () => { if (storedTheme() === "auto") applyTheme("auto"); });
  }
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {}));
  }
  boot();
})();
