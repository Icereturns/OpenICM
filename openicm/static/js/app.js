/* OpenICM Frontend Application */
let ws = null;
let activeTab = 'dashboard';
let liveChart = null;
let bmsCellChart = null;
let tariffChart = null;
let historyChart = null;
let dayHourlyChart = null;
let tempHistoryChart = null;
let scheduleSlots = [];
let cachedTariffRates = [];
let cachedPresets = {};
let currentSettings = null;
let currentHistoryPeriod = 'daily';
let currentHistoryDays = 30;
let currentHistoryRange = { start: '', end: '' };
let currentHistoryItems = [];
let currentHistoryChartType = localStorage.getItem('openicm_hist_chart') || 'bar';
let currentHistoryMetric = 'energy';
let currentDayMetric = 'power';
let tempToggles = { inv: true, pi: true, batt: true };
let tempInvMode = 'avg';
let selectedAutoMode = 'scheduled';
let _historyLoadSeq = 0;
let _battMetaStates = ['Idle'];
let _battMetaIdx = 0;
let _battMetaFadeTimer = null;
let _pvMetaStates = ['Max 11.0 kW'];
let _pvMetaIdx = 0;
let _pvMetaFadeTimer = null;
let latestStatusData = null;
let tempUnit = (localStorage.getItem('openicm_temp_unit') || 'C').toUpperCase() === 'F' ? 'F' : 'C';

function tempUnitLabel() {
  return tempUnit === 'F' ? '°F' : '°C';
}

function toDisplayTemp(c) {
  const n = Number(c);
  if (!Number.isFinite(n)) return 0;
  return tempUnit === 'F' ? (n * 9 / 5 + 32) : n;
}

function fmtTemp(c, decimals = 1) {
  return `${toDisplayTemp(c).toFixed(decimals)} ${tempUnitLabel()}`;
}

function formatAlarmSource(inverterId, shortForm = false) {
  const id = Number(inverterId || 0);
  if (id < 0) return shortForm ? `Bat ${Math.abs(id)}` : `Battery ${Math.abs(id)}`;
  return shortForm ? `Inv ${id}` : `Inverter ${id}`;
}
let trendHours = Math.max(1, Math.min(24, parseInt(localStorage.getItem('openicm_trend_hours') || '24', 10) || 24));
let livePanOffsetHrs = 0; // 0 = pinned to latest; >0 = hours back from latest end
let cachedLiveTrends = [];
let dayWindowHours = Math.max(1, Math.min(24, parseInt(localStorage.getItem('openicm_day_window_hours') || '24', 10) || 24));
let dayStartHour = 0;
let cachedDayDetail = null;
let cachedDayTrends = [];
let hiddenTrendSeries = JSON.parse(localStorage.getItem('openicm_hidden_trends') || '{}');
let selectedInverterId = 1;
let selectedBmsPackId = 1;
let latestTelemetry = null;
let latestBms = null;
let fleetConfig = [];
let bmsPacksConfig = [];
let isDevMode = false;
let syncedParamSnapshot = null;
let lastTariffTooltip = 'Automation status';
let hardwareCatalog = null;
let activeModelId = 'mks_5k';
let activeModelSpec = null;
let modalFilterFamily = null;
let currentUser = { id: 0, username: 'Open Access', role: 'admin' };
let authEnabled = false;

const MOON_SVG = '<svg class="ui-ico" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" fill="#c7d2fe" stroke="#4f46e5" stroke-width="1.8" stroke-linejoin="round"/></svg> Dark';
const SUN_SVG = '<svg class="ui-ico" viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="4.5" fill="#fbbf24" stroke="#d97706" stroke-width="1.8"/><g stroke="#f59e0b" stroke-width="2" stroke-linecap="round"><line x1="12" y1="2.5" x2="12" y2="5"/><line x1="12" y1="19" x2="12" y2="21.5"/><line x1="2.5" y1="12" x2="5" y2="12"/><line x1="19" y1="12" x2="21.5" y2="12"/><line x1="5.3" y1="5.3" x2="7.1" y2="7.1"/><line x1="16.9" y1="16.9" x2="18.7" y2="18.7"/><line x1="18.7" y1="5.3" x2="16.9" y2="7.1"/><line x1="7.1" y1="16.9" x2="5.3" y2="18.7"/></g></svg> Light';
const BOLT_SVG = '<svg class="slot-bolt" viewBox="0 0 24 24" fill="none" aria-hidden="true"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" fill="#f59e0b" stroke="#b45309" stroke-width="1.6" stroke-linejoin="round"/></svg>';

let _reducedMotion = false;
function applyChartAnimationPref(reduced) {
  _reducedMotion = !!reduced;
  // Never overwrite Chart.defaults.animation directly (breaks Chart.js 4 internal descriptors);
  // per-chart animation config with explicit types is applied safely inside createChartSafe().
}

function toggleReducedMotion(checked) {
  localStorage.setItem('openicm_reduced_motion', checked ? '1' : '0');
  applyChartAnimationPref(checked);
  showToast(checked ? 'Reduced Motion enabled (Pi Kiosk mode)' : 'Smooth chart animations enabled');
}

function toggleForceScrollDock(checked) {
  localStorage.setItem('openicm_force_scroll', checked ? '1' : '0');
  document.body.classList.toggle('force-scroll-dock', checked);
}

function $(id) { return document.getElementById(id); }

function getChartTheme() {
  const dark = document.body.classList.contains('theme-dark');
  return {
    text: dark ? '#cbd5e1' : '#334155',
    tick: dark ? '#94a3b8' : '#475569',
    grid: dark ? 'rgba(148,163,184,0.12)' : 'rgba(15,23,42,0.08)',
    loadColor: dark ? '#a78bfa' : '#7c3aed',
  };
}

function createChartSafe(canvasId, config) {
  const canvas = $(canvasId);
  if (!canvas) return null;
  const existing = (window.Chart && typeof Chart.getChart === 'function') ? Chart.getChart(canvas) : null;
  if (existing) {
    try {
      if (window.Chart && Chart.animator) Chart.animator.stop(existing);
      existing.destroy();
    } catch (_) {}
  }
  canvas.style.width = '';
  canvas.style.height = '';
  config.options = config.options || {};
  // Explicitly specify animation types ('color'/'number') so Chart.js 4 NEVER falls back to
  // Ds[typeof null] === undefined ("this._fn is not a function") when datasets contain gaps/nulls!
  if (_reducedMotion) {
    config.options.animation = false;
    config.options.animations = false;
  } else {
    config.options.animation = { duration: 260, easing: 'easeOutQuart' };
    config.options.animations = {
      colors: { type: 'color', duration: 200 },
      x: { type: 'number', duration: 260 },
      y: { type: 'number', duration: 260 },
    };
  }
  const ctx = canvas.getContext('2d');
  return new Chart(ctx, config);
}

function applyTheme(dark) {
  document.body.classList.toggle('theme-dark', dark);
  $('themeToggleBtn').innerHTML = dark ? SUN_SVG : MOON_SVG;
  localStorage.setItem('openicm_theme', dark ? 'dark' : 'light');
  // Re-render visible charts cleanly in-place (never destroy without rebuilding!)
  requestAnimationFrame(() => {
    if (activeTab === 'dashboard' && cachedLiveTrends.length) renderLiveTrendChart();
    if (activeTab === 'bms' && latestBms) renderBmsPanel(latestBms);
    if (activeTab === 'schedule' && cachedTariffRates.length) loadTariffRates();
    if (activeTab === 'history') {
      if (currentHistoryItems.length) {
        renderHistoryChart();
        renderTempHistoryChart();
      }
      if (cachedDayDetail) renderDayDetailChart();
    }
  });
}

function toggleTheme() {
  applyTheme(!document.body.classList.contains('theme-dark'));
}

function showToast(msg, isError = false) {
  const el = $('toast');
  el.textContent = msg;
  el.style.background = isError ? '#b91c1c' : '#1e40af';
  el.classList.remove('hidden');
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.add('hidden'), 3500);
}

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

function switchTab(tabName) {
  if (currentUser && currentUser.role === 'viewer' && tabName !== 'dashboard') {
    return;
  }
  activeTab = tabName;
  document.querySelectorAll('.nav-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === tabName));
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.toggle('active', p.id === `tab-${tabName}`));
  if (tabName === 'dashboard') {
    if (latestTelemetry) renderDashboardInverterCards(latestTelemetry);
    loadLiveTrends();
  }
  if (tabName === 'bms' && latestBms !== null) { renderBmsPanel(latestBms); }
  if (tabName === 'schedule') { loadSchedule(); loadTariffRates(); }
  if (tabName === 'history') {
    requestAnimationFrame(() => loadHistory(currentHistoryPeriod, currentHistoryDays || 30));
  }
  if (tabName === 'inverters') {
    if (latestTelemetry) {
      renderInverterDeepDive(latestTelemetry);
      syncParamControlsFromTelemetry(latestTelemetry);
    }
    loadAlarmsAndLogs();
  }
  if (tabName === 'settings') { loadSettings(); }
}

function openHelpAbout() {
  switchTab('settings');
  setTimeout(() => {
    const el = $('helpAboutCard');
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, 80);
}

// ---------- Touch-Friendly Floating Scroll Controls ----------
let _holdScrollTimer = null;
let _holdScrollInterval = null;

function scrollPageTop() {
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function scrollPageBy(viewportFraction) {
  const delta = Math.round(window.innerHeight * viewportFraction);
  window.scrollBy({ top: delta, behavior: 'smooth' });
}

function startHoldScroll(dir) {
  stopHoldScroll();
  _holdScrollTimer = setTimeout(() => {
    _holdScrollInterval = setInterval(() => {
      window.scrollBy({ top: dir * 60, behavior: 'auto' });
    }, 35);
  }, 300);
}

function stopHoldScroll() {
  if (_holdScrollTimer) { clearTimeout(_holdScrollTimer); _holdScrollTimer = null; }
  if (_holdScrollInterval) { clearInterval(_holdScrollInterval); _holdScrollInterval = null; }
}

document.querySelectorAll('.nav-btn').forEach(btn => {
  btn.addEventListener('click', () => switchTab(btn.dataset.tab));
});

// ---------- Live WebSocket & Status ----------
function connectWS() {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  ws = new WebSocket(`${proto}//${location.host}/ws/live`);
  ws.onopen = () => {
    $('connDot').classList.add('online');
  };
  ws.onmessage = (ev) => {
    try {
      renderStatus(JSON.parse(ev.data));
    } catch (e) { console.error(e); }
  };
  ws.onclose = () => {
    $('connDot').classList.remove('online');
    setTimeout(connectWS, 3000);
  };
}

function renderStatus(data) {
  latestStatusData = data;
  isDevMode = !!data.dev_mode;
  $('siteName').textContent = data.site_name || 'OpenICM';
  if (data.version && $('aboutVersion')) {
    $('aboutVersion').textContent = `v${data.version}`;
  }
  const tzAbbr = data.timezone_abbr ? ` ${data.timezone_abbr}` : '';
  $('pillClock').textContent = `${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}${tzAbbr}`;
  renderBleStatus(data.ble_status);
  renderGithubUpdateBanner(data.github_update);

  const tel = data.telemetry;
  if (!tel) return;
  latestTelemetry = tel;

  const onlineCount = (tel.inverters || []).filter(i => i.connected).length;
  const totalCount = (tel.inverters || []).length;
  $('subStatus').textContent = `${onlineCount}/${totalCount} Online · Updated ${tel.timestamp.slice(11, 19)}`;
  $('pillMode').textContent = tel.system_mode || '--';

  // Tariff / Automation Control Pill (with disabled grey-out + descriptive tooltip)
  const tPill = $('pillTariff');
  const autoOn = data.automation_enabled !== false;
  const dec = data.decision || {};
  if (data.override) {
    tPill.classList.remove('pill-disabled');
    tPill.textContent = `Override: ${data.override.output_mode}`;
    lastTariffTooltip = `Manual override active (${data.override.output_mode} / ${data.override.charger_mode}) until ${data.override.expires_at}`;
  } else if (!autoOn || dec.source === 'disabled') {
    tPill.classList.add('pill-disabled');
    tPill.textContent = 'Control: Disabled';
    lastTariffTooltip = 'Control disabled: Enable Automation Engine is unticked in Schedule & Tariffs.';
  } else if (data.current_tariff && String(dec.source || '').startsWith('tariff')) {
    tPill.classList.remove('pill-disabled');
    tPill.textContent = `${Number(data.current_tariff.unit_rate_pence).toFixed(2)} ${data.tariff_unit || 'p/kWh'}`;
    lastTariffTooltip = `Automation enabled: Using live dynamic tariff (${Number(data.current_tariff.unit_rate_pence).toFixed(2)} ${data.tariff_unit || 'p/kWh'}) — ${dec.reason || ''}`;
  } else {
    tPill.classList.remove('pill-disabled');
    tPill.textContent = data.current_tariff
      ? `Schedule (${Number(data.current_tariff.unit_rate_pence).toFixed(1)}p)`
      : 'Tariff: Schedule';
    lastTariffTooltip = `Automation enabled: Currently using the 48 half-hour static schedule (${dec.reason || 'Active'}).`;
  }
  tPill.title = lastTariffTooltip;

  // KPIs + GPU-accelerated pastel utilization bars (computed from actual per-inverter datasheet specs!)
  const connectedInvs = (tel.inverters || []).filter(i => i.connected);
  const specInvs = connectedInvs.length ? connectedInvs : (tel.inverters || []);

  // 1. Solar PV (sum of each inverter's max_pv_w, e.g. 11,000 W = 2x 5.5 kW MPPTs on MKS2-11000)
  const pvMaxW = specInvs.reduce((s, i) => s + (i.max_pv_w || 11000), 0) || 11000;
  const pvPct = Math.max(0, Math.min(100, (tel.total_pv_w / pvMaxW) * 100));
  $('kpiPvW').textContent = `${Math.round(tel.total_pv_w)} W`;
  $('kpiPvPct').textContent = `${pvPct.toFixed(0)}%`;
  const ts = data.today_solar || {};
  const peakTodayW = Math.max(Number(ts.peak_pv_w || 0), Number(tel.total_pv_w || 0));
  const peakStr = peakTodayW >= 1000 ? `${(peakTodayW / 1000).toFixed(2)} kW` : `${Math.round(peakTodayW)} W`;
  const todayKwhStr = `${Number(ts.pv_kwh || 0).toFixed(1)} kWh`;
  _pvMetaStates = [
    `Max ${(pvMaxW / 1000).toFixed(1)} kW`,
    `Peak today: ${peakStr}`,
    `Today: ${todayKwhStr}`,
  ];
  if (_pvMetaIdx >= _pvMetaStates.length) _pvMetaIdx = 0;
  const pvMetaEl = $('kpiPvMeta');
  if (pvMetaEl && !pvMetaEl.classList.contains('meta-fade-out')) {
    pvMetaEl.textContent = _pvMetaStates[_pvMetaIdx] || _pvMetaStates[0];
  }
  const pvSide = $('kpiPvSideCol');
  if (pvSide) {
    const pvUnits = (tel.inverters || []).slice(0, 9);
    pvSide.classList.toggle('kpi-side-multi', pvUnits.length > 3);
    pvSide.classList.toggle('kpi-side-cols-2', pvUnits.length > 3 && pvUnits.length <= 6);
    pvSide.classList.toggle('kpi-side-cols-3', pvUnits.length > 6);
    pvSide.innerHTML = pvUnits.map(i =>
      `<div class="kpi-side-item"><span class="kpi-side-label">Inv ${i.inverter_id}</span><strong>${Math.round(i.total_pv_watts || 0)} W</strong></div>`
    ).join('') || '<div class="kpi-side-item"><span class="kpi-side-label">Inv 1</span><strong>0 W</strong></div>';
  }
  setKpiBar('kpiPvBar', pvPct, getPvBarColor(pvPct));

  // 2. Battery SOC (Inverse color scheme: <=10% red, 10-25% orange, 25-50% amber, 50-100% green)
  const waitingForCycle = !!(data.soc_method && data.soc_method.waiting_for_cycle);
  const socPct = Math.max(0, Math.min(100, Number(tel.battery_soc || 0)));
  const battSocEl = $('kpiBattSoc');
  if (waitingForCycle) {
    battSocEl.textContent = 'Waiting for full charge/discharge cycle';
    battSocEl.classList.add('kpi-value-waiting');
    setKpiBar('kpiBattBar', 0, 'rgba(245, 158, 11, 0.16)');
  } else {
    battSocEl.textContent = `${socPct.toFixed(0)}%`;
    battSocEl.classList.remove('kpi-value-waiting');
    setKpiBar('kpiBattBar', socPct, getBatteryBarColor(socPct));
  }
  const battSign = tel.total_battery_w > 0 ? '+' : '';
  const battState = tel.total_battery_w > 40 ? 'Charging' : tel.total_battery_w < -40 ? 'Discharging' : 'Idle';

  // Breathing Battery Status Indicator:
  // Alternates "Discharging" <-> "XXX Ah remaining" (and "Learning" while Auto/Hybrid is still learning)
  // and "Charging" <-> "XXX Ah to go" (and "Learning" while still learning).
  // ONLY active when backed by calculated/learned Ah (Amber) or live RS485/BLE BMS (Green).
  const socInfo = data.soc_method || {};
  const bmsBank = data.bms || latestBms;
  let remAh = null;
  let capAh = null;
  if (socInfo.mode === 'rs485' && bmsBank && bmsBank.connected_count > 0 && Number(bmsBank.total_capacity_ah || 0) > 0) {
    remAh = Number(bmsBank.total_remaining_ah || 0);
    capAh = Number(bmsBank.total_capacity_ah || 0);
  } else if (socInfo.mode === 'coulomb' && !socInfo.waiting_for_cycle && Number(socInfo.effective_capacity_ah || 0) > 0) {
    remAh = Number(socInfo.remaining_ah || 0);
    capAh = Number(socInfo.effective_capacity_ah || 0);
  }
  const states = [battState];
  if (remAh !== null && capAh !== null) {
    if (battState === 'Discharging') {
      states.push(`${Math.max(0, Math.round(remAh))} Ah remaining`);
    } else if (battState === 'Charging') {
      states.push(`${Math.max(0, Math.round(capAh - remAh))} Ah to go`);
    }
  }
  if (socInfo.is_learning) {
    states.push('Learning');
  }
  _battMetaStates = states;
  if (_battMetaIdx >= _battMetaStates.length) _battMetaIdx = 0;
  const metaEl = $('kpiBattMeta');
  if (metaEl && !metaEl.classList.contains('meta-fade-out')) {
    metaEl.textContent = _battMetaStates[_battMetaIdx] || battState;
  }
  $('kpiBattV').textContent = `${tel.battery_voltage.toFixed(1)} V`;
  $('kpiBattA').textContent = `${tel.battery_amps > 0 ? '+' : ''}${tel.battery_amps.toFixed(1)} A`;
  $('kpiBattW').textContent = `${battSign}${Math.round(tel.total_battery_w)} W`;

  // 3. Grid Watts (sum of each inverter's rated_ac_w, e.g. 11,000 W on MKS2-11000)
  const gridMaxW = specInvs.reduce((s, i) => s + (i.rated_ac_w || 11000), 0) || 11000;
  const gridPct = Math.max(0, Math.min(100, (tel.total_grid_w / gridMaxW) * 100));
  const gridAmps = tel.grid_voltage > 10 ? (tel.total_grid_w / tel.grid_voltage) : 0;
  $('kpiGridW').textContent = `${Math.round(tel.total_grid_w)} W`;
  $('kpiGridPct').textContent = `${gridPct.toFixed(0)}%`;
  $('kpiGridMeta').textContent = tel.total_grid_w > 20 ? 'Importing' : (tel.grid_voltage > 100 ? 'Grid Present' : 'Offline');
  $('kpiGridV').textContent = `${tel.grid_voltage.toFixed(1)} V`;
  $('kpiGridA').textContent = `${gridAmps.toFixed(1)} A`;
  $('kpiGridHz').textContent = `${tel.grid_frequency.toFixed(1)} Hz`;
  setKpiBar('kpiGridBar', gridPct, getGridBarColor(gridPct));

  // 4. Home Load right-hand Volts/Amps/Hertz column + progressive pastel utilization bar
  // Exclude charger_only units from the load % denominator so standalone chargers don't dilute Home Load %
  $('kpiLoadW').textContent = `${Math.round(tel.total_load_w)} W`;
  $('kpiLoadMeta').textContent = `Max temp: ${fmtTemp(tel.max_temp_c, 0)}`;
  const loadBearingInvs = connectedInvs.filter(i => i.role !== 'charger_only');
  const activeLoadInvs = loadBearingInvs.length ? loadBearingInvs : connectedInvs;
  const outVolts = activeLoadInvs.length
    ? activeLoadInvs.reduce((s, i) => s + (i.ac_output_voltage || 0), 0) / activeLoadInvs.length
    : 0;
  const outHz = activeLoadInvs.length
    ? activeLoadInvs.reduce((s, i) => s + (i.ac_output_frequency || 0), 0) / activeLoadInvs.length
    : 0;
  const outAmps = outVolts > 10 ? (tel.total_load_w / outVolts) : 0;
  const loadPct = activeLoadInvs.length
    ? activeLoadInvs.reduce((s, i) => s + (i.load_percent || 0), 0) / activeLoadInvs.length
    : 0;
  const clampedPct = Math.max(0, Math.min(100, loadPct));

  $('kpiLoadV').textContent = `${outVolts.toFixed(1)} V`;
  $('kpiLoadA').textContent = `${outAmps.toFixed(1)} A`;
  $('kpiLoadHz').textContent = `${outHz.toFixed(1)} Hz`;
  $('kpiLoadPct').textContent = `${loadPct.toFixed(0)}%`;
  setKpiBar('kpiLoadBar', clampedPct, getLoadBarColor(clampedPct));

  // Decision
  if (data.decision) {
    $('decisionReason').textContent = `Slot ${data.decision.slot_time} · ${data.decision.output_mode} / ${data.decision.charger_mode} — ${data.decision.reason}`;
    $('decisionSourceBadge').textContent = (data.decision.source || 'AUTO').toUpperCase();
  }

  // Alarms Banner + Badge
  const alarms = tel.active_alarms || [];
  const banner = $('alarmBanner');
  const badge = $('navAlarmBadge');
  if (alarms.length > 0) {
    banner.classList.remove('hidden');
    badge.classList.remove('hidden');
    badge.textContent = String(alarms.length);
    $('alarmBannerText').textContent = `${alarms.length} Active Alarm(s): ${alarms.map(a => `[${formatAlarmSource(a.inverter_id, true)}] ${a.code} ${a.description}`).join(' | ')}`;
  } else {
    banner.classList.add('hidden');
    badge.classList.add('hidden');
  }

  // Render active alarms list on Inverters tab
  const alarmList = $('activeAlarmsList');
  if (alarms.length === 0) {
    alarmList.innerHTML = `<div class="ok-box">✓ All inverters healthy — no active faults or warnings.</div>`;
  } else {
    alarmList.innerHTML = alarms.map(a => `
      <div class="alarm-item ${a.severity}">
        <div><strong>[${formatAlarmSource(a.inverter_id, false)}] ${a.code}</strong> — ${a.description}</div>
        <span class="pill">${a.severity.toUpperCase()}</span>
      </div>
    `).join('');
  }

  // Only rebuild heavy tab DOMs when their tab is actively visible (major Pi CPU speedup)
  if (activeTab === 'dashboard') {
    renderDashboardInverterCards(tel);
  }
  if (activeTab === 'inverters') {
    renderInverterDeepDive(tel);
    syncParamControlsFromTelemetry(tel);
  }
  if (data.bms !== undefined) {
    latestBms = data.bms;
    if (activeTab === 'bms') {
      renderBmsPanel(data.bms);
    }
  }
  if (data.soc_method) {
    renderSocMethodStatus(data.soc_method);
  }
  if (data.active_model) {
    activeModelId = data.active_model_id || activeModelId;
    activeModelSpec = data.active_model;
    applyModelCapabilitiesToUi(activeModelSpec);
  }
}

function showTariffPillStatus() {
  showToast(lastTariffTooltip);
}

function setKpiBar(id, pct, color) {
  const el = $(id);
  if (!el) return;
  el.style.transform = `scaleX(${(pct / 100).toFixed(4)})`;
  el.style.backgroundColor = color;
}

function getLoadBarColor(pct) {
  if (pct >= 90) return `rgba(239, 68, 68, ${(0.34 + ((pct - 90) / 10) * 0.16).toFixed(2)})`;
  if (pct >= 70) return `rgba(249, 115, 22, ${(0.24 + ((pct - 70) / 20) * 0.14).toFixed(2)})`;
  if (pct >= 40) return `rgba(245, 158, 11, ${(0.18 + ((pct - 40) / 30) * 0.12).toFixed(2)})`;
  return `rgba(16, 185, 129, ${(0.14 + (pct / 40) * 0.10).toFixed(2)})`;
}

function getBatteryBarColor(soc) {
  // Inverse of load: <=10% intense red, 10-25% orange, 25-50% amber, 50-100% pastel green
  if (soc <= 10) return 'rgba(239, 68, 68, 0.38)';
  if (soc <= 25) return 'rgba(249, 115, 22, 0.28)';
  if (soc <= 50) return 'rgba(245, 158, 11, 0.22)';
  return `rgba(16, 185, 129, ${(0.14 + ((soc - 50) / 50) * 0.12).toFixed(2)})`;
}

function getGridBarColor(pct) {
  if (pct >= 90) return `rgba(239, 68, 68, ${(0.34 + ((pct - 90) / 10) * 0.16).toFixed(2)})`;
  if (pct >= 70) return `rgba(249, 115, 22, ${(0.24 + ((pct - 70) / 20) * 0.14).toFixed(2)})`;
  if (pct >= 40) return `rgba(245, 158, 11, ${(0.18 + ((pct - 40) / 30) * 0.12).toFixed(2)})`;
  return `rgba(2, 132, 199, ${(0.12 + (pct / 40) * 0.12).toFixed(2)})`;
}

function getPvBarColor(pct) {
  return `rgba(245, 158, 11, ${(0.14 + (pct / 100) * 0.24).toFixed(2)})`;
}

function renderDashboardInverterCards(tel) {
  const invHtml = tel.inverters.map(inv => {
    const roleTag = inv.role === 'charger_only'
      ? '<span class="tag tag-grid-chg">CHARGER ONLY</span>'
      : inv.role === 'standalone'
        ? '<span class="tag tag-grid">STANDALONE</span>'
        : '<span class="tag tag-sbu">MAIN</span>';
    const usbOnline = inv.connected && !inv.via_parallel_bus;
    const statusDotTitle = usbOnline
      ? 'Direct USB connected'
      : (inv.via_parallel_bus ? (inv.last_error || 'USB offline — reading live via parallel bus') : 'Inverter offline');
    const modeLabel = inv.via_parallel_bus
      ? `${inv.work_mode} · PARALLEL`
      : (inv.connected ? inv.work_mode : 'OFFLINE');
    return `
    <div class="inv-card" onclick="inspectInverter(${inv.inverter_id})">
      <div class="inv-card-head">
        <div>
          <strong>${inv.name}</strong> ${roleTag}
          <div class="muted">${inv.parallel_role || 'Parallel'} · ${inv.firmware_main || 'N/A'}</div>
        </div>
        <div class="inv-head-right">
          <span class="pill">${modeLabel}</span>
          <span class="inv-status-dot ${usbOnline ? 'online' : ''}" title="${statusDotTitle}"></span>
        </div>
      </div>
      <div class="inv-stats">
        <div class="inv-stat"><span>Load</span><strong>${Math.round(inv.ac_output_active_w)} W (${inv.load_percent}%)</strong></div>
        <div class="inv-stat"><span>PV Total</span><strong>${Math.round(inv.total_pv_watts)} W</strong></div>
        <div class="inv-stat"><span>Grid</span><strong>${Math.round(inv.grid_watts)} W</strong></div>
        <div class="inv-stat"><span>Priority</span><strong>${inv.output_priority}</strong></div>
        <div class="inv-stat"><span>Charger</span><strong>${inv.charger_priority.replace(/_/g, ' ')}</strong></div>
        <div class="inv-stat"><span>Temp / AC Max</span><strong>${fmtTemp(inv.heatsink_temp_c, 0)} / ${inv.max_ac_charge_amps}A</strong></div>
      </div>
    </div>
  `;
  }).join('');
  const sponsorCardHtml = `
    <div class="inv-card sponsor-card" aria-label="Reserved for future sponsor">
      <div class="sponsor-card-inner">
        <span>Reserved for future sponsor</span>
      </div>
    </div>
  `;
  $('inverterCards').innerHTML = invHtml + sponsorCardHtml;
}

function selectBmsPackChip(packId) {
  selectedBmsPackId = packId;
  if (latestBms) renderBmsPanel(latestBms);
}

function renderBmsPanel(bank) {
  if (!bank || !bank.packs || bank.packs.length === 0) {
    $('bmsBankTitle').textContent = 'No Dedicated BMS Configured';
    $('bmsBankSubtitle').textContent = 'Using inverter battery voltage estimates. Add 1 to 16+ battery packs in Settings & Import.';
    $('bmsBankCountPill').textContent = '0 Packs';
    $('bmsSelectorBar').innerHTML = '';
    return;
  }

  $('bmsBankTitle').textContent = `Battery Bank Overview (${bank.total_packs} Pack${bank.total_packs === 1 ? '' : 's'})`;
  $('bmsBankSubtitle').textContent = `${bank.connected_count} of ${bank.total_packs} BMS pack(s) reporting live telemetry`;
  $('bmsBankCountPill').textContent = `${bank.connected_count} / ${bank.total_packs} Online`;

  $('bmsBankSoc').textContent = `${Number(bank.weighted_soc || 0).toFixed(1)}%`;
  $('bmsBankV').textContent = `${Number(bank.avg_voltage || 0).toFixed(2)} V`;
  const bSign = (bank.total_current || 0) >= 0 ? '+' : '';
  $('bmsBankI').textContent = `${bSign}${Number(bank.total_current || 0).toFixed(1)} A (${Math.round(bank.total_watts || 0)} W)`;
  $('bmsBankAh').textContent = `${Number(bank.total_remaining_ah || 0).toFixed(0)} / ${Number(bank.total_capacity_ah || 0).toFixed(0)} Ah`;
  $('bmsBankDelta').textContent = `${Number(bank.max_cell_delta_mv || 0).toFixed(1)} mV`;

  const packs = bank.packs;
  if (!packs.some(p => p.pack_id === selectedBmsPackId)) {
    selectedBmsPackId = packs[0].pack_id;
  }

  $('bmsSelectorBar').innerHTML = packs.map(p => {
    let dotCls = '';
    if (!p.connected) dotCls = 'off';
    else if ((p.alarms || []).some(a => a.severity === 'fault')) dotCls = 'fault';
    else if ((p.alarms || []).length > 0) dotCls = 'warn';
    const act = p.pack_id === selectedBmsPackId ? 'active' : '';
    const pSign = (p.pack_current || 0) >= 0 ? '+' : '';
    return `<button class="inv-chip ${act}" onclick="selectBmsPackChip(${p.pack_id})">
      <span class="dot ${dotCls}"></span>
      <span>Bat ${p.pack_id}</span>
      <small>${Number(p.soc || 0).toFixed(0)}% · ${pSign}${Number(p.pack_current || 0).toFixed(1)}A · ${Number(p.cell_delta_mv || 0).toFixed(0)}mV</small>
    </button>`;
  }).join('');

  const bms = packs.find(p => p.pack_id === selectedBmsPackId) || packs[0];
  $('bmsTitle').textContent = bms.name || `Battery ${bms.pack_id}`;
  const subEl = $('bmsSubtitle');
  if (bms.connected) {
    subEl.textContent = `Driver: ${bms.driver} · Connected (${bms.cell_count || 0} cells)`;
    subEl.title = subEl.textContent;
  } else {
    const rawErr = String(bms.last_error || 'Check port/wiring');
    subEl.textContent = `Driver: ${bms.driver} · Disconnected`;
    subEl.title = `Driver: ${bms.driver} · Disconnected (${rawErr})`;
  }

  $('bmsChgMos').textContent = `Charge MOS: ${bms.charge_mos_on ? 'ON' : 'OFF'}`;
  $('bmsDisMos').textContent = `Discharge MOS: ${bms.discharge_mos_on ? 'ON' : 'OFF'}`;
  $('bmsBalPill').textContent = `Balance: ${bms.balancing ? 'ACTIVE' : 'Idle'}`;

  $('bmsSoc').textContent = `${Number(bms.soc || 0).toFixed(1)}% / ${Number(bms.soh || 100).toFixed(0)}%`;
  $('bmsPackV').textContent = `${Number(bms.pack_voltage || 0).toFixed(2)} V`;
  const sign = (bms.pack_current || 0) >= 0 ? '+' : '';
  $('bmsPackI').textContent = `${sign}${Number(bms.pack_current || 0).toFixed(1)} A (${Math.round(bms.pack_watts || 0)} W)`;
  $('bmsDeltaMv').textContent = `${Number(bms.cell_delta_mv || 0).toFixed(1)} mV`;
  $('bmsRemAh').textContent = `${Number(bms.remaining_ah || 0).toFixed(0)} / ${Number(bms.capacity_ah || 0).toFixed(0)} Ah (${bms.cycles || 0} cyc)`;

  const cells = bms.cell_voltages || [];
  $('bmsCellSummary').textContent = cells.length
    ? `Min: ${Number(bms.min_cell_v).toFixed(3)} V · Max: ${Number(bms.max_cell_v).toFixed(3)} V · Delta: ${Number(bms.cell_delta_mv).toFixed(1)} mV`
    : 'This BMS protocol does not report individual cell voltages (pack-level telemetry only).';

  const temps = (bms.temperatures_c || []).map((t, i) => `T${i + 1}: ${fmtTemp(t, 1)}`).join(' · ');
  $('bmsTempSummary').textContent = `MOS: ${fmtTemp(bms.mos_temp_c || 0, 1)}${temps ? ' · ' + temps : ''}`;

  const bmsAlarms = bank.alarms || [];
  $('bmsAlarmsList').innerHTML = bmsAlarms.length === 0
    ? '<div class="ok-box">✓ All battery packs healthy — no active cell or pack protection alarms.</div>'
    : bmsAlarms.map(a => `<div class="alarm-item ${a.severity}"><div><strong>[${a.pack_name || 'BMS'}] ${a.code}</strong> — ${a.description}</div><span class="pill">${a.severity.toUpperCase()}</span></div>`).join('');

  if (cells.length > 0 && $('bmsCellChart')) {
    const minV = Math.min(...cells);
    const maxV = Math.max(...cells);
    const th = getChartTheme();
    const ctx = $('bmsCellChart').getContext('2d');
    if (bmsCellChart) {
      bmsCellChart.data.labels = cells.map((_, i) => `C${i + 1}`);
      bmsCellChart.data.datasets[0].data = cells;
      bmsCellChart.data.datasets[0].backgroundColor = cells.map(v => v === maxV ? '#0284c7' : v === minV ? '#f59e0b' : '#10b981');
      bmsCellChart.options.scales.x.ticks.color = th.tick;
      bmsCellChart.options.scales.y.ticks.color = th.tick;
      bmsCellChart.options.scales.y.grid.color = th.grid;
      bmsCellChart.update('none');
    } else {
      bmsCellChart = new Chart(ctx, {
        type: 'bar',
        data: {
          labels: cells.map((_, i) => `C${i + 1}`),
          datasets: [{
            label: 'Cell Voltage (V)',
            data: cells,
            backgroundColor: cells.map(v => v === maxV ? '#0284c7' : v === minV ? '#f59e0b' : '#10b981'),
            borderRadius: 6,
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: {
            x: { ticks: { color: th.tick }, grid: { display: false } },
            y: {
              suggestedMin: Math.max(2.5, Math.floor((minV - 0.05) * 20) / 20),
              suggestedMax: Math.min(3.7, Math.ceil((maxV + 0.05) * 20) / 20),
              ticks: { color: th.tick },
              grid: { color: th.grid },
            },
          },
        },
      });
    }
  }
}

function inspectInverter(invId) {
  if (currentUser && currentUser.role === 'viewer') return;
  selectedInverterId = invId;
  switchTab('inverters');
  if (latestTelemetry) renderInverterDeepDive(latestTelemetry);
}

function renderInverterDeepDive(tel) {
  const invs = tel.inverters || [];
  if (!invs.length) return;
  if (!invs.some(i => i.inverter_id === selectedInverterId)) {
    selectedInverterId = invs[0].inverter_id;
  }

  $('invFleetSummary').textContent = `${invs.length} parallel unit(s) configured · Total Load: ${Math.round(tel.total_load_w)} W · Total PV: ${Math.round(tel.total_pv_w)} W · Tap any unit for detailed metrics`;

  $('invSelectorBar').innerHTML = invs.map(inv => {
    let dotCls = '';
    if (!inv.connected) dotCls = 'off';
    else if ((inv.alarms || []).some(a => a.severity === 'fault')) dotCls = 'fault';
    else if ((inv.alarms || []).length > 0) dotCls = 'warn';
    const act = inv.inverter_id === selectedInverterId ? 'active' : '';
    const sub = inv.role === 'charger_only'
      ? `Chg ${Math.round(inv.grid_watts)}W · ${fmtTemp(inv.heatsink_temp_c, 0)}`
      : `${Math.round(inv.ac_output_active_w)}W · ${fmtTemp(inv.heatsink_temp_c, 0)}`;
    return `<button class="inv-chip ${act}" onclick="selectInverterChip(${inv.inverter_id})">
      <span class="dot ${dotCls}"></span>
      <span>Inv ${inv.inverter_id}</span>
      <small>${sub}</small>
    </button>`;
  }).join('');

  const inv = invs.find(i => i.inverter_id === selectedInverterId) || invs[0];
  $('invDeepDive').innerHTML = `
    <div class="detail-box">
      <h3>Identity &amp; Parallel Status</h3>
      <div class="detail-kv-grid">
        <span class="k">Name</span><span class="v">${inv.name}</span>
        <span class="k">Model</span><span class="v">${inv.model}</span>
        <span class="k">Serial Number</span><span class="v">${inv.serial_number || 'N/A'}</span>
        <span class="k">Pinned Serial / Active Port</span><span class="v">${inv.pinned_serial || 'Unpinned'} · ${inv.active_port || '-'}</span>
        <span class="k">Main CPU Firmware</span><span class="v">${inv.firmware_main || 'N/A'}</span>
        <span class="k">Panel Firmware</span><span class="v">${inv.firmware_panel || 'N/A'}</span>
        <span class="k">Parallel Role</span><span class="v">${inv.parallel_role || 'Parallel'}</span>
        <span class="k">Work Mode</span><span class="v">${inv.work_mode} (${inv.work_mode_code || '-'})</span>
        <span class="k">Fault Code / Comms Errs</span><span class="v">${inv.fault_code || '00'} / ${inv.consecutive_failures || 0}</span>
      </div>
    </div>
    <div class="detail-box">
      <h3>AC Grid &amp; Output</h3>
      <div class="detail-kv-grid">
        <span class="k">Grid Voltage</span><span class="v">${inv.grid_voltage.toFixed(1)} V</span>
        <span class="k">Grid Frequency</span><span class="v">${inv.grid_frequency.toFixed(2)} Hz</span>
        <span class="k">Grid Power</span><span class="v">${Math.round(inv.grid_watts)} W</span>
        <span class="k">AC Output Voltage</span><span class="v">${inv.ac_output_voltage.toFixed(1)} V</span>
        <span class="k">AC Output Frequency</span><span class="v">${inv.ac_output_frequency.toFixed(2)} Hz</span>
        <span class="k">Apparent Power</span><span class="v">${Math.round(inv.ac_output_apparent_va)} VA</span>
        <span class="k">Active Power</span><span class="v">${Math.round(inv.ac_output_active_w)} W</span>
        <span class="k">Load Percentage</span><span class="v">${inv.load_percent.toFixed(1)} %</span>
        <span class="k">DC Bus Voltage</span><span class="v">${inv.bus_voltage.toFixed(1)} V</span>
      </div>
    </div>
    <div class="detail-box">
      <h3>Solar MPPT Strings</h3>
      <div class="detail-kv-grid">
        <span class="k">PV1 Voltage</span><span class="v">${inv.pv1_voltage.toFixed(1)} V</span>
        <span class="k">PV1 Current</span><span class="v">${inv.pv1_current.toFixed(1)} A</span>
        <span class="k">PV1 Power</span><span class="v">${Math.round(inv.pv1_watts)} W</span>
        ${(!activeModelSpec || !activeModelSpec.features || activeModelSpec.features.dual_mppt) ? `
        <span class="k">PV2 Voltage</span><span class="v">${inv.pv2_voltage.toFixed(1)} V</span>
        <span class="k">PV2 Current</span><span class="v">${inv.pv2_current.toFixed(1)} A</span>
        <span class="k">PV2 Power</span><span class="v">${Math.round(inv.pv2_watts)} W</span>` : ''}
        <span class="k">Total Inverter PV</span><span class="v">${Math.round(inv.total_pv_watts)} W</span>
      </div>
    </div>
    <div class="detail-box">
      <h3>Battery, Thermal &amp; Active Settings</h3>
      <div class="detail-kv-grid">
        <span class="k">Battery Voltage / SCC V</span><span class="v">${inv.battery_voltage.toFixed(2)} V / ${(inv.scc_battery_voltage || 0).toFixed(2)} V</span>
        <span class="k">Charge / Discharge Amps</span><span class="v">+${inv.battery_charge_amps.toFixed(1)} A / -${inv.battery_discharge_amps.toFixed(1)} A</span>
        <span class="k">Net Battery Power</span><span class="v">${Math.round(inv.battery_watts)} W</span>
        <span class="k">Battery SOC</span><span class="v">${inv.battery_soc.toFixed(1)} %</span>
        <span class="k">Heatsink Temperature</span><span class="v">${fmtTemp(inv.heatsink_temp_c, 1)}</span>
        <span class="k">Output / Charger Priority</span><span class="v">${inv.output_priority} / ${inv.charger_priority}</span>
        <span class="k">Max AC / Total Charge</span><span class="v">${inv.max_ac_charge_amps} A / ${inv.max_total_charge_amps} A</span>
        <span class="k">Bulk / Float Voltage</span><span class="v">${inv.bulk_voltage.toFixed(1)} V / ${inv.float_voltage.toFixed(1)} V</span>
        <span class="k">Back-to-Grid / Discharge</span><span class="v">${inv.back_to_grid_voltage.toFixed(1)} V / ${inv.back_to_discharge_voltage.toFixed(1)} V</span>
      </div>
    </div>
  `;
}

function selectInverterChip(invId) {
  selectedInverterId = invId;
  syncedParamSnapshot = null;
  if (latestTelemetry) {
    renderInverterDeepDive(latestTelemetry);
    syncParamControlsFromTelemetry(latestTelemetry, true);
  }
}

function setParamControlsLocked(locked, statusText) {
  const card = $('invParamCard');
  if (!card) return;
  if ($('paramSyncStatus')) $('paramSyncStatus').textContent = statusText;
  card.querySelectorAll('select:not(#ctrlTargetScope), input, .step-btn, #applyParamsBtn').forEach(el => {
    el.disabled = locked;
  });
}

function populateAmpDropdown(selectId, steps, currentVal) {
  const el = $(selectId);
  if (!el) return;
  const vals = Array.isArray(steps) && steps.length ? [...steps] : [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120];
  if (currentVal != null && !vals.includes(Number(currentVal))) {
    vals.push(Number(currentVal));
    vals.sort((a, b) => a - b);
  }
  el.innerHTML = vals.map(v => `<option value="${v}" ${Number(v) === Number(currentVal) ? 'selected' : ''}>${v} A</option>`).join('');
}

function syncParamControlsFromTelemetry(tel, forcePopulate = false) {
  const inv = (tel.inverters || []).find(i => i.inverter_id === selectedInverterId) || (tel.inverters || [])[0];
  if (!inv || !inv.connected || !inv.settings_synced) {
    syncedParamSnapshot = null;
    setParamControlsLocked(
      true,
      inv && !inv.connected
        ? `Inverter ${inv.inverter_id} is offline — controls locked to prevent accidental writes.`
        : `Syncing live values from Inverter ${inv ? inv.inverter_id : 1}... controls locked until synced.`
    );
    return;
  }

  if (forcePopulate || !syncedParamSnapshot || syncedParamSnapshot.inverter_id !== inv.inverter_id) {
    populateAmpDropdown('ctrlAcAmps', inv.supported_ac_charge_amps, inv.max_ac_charge_amps);
    populateAmpDropdown('ctrlTotAmps', inv.supported_total_charge_amps, inv.max_total_charge_amps);
    $('ctrlBulkV').value = Number(inv.bulk_voltage).toFixed(1);
    $('ctrlFloatV').value = Number(inv.float_voltage).toFixed(1);
    $('ctrlBtgV').value = Number(inv.back_to_grid_voltage).toFixed(1);
    $('ctrlBtdV').value = Number(inv.back_to_discharge_voltage).toFixed(1);
    $('ctrlOverloadRestart').checked = !!inv.overload_restart_enabled;
    $('ctrlOvertempRestart').checked = !!inv.overtemp_restart_enabled;
    syncedParamSnapshot = {
      inverter_id: inv.inverter_id,
      max_ac_charge_amps: Number(inv.max_ac_charge_amps),
      max_total_charge_amps: Number(inv.max_total_charge_amps),
      bulk_voltage: Number(Number(inv.bulk_voltage).toFixed(1)),
      float_voltage: Number(Number(inv.float_voltage).toFixed(1)),
      back_to_grid_voltage: Number(Number(inv.back_to_grid_voltage).toFixed(1)),
      back_to_discharge_voltage: Number(Number(inv.back_to_discharge_voltage).toFixed(1)),
      overload_restart: !!inv.overload_restart_enabled,
      overtemp_restart: !!inv.overtemp_restart_enabled,
    };
  }
  setParamControlsLocked(false, `✓ Synced live values from ${inv.name} (Serial ${inv.serial_number || 'N/A'})`);
}

function stepVoltage(inputId, delta) {
  const el = $(inputId);
  if (!el || el.disabled) return;
  const cur = parseFloat(el.value);
  if (isNaN(cur)) return;
  const next = Math.max(40.0, Math.min(64.0, Math.round((cur + delta) * 10) / 10));
  el.value = next.toFixed(1);
}

async function resyncInverterParams() {
  syncedParamSnapshot = null;
  setParamControlsLocked(true, `Resyncing live settings from Inverter ${selectedInverterId}...`);
  try {
    const res = await api(`/api/inverter/resync?inverter_id=${selectedInverterId}`, { method: 'POST' });
    if (res.telemetry) {
      latestTelemetry = res.telemetry;
      renderInverterDeepDive(res.telemetry);
      syncParamControlsFromTelemetry(res.telemetry, true);
      showToast('Resynced live settings from inverter');
    }
  } catch (e) {
    showToast(`Resync failed: ${e.message}`, true);
  }
}

async function triggerOverride(outMode, chgMode, amps) {
  const mins = parseInt($('overrideDuration').value, 10) || 60;
  try {
    await api('/api/control/override', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ output_mode: outMode, charger_mode: chgMode, duration_minutes: mins, ac_charge_amps: amps }),
    });
    showToast(`Override active: ${outMode} for ${mins} mins`);
  } catch (e) { showToast(e.message, true); }
}

async function clearOverride() {
  try {
    await api('/api/control/override', { method: 'DELETE' });
    showToast('Returned to automatic schedule');
  } catch (e) { showToast(e.message, true); }
}

// ---------- Live Power Flow Trend Chart (1h-24h instant slider + L/R pan, KPI-matched order/colors, in-place legend persistence) ----------
let _liveSliderBusy = false;

function updateLiveSliderUi(windowLabel = '') {
  const maxOffset = Math.max(0, 24 - trendHours);
  if (livePanOffsetHrs > maxOffset) livePanOffsetHrs = maxOffset;
  if (livePanOffsetHrs < 0) livePanOffsetHrs = 0;

  const isFull24 = trendHours >= 24;
  if ($('trendHoursSlider') && !_liveSliderBusy) {
    $('trendHoursSlider').value = String(trendHours);
  }
  if ($('trendHoursLabel')) $('trendHoursLabel').textContent = `${trendHours}h`;

  const panWrap = $('livePanWrap');
  if (panWrap) panWrap.classList.toggle('pan-inactive', isFull24);
  const panSlider = $('livePanSlider');
  if (panSlider) {
    panSlider.disabled = isFull24;
    panSlider.max = String(Math.max(1, maxOffset));
    const sliderPos = isFull24 ? 1 : (maxOffset - livePanOffsetHrs);
    if (!_liveSliderBusy) panSlider.value = String(sliderPos);
  }
  if ($('livePanPrevBtn')) $('livePanPrevBtn').disabled = isFull24 || livePanOffsetHrs >= maxOffset;
  if ($('livePanNextBtn')) $('livePanNextBtn').disabled = isFull24 || livePanOffsetHrs <= 0;

  const suffix = (!isFull24 && livePanOffsetHrs > 0)
    ? (windowLabel ? ` (${windowLabel})` : ` (${livePanOffsetHrs}h ago)`)
    : ` (Last ${trendHours}h)`;
  if ($('liveTrendHeading')) $('liveTrendHeading').textContent = `Live Power Flow${suffix}`;
  if ($('livePanLabel')) {
    $('livePanLabel').textContent = isFull24 ? 'Full 24h' : (windowLabel || (livePanOffsetHrs === 0 ? `Last ${trendHours}h` : `${livePanOffsetHrs}h ago`));
  }
}

function onTrendHoursSlide(val) {
  _liveSliderBusy = true;
  trendHours = Math.max(1, Math.min(24, parseInt(val, 10) || 24));
  localStorage.setItem('openicm_trend_hours', String(trendHours));
  if (trendHours >= 24) livePanOffsetHrs = 0;
  renderLiveTrendChart();
  setTimeout(() => { _liveSliderBusy = false; }, 120);
}

function onLivePanSlide(val) {
  _liveSliderBusy = true;
  const maxOffset = Math.max(0, 24 - trendHours);
  const pos = Math.max(0, Math.min(maxOffset, parseInt(val, 10) || 0));
  livePanOffsetHrs = maxOffset - pos;
  renderLiveTrendChart();
  setTimeout(() => { _liveSliderBusy = false; }, 120);
}

function nudgeLivePan(deltaRight) {
  if (trendHours >= 24) return;
  const maxOffset = Math.max(0, 24 - trendHours);
  livePanOffsetHrs = Math.max(0, Math.min(maxOffset, livePanOffsetHrs - deltaRight));
  renderLiveTrendChart();
}

function _parseTrendMs(ts) {
  if (!ts) return NaN;
  const m = String(ts).match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/);
  if (m) {
    return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)).getTime();
  }
  return Date.parse(String(ts).replace(' ', 'T'));
}

function renderLiveTrendChart() {
  const allItems = cachedLiveTrends || [];
  let items = allItems;
  let winLabel = '';
  if (allItems.length > 0 && trendHours < 24) {
    const latestMs = _parseTrendMs(allItems[allItems.length - 1].ts);
    if (!Number.isNaN(latestMs)) {
      const endMs = latestMs - livePanOffsetHrs * 3600000;
      const startMs = endMs - trendHours * 3600000;
      items = allItems.filter(i => {
        const ms = _parseTrendMs(i.ts);
        return !Number.isNaN(ms) && ms >= startMs && ms <= endMs;
      });
      const pad = n => String(n).padStart(2, '0');
      const fmt = ms => { const d = new Date(ms); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
      winLabel = `${fmt(startMs)} – ${fmt(endMs)}`;
    }
  }
  updateLiveSliderUi(winLabel);

  const labels = items.map(i => String(i.ts || '').slice(11, 16));
  const th = getChartTheme();
  const seriesData = [
    items.map(i => i.pv_w),
    items.map(i => i.battery_w),
    items.map(i => i.grid_w),
    items.map(i => i.load_w),
  ];

  if (liveChart && liveChart.canvas && liveChart.canvas.isConnected) {
    try {
      liveChart.data.labels = labels;
      seriesData.forEach((arr, idx) => {
        if (liveChart.data.datasets[idx]) liveChart.data.datasets[idx].data = arr;
      });
      if (liveChart.data.datasets[3]) liveChart.data.datasets[3].borderColor = th.loadColor;
      liveChart.options.plugins.legend.labels.color = th.text;
      liveChart.options.scales.x.ticks.color = th.tick;
      liveChart.options.scales.y.ticks.color = th.tick;
      liveChart.options.scales.x.grid.color = th.grid;
      liveChart.options.scales.y.grid.color = th.grid;
      liveChart.update('none');
      return;
    } catch (err) {
      try { liveChart.destroy(); } catch (_) {}
      liveChart = null;
    }
  } else if (liveChart) {
    try { liveChart.destroy(); } catch (_) {}
    liveChart = null;
  }

  const canvas = $('liveTrendChart');
  if (!canvas) return;
  liveChart = createChartSafe('liveTrendChart', {
    type: 'line',
    data: {
      labels,
      datasets: [
        { label: 'Solar PV (W)', data: seriesData[0], borderColor: '#f59e0b', backgroundColor: '#f59e0b', tension: 0.25, pointRadius: 0, hidden: !!hiddenTrendSeries['Solar PV (W)'] },
        { label: 'Battery (W)', data: seriesData[1], borderColor: '#10b981', backgroundColor: '#10b981', tension: 0.25, pointRadius: 0, hidden: !!hiddenTrendSeries['Battery (W)'] },
        { label: 'Grid (W)', data: seriesData[2], borderColor: '#ef4444', backgroundColor: '#ef4444', tension: 0.25, pointRadius: 0, hidden: !!hiddenTrendSeries['Grid (W)'] },
        { label: 'Home Load (W)', data: seriesData[3], borderColor: th.loadColor, backgroundColor: th.loadColor, tension: 0.25, pointRadius: 0, hidden: !!hiddenTrendSeries['Home Load (W)'] },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: {
          labels: { color: th.text },
          onClick: (e, legendItem, legend) => {
            const idx = legendItem.datasetIndex;
            const ci = legend.chart;
            const currentlyVisible = ci.isDatasetVisible(idx);
            if (currentlyVisible) {
              ci.hide(idx);
              hiddenTrendSeries[legendItem.text] = true;
            } else {
              ci.show(idx);
              delete hiddenTrendSeries[legendItem.text];
            }
            localStorage.setItem('openicm_hidden_trends', JSON.stringify(hiddenTrendSeries));
          },
        },
      },
      scales: {
        x: { ticks: { color: th.tick, maxTicksLimit: 12 }, grid: { color: th.grid } },
        y: { ticks: { color: th.tick }, grid: { color: th.grid } },
      },
    },
  });
}

async function loadLiveTrends() {
  try {
    // Always fetch the full 24h buffer so 1h-24h zoom & left/right panning are instant client-side!
    const res = await api('/api/history/trends?hours=24');
    cachedLiveTrends = res.items || [];
    renderLiveTrendChart();
  } catch (e) { console.error(e); }
}

// ---------- 48-Slot Schedule & Tariff Auto-Import Indicators ----------
function computeTariffImportSlots() {
  const autoOn = selectedAutoMode !== 'off';
  const dynOn = selectedAutoMode === 'dynamic' || selectedAutoMode === 'dynamic_fallback';
  if (!autoOn || !dynOn || !cachedTariffRates.length) {
    return { slotSet: new Set(), plannedCount: 0 };
  }
  const cheapThresh = Number($('autoCheapThresh').value || 12);
  const plungeThresh = Number($('autoPlungeThresh').value || 0);
  const cheapestN = parseInt($('autoCheapestN').value, 10) || 0;

  // Consider today's local date (or next 24h window if today has few remaining slots)
  const now = new Date();
  const next24hEnd = new Date(now.getTime() + 24 * 3600 * 1000);
  const windowRates = cachedTariffRates.filter(r => {
    const dt = new Date(r.valid_from);
    return dt >= new Date(now.getTime() - 30 * 60 * 1000) && dt < next24hEnd;
  });
  const ratesToEval = windowRates.length ? windowRates : cachedTariffRates.slice(0, 48);

  const cheapestSet = new Set();
  if (cheapestN > 0) {
    [...ratesToEval]
      .sort((a, b) => Number(a.unit_rate_pence) - Number(b.unit_rate_pence))
      .slice(0, cheapestN)
      .forEach(r => cheapestSet.add(r.valid_from));
  }

  const slotSet = new Set();
  let plannedCount = 0;
  for (const r of ratesToEval) {
    const price = Number(r.unit_rate_pence);
    const willImport = price <= plungeThresh || price <= cheapThresh || cheapestSet.has(r.valid_from);
    if (willImport) {
      plannedCount++;
      const dt = new Date(r.valid_from);
      const slotIdx = dt.getHours() * 2 + (dt.getMinutes() >= 30 ? 1 : 0);
      slotSet.add(slotIdx);
    }
  }
  return { slotSet, plannedCount };
}

async function loadSchedule() {
  try {
    const res = await api('/api/schedule');
    scheduleSlots = res.slots || [];
    renderSlotGrid();
  } catch (e) { showToast(e.message, true); }
}

function renderSlotGrid() {
  const now = new Date();
  const nowSlot = now.getHours() * 2 + (now.getMinutes() >= 30 ? 1 : 0);
  const { slotSet, plannedCount } = computeTariffImportSlots();

  const plannedPill = $('plannedGridHoursPill');
  if (plannedPill) {
    const dynOn = (selectedAutoMode === 'dynamic' || selectedAutoMode === 'dynamic_fallback') && cachedTariffRates.length > 0;
    plannedPill.classList.toggle('hidden', !dynOn);
    if (dynOn) {
      plannedPill.textContent = `Planned Grid: ${(plannedCount * 0.5).toFixed(1)} hrs (${plannedCount} slots)`;
    }
  }

  $('slotGrid').innerHTML = scheduleSlots.map((s, idx) => {
    let cls = 'slot-sbu', label = 'SBU';
    if (s.output_mode === 'GRID' && s.charger_mode !== 'SOLAR_ONLY') {
      cls = 'slot-grid-chg'; label = 'Grid+Chg';
    } else if (s.output_mode === 'GRID') {
      cls = 'slot-grid'; label = 'Grid';
    }
    const nowCls = idx === nowSlot ? 'slot-now' : '';
    const bolt = slotSet.has(idx) ? BOLT_SVG : '';
    return `<button class="slot-btn ${cls} ${nowCls}" onclick="cycleSlot(${idx})" title="${slotSet.has(idx) ? 'Tariff will auto-import from Grid during this slot' : 'Tap to cycle static schedule'}">
      ${bolt}<span>${s.time}</span><small>${label}</small>
    </button>`;
  }).join('');
}

function cycleSlot(idx) {
  const s = scheduleSlots[idx];
  if (s.output_mode === 'SBU') {
    s.output_mode = 'GRID'; s.charger_mode = 'UTILITY_AND_SOLAR'; s.ac_charge_amps = 60;
  } else if (s.output_mode === 'GRID' && s.charger_mode !== 'SOLAR_ONLY') {
    s.output_mode = 'GRID'; s.charger_mode = 'SOLAR_ONLY'; s.ac_charge_amps = null;
  } else {
    s.output_mode = 'SBU'; s.charger_mode = 'SOLAR_ONLY'; s.ac_charge_amps = null;
  }
  renderSlotGrid();
}

function presetSchedule(kind) {
  scheduleSlots.forEach((s, idx) => {
    if (kind === 'offpeak' && idx < 12) {
      s.output_mode = 'GRID'; s.charger_mode = 'UTILITY_AND_SOLAR'; s.ac_charge_amps = 60;
    } else {
      s.output_mode = 'SBU'; s.charger_mode = 'SOLAR_ONLY'; s.ac_charge_amps = null;
    }
  });
  renderSlotGrid();
}

async function saveSchedule() {
  try {
    await api('/api/schedule', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slots: scheduleSlots }),
    });
    showToast('48 half-hour schedule saved');
  } catch (e) { showToast(e.message, true); }
}

// ---------- Tariffs ----------
function formatLocalHHMM(isoUtc) {
  try {
    return new Date(isoUtc).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
  } catch (e) {
    return String(isoUtc || '').slice(11, 16);
  }
}

async function loadTariffRates() {
  try {
    const res = await api('/api/tariffs/rates');
    cachedPresets = res.presets || {};
    const rates = res.rates || [];
    cachedTariffRates = rates;
    const cheapThresh = Number($('autoCheapThresh').value || 12);
    const plungeThresh = Number($('autoPlungeThresh').value || 0);

    $('tariffChartSub').textContent = rates.length
      ? `${rates.length} half-hour slots loaded (local time) · Last refresh: ${res.last_refresh || 'Cached'}`
      : 'No tariff rates cached yet. Click "Fetch Live Rates" or configure a provider below.';

    tariffChart = createChartSafe('tariffChart', {
      type: 'bar',
      data: {
        labels: rates.map(r => formatLocalHHMM(r.valid_from)),
        datasets: [{
          label: 'Import Rate (p/kWh)',
          data: rates.map(r => r.unit_rate_pence),
          backgroundColor: rates.map(r => {
            if (r.unit_rate_pence <= plungeThresh) return '#22d3ee';
            if (r.unit_rate_pence <= cheapThresh) return '#10b981';
            if (r.unit_rate_pence <= cheapThresh * 2) return '#f59e0b';
            return '#ef4444';
          }),
          borderRadius: 4,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: getChartTheme().tick, maxTicksLimit: 16 }, grid: { display: false } },
          y: { ticks: { color: getChartTheme().tick }, grid: { color: getChartTheme().grid } },
        },
      },
    });
    renderSlotGrid();
  } catch (e) { console.error(e); }
}

function selectAutomationMode(mode) {
  selectedAutoMode = mode || 'scheduled';
  const map = {
    off: ['autoModeOptOff', 'autoModeOff'],
    scheduled: ['autoModeOptScheduled', 'autoModeScheduled'],
    dynamic: ['autoModeOptDynamic', 'autoModeDynamic'],
    dynamic_fallback: ['autoModeOptDynamicFallback', 'autoModeDynamicFallback'],
  };
  Object.entries(map).forEach(([k, [optId, radioId]]) => {
    const active = k === selectedAutoMode;
    if ($(optId)) $(optId).classList.toggle('active', active);
    if ($(radioId)) $(radioId).checked = active;
  });

  // Grey out 48-slot schedule when OFF or pure Dynamic Tariff (no fallback)
  const useSched = selectedAutoMode === 'scheduled' || selectedAutoMode === 'dynamic_fallback';
  const schedCard = $('schedule48Card');
  if (schedCard) {
    schedCard.classList.toggle('fields-disabled', !useSched);
    schedCard.querySelectorAll('button').forEach(b => { b.disabled = !useSched; });
  }

  // Grey out Dynamic Tariff rule inputs when OFF or pure Scheduled
  const useDyn = selectedAutoMode === 'dynamic' || selectedAutoMode === 'dynamic_fallback';
  const grp = $('dynamicTariffRulesGroup');
  if (grp) {
    grp.classList.toggle('fields-disabled', !useDyn);
    grp.querySelectorAll('input, select').forEach(el => { el.disabled = !useDyn; });
  }
  renderSlotGrid();
}

function toggleDynamicTariffFields() {
  selectAutomationMode(selectedAutoMode);
}

function toggleTariffProviderFields() {
  const p = $('tariffProvider').value;
  $('octopusFields').classList.toggle('hidden', p !== 'octopus');
  $('genericFields').classList.toggle('hidden', p !== 'generic_json');
}

function toggleOctopusMode() {
  const m = $('octoMode').value;
  $('octoPublicFields').classList.toggle('hidden', m !== 'public');
  $('octoAccountFields').classList.toggle('hidden', m !== 'account');
}

function applyGenericPreset() {
  const key = $('genPreset').value;
  const p = cachedPresets[key];
  if (!p) return;
  $('genUrl').value = p.url || '';
  $('genAuthType').value = p.auth_type || 'none';
  $('genHeaderName').value = p.auth_header_name || 'X-API-Key';
  $('genItemsPath').value = p.items_path || '';
  $('genStartField').value = p.start_field || 'valid_from';
  $('genEndField').value = p.end_field || 'valid_to';
  $('genPriceField').value = p.price_field || 'price';
  $('genMultiplier').value = p.price_multiplier || 1.0;
}

function collectTariffConfig() {
  return {
    provider: $('tariffProvider').value,
    octopus: {
      mode: $('octoMode').value,
      product_code: $('octoProduct').value.trim(),
      tariff_code: $('octoTariff').value.trim(),
      account_number: $('octoAccount').value.trim(),
      api_key: $('octoApiKey').value.trim(),
    },
    generic_json: {
      preset: $('genPreset').value,
      url: $('genUrl').value.trim(),
      method: 'GET',
      auth_type: $('genAuthType').value,
      auth_header_name: $('genHeaderName').value.trim(),
      api_key: $('genApiKey').value.trim(),
      items_path: $('genItemsPath').value.trim(),
      start_field: $('genStartField').value.trim(),
      end_field: $('genEndField').value.trim(),
      price_field: $('genPriceField').value.trim(),
      price_multiplier: parseFloat($('genMultiplier').value) || 1.0,
    },
  };
}

async function testTariffProvider() {
  const out = $('tariffTestOutput');
  out.classList.remove('hidden');
  out.textContent = 'Testing provider...';
  try {
    const res = await api('/api/tariffs/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(collectTariffConfig()),
    });
    const preview = (res.rates || []).slice(0, 4).map(r => `${r.valid_from.slice(11, 16)}: ${r.unit_rate_pence}`).join(' · ');
    out.textContent = `✓ Fetched ${res.count} half-hour slots (${res.tariff_code || res.provider}). Sample: ${preview}`;
  } catch (e) {
    out.textContent = `✗ Error: ${e.message}`;
  }
}

async function saveTariffSettings() {
  try {
    await api('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tariff: collectTariffConfig() }),
    });
    await refreshTariffsNow();
  } catch (e) { showToast(e.message, true); }
}

async function refreshTariffsNow() {
  try {
    const res = await api('/api/tariffs/refresh', { method: 'POST' });
    showToast(`Fetched ${res.count} tariff slots`);
    await loadTariffRates();
  } catch (e) { showToast(e.message, true); }
}

async function saveAutomationSettings() {
  const enabled = selectedAutoMode !== 'off';
  const useDyn = selectedAutoMode === 'dynamic' || selectedAutoMode === 'dynamic_fallback';
  const fallback = selectedAutoMode === 'dynamic_fallback';
  const auto = {
    enabled,
    use_dynamic_tariff: useDyn,
    fallback_to_schedule: fallback,
    tariff_price_threshold_pence: parseFloat($('autoCheapThresh').value) || 12.0,
    tariff_cheap_charge_amps: parseInt($('autoCheapAmps').value, 10) || 60,
    tariff_plunge_threshold_pence: parseFloat($('autoPlungeThresh').value) || 0.0,
    tariff_plunge_charge_amps: parseInt($('autoPlungeAmps').value, 10) || 80,
    tariff_cheapest_n_slots: parseInt($('autoCheapestN').value, 10) || 0,
    use_soc_guard: $('autoSocGuard').checked,
    soc_to_grid: parseInt($('autoSocGrid').value, 10) || 25,
    soc_stop_ac_charge: parseInt($('autoSocStop').value, 10) || 95,
  };
  try {
    await api('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ automation: auto }),
    });
    showToast('Automation rules saved');
    loadTariffRates();
  } catch (e) { showToast(e.message, true); }
}

// ---------- History Explorer (Active Range Highlight, Chart Type Switcher, 24h KPIs & Year Sync) ----------
function updateHistoryButtonHighlight(period, days) {
  const map = {
    histBtnDaily: period === 'daily' && days <= 30,
    histBtnDaily90: period === 'daily' && days > 30,
    histBtnWeekly: period === 'weekly',
    histBtnMonthly: period === 'monthly',
    histBtnYearly: period === 'yearly',
  };
  Object.entries(map).forEach(([id, active]) => {
    const btn = $(id);
    if (!btn) return;
    btn.classList.toggle('btn-primary', active);
    btn.classList.toggle('btn-secondary', !active);
  });
}

function onHistoryChartTypeChange(val) {
  currentHistoryChartType = val || 'bar';
  localStorage.setItem('openicm_hist_chart', currentHistoryChartType);
  renderHistoryChart();
  renderTempHistoryChart();
  if (cachedDayDetail) {
    renderDayDetailChart();
  } else if ($('dayPicker') && $('dayPicker').value) {
    loadDayDetail($('dayPicker').value);
  }
}

function selectHistoryMetric(metric) {
  currentHistoryMetric = metric || 'energy';
  document.querySelectorAll('#histMetricBar [data-metric]').forEach(b => {
    const active = b.dataset.metric === currentHistoryMetric;
    b.classList.toggle('btn-primary', active);
    b.classList.toggle('btn-secondary', !active);
  });
  document.querySelectorAll('.kpi-mini-btn[data-hmetric]').forEach(b => {
    b.classList.toggle('active', b.dataset.hmetric === currentHistoryMetric);
  });
  renderHistoryChart();
}

function selectDayMetric(metric) {
  currentDayMetric = metric || 'power';
  document.querySelectorAll('#dayMetricBar [data-dmetric]').forEach(b => {
    const active = b.dataset.dmetric === currentDayMetric;
    b.classList.toggle('btn-primary', active);
    b.classList.toggle('btn-secondary', !active);
  });
  renderDayDetailChart();
}

function toggleTempSeries(key) {
  tempToggles[key] = !tempToggles[key];
  const map = { inv: 'tempToggleInv', pi: 'tempTogglePi', batt: 'tempToggleBatt' };
  Object.entries(map).forEach(([k, id]) => {
    const btn = $(id);
    if (!btn) return;
    btn.classList.toggle('btn-primary', !!tempToggles[k]);
    btn.classList.toggle('btn-secondary', !tempToggles[k]);
  });
  renderTempHistoryChart();
}

function onTempInvModeChange(val) {
  tempInvMode = val || 'avg';
  renderTempHistoryChart();
}

function renderTempHistoryChart() {
  const canvas = $('tempHistoryChart');
  if (!canvas) return;
  const th = getChartTheme();
  const isLine = currentHistoryChartType === 'line' || currentHistoryChartType === 'area' || true;
  const fill = currentHistoryChartType === 'area';
  const items = currentHistoryItems || [];

  // Populate dynamic per-inverter dropdown options from configured fleet / history data
  const sel = $('tempInvMode');
  if (sel) {
    const invIds = new Set();
    (fleetConfig || []).forEach(i => invIds.add(String(i.id)));
    items.forEach(it => {
      if (it.inv_temps_json) {
        try { Object.keys(JSON.parse(it.inv_temps_json)).forEach(k => invIds.add(String(k))); } catch (_) {}
      }
    });
    const sortedIds = [...invIds].sort((a, b) => Number(a) - Number(b));
    const opts = [
      '<option value="avg">All Inverters (Avg)</option>',
      '<option value="separate">Each Inverter Separately</option>',
      ...sortedIds.map(id => `<option value="inv_${id}">Inverter ${id} Only</option>`),
    ].join('');
    if (sel.dataset.sig !== sortedIds.join(',')) {
      sel.dataset.sig = sortedIds.join(',');
      sel.innerHTML = opts;
      sel.value = tempInvMode;
    }
  }

  const datasets = [];
  const invPalette = ['#ef4444', '#f97316', '#ec4899', '#8b5cf6', '#06b6d4', '#eab308', '#14b8a6', '#f43f5e', '#6366f1'];

  if (tempToggles.inv) {
    if (tempInvMode === 'separate') {
      const invIds = new Set();
      items.forEach(it => {
        if (it.inv_temps_json) {
          try { Object.keys(JSON.parse(it.inv_temps_json)).forEach(k => invIds.add(String(k))); } catch (_) {}
        }
      });
      const sortedIds = [...invIds].sort((a, b) => Number(a) - Number(b));
      if (sortedIds.length) {
        sortedIds.forEach((id, idx) => {
          const col = invPalette[idx % invPalette.length];
          datasets.push({
            label: `Inverter ${id} (${tempUnitLabel()})`,
            data: items.map(it => {
              try {
                const m = it.inv_temps_json ? JSON.parse(it.inv_temps_json) : {};
                return m[id] != null ? Number(toDisplayTemp(m[id]).toFixed(1)) : null;
              } catch (_) { return null; }
            }),
            borderColor: col,
            backgroundColor: fill ? `${col}28` : col,
            fill,
            tension: 0.25,
            spanGaps: true,
            pointRadius: 2,
          });
        });
      } else {
        datasets.push({
          label: `Inverter Max Temp (${tempUnitLabel()})`,
          data: items.map(it => it.max_inv_temp != null ? Number(toDisplayTemp(it.max_inv_temp).toFixed(1)) : null),
          borderColor: '#ef4444',
          backgroundColor: fill ? 'rgba(239,68,68,0.16)' : '#ef4444',
          fill,
          tension: 0.25,
          spanGaps: true,
          pointRadius: 2,
        });
      }
    } else if (tempInvMode.startsWith('inv_')) {
      const targetId = tempInvMode.slice(4);
      datasets.push({
        label: `Inverter ${targetId} (${tempUnitLabel()})`,
        data: items.map(it => {
          try {
            const m = it.inv_temps_json ? JSON.parse(it.inv_temps_json) : {};
            if (m[targetId] != null) return Number(toDisplayTemp(m[targetId]).toFixed(1));
          } catch (_) {}
          return it.max_inv_temp != null ? Number(toDisplayTemp(it.max_inv_temp).toFixed(1)) : null;
        }),
        borderColor: '#ef4444',
        backgroundColor: fill ? 'rgba(239,68,68,0.16)' : '#ef4444',
        fill,
        tension: 0.25,
        spanGaps: true,
        pointRadius: 2,
      });
    } else {
      datasets.push({
        label: `Inverter Temp Avg/Max (${tempUnitLabel()})`,
        data: items.map(it => {
          const v = it.avg_inv_temp != null ? it.avg_inv_temp : it.max_inv_temp;
          return v != null ? Number(toDisplayTemp(v).toFixed(1)) : null;
        }),
        borderColor: '#ef4444',
        backgroundColor: fill ? 'rgba(239,68,68,0.16)' : '#ef4444',
        fill,
        tension: 0.25,
        spanGaps: true,
        pointRadius: 2,
      });
    }
  }

  if (tempToggles.pi) {
    datasets.push({
      label: `Raspberry Pi CPU (${tempUnitLabel()})`,
      data: items.map(it => it.max_pi_temp != null ? Number(toDisplayTemp(it.max_pi_temp).toFixed(1)) : null),
      borderColor: '#0284c7',
      backgroundColor: fill ? 'rgba(2,132,199,0.16)' : '#0284c7',
      fill,
      tension: 0.25,
      spanGaps: true,
      pointRadius: 2,
    });
  }

  if (tempToggles.batt) {
    datasets.push({
      label: `Battery Temp (${tempUnitLabel()})`,
      data: items.map(it => it.max_batt_temp != null ? Number(toDisplayTemp(it.max_batt_temp).toFixed(1)) : null),
      borderColor: '#10b981',
      backgroundColor: fill ? 'rgba(16,185,129,0.16)' : '#10b981',
      fill,
      tension: 0.25,
      spanGaps: true,
      pointRadius: 2,
    });
  }

  const useBar = currentHistoryChartType === 'bar' || currentHistoryChartType === 'stacked';
  tempHistoryChart = createChartSafe('tempHistoryChart', {
    type: useBar ? 'bar' : 'line',
    data: {
      labels: items.map(i => i.label),
      datasets,
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: { legend: { labels: { color: th.text } } },
      scales: {
        x: { ticks: { color: th.tick }, grid: { display: false } },
        y: { ticks: { color: th.tick }, grid: { color: th.grid } },
      },
    },
  });
}

function buildEnergyDatasets(pvArr, battArr, gridArr, loadArr) {
  const th = getChartTheme();
  const isLine = currentHistoryChartType === 'line' || currentHistoryChartType === 'area';
  const fill = currentHistoryChartType === 'area';
  const mk = (label, data, color, fillColor) => ({
    label,
    data,
    borderColor: color,
    backgroundColor: isLine ? fillColor : color,
    fill,
    tension: 0.25,
    pointRadius: isLine ? 2 : 0,
  });
  return [
    mk('Solar PV (kWh)', pvArr, '#f59e0b', 'rgba(245, 158, 11, 0.18)'),
    mk('Batt Chg (kWh)', battArr, '#10b981', 'rgba(16, 185, 129, 0.18)'),
    mk('Grid (kWh)', gridArr, '#ef4444', 'rgba(239, 68, 68, 0.18)'),
    mk('Home Load (kWh)', loadArr, th.loadColor, 'rgba(124, 58, 237, 0.16)'),
  ];
}

function renderHistoryChart() {
  const canvas = $('historyChart');
  if (!canvas) return;
  const th = getChartTheme();
  const isLine = currentHistoryChartType === 'line' || currentHistoryChartType === 'area' || currentHistoryMetric !== 'energy';
  const isStacked = currentHistoryChartType === 'stacked' && currentHistoryMetric === 'energy';
  const fill = currentHistoryChartType === 'area';

  let datasets;
  if (currentHistoryMetric === 'batt_v') {
    datasets = [
      { label: 'Max Batt (V)', data: currentHistoryItems.map(i => i.max_batt_v != null ? +Number(i.max_batt_v).toFixed(2) : null), borderColor: '#10b981', backgroundColor: '#10b981', tension: 0.25, spanGaps: true, pointRadius: 2 },
      { label: 'Avg Batt (V)', data: currentHistoryItems.map(i => i.avg_batt_v != null ? +Number(i.avg_batt_v).toFixed(2) : null), borderColor: '#0284c7', backgroundColor: '#0284c7', tension: 0.25, spanGaps: true, pointRadius: 2 },
      { label: 'Min Batt (V)', data: currentHistoryItems.map(i => i.min_batt_v != null ? +Number(i.min_batt_v).toFixed(2) : null), borderColor: '#ef4444', backgroundColor: '#ef4444', tension: 0.25, spanGaps: true, pointRadius: 2 },
    ];
  } else if (currentHistoryMetric === 'grid_v') {
    datasets = [
      { label: 'Max Grid (V)', data: currentHistoryItems.map(i => i.max_grid_v != null ? +Number(i.max_grid_v).toFixed(1) : null), borderColor: '#ef4444', backgroundColor: '#ef4444', tension: 0.25, spanGaps: true, pointRadius: 2 },
      { label: 'Avg Grid (V)', data: currentHistoryItems.map(i => i.avg_grid_v != null ? +Number(i.avg_grid_v).toFixed(1) : null), borderColor: '#f59e0b', backgroundColor: '#f59e0b', tension: 0.25, spanGaps: true, pointRadius: 2 },
      { label: 'Min Grid (V)', data: currentHistoryItems.map(i => i.min_grid_v != null ? +Number(i.min_grid_v).toFixed(1) : null), borderColor: '#0284c7', backgroundColor: '#0284c7', tension: 0.25, spanGaps: true, pointRadius: 2 },
    ];
  } else if (currentHistoryMetric === 'batt_soc') {
    datasets = [
      { label: 'Max SOC (%)', data: currentHistoryItems.map(i => i.max_soc != null ? +Number(i.max_soc).toFixed(1) : null), borderColor: '#10b981', backgroundColor: 'rgba(16,185,129,0.16)', fill, tension: 0.25, spanGaps: true, pointRadius: 2 },
      { label: 'Avg SOC (%)', data: currentHistoryItems.map(i => i.avg_soc != null ? +Number(i.avg_soc).toFixed(1) : null), borderColor: '#0284c7', backgroundColor: 'rgba(2,132,199,0.16)', fill: false, tension: 0.25, spanGaps: true, pointRadius: 2 },
      { label: 'Min SOC (%)', data: currentHistoryItems.map(i => i.min_soc != null ? +Number(i.min_soc).toFixed(1) : null), borderColor: '#f59e0b', backgroundColor: 'rgba(245,158,11,0.16)', fill: false, tension: 0.25, spanGaps: true, pointRadius: 2 },
    ];
  } else if (currentHistoryMetric === 'peak_w') {
    datasets = [
      { label: 'Peak Home Load (W)', data: currentHistoryItems.map(i => Math.round(i.max_load_w || 0)), borderColor: th.loadColor, backgroundColor: th.loadColor, tension: 0.25, pointRadius: 2 },
      { label: 'Peak Solar PV (W)', data: currentHistoryItems.map(i => Math.round(i.max_pv_w || 0)), borderColor: '#f59e0b', backgroundColor: '#f59e0b', tension: 0.25, pointRadius: 2 },
    ];
  } else {
    datasets = buildEnergyDatasets(
      currentHistoryItems.map(i => +(i.pv_kwh || 0).toFixed(2)),
      currentHistoryItems.map(i => +(i.battery_charge_kwh || 0).toFixed(2)),
      currentHistoryItems.map(i => +(i.grid_kwh || 0).toFixed(2)),
      currentHistoryItems.map(i => +(i.load_kwh || 0).toFixed(2)),
    );
  }

  historyChart = createChartSafe('historyChart', {
    type: isLine ? 'line' : 'bar',
    data: {
      labels: currentHistoryItems.map(i => i.label),
      datasets,
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      onClick: (evt, elems) => {
        if (elems.length > 0 && currentHistoryPeriod === 'daily') {
          const label = currentHistoryItems[elems[0].index].label;
          $('dayPicker').value = label;
          loadDayDetail(label);
        }
      },
      plugins: { legend: { labels: { color: th.text } } },
      scales: {
        x: { stacked: isStacked, ticks: { color: th.tick }, grid: { display: false } },
        y: { stacked: isStacked, ticks: { color: th.tick }, grid: { color: th.grid } },
      },
    },
  });
}

async function onDayPickerChange(dateStr) {
  if (!dateStr) return;
  await loadDayDetail(dateStr);
  // If selected date is outside current upper chart range (e.g. a different year), sync upper chart to that year/period!
  const selYear = dateStr.slice(0, 4);
  const curEndYear = (currentHistoryRange.end || '').slice(0, 4);
  const outsideRange = !currentHistoryRange.start || dateStr < currentHistoryRange.start || dateStr > currentHistoryRange.end;
  if (outsideRange || (curEndYear && selYear !== curEndYear)) {
    if (currentHistoryPeriod === 'daily') {
      const dt = new Date(`${dateStr}T12:00:00Z`);
      const half = Math.floor(currentHistoryDays / 2);
      const startDt = new Date(dt.getTime() - half * 86400000);
      const endDt = new Date(dt.getTime() + (currentHistoryDays - half) * 86400000);
      await loadHistory('daily', currentHistoryDays, startDt.toISOString().slice(0, 10), endDt.toISOString().slice(0, 10), true);
    } else if (currentHistoryPeriod === 'weekly' || currentHistoryPeriod === 'monthly') {
      await loadHistory(currentHistoryPeriod, currentHistoryDays, `${selYear}-01-01`, `${selYear}-12-31`, true);
    }
  }
}

async function loadHistory(period = 'daily', days = 30, startDate = null, endDate = null, skipAutoDay = false) {
  const seq = ++_historyLoadSeq;
  currentHistoryPeriod = period;
  currentHistoryDays = days;
  updateHistoryButtonHighlight(period, days);
  if ($('historyChartType')) $('historyChartType').value = currentHistoryChartType;

  try {
    let url = `/api/history/summary?period=${period}&days=${days}`;
    if (startDate) url += `&start_date=${encodeURIComponent(startDate)}`;
    if (endDate) url += `&end_date=${encodeURIComponent(endDate)}`;
    const res = await api(url);
    if (seq !== _historyLoadSeq) return; // Ignore stale out-of-order response
    currentHistoryItems = res.items || [];
    currentHistoryRange = { start: res.start_date || '', end: res.end_date || '' };
    const t = res.totals || {};
    $('histTotGrid').textContent = `${t.grid_kwh || 0} kWh`;
    $('histTotLoad').textContent = `${t.load_kwh || 0} kWh`;
    $('histTotPv').textContent = `${t.pv_kwh || 0} kWh`;
    $('histTotChg').textContent = `${t.battery_charge_kwh || 0} kWh`;
    $('histTotDis').textContent = `${t.battery_discharge_kwh || 0} kWh`;

    const b = res.bounds || {};
    $('histRangeNote').textContent = b.count
      ? `Showing ${res.start_date} to ${res.end_date} (${b.count} total days in database: ${b.min_date} → ${b.max_date}). Tap any daily bar for 24h breakdown.`
      : 'No historical data yet. Import ICMSolar.db in Settings or let OpenICM record live data.';

    renderHistoryChart();
    renderTempHistoryChart();

    if (!skipAutoDay && period === 'daily' && currentHistoryItems.length > 0) {
      const latestDay = currentHistoryItems[currentHistoryItems.length - 1].label;
      $('dayPicker').value = latestDay;
      loadDayDetail(latestDay);
    }
  } catch (e) { showToast(e.message, true); }
}

function updateDaySliderUi() {
  const maxStart = Math.max(0, 24 - dayWindowHours);
  if (dayStartHour > maxStart) dayStartHour = maxStart;
  if (dayStartHour < 0) dayStartHour = 0;
  const isFull24 = dayWindowHours >= 24;
  if ($('dayWindowSlider')) $('dayWindowSlider').value = String(dayWindowHours);
  if ($('dayWindowLabel')) $('dayWindowLabel').textContent = `${dayWindowHours}h`;
  const panWrap = $('dayPanWrap');
  if (panWrap) panWrap.classList.toggle('pan-inactive', isFull24);
  if ($('dayStartSlider')) {
    $('dayStartSlider').disabled = isFull24;
    $('dayStartSlider').max = String(Math.max(1, maxStart));
    $('dayStartSlider').value = String(isFull24 ? 0 : dayStartHour);
  }
  if ($('dayPanPrevBtn')) $('dayPanPrevBtn').disabled = isFull24 || dayStartHour <= 0;
  if ($('dayPanNextBtn')) $('dayPanNextBtn').disabled = isFull24 || dayStartHour >= maxStart;
  const endHour = Math.min(24, dayStartHour + dayWindowHours);
  const startTxt = `${String(dayStartHour).padStart(2, '0')}:00`;
  const endTxt = `${String(endHour).padStart(2, '0')}:00`;
  if ($('dayPanLabel')) $('dayPanLabel').textContent = `${startTxt} – ${endTxt}`;
  if (cachedDayDetail && $('dayDetailTitle')) {
    const suffix = !isFull24 ? ` (${startTxt}–${endTxt})` : '';
    $('dayDetailTitle').textContent = `24-Hour Breakdown — ${cachedDayDetail.record_date}${suffix}`;
  }
}

function onDayWindowSlide(val) {
  dayWindowHours = Math.max(1, Math.min(24, parseInt(val, 10) || 24));
  localStorage.setItem('openicm_day_window_hours', String(dayWindowHours));
  updateDaySliderUi();
  if (cachedDayDetail) renderDayDetailChart();
}

function onDayStartSlide(val) {
  dayStartHour = Math.max(0, Math.min(24 - dayWindowHours, parseInt(val, 10) || 0));
  updateDaySliderUi();
  if (cachedDayDetail) renderDayDetailChart();
}

function nudgeDayStart(delta) {
  onDayStartSlide(dayStartHour + delta);
}

function renderDayDetailChart() {
  if (!cachedDayDetail) return;
  updateDaySliderUi();
  const hrs = cachedDayDetail.hourly || [];
  const startH = dayStartHour;
  const endH = Math.min(24, dayStartHour + dayWindowHours);

  // When zoomed in (< 24h) and high-res trend_samples exist for that window, plot minute-level Watts
  // so zooming down to 1h behaves just like the Live Power Flow chart on the front dashboard!
  const windowTrends = (dayWindowHours < 24 && cachedDayTrends.length)
    ? cachedDayTrends.filter(t => {
        const hh = parseInt(String(t.ts || '').slice(11, 13), 10);
        return !Number.isNaN(hh) && hh >= startH && hh < endH;
      })
    : [];

  const th = getChartTheme();
  const isLine = currentHistoryChartType === 'line' || currentHistoryChartType === 'area';
  const isStacked = currentHistoryChartType === 'stacked';
  const fill = currentHistoryChartType === 'area';
  const canvas = $('dayHourlyChart');
  if (!canvas) return;

  // If user selected Battery Volts / Amps / SOC on 24h breakdown, plot from trend_samples in the window!
  if (currentDayMetric !== 'power') {
    const tList = (cachedDayTrends || []).filter(t => {
      const hh = parseInt(String(t.ts || '').slice(11, 13), 10);
      return !Number.isNaN(hh) && hh >= startH && hh < endH;
    });
    const mMap = {
      batt_v: { label: 'Battery Voltage (V)', key: 'battery_v', color: '#10b981' },
      batt_a: { label: 'Battery Current (A)', key: 'battery_a', color: '#0284c7' },
      batt_soc: { label: 'Battery SOC (%)', key: 'battery_soc', color: '#f59e0b' },
    };
    const cfg = mMap[currentDayMetric] || mMap.batt_v;
    dayHourlyChart = createChartSafe('dayHourlyChart', {
      type: 'line',
      data: {
        labels: tList.map(t => String(t.ts || '').slice(11, 16)),
        datasets: [{
          label: cfg.label,
          data: tList.map(t => Number(t[cfg.key] || 0)),
          borderColor: cfg.color,
          backgroundColor: `${cfg.color}28`,
          fill: currentHistoryChartType === 'area',
          tension: 0.25,
          pointRadius: 0,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        plugins: { legend: { labels: { color: th.text } } },
        scales: {
          x: { ticks: { color: th.tick, maxTicksLimit: 12 }, grid: { display: false } },
          y: { ticks: { color: th.tick }, grid: { color: th.grid } },
        },
      },
    });
    return;
  }

  if (windowTrends.length >= 2) {
    const useLine = isLine || windowTrends.length > 30;
    const mkW = (label, data, color, fillColor) => ({
      label,
      data,
      borderColor: color,
      backgroundColor: useLine ? fillColor : color,
      fill: useLine ? fill : false,
      tension: 0.25,
      pointRadius: 0,
    });
    dayHourlyChart = createChartSafe('dayHourlyChart', {
      type: useLine ? 'line' : 'bar',
      data: {
        labels: windowTrends.map(t => String(t.ts || '').slice(11, 16)),
        datasets: [
          mkW('Solar PV (W)', windowTrends.map(t => Math.round(t.pv_w || 0)), '#f59e0b', 'rgba(245, 158, 11, 0.18)'),
          mkW('Battery (W)', windowTrends.map(t => Math.round(t.battery_w || 0)), '#10b981', 'rgba(16, 185, 129, 0.18)'),
          mkW('Grid (W)', windowTrends.map(t => Math.round(t.grid_w || 0)), '#ef4444', 'rgba(239, 68, 68, 0.18)'),
          mkW('Home Load (W)', windowTrends.map(t => Math.round(t.load_w || 0)), th.loadColor, 'rgba(124, 58, 237, 0.16)'),
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        plugins: { legend: { labels: { color: th.text } } },
        scales: {
          x: { stacked: !useLine && isStacked, ticks: { color: th.tick, maxTicksLimit: 12 }, grid: { display: false } },
          y: { stacked: !useLine && isStacked, ticks: { color: th.tick }, grid: { color: th.grid } },
        },
      },
    });
    return;
  }

  const slicedHrs = hrs.filter(h => h.hour >= startH && h.hour < endH);
  dayHourlyChart = createChartSafe('dayHourlyChart', {
    type: isLine ? 'line' : 'bar',
    data: {
      labels: slicedHrs.map(h => `${String(h.hour).padStart(2, '0')}:00`),
      datasets: buildEnergyDatasets(
        slicedHrs.map(h => +(h.pv_kwh || 0).toFixed(2)),
        slicedHrs.map(h => +(h.charge_kwh || 0).toFixed(2)),
        slicedHrs.map(h => +(h.grid_kwh || 0).toFixed(2)),
        slicedHrs.map(h => +(h.load_kwh || 0).toFixed(2)),
      ),
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { labels: { color: th.text } } },
      scales: {
        x: { stacked: isStacked, ticks: { color: th.tick }, grid: { display: false } },
        y: { stacked: isStacked, ticks: { color: th.tick }, grid: { color: th.grid } },
      },
    },
  });
}

async function loadDayDetail(dateStr) {
  if (!dateStr) return;
  try {
    const [res, trendsRes] = await Promise.all([
      api(`/api/history/day/${dateStr}`),
      api(`/api/history/trends?date=${encodeURIComponent(dateStr)}`).catch(() => ({ items: [] })),
    ]);
    cachedDayDetail = res;
    cachedDayTrends = trendsRes.items || [];
    const d = res.daily;
    const hrs = res.hourly || [];

    // Populate the 5-card KPI summary strip for this specific day
    const sumH = (k) => hrs.reduce((s, h) => s + Number(h[k] || 0), 0);
    const dayGrid = d ? Number(d.grid_kwh || 0) : sumH('grid_kwh');
    const dayLoad = d ? Number(d.load_kwh || 0) : sumH('load_kwh');
    const dayPv = d ? Number(d.pv_kwh || 0) : sumH('pv_kwh');
    const dayChg = d ? Number(d.battery_charge_kwh || 0) : sumH('charge_kwh');
    const dayDis = d ? Number(d.battery_discharge_kwh || 0) : sumH('discharge_kwh');
    if ($('dayTotGrid')) $('dayTotGrid').textContent = `${dayGrid.toFixed(2)} kWh`;
    if ($('dayTotLoad')) $('dayTotLoad').textContent = `${dayLoad.toFixed(2)} kWh`;
    if ($('dayTotPv')) $('dayTotPv').textContent = `${dayPv.toFixed(2)} kWh`;
    if ($('dayTotChg')) $('dayTotChg').textContent = `${dayChg.toFixed(2)} kWh`;
    if ($('dayTotDis')) $('dayTotDis').textContent = `${dayDis.toFixed(2)} kWh`;

    if (d) {
      const parts = [
        `Peak Load: ${Math.round(d.max_load_w || 0)}W`,
        `Peak PV: ${Math.round(d.max_pv_w || 0)}W`,
        d.min_soc != null ? `SOC: ${Math.round(d.min_soc)}%–${Math.round(d.max_soc || 0)}%` : null,
        d.min_batt_v != null ? `Batt: ${Number(d.min_batt_v).toFixed(1)}V–${Number(d.max_batt_v || 0).toFixed(1)}V` : null,
        d.max_inv_temp != null ? `Max Temp: ${fmtTemp(d.max_inv_temp, 0)}` : null,
      ].filter(Boolean);
      $('dayDetailStats').textContent = parts.join(' · ');
    } else {
      $('dayDetailStats').textContent = 'No daily summary recorded for this date.';
    }

    renderDayDetailChart();
  } catch (e) { console.error(e); }
}

// ---------- Inverters & Alarms ----------
async function loadAlarmsAndLogs() {
  try {
    const [alarmsRes, logsRes] = await Promise.all([api('/api/alarms?limit=50'), api('/api/logs?limit=50')]);
    $('alarmHistoryBody').innerHTML = (alarmsRes.items || []).map(a => `
      <tr>
        <td>${a.ts}</td>
        <td>Inv ${a.inverter_id}</td>
        <td><strong>${a.code}</strong></td>
        <td>${a.description}</td>
        <td>${a.active ? '<span style="color:#ef4444">ACTIVE</span>' : 'Cleared'}</td>
      </tr>
    `).join('') || '<tr><td colspan="5" class="muted">No alarm history recorded.</td></tr>';

    $('cmdLogBody').innerHTML = (logsRes.items || []).map(l => `
      <tr>
        <td>${l.ts}</td>
        <td>${l.source}</td>
        <td><strong>${l.command}</strong></td>
        <td>${l.detail}</td>
      </tr>
    `).join('') || '<tr><td colspan="4" class="muted">No commands logged yet.</td></tr>';
  } catch (e) { console.error(e); }
}

async function applyInverterParams() {
  if (!syncedParamSnapshot) {
    return showToast('Wait for live sync from inverter before applying parameters', true);
  }
  const scope = $('ctrlTargetScope').value;
  const labels = {
    selected: `Inverter ${selectedInverterId}`,
    main: 'Main / Parallel Bank',
    charger_only: 'Charger-Only Units',
    all: 'All Inverters',
  };
  const targetLabel = labels[scope] || 'Inverters';

  // Compute diff-only payload so unchanged settings are NEVER needlessly rewritten
  const nextVals = {
    max_ac_charge_amps: parseInt($('ctrlAcAmps').value, 10),
    max_total_charge_amps: parseInt($('ctrlTotAmps').value, 10),
    bulk_voltage: Number(parseFloat($('ctrlBulkV').value).toFixed(1)),
    float_voltage: Number(parseFloat($('ctrlFloatV').value).toFixed(1)),
    back_to_grid_voltage: Number(parseFloat($('ctrlBtgV').value).toFixed(1)),
    back_to_discharge_voltage: Number(parseFloat($('ctrlBtdV').value).toFixed(1)),
    overload_restart: $('ctrlOverloadRestart').checked,
    overtemp_restart: $('ctrlOvertempRestart').checked,
  };

  const body = {
    inverter_id: scope === 'selected' ? selectedInverterId : null,
    role: (scope === 'main' || scope === 'charger_only') ? scope : null,
  };
  const diffLines = [];
  for (const [k, v] of Object.entries(nextVals)) {
    if (v !== syncedParamSnapshot[k] && !(typeof v === 'number' && isNaN(v))) {
      body[k] = v;
      diffLines.push(`• ${k.replace(/_/g, ' ')}: ${syncedParamSnapshot[k]} → ${v}`);
    }
  }
  if (diffLines.length === 0) {
    return showToast('No parameter values were changed from the synced inverter state.');
  }

  // Two-step confirmation gate
  if (!confirm(`Step 1 of 2 — Review Changes for ${targetLabel}:\n\n${diffLines.join('\n')}\n\nContinue to final confirmation?`)) return;
  if (!confirm(`Step 2 of 2 — FINAL CONFIRMATION:\n\nAre you 100% sure you want to write these ${diffLines.length} setting(s) to live inverter hardware (${targetLabel})?`)) return;

  try {
    const res = await api('/api/inverter/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const el = $('invCtrlStatus');
    el.classList.remove('hidden');
    el.textContent = res.ok ? `✓ Parameters applied to ${targetLabel}.` : '⚠ Some parameters failed; check audit log.';
    syncedParamSnapshot = null; // Force fresh sync after write
    loadAlarmsAndLogs();
  } catch (e) { showToast(e.message, true); }
}

async function clearAlarmHistory() {
  if (!confirm('Clear all resolved/past alarms from visible Alarm History?\n\nCurrently active hardware alarms will remain visible until resolved.')) return;
  try {
    const res = await api('/api/alarms/history', { method: 'DELETE' });
    showToast(`Cleared ${res.deleted} resolved alarm(s) from history`);
    loadAlarmsAndLogs();
  } catch (e) { showToast(e.message, true); }
}

async function recheckAlarmsNow() {
  try {
    const res = await api('/api/alarms/recheck', { method: 'POST' });
    const cnt = (res.active_alarms || []).length;
    showToast(cnt === 0 ? 'Re-polled inverters: no active faults' : `Re-polled inverters: ${cnt} active alarm(s)`);
    loadAlarmsAndLogs();
  } catch (e) { showToast(e.message, true); }
}

async function acknowledgeAlarms() {
  try {
    const res = await api('/api/alarms/acknowledge', { method: 'POST' });
    if ($('alarmBanner')) $('alarmBanner').classList.add('hidden');
    if ($('navAlarmBadge')) $('navAlarmBadge').classList.add('hidden');
    showToast(`Cleared ${res.acknowledged} alarm(s) from dashboard`);
    const st = await api('/api/status');
    renderStatus(st);
    loadAlarmsAndLogs();
  } catch (e) { showToast(e.message, true); }
}

function setSendRawEnabled(enabled) {
  const btn = $('sendRawCmdBtn');
  if (btn) btn.disabled = !enabled;
}

function onRawCmdInput() {
  const val = ($('rawPi30Input').value || '').trim();
  setSendRawEnabled(val.length > 0);
}

function sendQuickRawCmd(cmd) {
  $('rawPi30Input').value = cmd;
  setSendRawEnabled(false); // Quick button sends immediately; keep Send greyed out until user edits text box
  sendRawPi30(cmd);
}

function prefillRawCmd(cmd) {
  $('rawPi30Input').value = cmd;
  setSendRawEnabled(true);
  $('rawPi30Input').focus();
}

const ADV_CMD_READ = [
  ['QID', 'Inverter serial number'],
  ['QSID', 'Extended serial number (newer MAX/MKS2)'],
  ['QVFW', 'Main CPU firmware version'],
  ['QVFW2', 'Secondary / SCC CPU firmware version'],
  ['QVFW3', 'Remote Panel / Display CPU firmware version'],
  ['QMN', 'Model name (e.g. MKS2-11000)'],
  ['QPI', 'Protocol ID (e.g. PI30)'],
  ['QMOD', 'Operating mode (Line, Battery, Standby, Fault)'],
  ['QPIGS', 'General live status (V, Hz, W, Load %, Batt, PV1)'],
  ['QPIGS2', 'PV2 MPPT live status (dual-MPPT models)'],
  ['QPGS0', 'Parallel cluster unit 0 (Master HS) status'],
  ['QPGS1', 'Parallel cluster unit 1 (Slave SL) status'],
  ['QPIWS', 'Live warning & fault bitfield'],
  ['QPIRI', 'Device ratings & active settings'],
  ['QFLAG', 'Feature enable/disable flags'],
  ['QDI', 'Factory default setting values'],
  ['QMUCHGCR', 'Supported AC charging current steps (A)'],
  ['QMCHGCR', 'Supported total charging current steps (A)'],
  ['QOPM', 'Current output mode (Single / Parallel / 3-Phase)'],
  ['QT', 'Inverter internal date & time'],
  ['QET', 'Total lifetime PV energy generated (Wh)'],
];
const ADV_CMD_WRITE = [
  ['POP00', 'Output priority: Utility / Grid first'],
  ['POP01', 'Output priority: Solar first / SUB'],
  ['POP02', 'Output priority: SBU (Solar-Battery-Utility)'],
  ['PCP02', 'Charger priority: Solar + Utility'],
  ['PCP03', 'Charger priority: Solar Only (no AC charge)'],
  ['MUCHGC060', 'Set Max AC charge current (e.g. 060 = 60A)'],
  ['MNCHGC100', 'Set Max Total charge current (e.g. 100 = 100A)'],
  ['PCVV55.2', 'Set Bulk / C.V. charging voltage'],
  ['PBFT54.0', 'Set Float charging voltage'],
  ['PBCV48.0', 'Set Back-to-Grid voltage'],
  ['PBDV53.0', 'Set Back-to-Discharge voltage'],
  ['PEu', 'Enable auto-restart on transient overload'],
  ['PEv', 'Enable auto-restart on transient over-temp'],
  ['PEa / PDa', 'Enable (PEa) or Disable (PDa) buzzer'],
  ['PEx / PDx', 'Enable (PEx) or Disable (PDx) LCD backlight'],
];
const ADV_CMD_CAUTION = [
  ['PSDV44.0', 'CAUTION: Low DC cut-off voltage — wrong value risks battery damage or instant shutdown!'],
  ['PBT02', 'CAUTION: Battery type (00 AGM, 01 Flooded, 02 User) — changing from 02 overwrites custom voltages!'],
  ['PGR00', 'CAUTION: AC input range (00 Appliance, 01 UPS) — UPS mode may drop unstable grid!'],
  ['F50', 'DANGER: Output frequency (F50/F60) — NEVER change on live grid or parallel system!'],
  ['POPM1', 'DANGER: Output mode (Single/Parallel/3-Phase) — Standby ONLY; wrong setting causes parallel fault!'],
  ['PF', 'DANGER: Factory Reset — wipes ALL custom voltages, limits, and parallel settings!'],
];

let _advCmdRendered = false;
function toggleAdvancedCmdRef() {
  const panel = $('advCmdRefPanel');
  const btn = $('advCmdToggleBtn');
  if (!panel) return;
  const willShow = panel.classList.contains('hidden');
  panel.classList.toggle('hidden', !willShow);
  if (btn) btn.textContent = willShow ? 'Advanced Command Reference ▴' : 'Advanced Command Reference ▾';
  if (willShow && !_advCmdRendered) {
    _advCmdRendered = true;
    const render = (elId, list, cls) => {
      $(elId).innerHTML = list.map(([c, desc]) =>
        `<button type="button" class="cmd-ref-btn ${cls}" onclick="prefillRawCmd('${c.split(' ')[0]}')"><code>${c}</code><small>${desc}</small></button>`
      ).join('');
    };
    render('advCmdReadGrid', ADV_CMD_READ, '');
    render('advCmdWriteGrid', ADV_CMD_WRITE, '');
    render('advCmdCautionGrid', ADV_CMD_CAUTION, 'cmd-caution');
  }
}

async function sendRawPi30(explicitCmd = null) {
  const cmd = (explicitCmd != null ? explicitCmd : ($('rawPi30Input').value || '')).trim();
  if (!cmd) return showToast('Enter an inverter command first', true);
  setSendRawEnabled(false);
  const out = $('rawPi30Output');
  out.classList.remove('hidden');
  out.textContent = `Sending '${cmd}' to Inverter ${selectedInverterId}...`;
  try {
    const res = await api('/api/inverter/raw-command', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ command: cmd, inverter_id: selectedInverterId || 1 }),
    });
    out.textContent = `[Inv ${res.inverter_id}] ${res.command} -> (${res.ok ? 'OK' : 'ERROR'})\n${res.response}`;
  } catch (e) {
    out.textContent = `✗ ${e.message}`;
  }
}

// ---------- Battery Percentage (SOC) Calculation Method ----------
let selectedSocMode = 'coulomb';

function selectSocMethod(mode) {
  selectedSocMode = mode || 'coulomb';
  const map = {
    voltage: ['socOptVoltage', 'socRadioVoltage'],
    coulomb: ['socOptCoulomb', 'socRadioCoulomb'],
    rs485: ['socOptRs485', 'socRadioRs485'],
  };
  Object.entries(map).forEach(([k, [cardId, radioId]]) => {
    const active = k === selectedSocMode;
    if ($(cardId)) $(cardId).classList.toggle('active', active);
    if ($(radioId)) $(radioId).checked = active;
  });
}

function renderSocMethodStatus(info) {
  if (!info) return;
  if ($('socMethodActiveSummary')) {
    $('socMethodActiveSummary').textContent = `Active Source: ${info.source_label || info.mode}`;
  }
  if ($('socLearnedCapVal')) {
    const learned = Number(info.learned_capacity_ah || 0);
    $('socLearnedCapVal').textContent = learned >= 20 ? `${learned.toFixed(1)} Ah` : 'Learning...';
  }
  if ($('socStatTracked')) {
    const estTag = info.capacity_is_estimated ? ' (Auto/Est)' : '';
    $('socStatTracked').textContent = `${Number(info.remaining_ah || 0).toFixed(1)} / ${Number(info.effective_capacity_ah || 0).toFixed(0)} Ah${estTag} (${Number(info.coulomb_soc || 0).toFixed(1)}%)`;
  }
  if ($('socStatSeenV')) {
    $('socStatSeenV').textContent = (info.min_v_seen != null && info.max_v_seen != null)
      ? `${Number(info.min_v_seen).toFixed(1)} V – ${Number(info.max_v_seen).toFixed(1)} V`
      : 'Waiting for readings...';
  }
  if ($('socStatSeenA')) {
    $('socStatSeenA').textContent = (info.min_a_seen != null && info.max_a_seen != null)
      ? `${Number(info.min_a_seen).toFixed(1)} A to +${Number(info.max_a_seen).toFixed(1)} A`
      : 'Waiting for readings...';
  }
  if ($('socRs485LiveStats')) {
    const online = info.bms_online_count || 0;
    const total = info.bms_total_packs || 0;
    $('socRs485LiveStats').textContent = online > 0
      ? `✓ ${online} / ${total} BMS pack(s) online and reporting live SOC`
      : (total > 0 ? `Waiting for ${total} configured BMS pack(s) to respond` : 'No BMS packs configured yet');
  }
}

async function saveSocMethodSettings() {
  const capVal = parseFloat($('socCoulombAh') ? $('socCoulombAh').value : '0');
  const capAh = (!isNaN(capVal) && capVal >= 0) ? capVal : 0;
  const hybrid = $('socCoulombHybrid') ? $('socCoulombHybrid').checked : true;
  const chemistry = $('socCoulombChemistry') ? $('socCoulombChemistry').value : 'lifepo4';
  try {
    await api('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        bms: {
          soc_mode: selectedSocMode,
          coulomb_chemistry: chemistry,
          coulomb_capacity_ah: capAh,
          coulomb_auto_hybrid: hybrid,
        },
      }),
    });
    const labels = {
      voltage: 'Voltage Estimate',
      coulomb: 'Capacity Used (Coulomb Counter)',
      rs485: 'RS485 BMS Communications',
    };
    showToast(`Battery SOC method saved: ${labels[selectedSocMode] || selectedSocMode}`);
    const st = await api('/api/status');
    renderStatus(st);
  } catch (e) { showToast(e.message, true); }
}

async function calibrateSocFull() {
  try {
    const res = await api('/api/bms/soc-calibrate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ soc_pct: 100.0 }),
    });
    if (res.soc_method) renderSocMethodStatus(res.soc_method);
    showToast('Coulomb counter anchored to 100% Full');
  } catch (e) { showToast(e.message, true); }
}

// ---------- Settings & ICM Migration ----------
async function loadSettings() {
  try {
    const s = await api('/api/settings');
    currentSettings = s;
    const bmsCfg = s.bms || {};
    selectSocMethod(bmsCfg.soc_mode || 'coulomb');
    if ($('socCoulombChemistry')) {
      $('socCoulombChemistry').value = bmsCfg.coulomb_chemistry || 'lifepo4';
    }
    if ($('socCoulombAh')) {
      $('socCoulombAh').value = bmsCfg.coulomb_capacity_ah > 0 ? bmsCfg.coulomb_capacity_ah : '';
    }
    if ($('socCoulombHybrid')) {
      $('socCoulombHybrid').checked = bmsCfg.coulomb_auto_hybrid !== false;
    }
    const auto = s.automation || {};
    let mode = 'scheduled';
    if (!auto.enabled) mode = 'off';
    else if (auto.use_dynamic_tariff && auto.fallback_to_schedule) mode = 'dynamic_fallback';
    else if (auto.use_dynamic_tariff) mode = 'dynamic';
    else mode = 'scheduled';
    selectAutomationMode(mode);
    $('autoCheapThresh').value = auto.tariff_price_threshold_pence ?? 12;
    $('autoCheapAmps').value = auto.tariff_cheap_charge_amps ?? 60;
    $('autoPlungeThresh').value = auto.tariff_plunge_threshold_pence ?? 0;
    $('autoPlungeAmps').value = auto.tariff_plunge_charge_amps ?? 80;
    $('autoCheapestN').value = auto.tariff_cheapest_n_slots ?? 0;
    $('autoSocGuard').checked = !!auto.use_soc_guard;
    $('autoSocGrid').value = auto.soc_to_grid ?? 25;
    $('autoSocStop').value = auto.soc_stop_ac_charge ?? 95;

    const t = s.tariff || {};
    $('tariffProvider').value = t.provider || 'octopus';
    const octo = t.octopus || {};
    $('octoMode').value = octo.mode || 'public';
    $('octoProduct').value = octo.product_code || '';
    $('octoTariff').value = octo.tariff_code || '';
    $('octoAccount').value = octo.account_number || '';
    $('octoApiKey').value = octo.api_key || '';

    const gen = t.generic_json || {};
    $('genPreset').value = gen.preset || 'custom';
    $('genUrl').value = gen.url || '';
    $('genAuthType').value = gen.auth_type || 'none';
    $('genHeaderName').value = gen.auth_header_name || 'X-API-Key';
    $('genApiKey').value = gen.api_key || '';
    $('genItemsPath').value = gen.items_path || '';
    $('genStartField').value = gen.start_field || 'valid_from';
    $('genEndField').value = gen.end_field || 'valid_to';
    $('genPriceField').value = gen.price_field || 'value_inc_vat';
    $('genMultiplier').value = gen.price_multiplier ?? 1.0;
    toggleTariffProviderFields();
    toggleOctopusMode();

    const sys = s.system || {};
    $('setSiteName').value = sys.site_name || 'My Solar System';
    if ($('setTimezone')) {
      const tz = sys.timezone || 'auto';
      if (![...$('setTimezone').options].some(o => o.value === tz)) {
        const opt = document.createElement('option');
        opt.value = tz; opt.textContent = tz;
        $('setTimezone').appendChild(opt);
      }
      $('setTimezone').value = tz;
    }
    const langCode = sys.language || localStorage.getItem('openicm_lang') || 'en';
    if (window.populateLanguageSelector) window.populateLanguageSelector($('setLanguage'), langCode);
    if (window.applyLanguage) window.applyLanguage(langCode);
    tempUnit = String(sys.temp_unit || localStorage.getItem('openicm_temp_unit') || 'C').toUpperCase() === 'F' ? 'F' : 'C';
    localStorage.setItem('openicm_temp_unit', tempUnit);
    if ($('setTempUnit')) $('setTempUnit').value = tempUnit;
    if ($('uiReducedMotion')) $('uiReducedMotion').checked = localStorage.getItem('openicm_reduced_motion') === '1';
    if ($('uiForceScrollDock')) $('uiForceScrollDock').checked = localStorage.getItem('openicm_force_scroll') === '1';
    const hw = s.hardware || {};
    const drvVal = (hw.driver === 'simulator' && !isDevMode) ? 'voltronic_pi30' : (hw.driver || 'voltronic_pi30');
    if ($('setDriver')) $('setDriver').value = drvVal;
    activeModelId = hw.model || 'mks_5k';
    if ($('setModelId')) $('setModelId').value = activeModelId;
    updateSelectedModelBanner();
    $('setUsbWatchdog').checked = hw.usb_watchdog_enabled !== false;
    fleetConfig = (hw.inverters || []).map((inv, idx) => {
      const rawSn = String(inv.serial_number || '').trim();
      const validSn = rawSn && rawSn.length >= 8 && rawSn.length <= 20 && /^\d+$/.test(rawSn) && !/^[01]+$/.test(rawSn) ? rawSn : '';
      return {
        id: inv.id || idx + 1,
        name: inv.name || `Inverter ${idx + 1}`,
        role: inv.role || 'main',
        serial_number: validSn,
        port: inv.port || `/dev/ttyUSB${idx}`,
        baudrate: inv.baudrate || 2400,
        transport: inv.transport || 'serial',
      };
    });
    renderFleetRows();

    const mq = (s.integrations || {}).mqtt || {};
    $('mqttEnabled').checked = !!mq.enabled;

    const bms = s.bms || {};
    $('bmsPrimarySoc').checked = bms.use_as_primary_soc !== false;
    const rawPacks = Array.isArray(bms.packs)
      ? bms.packs
      : (bms.driver && bms.driver !== 'none' ? [bms] : []);
    bmsPacksConfig = rawPacks.map((p, idx) => ({
      id: p.id || idx + 1,
      name: p.name || `Battery ${idx + 1}`,
      driver: p.driver || 'simulator',
      port: p.port || `/dev/ttyUSB${idx + 2}`,
      baudrate: p.baudrate || 9600,
      cell_count: p.cell_count || 16,
      capacity_ah: p.capacity_ah || 360,
      address: p.address ?? idx,
      mac_locked: !!p.mac_locked,
    }));
    renderBmsPackRows();
    $('mqttHost').value = mq.host || '127.0.0.1';
    $('mqttPort').value = mq.port || 1883;
    $('mqttUser').value = mq.username || '';
    $('mqttPass').value = mq.password || '';
    $('mqttHa').checked = !!mq.ha_discovery;
    $('mqttCompat').checked = !!mq.icm_compat_topics;

    const em = (s.integrations || {}).emoncms || {};
    $('emonEnabled').checked = !!em.enabled;
    $('emonUrl').value = em.url || 'http://localhost/emoncms';
    $('emonKey').value = em.api_key || '';
    $('emonNode').value = em.node || 'OpenICM';

    if ($('setGithubRepo')) $('setGithubRepo').value = sys.github_repo || 'Icereturns/OpenICM';
    loadPiMigrationStatus();
    loadUpdateStatus();
    loadGithubUpdateStatus();
  } catch (e) { console.error(e); }
}

async function loadUpdateStatus() {
  try {
    const info = await api('/api/system/update-status');
    if ($('updateDirPath')) $('updateDirPath').textContent = info.updates_dir;
    const note = $('updateReadyNote');
    if (note) {
      note.textContent = info.ready
        ? `✓ Update ready to apply: ${info.found_items.join(', ')}`
        : 'Folder is currently empty. Copy new OpenICM files there, then click Check Folder or Apply.';
    }
  } catch (e) { console.error(e); }
}

async function applyStagedUpdate() {
  if (!confirm('Apply staged OpenICM update now?\n\nYour database, settings, and schedules are preserved. OpenICM will back up the current code and restart automatically.')) return;
  const out = $('updateApplyOutput');
  out.classList.remove('hidden');
  out.textContent = 'Applying update & creating backup... please wait.';
  try {
    const res = await api('/api/system/apply-update', { method: 'POST' });
    out.textContent = `✓ Updated: ${(res.updated || []).join(', ')}${res.pip_note ? ' · ' + res.pip_note : ''}. ${res.restarting ? 'Restarting OpenICM service — page will reload in 5s...' : 'Please restart the server to load new backend changes.'}`;
    showToast('Update applied successfully!');
    if (res.restarting) {
      setTimeout(() => location.reload(), 5500);
    } else {
      loadUpdateStatus();
    }
  } catch (e) {
    out.textContent = `✗ ${e.message}`;
    showToast(e.message, true);
  }
}

async function uploadUpdateZip() {
  const input = $('updateZipFile');
  if (!input || !input.files || !input.files[0]) return showToast('Select an OpenICM .zip file first', true);
  if (!confirm(`Upload and apply update from "${input.files[0].name}"?\n\nYour database and settings will not be overwritten.`)) return;
  const out = $('updateApplyOutput');
  out.classList.remove('hidden');
  out.textContent = 'Uploading, extracting & applying update... please wait.';
  const fd = new FormData();
  fd.append('file', input.files[0]);
  try {
    const res = await api('/api/system/upload-update-zip', { method: 'POST', body: fd });
    out.textContent = `✓ Updated from zip: ${(res.updated || []).join(', ')}${res.pip_note ? ' · ' + res.pip_note : ''}. ${res.restarting ? 'Restarting OpenICM service — page will reload in 5s...' : 'Please restart the server to load new backend changes.'}`;
    showToast('Zip update applied!');
    if (res.restarting) {
      setTimeout(() => location.reload(), 5500);
    } else {
      loadUpdateStatus();
    }
  } catch (e) {
    out.textContent = `✗ ${e.message}`;
    showToast(e.message, true);
  }
}

async function loadPiMigrationStatus() {
  try {
    const st = await api('/api/system/migration-status');
    const el = $('piMigStatus');
    if (!el) return;
    if (!st.is_linux) {
      el.textContent = `Running on ${st.platform}. Once deployed to your Raspberry Pi, use these buttons (or the Pi Desktop "OpenICM Migrate / Revert" shortcut) to switch startup between ICM and OpenICM.`;
    } else if (st.migrated_at) {
      el.textContent = `✓ Migrated from legacy ICM on ${st.migrated_at}. Autostart backup is saved and ready if you ever need Emergency Revert.`;
    } else {
      el.textContent = 'Running on Linux / Raspberry Pi. Click Migrate to back up ICM autostart, import ICMSolar.db, and switch startup to OpenICM.';
    }
  } catch (e) { console.error(e); }
}

async function migrateFromIcmOnPi() {
  if (!confirm('Migrate Raspberry Pi startup from Legacy ICM to OpenICM?\n\nThis will stop legacy ICM, back up its autostart files, import ICMSolar.db, and set OpenICM to start on boot. Your original ICM folder is never modified.')) return;
  const out = $('piMigOutput');
  out.classList.remove('hidden');
  out.textContent = 'Running safe migration... please wait.';
  try {
    const res = await api('/api/system/migrate-from-icm', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ icm_dir: $('piIcmDir').value.trim() }),
    });
    out.textContent = res.output || 'Migration complete!';
    showToast('Migrated from ICM to OpenICM!');
    loadPiMigrationStatus();
  } catch (e) {
    out.textContent = `✗ ${e.message}`;
    showToast(e.message, true);
  }
}

async function emergencyRevertToIcm() {
  if (!confirm('EMERGENCY REVERT TO LEGACY ICM?\n\nThis will stop OpenICM, remove OpenICM from Raspberry Pi startup, and restore your backed-up legacy ICM startup entries.')) return;
  const out = $('piMigOutput');
  out.classList.remove('hidden');
  out.textContent = 'Reverting to legacy ICM...';
  try {
    const res = await api('/api/system/revert-to-icm', { method: 'POST' });
    out.textContent = res.output || 'Reverted to legacy ICM. You can now reboot your Pi.';
    showToast('Reverted startup to legacy ICM');
  } catch (e) {
    out.textContent = `✗ ${e.message}`;
    showToast(e.message, true);
  }
}

function formatFleetSummary(list) {
  const total = list.length;
  if (total === 0) return '0 Inverters';
  const nMain = list.filter(i => (i.role || 'main') === 'main').length;
  const nChg = list.filter(i => i.role === 'charger_only').length;
  const nStd = list.filter(i => i.role === 'standalone').length;
  if (nChg === 0 && nStd === 0) {
    return nMain === 1 ? '1 Inverter (Standalone)' : `${nMain} Inverters (Parallel)`;
  }
  const parts = [];
  if (nMain > 0) parts.push(`${nMain} Parallel`);
  if (nChg > 0) parts.push(`${nChg} Charger${nChg === 1 ? '' : 's'}`);
  if (nStd > 0) parts.push(`${nStd} Standalone`);
  return `${parts.join(' + ')} (${total} Total)`;
}

function matchBrowserTimezone() {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (!tz) return;
    const sel = $('setTimezone');
    if (sel) {
      if (![...sel.options].some(o => o.value === tz)) {
        const opt = document.createElement('option');
        opt.value = tz; opt.textContent = tz;
        sel.appendChild(opt);
      }
      sel.value = tz;
      showToast(`Selected browser timezone: ${tz} (click Save Hardware Settings)`);
    }
  } catch (e) { showToast('Could not detect browser timezone', true); }
}

function moveInverterRow(idx, delta) {
  const target = idx + delta;
  if (target < 0 || target >= fleetConfig.length) return;
  const tmp = fleetConfig[idx];
  fleetConfig[idx] = fleetConfig[target];
  fleetConfig[target] = tmp;
  fleetConfig.forEach((inv, i) => { inv.id = i + 1; });
  renderFleetRows();
}

function renderFleetRows() {
  const badge = $('fleetSummaryBadge');
  if (badge) badge.textContent = formatFleetSummary(fleetConfig);

  $('fleetRows').innerHTML = fleetConfig.map((inv, idx) => `
    <div class="fleet-row">
      <div class="fleet-line-1">
        <div class="reorder-btns">
          <strong>#${idx + 1}</strong>
          <button type="button" class="reorder-btn" onclick="moveInverterRow(${idx}, -1)" ${idx === 0 ? 'disabled' : ''} title="Move Up">▲</button>
          <button type="button" class="reorder-btn" onclick="moveInverterRow(${idx}, 1)" ${idx === fleetConfig.length - 1 ? 'disabled' : ''} title="Move Down">▼</button>
        </div>
        <input type="text" class="touch-input" value="${inv.name}" onchange="fleetConfig[${idx}].name = this.value" placeholder="Inverter Name" title="Inverter Name" />
        <select class="touch-input" onchange="fleetConfig[${idx}].role = this.value; renderFleetRows();" title="Inverter Role / Group">
          <option value="main" ${(inv.role || 'main') === 'main' ? 'selected' : ''}>Main / Parallel</option>
          <option value="charger_only" ${inv.role === 'charger_only' ? 'selected' : ''}>Charger Only</option>
          <option value="standalone" ${inv.role === 'standalone' ? 'selected' : ''}>Standalone (Manual)</option>
        </select>
        <button class="btn btn-sm btn-danger" onclick="removeInverterRow(${idx})" ${fleetConfig.length <= 1 ? 'disabled' : ''} title="Remove Inverter">✕</button>
      </div>
      <div class="fleet-line-2">
        <div class="fleet-sub-field">
          <span class="fleet-sub-lbl">Serial #</span>
          <div class="readonly-serial" title="Hardware Serial # (read-only — populated via Scan & Auto-Bind)">${inv.serial_number || 'Not yet bound'}</div>
        </div>
        <div class="fleet-sub-field">
          <span class="fleet-sub-lbl">USB Port</span>
          <input type="text" class="touch-input" value="${inv.port}" onchange="fleetConfig[${idx}].port = this.value" placeholder="/dev/ttyUSB${idx}" title="Fallback Port" />
        </div>
        <div class="fleet-sub-field">
          <span class="fleet-sub-lbl">Transport</span>
          <select class="touch-input" onchange="fleetConfig[${idx}].transport = this.value">
            <option value="serial" ${inv.transport === 'serial' ? 'selected' : ''}>Serial</option>
            <option value="hidraw" ${inv.transport === 'hidraw' ? 'selected' : ''}>HID</option>
          </select>
        </div>
      </div>
    </div>
  `).join('');
}

function addInverterRow() {
  const n = fleetConfig.length + 1;
  fleetConfig.push({ id: n, name: `Inverter ${n}`, role: 'main', serial_number: '', port: `/dev/ttyUSB${n - 1}`, baudrate: 2400, transport: 'serial' });
  renderFleetRows();
}

function removeInverterRow(idx) {
  if (fleetConfig.length <= 1) return;
  fleetConfig.splice(idx, 1);
  fleetConfig.forEach((inv, i) => { inv.id = i + 1; });
  renderFleetRows();
}

async function scanAndAutoPinInverters() {
  const el = $('hwStatus');
  el.classList.remove('hidden');
  el.textContent = 'Scanning USB/serial ports for Voltronic inverters (QID)...';
  try {
    const res = await api('/api/hardware/discover?auto_pin=true', { method: 'POST' });
    const count = (res.discovered || []).length;
    const modelNote = res.auto_model_label ? ` · Auto-selected model: ${res.auto_model_label}` : '';
    el.textContent = count > 0
      ? `✓ Found & pinned ${count} inverter(s) by Serial Number: ${res.discovered.map(d => `${d.serial_number}${d.qmn ? ' [' + d.qmn + ']' : ''} @ ${d.port}`).join(', ')}${modelNote}`
      : 'No Voltronic inverters responded to QID scan. Check USB cables/ports.';
    if (count > 0) await loadSettings();
  } catch (e) {
    el.textContent = `✗ Scan failed: ${e.message}`;
  }
}

async function triggerUsbReset(inverterId) {
  try {
    const q = inverterId != null ? `?inverter_id=${inverterId}` : '';
    const res = await api(`/api/hardware/usb-reset${q}`, { method: 'POST' });
    showToast(res.message || 'USB recovery triggered', !res.ok);
    loadAlarmsAndLogs();
  } catch (e) { showToast(e.message, true); }
}

async function saveHardwareSettings() {
  const invs = fleetConfig.map((inv, idx) => ({
    id: idx + 1,
    name: inv.name.trim() || `Inverter ${idx + 1}`,
    role: inv.role || 'main',
    serial_number: (inv.serial_number || '').trim(),
    port: inv.port.trim() || `/dev/ttyUSB${idx}`,
    baudrate: 2400,
    transport: inv.transport || 'serial',
  }));
  try {
    await api('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        system: {
          site_name: $('setSiteName').value.trim(),
          timezone: $('setTimezone') ? $('setTimezone').value : 'auto',
        },
        hardware: {
          driver: $('setDriver').value,
          model: $('setModelId') ? $('setModelId').value : activeModelId,
          usb_watchdog_enabled: $('setUsbWatchdog').checked,
          inverters: invs.map(i => ({ ...i, model: $('setModelId') ? $('setModelId').value : activeModelId })),
        },
      }),
    });
    showToast(`Saved ${invs.length} inverter(s) & reloaded driver`);
  } catch (e) { showToast(e.message, true); }
}

const BMS_DEFAULT_BAUD = {
  daly: 9600,
  jk_bms: 115200,
  pylontech: 115200,
  victron_vedirect: 19200,
  seplos_pace: 19200,
  jk_ble: 0,
  daly_ble: 0,
  jbd_ble: 0,
  simulator: 9600,
};

function isBleBmsDriver(drv) {
  return drv === 'jk_ble' || drv === 'daly_ble' || drv === 'jbd_ble';
}

function moveBmsPackRow(idx, delta) {
  const target = idx + delta;
  if (target < 0 || target >= bmsPacksConfig.length) return;
  const tmp = bmsPacksConfig[idx];
  bmsPacksConfig[idx] = bmsPacksConfig[target];
  bmsPacksConfig[target] = tmp;
  bmsPacksConfig.forEach((p, i) => { p.id = i + 1; });
  renderBmsPackRows();
}

function renderBmsPackRows() {
  const badge = $('bmsConfigSummaryBadge');
  if (badge) {
    if (bmsPacksConfig.length === 0) {
      badge.textContent = '0 Packs (Inverter Estimate)';
    } else {
      const totalAh = bmsPacksConfig.reduce((s, p) => s + (parseFloat(p.capacity_ah) || 0), 0);
      badge.textContent = `${bmsPacksConfig.length} Pack${bmsPacksConfig.length === 1 ? '' : 's'} (${Math.round(totalAh)} Ah Total)`;
    }
  }
  if (bmsPacksConfig.length === 0) {
    $('bmsPackRows').innerHTML = '<div class="muted">No BMS packs configured (using inverter battery estimate). Click "+ Add Battery" to add packs.</div>';
    return;
  }
  const connectedBleAddrs = new Set(
    ((latestBms && latestBms.packs) || [])
      .filter(pk => pk.connected && isBleBmsDriver(pk.driver))
      .map(pk => String(pk.pack_id))
  );
  $('bmsPackRows').innerHTML = bmsPacksConfig.map((p, idx) => {
    const isBle = isBleBmsDriver(p.driver);
    const macLocked = isBle && (!!p.mac_locked || connectedBleAddrs.has(String(p.id || idx + 1)));
    return `
    <div class="bms-pack-row">
      <div class="reorder-btns">
        <strong>B${idx + 1}</strong>
        <button type="button" class="reorder-btn" onclick="moveBmsPackRow(${idx}, -1)" ${idx === 0 ? 'disabled' : ''} title="Move Up">▲</button>
        <button type="button" class="reorder-btn" onclick="moveBmsPackRow(${idx}, 1)" ${idx === bmsPacksConfig.length - 1 ? 'disabled' : ''} title="Move Down">▼</button>
      </div>
      <input type="text" class="touch-input" value="${p.name}" onchange="bmsPacksConfig[${idx}].name = this.value" placeholder="Battery ${idx + 1}" title="Pack Name" />
      <select class="touch-input" onchange="onBmsPackDriverChange(${idx}, this.value)" title="BMS Protocol">
        <option value="daly" ${p.driver === 'daly' ? 'selected' : ''}>Daly BMS (RS485/UART)</option>
        <option value="jk_bms" ${p.driver === 'jk_bms' ? 'selected' : ''}>JK BMS (RS485/UART)</option>
        <option value="jk_ble" ${p.driver === 'jk_ble' ? 'selected' : ''}>JK BMS (Bluetooth BLE)</option>
        <option value="daly_ble" ${p.driver === 'daly_ble' ? 'selected' : ''}>Daly BMS (Bluetooth BLE)</option>
        <option value="jbd_ble" ${p.driver === 'jbd_ble' ? 'selected' : ''}>JBD / Overkill / LiTime (Bluetooth BLE)</option>
        <option value="pylontech" ${p.driver === 'pylontech' ? 'selected' : ''}>Pylontech (RS232)</option>
        <option value="victron_vedirect" ${p.driver === 'victron_vedirect' ? 'selected' : ''}>Victron BMV/Shunt</option>
        <option value="seplos_pace" ${p.driver === 'seplos_pace' ? 'selected' : ''}>Seplos/Pace/Narada</option>
      </select>
      <input type="text" class="touch-input" value="${p.port}" ${macLocked ? 'readonly style="opacity:0.75;cursor:not-allowed;"' : ''} onchange="bmsPacksConfig[${idx}].port = this.value" placeholder="${isBle ? 'AA:BB:CC:DD:EE:FF' : '/dev/ttyUSB' + (idx + 2)}" title="${macLocked ? 'Locked Bluetooth MAC (discovered/connected)' : (isBle ? 'Bluetooth MAC Address (manual entry)' : 'Serial Port')}" />
      <input type="number" class="touch-input" value="${isBle ? 0 : p.baudrate}" ${isBle ? 'disabled style="opacity:0.45;"' : ''} onchange="bmsPacksConfig[${idx}].baudrate = parseInt(this.value,10)||9600" title="${isBle ? 'Not used for Bluetooth BLE' : 'Baud Rate'}" />
      <input type="number" class="touch-input" value="${p.cell_count}" min="4" max="32" onchange="bmsPacksConfig[${idx}].cell_count = parseInt(this.value,10)||16" title="Cells (e.g. 16)" />
      <input type="number" class="touch-input" value="${p.capacity_ah}" onchange="bmsPacksConfig[${idx}].capacity_ah = parseFloat(this.value)||280; renderBmsPackRows();" title="Capacity (Ah)" />
      <input type="number" class="touch-input" value="${isBle ? 0 : p.address}" min="0" max="15" ${isBle ? 'disabled style="opacity:0.45;"' : ''} onchange="bmsPacksConfig[${idx}].address = parseInt(this.value,10)||0" title="${isBle ? 'Not used for Bluetooth BLE' : 'RS485 Addr'}" />
      <button class="btn btn-sm btn-danger" onclick="removeBmsPackRow(${idx})">✕</button>
    </div>
  `;
  }).join('');
}

// ---------- Bluetooth BLE BMS Scanner & Pause/Resume ----------
function renderBleStatus(ble) {
  const bar = $('bleControlBar');
  if (!bar) return;
  if (!ble || !ble.ble_pack_count) {
    bar.classList.add('hidden');
    return;
  }
  bar.classList.remove('hidden');
  const pill = $('bleStatusPill');
  const statusEl = $('bleControlStatus');
  const btnPause = $('btnPauseBle');
  const btnResume = $('btnResumeBle');
  if (!ble.bleak_available) {
    if (pill) pill.textContent = 'BLE Library Missing';
    if (statusEl) statusEl.textContent = 'Install bleak (pip install bleak) & BlueZ on Raspberry Pi to enable Bluetooth BMS polling.';
    return;
  }
  if (ble.paused) {
    const mins = Math.floor((ble.pause_remaining_sec || 0) / 60);
    const secs = (ble.pause_remaining_sec || 0) % 60;
    if (pill) { pill.textContent = `Paused (${mins}m ${String(secs).padStart(2, '0')}s)`; pill.classList.add('pill-disabled'); }
    if (statusEl) statusEl.textContent = 'Bluetooth BMS polling is paused — your phone BMS app can now connect freely.';
    if (btnPause) btnPause.classList.add('hidden');
    if (btnResume) btnResume.classList.remove('hidden');
  } else {
    if (pill) { pill.textContent = `Active (${ble.ble_pack_count} BLE Pack${ble.ble_pack_count === 1 ? '' : 's'})`; pill.classList.remove('pill-disabled'); }
    if (statusEl) statusEl.textContent = 'Round-robin connect → read → disconnect polling active. Tap Pause before opening your phone BMS app.';
    if (btnPause) btnPause.classList.remove('hidden');
    if (btnResume) btnResume.classList.add('hidden');
  }
}

async function pauseBlePolling(minutes = 5) {
  try {
    const res = await api(`/api/bms/ble-pause?minutes=${minutes}`, { method: 'POST' });
    renderBleStatus(res);
    showToast(`Bluetooth BMS paused for ${minutes} minutes — phone app can connect now`);
  } catch (e) { showToast(e.message, true); }
}

async function resumeBlePolling() {
  try {
    const res = await api('/api/bms/ble-resume', { method: 'POST' });
    renderBleStatus(res);
    showToast('Bluetooth BMS polling resumed');
  } catch (e) { showToast(e.message, true); }
}

let _bleScanController = null;
let _bleScanTimer = null;

function stopBleBmsScan() {
  if (_bleScanController) {
    try { _bleScanController.abort(); } catch (_) {}
    _bleScanController = null;
  }
  clearInterval(_bleScanTimer);
  _bleScanTimer = null;
  if ($('btnScanBle')) $('btnScanBle').disabled = false;
  if ($('btnStopScanBle')) $('btnStopScanBle').classList.add('hidden');
  if ($('bleScanResults')) {
    $('bleScanResults').innerHTML = '<div class="muted">⏹ Bluetooth scan stopped.</div>';
  }
}

async function scanBleBmsDevices() {
  const box = $('bleScanResults');
  const btn = $('btnScanBle');
  const stopBtn = $('btnStopScanBle');
  if (!box) return;
  if (_bleScanController) stopBleBmsScan();
  _bleScanController = new AbortController();
  box.classList.remove('hidden');
  let elapsed = 0;
  box.innerHTML = '<div class="muted">📡 Scanning nearby Bluetooth BLE devices... (0s)</div>';
  _bleScanTimer = setInterval(() => {
    elapsed += 1;
    if (box) box.innerHTML = `<div class="muted">📡 Scanning nearby Bluetooth BLE devices... (${elapsed}s)</div>`;
    if (elapsed >= 22 && _bleScanController) {
      _bleScanController.abort();
    }
  }, 1000);
  if (btn) btn.disabled = true;
  if (stopBtn) stopBtn.classList.remove('hidden');
  try {
    const resp = await fetch('/api/bms/ble-scan?timeout=6.0', {
      method: 'POST',
      signal: _bleScanController.signal,
    });
    const res = await resp.json();
    clearInterval(_bleScanTimer);
    if (!resp.ok || !res.ok) {
      box.innerHTML = `<div class="status-msg">⚠ ${res.detail || res.error || 'Bluetooth scan unavailable on this host.'}</div>`;
      return;
    }
    const devs = (res.devices || []).slice().sort((a, b) => (b.rssi ?? -100) - (a.rssi ?? -100));
    if (devs.length === 0) {
      box.innerHTML = '<div class="muted">No nearby Bluetooth devices found. Ensure your battery BMS is awake, your phone BMS app is closed, and the Pi is within ~5–10m.</div>';
      return;
    }
    const driverLabels = { jk_ble: 'JK BMS (BLE)', daly_ble: 'Daly BMS (BLE)', jbd_ble: 'JBD / Overkill / LiTime (BLE)' };
    box.innerHTML = `
      <div class="muted" style="margin-bottom:6px;font-size:0.84rem;">Found ${devs.length} Bluetooth device(s) — sorted by strongest signal first (closest devices at the top):</div>
      ${devs.map((d) => {
        const safeName = String(d.name || 'Unnamed BLE').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
        const safeAddr = String(d.address || '').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
        const drv = d.suggested_driver || 'jk_ble';
        const isBms = !!(d.is_likely_bms || d.likely_bms);
        const badge = isBms
          ? `<span class="pill" style="background:rgba(16,185,129,0.16);color:#059669;">${driverLabels[drv] || drv}</span>`
          : '<span class="pill">BLE Device</span>';
        return `
          <div class="ble-scan-item">
            <div>
              <strong>${safeName}</strong> ${badge}
              <div class="muted" style="font-size:0.8rem;">MAC: <code>${safeAddr}</code>${d.rssi != null ? ` · Signal: ${d.rssi} dBm` : ''}</div>
            </div>
            <button type="button" class="btn btn-sm btn-primary" onclick="addScannedBlePack('${safeAddr}', '${safeName}', '${drv}')">+ Add Pack</button>
          </div>
        `;
      }).join('')}
    `;
  } catch (e) {
    clearInterval(_bleScanTimer);
    if (e && e.name === 'AbortError') {
      box.innerHTML = '<div class="status-msg">⏹ Bluetooth scan stopped (or timed out). Try again in a few seconds.</div>';
    } else {
      box.innerHTML = `<div class="status-msg">✗ Bluetooth scan failed: ${e.message}</div>`;
    }
  } finally {
    clearInterval(_bleScanTimer);
    _bleScanTimer = null;
    _bleScanController = null;
    if (btn) btn.disabled = false;
    if (stopBtn) stopBtn.classList.add('hidden');
  }
}

function addScannedBlePack(address, name, driver) {
  const existing = bmsPacksConfig.find(p => String(p.port || '').toUpperCase() === String(address).toUpperCase());
  if (existing) {
    showToast(`Pack ${address} is already in your BMS list`, true);
    return;
  }
  const n = bmsPacksConfig.length + 1;
  bmsPacksConfig.push({
    id: n,
    name: name && !name.startsWith('Unnamed BLE') ? name : `BLE Battery ${n}`,
    driver: driver || 'jk_ble',
    port: address,
    baudrate: 0,
    cell_count: 16,
    capacity_ah: 280,
    address: 0,
    mac_locked: true,
  });
  renderBmsPackRows();
  showToast(`Added ${name} (${address}) — click "Save BMS Bank Settings" to connect`);
}

// ---------- One-Click GitHub OTA Updates ----------
function renderGithubUpdateBanner(gh) {
  const pill = $('githubUpdatePill');
  if (!pill) return;
  if (gh && gh.ok && gh.update_available && gh.latest_version) {
    pill.textContent = `⬆ Update v${gh.latest_version}`;
    pill.title = `OpenICM v${gh.latest_version} is available on GitHub (current: v${gh.current_version}). Click to view & install.`;
    pill.classList.remove('hidden');
  } else {
    pill.classList.add('hidden');
  }
}

function jumpToSoftwareUpdate() {
  switchTab('settings');
  setTimeout(() => {
    const card = $('softwareUpdateCard');
    if (card) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
    loadGithubUpdateStatus();
  }, 120);
}

function renderGithubUpdateDetails(info) {
  const pill = $('githubVersionPill');
  const box = $('githubUpdateInfo');
  const btnApply = $('btnApplyGithubUpdate');
  const notesEl = $('githubReleaseNotes');
  if (!info) return;
  renderGithubUpdateBanner(info);

  if (!info.ok) {
    if (pill) pill.textContent = info.current_version ? `v${info.current_version}` : 'Offline';
    if (box) box.textContent = info.error ? `ℹ ${info.error}` : 'Unable to reach GitHub right now (offline).';
    if (btnApply) btnApply.classList.add('hidden');
    if (notesEl) notesEl.classList.add('hidden');
    return;
  }

  if (info.update_available) {
    if (pill) { pill.textContent = `New: v${info.latest_version}`; pill.classList.add('pill-update'); }
    if (box) {
      box.innerHTML = `✨ <strong>Update Available!</strong> Current: <code>v${info.current_version}</code> → Latest: <code>v${info.latest_version}</code> (${info.asset_name || 'Release Zip'}).`;
    }
    if (btnApply) {
      btnApply.classList.remove('hidden');
      btnApply.textContent = `⬇ Download & Install v${info.latest_version}`;
    }
  } else {
    if (pill) { pill.textContent = `Up to date (v${info.current_version})`; pill.classList.remove('pill-update'); }
    if (box) box.textContent = `✓ You are running the latest OpenICM release (v${info.current_version}).`;
    if (btnApply) btnApply.classList.add('hidden');
  }

  if (notesEl) {
    const notes = (info.release_notes || '').trim();
    if (notes) {
      notesEl.textContent = notes.slice(0, 1200);
      notesEl.classList.remove('hidden');
    } else {
      notesEl.classList.add('hidden');
    }
  }
}

async function loadGithubUpdateStatus() {
  try {
    const info = await api('/api/system/github-update?force=false');
    renderGithubUpdateDetails(info);
  } catch (e) { console.error(e); }
}

async function checkGithubUpdate(force = true) {
  const btn = $('btnCheckGithub');
  const box = $('githubUpdateInfo');
  const repoInput = $('setGithubRepo');
  const repo = repoInput ? repoInput.value.trim() : 'Icereturns/OpenICM';
  if (btn) btn.disabled = true;
  if (box) box.textContent = `Checking GitHub (${repo}) for latest release...`;
  try {
    if (repo) {
      await api('/api/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ system: { github_repo: repo } }),
      });
    }
    const info = await api(`/api/system/github-update?force=${force ? 'true' : 'false'}`);
    renderGithubUpdateDetails(info);
    if (info.ok) {
      showToast(info.update_available ? `Update v${info.latest_version} available!` : 'OpenICM is up to date');
    }
  } catch (e) {
    if (box) box.textContent = `✗ GitHub check failed: ${e.message}`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function applyGithubUpdate() {
  if (!confirm('Download and install the latest OpenICM release directly from GitHub?\n\nYour database, settings, and schedules will NOT be overwritten. OpenICM will back up the current version and restart automatically.')) return;
  const out = $('updateApplyOutput');
  const btn = $('btnApplyGithubUpdate');
  if (btn) btn.disabled = true;
  if (out) {
    out.classList.remove('hidden');
    out.textContent = 'Downloading release package from GitHub & applying update... please wait.';
  }
  try {
    const res = await api('/api/system/github-update/apply', { method: 'POST' });
    if (out) {
      out.textContent = `✓ Updated from GitHub (${res.github_tag || 'latest'}): ${(res.updated || []).join(', ')}${res.pip_note ? ' · ' + res.pip_note : ''}. ${res.restarting ? 'Restarting OpenICM service — page will reload in 6s...' : 'Please restart OpenICM to load new backend changes.'}`;
    }
    showToast('GitHub update applied!');
    if (res.restarting) {
      setTimeout(() => location.reload(), 6000);
    } else {
      loadGithubUpdateStatus();
    }
  } catch (e) {
    if (out) out.textContent = `✗ GitHub update failed: ${e.message}`;
    showToast(e.message, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function onBmsPackDriverChange(idx, drv) {
  bmsPacksConfig[idx].driver = drv;
  if (BMS_DEFAULT_BAUD[drv]) {
    bmsPacksConfig[idx].baudrate = BMS_DEFAULT_BAUD[drv];
  }
  renderBmsPackRows();
}

function addBmsPackRow() {
  const n = bmsPacksConfig.length + 1;
  const tpl = bmsPacksConfig[bmsPacksConfig.length - 1] || { driver: 'daly', baudrate: 9600, cell_count: 16, capacity_ah: 360 };
  bmsPacksConfig.push({
    id: n,
    name: `Battery ${n}`,
    driver: tpl.driver,
    port: `/dev/ttyUSB${n + 1}`,
    baudrate: tpl.baudrate,
    cell_count: tpl.cell_count,
    capacity_ah: tpl.capacity_ah,
    address: n - 1,
  });
  renderBmsPackRows();
}

function removeBmsPackRow(idx) {
  bmsPacksConfig.splice(idx, 1);
  bmsPacksConfig.forEach((p, i) => { p.id = i + 1; });
  renderBmsPackRows();
}

async function saveBmsSettings() {
  const packs = bmsPacksConfig.map((p, idx) => ({
    id: idx + 1,
    name: (p.name || '').trim() || `Battery ${idx + 1}`,
    driver: p.driver || 'simulator',
    port: (p.port || '').trim() || `/dev/ttyUSB${idx + 2}`,
    baudrate: parseInt(p.baudrate, 10) || 9600,
    cell_count: parseInt(p.cell_count, 10) || 16,
    capacity_ah: parseFloat(p.capacity_ah) || 280,
    address: parseInt(p.address, 10) || 0,
    mac_locked: !!p.mac_locked,
  }));
  try {
    await api('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        bms: {
          use_as_primary_soc: $('bmsPrimarySoc').checked,
          packs,
        },
      }),
    });
    showToast(`Saved ${packs.length} BMS pack(s) & reloaded drivers`);
  } catch (e) { showToast(e.message, true); }
}

async function saveIntegrations() {
  try {
    await api('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        integrations: {
          mqtt: {
            enabled: $('mqttEnabled').checked,
            host: $('mqttHost').value.trim(),
            port: parseInt($('mqttPort').value, 10) || 1883,
            username: $('mqttUser').value.trim(),
            password: $('mqttPass').value,
            ha_discovery: $('mqttHa').checked,
            icm_compat_topics: $('mqttCompat').checked,
          },
          emoncms: {
            enabled: $('emonEnabled').checked,
            url: $('emonUrl').value.trim(),
            api_key: $('emonKey').value.trim(),
            node: $('emonNode').value.trim() || 'OpenICM',
          },
        },
      }),
    });
    showToast('Integrations saved');
  } catch (e) { showToast(e.message, true); }
}

async function uploadIcmDb() {
  const input = $('icmDbFile');
  if (!input.files || !input.files[0]) return showToast('Select ICMSolar.db first', true);
  const el = $('icmDbStatus');
  el.classList.remove('hidden');
  el.textContent = 'Importing ICMSolar.db... please wait.';
  const fd = new FormData();
  fd.append('file', input.files[0]);
  const wipe = $('icmWipeFirst') && $('icmWipeFirst').checked ? 'true' : 'false';
  try {
    const res = await api(`/api/import/icm-db?wipe=${wipe}`, { method: 'POST', body: fd });
    const st = res.stats;
    el.textContent = `✓ Imported ${st.daily_rows} days, ${st.hourly_rows} hourly rows, ${st.trend_rows} trend points, ${st.log_rows} logs!`;
    showToast('ICMSolar.db imported successfully!');
  } catch (e) {
    el.textContent = `✗ ${e.message}`;
  }
}

async function uploadIcmInis() {
  const gt = $('gridIniFile').files[0];
  const ac = $('acIniFile').files[0];
  if (!gt && !ac) return showToast('Select GridTimes.ini or ACChargeSettings.ini', true);
  const fd = new FormData();
  if (gt) fd.append('grid_times', gt);
  if (ac) fd.append('ac_charge', ac);
  const el = $('icmIniStatus');
  el.classList.remove('hidden');
  try {
    const res = await api('/api/import/icm-ini', { method: 'POST', body: fd });
    el.textContent = `✓ Expanded legacy 24h .ini into ${res.slots_imported} half-hour slots!`;
    showToast('Schedule imported into 48 half-hour slots');
  } catch (e) {
    el.textContent = `✗ ${e.message}`;
  }
}

// ---------- Protocol Family -> Inverter Model Popup Picker & Capability-Gated Controls ----------
async function loadHardwareCatalog() {
  try {
    hardwareCatalog = await api('/api/hardware/catalog');
    updateSelectedModelBanner();
  } catch (e) { console.error('Catalog load failed:', e); }
}

function updateSelectedModelBanner() {
  if (!hardwareCatalog || !hardwareCatalog.models) return;
  const spec = hardwareCatalog.models[activeModelId] || Object.values(hardwareCatalog.models)[0];
  if (!spec) return;
  activeModelSpec = spec;
  if ($('setDriver')) $('setDriver').value = spec.family || spec.driver || 'voltronic_pi30';
  if ($('setModelId')) $('setModelId').value = activeModelId;
  if ($('selectedModelLabel')) $('selectedModelLabel').textContent = spec.label;
  if ($('selectedModelMeta')) {
    const f = spec.features || {};
    const caps = [
      `${(spec.rated_ac_w / 1000).toFixed(1)}kW AC`,
      `${(spec.max_pv_w / 1000).toFixed(1)}kW PV (${spec.mppt_count} MPPT)`,
      f.dual_ac_input ? 'Dual AC Input' : null,
      f.dual_ac_output ? 'Dual AC Output' : null,
      f.grid_feed_in ? 'Grid Feed-In' : null,
      f.rgb_led_ring ? 'RGB LED' : null,
      f.parallel_capable ? 'Parallel' : 'Single Unit',
    ].filter(Boolean);
    $('selectedModelMeta').textContent = caps.join(' · ');
  }
  document.querySelectorAll('#protocolFamilyBar .family-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.family === spec.family);
  });
  applyModelCapabilitiesToUi(spec);
}

function openFamilyPicker(familyId) {
  modalFilterFamily = familyId;
  const modal = $('modelPickerModal');
  if (!modal) return;
  modal.classList.remove('hidden');
  if ($('modelSearchInput')) $('modelSearchInput').value = '';
  renderModalFamilyTabs();
  renderModelPickerList();
}

function closeModelPicker() {
  if ($('modelPickerModal')) $('modelPickerModal').classList.add('hidden');
}

function renderModalFamilyTabs() {
  const wrap = $('modalFamilyTabs');
  if (!wrap || !hardwareCatalog) return;
  const fams = hardwareCatalog.families || [];
  wrap.innerHTML = [
    `<button type="button" class="family-btn ${!modalFilterFamily ? 'active' : ''}" onclick="modalFilterFamily=null; renderModalFamilyTabs(); renderModelPickerList();">All Families</button>`,
    ...fams.map(f =>
      `<button type="button" class="family-btn ${modalFilterFamily === f.id ? 'active' : ''}" onclick="modalFilterFamily='${f.id}'; renderModalFamilyTabs(); renderModelPickerList();">${f.name}</button>`
    ),
  ].join('');
  const curFam = fams.find(f => f.id === modalFilterFamily);
  if ($('modelModalTitle')) {
    $('modelModalTitle').textContent = curFam ? `${curFam.name} — Supported Inverters` : 'All Supported Inverter Families & Models';
  }
  if ($('modelModalSubtitle')) {
    $('modelModalSubtitle').textContent = curFam
      ? `${curFam.short_desc}. Tap your inverter to apply its exact protocol & feature set.`
      : 'Tap your exact inverter model below to automatically configure its protocol, ratings, and supported features.';
  }
}

function renderModelPickerList() {
  const listEl = $('modelPickerList');
  if (!listEl || !hardwareCatalog) return;
  const q = ($('modelSearchInput') ? $('modelSearchInput').value : '').trim().toLowerCase();
  const fams = hardwareCatalog.families || [];
  const items = [];
  fams.forEach(f => {
    if (modalFilterFamily && f.id !== modalFilterFamily) return;
    (f.models || []).forEach(m => {
      const hay = `${m.label} ${(m.aliases || []).join(' ')} ${f.name} ${f.brands}`.toLowerCase();
      if (!q || hay.includes(q)) items.push({ ...m, familyName: f.name });
    });
  });

  if (!items.length) {
    listEl.innerHTML = '<div class="muted" style="padding:14px;">No matching inverters found. Try searching "Axpert", "Kodak", "PIP", "InfiniSolar", or click All Families.</div>';
    return;
  }

  listEl.innerHTML = items.map(m => {
    const f = m.features || {};
    const badges = [
      m.familyName,
      `${(m.rated_ac_w / 1000).toFixed(1)}kW`,
      m.mppt_count > 1 ? 'Dual MPPT' : '1 MPPT',
      f.dual_ac_input ? 'Dual AC Input' : null,
      f.dual_ac_output ? 'Dual AC Output' : null,
      f.grid_feed_in ? 'Grid Feed-In' : null,
      f.rgb_led_ring ? 'RGB LED' : null,
    ].filter(Boolean);
    const sel = m.id === activeModelId ? 'selected' : '';
    return `
      <button type="button" class="model-card ${sel}" onclick="selectInverterModel('${m.id}')">
        <strong>${m.label}</strong>
        <div class="model-card-aliases">Also sold as: ${(m.aliases || []).join(', ')}</div>
        <div class="feat-badges">${badges.map(b => `<span class="feat-badge">${b}</span>`).join('')}</div>
      </button>
    `;
  }).join('');
}

function selectInverterModel(modelId) {
  activeModelId = modelId;
  updateSelectedModelBanner();
  closeModelPicker();
  showToast(`Selected ${activeModelSpec ? activeModelSpec.label : modelId} — click Save Hardware & Reload Driver to apply`);
}

function applyModelCapabilitiesToUi(spec) {
  if (!spec) return;
  const f = spec.features || {};
  const toggle = (id, show) => { if ($(id)) $(id).classList.toggle('hidden', !show); };
  toggle('featDualOutputPanel', !!f.dual_ac_output);
  toggle('featDualInputPanel', !!f.dual_ac_input);
  toggle('featCutoffRangePanel', !!(f.low_dc_cutoff || f.ac_input_range));
  toggle('featEqualizationPanel', !!f.battery_equalization);
  toggle('featDeviceTogglesPanel', !!(f.qflag_controls || f.rgb_led_ring));
  toggle('featRgbLedWrap', !!f.rgb_led_ring);
  toggle('featGridFeedInPanel', !!f.grid_feed_in);
  if ($('modelFeaturesPill')) {
    $('modelFeaturesPill').textContent = (spec.family || 'voltronic_pi30').replace('voltronic_', '').toUpperCase();
  }
  if ($('modelFeaturesSubtitle')) {
    $('modelFeaturesSubtitle').textContent = `Showing features supported by: ${spec.label}`;
  }
}

async function applyModelFeatures() {
  const feats = {};
  const num = (id) => {
    const el = $(id);
    if (!el || el.closest('.hidden') || !String(el.value || '').trim()) return null;
    const v = parseFloat(el.value);
    return Number.isNaN(v) ? null : v;
  };
  const selBool = (id) => {
    const el = $(id);
    if (!el || el.closest('.hidden') || el.value === '') return null;
    return el.value === '1';
  };
  const vDual = num('featDualOutV'); if (vDual !== null) feats.dual_output_cutoff_v = vDual;
  const sDual = num('featDualOutSoc'); if (sDual !== null) feats.dual_output_cutoff_soc = Math.round(sDual);
  const tDual = num('featDualOutTimer'); if (tDual !== null) feats.dual_output_timer_min = Math.round(tDual);
  if ($('featDualInPriority') && !$('featDualInPriority').closest('.hidden') && $('featDualInPriority').value) {
    feats.dual_ac_input_priority = $('featDualInPriority').value;
  }
  const lowDc = num('featLowDcV'); if (lowDc !== null) feats.low_dc_cutoff_v = lowDc;
  if ($('featAcRange') && !$('featAcRange').closest('.hidden') && $('featAcRange').value) {
    feats.ac_input_range = $('featAcRange').value;
  }
  const eqEn = selBool('featEqEnable'); if (eqEn !== null) feats.eq_enabled = eqEn;
  const eqV = num('featEqVolt'); if (eqV !== null) feats.eq_voltage = eqV;
  const eqT = num('featEqTime'); if (eqT !== null) feats.eq_time_min = Math.round(eqT);
  const buz = selBool('featBuzzer'); if (buz !== null) feats.buzzer = buz;
  const byp = selBool('featBypass'); if (byp !== null) feats.overload_bypass = byp;
  const bl = selBool('featBacklight'); if (bl !== null) feats.lcd_backlight = bl;
  const rgb = selBool('featRgbLed'); if (rgb !== null) feats.rgb_led_enabled = rgb;
  const fiEn = selBool('featFeedInEnable'); if (fiEn !== null) feats.grid_feed_in_enabled = fiEn;
  const fiW = num('featFeedInMaxW'); if (fiW !== null) feats.grid_feed_in_max_w = Math.round(fiW);

  const keys = Object.keys(feats);
  if (!keys.length) return showToast('Enter or select at least one feature setting to apply', true);

  const scope = $('ctrlTargetScope') ? $('ctrlTargetScope').value : 'all';
  const summary = keys.map(k => `• ${k}: ${feats[k]}`).join('\n');
  if (!confirm(`Step 1 of 2 — Apply these model features to [${scope}]?\n\n${summary}`)) return;
  if (!confirm(`Step 2 of 2 — Final Confirmation:\nWrite these settings directly to your inverter hardware now?`)) return;

  const payload = { advanced_features: feats };
  if (scope === 'selected') payload.inverter_id = selectedInverterId || 1;
  else if (scope === 'main' || scope === 'charger_only') payload.role = scope;

  const out = $('modelFeatStatus');
  if (out) { out.classList.remove('hidden'); out.textContent = 'Writing model features to inverter...'; }
  try {
    const res = await api('/api/inverter/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const txt = (res.results || []).map(r => `${r.ok ? '✓' : '✗'} ${r.message}`).join(' · ');
    if (out) out.textContent = txt || 'Done';
    showToast(res.ok ? 'Model features applied!' : 'Some commands returned NAK (check status)', !res.ok);
  } catch (e) {
    if (out) out.textContent = `✗ ${e.message}`;
    showToast(e.message, true);
  }
}

// ---------- User Accounts & Role-Based Access Control ----------
function applyUserRoleUi() {
  const role = (currentUser && currentUser.role) ? currentUser.role : 'admin';
  document.body.classList.remove('role-admin', 'role-user', 'role-viewer');
  document.body.classList.add(`role-${role}`);

  const btn = $('userAuthBtn');
  if (btn) {
    if (authEnabled && currentUser && currentUser.username) {
      const roleTag = role === 'admin' ? 'Admin' : (role === 'user' ? 'Read-Only' : 'Viewer');
      btn.textContent = `${currentUser.username} (${roleTag}) · Sign Out`;
      btn.classList.remove('hidden');
    } else {
      btn.classList.add('hidden');
    }
  }
  if (role === 'viewer' && activeTab !== 'dashboard') {
    activeTab = 'dashboard';
    document.querySelectorAll('.tab-panel').forEach(p => p.classList.toggle('active', p.id === 'tab-dashboard'));
  }
}

async function checkAuthState() {
  try {
    const res = await api('/api/auth/me');
    authEnabled = !!res.auth_enabled;
    if (res.authenticated && res.user) {
      currentUser = res.user;
      if ($('loginModal')) $('loginModal').classList.add('hidden');
      applyUserRoleUi();
      return true;
    } else {
      currentUser = null;
      if ($('loginModal')) $('loginModal').classList.remove('hidden');
      if ($('loginUsername')) $('loginUsername').focus();
      return false;
    }
  } catch (e) {
    console.error('Auth check failed:', e);
    return true;
  }
}

async function submitLoginForm(evt) {
  evt.preventDefault();
  const errEl = $('loginError');
  if (errEl) errEl.classList.add('hidden');
  try {
    const res = await api('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        username: $('loginUsername').value.trim(),
        password: $('loginPassword').value,
        remember: $('loginRemember') ? $('loginRemember').checked : true,
      }),
    });
    currentUser = res.user;
    authEnabled = true;
    if ($('loginPassword')) $('loginPassword').value = '';
    if ($('loginModal')) $('loginModal').classList.add('hidden');
    applyUserRoleUi();
    await bootAuthenticatedApp();
  } catch (e) {
    if (errEl) {
      errEl.textContent = e.message || 'Invalid username or password';
      errEl.classList.remove('hidden');
    }
  }
}

async function logoutUser() {
  try {
    await api('/api/auth/logout', { method: 'POST' });
  } catch (_) {}
  if (ws) { try { ws.close(); } catch (_) {} ws = null; }
  location.reload();
}

async function loadUsersList() {
  if (!currentUser || currentUser.role !== 'admin') return;
  try {
    const res = await api('/api/users');
    authEnabled = !!res.auth_enabled;
    const users = res.users || [];
    if ($('authModePill')) $('authModePill').textContent = authEnabled ? `Login Active (${users.length})` : 'Open Access';
    if ($('userMgmtStatus')) {
      $('userMgmtStatus').textContent = authEnabled
        ? `Access Control is active with ${users.length} account(s). Guests or wall-mounted tablets can sign in as Viewer.`
        : 'Open Access (no users created yet). Create your first Administrator account below to enable login & role protection.';
    }
    const tbody = $('usersTableBody');
    if (!tbody) return;
    if (!users.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="muted">No user accounts configured (Open Access mode).</td></tr>';
      return;
    }
    tbody.innerHTML = users.map(u => `
      <tr>
        <td><strong>${u.username}</strong></td>
        <td>
          <select class="touch-input" style="min-height:36px;padding:4px 8px;" onchange="changeUserRole(${u.id}, this.value)">
            <option value="admin" ${u.role === 'admin' ? 'selected' : ''}>Administrator</option>
            <option value="user" ${u.role === 'user' ? 'selected' : ''}>Regular User (Read-Only)</option>
            <option value="viewer" ${u.role === 'viewer' ? 'selected' : ''}>Viewer (Dashboard Only)</option>
          </select>
        </td>
        <td class="muted">${u.created_at || ''}</td>
        <td>
          <div class="btn-row" style="gap:6px;">
            <button type="button" class="btn btn-sm btn-secondary" onclick="resetUserPassword(${u.id}, '${u.username}')">Reset Password</button>
            <button type="button" class="btn btn-sm btn-danger" onclick="deleteUserAccount(${u.id}, '${u.username}')">Delete</button>
          </div>
        </td>
      </tr>
    `).join('');
  } catch (e) { console.error(e); }
}

async function createUserAccount() {
  const username = ($('newUsername') ? $('newUsername').value : '').trim();
  const password = $('newUserPass') ? $('newUserPass').value : '';
  const role = $('newUserRole') ? $('newUserRole').value : 'viewer';
  if (!username || !password) return showToast('Enter both username and password', true);
  try {
    await api('/api/users', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password, role }),
    });
    if ($('newUsername')) $('newUsername').value = '';
    if ($('newUserPass')) $('newUserPass').value = '';
    showToast(`Created ${role} account '${username}'`);
    await checkAuthState();
    await loadUsersList();
  } catch (e) { showToast(e.message, true); }
}

async function changeUserRole(userId, newRole) {
  try {
    await api(`/api/users/${userId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: newRole }),
    });
    showToast('User access level updated');
    await loadUsersList();
  } catch (e) {
    showToast(e.message, true);
    await loadUsersList();
  }
}

async function resetUserPassword(userId, username) {
  const pw = prompt(`Enter a new password for '${username}' (min 4 characters):`);
  if (!pw) return;
  try {
    await api(`/api/users/${userId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: pw }),
    });
    showToast(`Password updated for '${username}'`);
  } catch (e) { showToast(e.message, true); }
}

async function deleteUserAccount(userId, username) {
  if (!confirm(`Delete user account '${username}'?`)) return;
  try {
    await api(`/api/users/${userId}`, { method: 'DELETE' });
    showToast(`Deleted user '${username}'`);
    await checkAuthState();
    await loadUsersList();
  } catch (e) { showToast(e.message, true); }
}

// Close modal on Escape key
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') closeModelPicker();
});

let _appBooted = false;
async function bootAuthenticatedApp() {
  await loadHardwareCatalog();
  if (currentUser && currentUser.role !== 'viewer') {
    await loadSettings();
    if (currentUser.role === 'admin') await loadUsersList();
  }
  connectWS();
  loadLiveTrends();
  if (!_appBooted) {
    _appBooted = true;
    setInterval(() => {
      if (activeTab === 'dashboard' && !_liveSliderBusy && currentUser) loadLiveTrends();
    }, 30000);
    // Smooth breathing fade cycle for Battery & Solar PV KPI status lines
    setInterval(() => {
      if (activeTab !== 'dashboard') return;
      const metaEl = $('kpiBattMeta');
      if (metaEl) {
        if (_battMetaStates.length <= 1) {
          _battMetaIdx = 0;
          metaEl.classList.remove('meta-fade-out');
          metaEl.textContent = _battMetaStates[0] || 'Idle';
        } else {
          metaEl.classList.add('meta-fade-out');
          clearTimeout(_battMetaFadeTimer);
          _battMetaFadeTimer = setTimeout(() => {
            _battMetaIdx = (_battMetaIdx + 1) % _battMetaStates.length;
            metaEl.textContent = _battMetaStates[_battMetaIdx] || 'Idle';
            metaEl.classList.remove('meta-fade-out');
          }, 560);
        }
      }
      const pvMetaEl = $('kpiPvMeta');
      if (pvMetaEl && _pvMetaStates.length > 1) {
        pvMetaEl.classList.add('meta-fade-out');
        clearTimeout(_pvMetaFadeTimer);
        _pvMetaFadeTimer = setTimeout(() => {
          _pvMetaIdx = (_pvMetaIdx + 1) % _pvMetaStates.length;
          pvMetaEl.textContent = _pvMetaStates[_pvMetaIdx] || _pvMetaStates[0];
          pvMetaEl.classList.remove('meta-fade-out');
        }, 560);
      }
    }, 3600);
  }
}

// ---------- Tappable Dashboard KPI Deep-Stats Modal ----------
function closeKpiStats() {
  if ($('kpiStatsModal')) $('kpiStatsModal').classList.add('hidden');
}

function _statRow(label, value) {
  return `<div class="kpi-stat-kv"><span>${label}</span><strong>${value}</strong></div>`;
}

async function openKpiStats(kind) {
  const modal = $('kpiStatsModal');
  const body = $('kpiStatsBody');
  const titleEl = $('kpiStatsTitle');
  const subEl = $('kpiStatsSubtitle');
  if (!modal || !body) return;

  const titles = {
    pv: ['Solar PV — Deep Statistics', 'Live MPPT channels, today, 30-day & all-time solar production'],
    battery: ['Battery & BMS — Deep Statistics', 'Live SOC, Ah tracking, BMS bank health & energy throughput'],
    grid: ['Grid & Tariff — Deep Statistics', 'Live AC input, tariff automation & grid import history'],
    load: ['Home Load — Deep Statistics', 'Live AC output, power factor, inverter temps & load history'],
  };
  const [t, s] = titles[kind] || ['Detailed Statistics', 'Logged telemetry & history'];
  if (titleEl) titleEl.textContent = t;
  if (subEl) subEl.textContent = s;
  body.innerHTML = '<div class="muted">Loading logged statistics...</div>';
  modal.classList.remove('hidden');

  let stats = { today: {}, last_30d: {}, all_time: {}, records: {} };
  try {
    stats = await api('/api/kpi-stats');
  } catch (e) {
    console.error('KPI stats fetch failed:', e);
  }

  const tel = latestTelemetry || { inverters: [] };
  const st = latestStatusData || {};
  const today = stats.today || {};
  const d30 = stats.last_30d || {};
  const all = stats.all_time || {};
  const rec = stats.records || {};
  const invs = tel.inverters || [];

  if (kind === 'pv') {
    const pvMaxW = invs.filter(i => i.connected).reduce((sum, i) => sum + (i.max_pv_w || 11000), 0) || 11000;
    const peakTodayW = Math.max(Number(today.max_pv_w || 0), Number(tel.total_pv_w || 0));
    const perInvHtml = invs.map(i => `
      <div class="kpi-stat-section">
        <h4>${i.name} ${i.connected ? '' : '(Offline)'}</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Total PV', `${Math.round(i.total_pv_watts || 0)} W`)}
          ${_statRow('MPPT 1', `${Number(i.pv1_voltage || 0).toFixed(1)} V · ${Number(i.pv1_current || 0).toFixed(1)} A · ${Math.round(i.pv1_watts || 0)} W`)}
          ${_statRow('MPPT 2', `${Number(i.pv2_voltage || 0).toFixed(1)} V · ${Number(i.pv2_current || 0).toFixed(1)} A · ${Math.round(i.pv2_watts || 0)} W`)}
          ${_statRow('Rated PV Max', `${((i.max_pv_w || 11000) / 1000).toFixed(1)} kW`)}
        </div>
      </div>
    `).join('');
    body.innerHTML = `
      <div class="kpi-stat-section">
        <h4>Live &amp; Today (${today.record_date || 'Today'})</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Live Solar PV', `${Math.round(tel.total_pv_w || 0)} W (${((Number(tel.total_pv_w || 0) / pvMaxW) * 100).toFixed(1)}%)`)}
          ${_statRow('Combined Rated Max', `${(pvMaxW / 1000).toFixed(1)} kW`)}
          ${_statRow('Today Cumulative', `${Number(today.pv_kwh || 0).toFixed(2)} kWh`)}
          ${_statRow('Peak Solar Today', `${Math.round(peakTodayW)} W (${(peakTodayW / 1000).toFixed(2)} kW)`)}
        </div>
      </div>
      <div class="kpi-stat-section">
        <h4>30-Day &amp; All-Time Records (${all.days || 0} logged days${all.first_date ? ' since ' + all.first_date : ''})</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Last 30 Days Solar', `${Number(d30.pv_kwh || 0).toFixed(1)} kWh`)}
          ${_statRow('All-Time Solar Total', `${Number(all.pv_kwh || 0).toFixed(1)} kWh`)}
          ${_statRow('All-Time Peak Power', `${Math.round(rec.peak_pv_w || 0)} W (${rec.peak_pv_date || '--'})`)}
          ${_statRow('Best Solar Day', `${Number(rec.best_pv_kwh || 0).toFixed(2)} kWh (${rec.best_pv_date || '--'})`)}
        </div>
      </div>
      ${perInvHtml}
    `;
  } else if (kind === 'battery') {
    const soc = st.soc_method || {};
    const bank = st.bms || latestBms;
    const bmsHtml = (bank && bank.total_packs > 0) ? `
      <div class="kpi-stat-section">
        <h4>BMS Bank (${bank.connected_count || 0} / ${bank.total_packs || 0} Online)</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Weighted Bank SOC', `${Number(bank.weighted_soc || 0).toFixed(1)}%`)}
          ${_statRow('Remaining / Capacity', `${Number(bank.total_remaining_ah || 0).toFixed(1)} / ${Number(bank.total_capacity_ah || 0).toFixed(0)} Ah`)}
          ${_statRow('Worst Cell Spread', `${Number(bank.max_cell_delta_mv || 0).toFixed(1)} mV`)}
          ${_statRow('Min / Max Cell V', `${Number(bank.worst_min_cell_v || 0).toFixed(3)} V / ${Number(bank.worst_max_cell_v || 0).toFixed(3)} V`)}
        </div>
      </div>
    ` : '';
    body.innerHTML = `
      <div class="kpi-stat-section">
        <h4>Live Battery &amp; SOC Tracker</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Battery SOC', `${Number(tel.battery_soc || 0).toFixed(1)}%`)}
          ${_statRow('Voltage / Current / Power', `${Number(tel.battery_voltage || 0).toFixed(2)} V · ${Number(tel.battery_amps || 0).toFixed(1)} A · ${Math.round(tel.total_battery_w || 0)} W`)}
          ${_statRow('Active SOC Source', soc.source_label || soc.mode || '--')}
          ${_statRow('Tracked / Effective Ah', `${Number(soc.remaining_ah || 0).toFixed(1)} / ${Number(soc.effective_capacity_ah || 0).toFixed(1)} Ah`)}
          ${_statRow('Learned Capacity', Number(soc.learned_capacity_ah || 0) >= 20 ? `${Number(soc.learned_capacity_ah).toFixed(1)} Ah` : 'Learning...')}
          ${_statRow('Observed V / A Extremes', `${soc.min_v_seen ?? '--'}–${soc.max_v_seen ?? '--'} V · ${soc.min_a_seen ?? '--'}–${soc.max_a_seen ?? '--'} A`)}
        </div>
      </div>
      ${bmsHtml}
      <div class="kpi-stat-section">
        <h4>Today, 30-Day &amp; All-Time Energy Throughput</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Today Charged / Discharged', `${Number(today.battery_charge_kwh || 0).toFixed(2)} / ${Number(today.battery_discharge_kwh || 0).toFixed(2)} kWh`)}
          ${_statRow('Today Min / Max Voltage', `${today.min_batt_v != null ? Number(today.min_batt_v).toFixed(2) : '--'} V / ${today.max_batt_v != null ? Number(today.max_batt_v).toFixed(2) : '--'} V`)}
          ${_statRow('Today Min / Max SOC', `${today.min_soc != null ? Number(today.min_soc).toFixed(0) : '--'}% / ${today.max_soc != null ? Number(today.max_soc).toFixed(0) : '--'}%`)}
          ${_statRow('Last 30d Charged / Discharged', `${Number(d30.battery_charge_kwh || 0).toFixed(1)} / ${Number(d30.battery_discharge_kwh || 0).toFixed(1)} kWh`)}
          ${_statRow('All-Time Charged', `${Number(all.battery_charge_kwh || 0).toFixed(1)} kWh`)}
          ${_statRow('All-Time Discharged', `${Number(all.battery_discharge_kwh || 0).toFixed(1)} kWh`)}
        </div>
      </div>
    `;
  } else if (kind === 'grid') {
    const gridAmps = tel.grid_voltage > 10 ? (tel.total_grid_w / tel.grid_voltage) : 0;
    const rateTxt = st.current_tariff ? `${Number(st.current_tariff.unit_rate_pence).toFixed(2)} ${st.tariff_unit || 'p/kWh'}` : 'Not configured';
    body.innerHTML = `
      <div class="kpi-stat-section">
        <h4>Live Grid &amp; Tariff Status</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Live Grid Power', `${Math.round(tel.total_grid_w || 0)} W`)}
          ${_statRow('Grid Voltage / Frequency', `${Number(tel.grid_voltage || 0).toFixed(1)} V · ${Number(tel.grid_frequency || 0).toFixed(2)} Hz`)}
          ${_statRow('Estimated Grid Current', `${gridAmps.toFixed(1)} A`)}
          ${_statRow('Active Tariff Rate', rateTxt)}
          ${_statRow('System Mode', tel.system_mode || '--')}
          ${_statRow('Automation Decision', (st.decision && st.decision.reason) ? st.decision.reason : 'Idle / Manual')}
        </div>
      </div>
      <div class="kpi-stat-section">
        <h4>Today, 30-Day &amp; All-Time Grid Import</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Today Grid Import', `${Number(today.grid_kwh || 0).toFixed(2)} kWh`)}
          ${_statRow('Today Min / Max Grid V', `${today.min_grid_v != null ? Number(today.min_grid_v).toFixed(1) : '--'} V / ${today.max_grid_v != null ? Number(today.max_grid_v).toFixed(1) : '--'} V`)}
          ${_statRow('Last 30 Days Import', `${Number(d30.grid_kwh || 0).toFixed(1)} kWh`)}
          ${_statRow('All-Time Grid Import', `${Number(all.grid_kwh || 0).toFixed(1)} kWh`)}
          ${_statRow('Highest Import Day', `${Number(rec.high_grid_kwh || 0).toFixed(2)} kWh (${rec.high_grid_date || '--'})`)}
        </div>
      </div>
    `;
  } else {
    const totalVa = invs.filter(i => i.connected && i.role !== 'charger_only').reduce((s, i) => s + Number(i.ac_output_apparent_va || 0), 0);
    const pf = totalVa > 10 ? Math.min(1.0, Number(tel.total_load_w || 0) / totalVa) : 1.0;
    const loadV = invs.find(i => i.connected && i.ac_output_voltage > 10)?.ac_output_voltage || 0;
    const loadHz = invs.find(i => i.connected && i.ac_output_frequency > 10)?.ac_output_frequency || 0;
    const loadA = loadV > 10 ? (Number(tel.total_load_w || 0) / loadV) : 0;
    const peakLoadToday = Math.max(Number(today.max_load_w || 0), Number(tel.total_load_w || 0));
    const perInvHtml = invs.map(i =>
      _statRow(`${i.name}`, `${Math.round(i.ac_output_active_w || 0)} W (${i.load_percent || 0}%) · ${fmtTemp(i.heatsink_temp_c || 0, 0)}`)
    ).join('');
    body.innerHTML = `
      <div class="kpi-stat-section">
        <h4>Live Home Load</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Active Power (W)', `${Math.round(tel.total_load_w || 0)} W`)}
          ${_statRow('Apparent Power (VA)', `${Math.round(totalVa)} VA (PF ${pf.toFixed(2)})`)}
          ${_statRow('AC Output V / Hz / A', `${Number(loadV).toFixed(1)} V · ${Number(loadHz).toFixed(2)} Hz · ${loadA.toFixed(1)} A`)}
          ${_statRow('Max Inverter Temp', fmtTemp(tel.max_temp_c || 0, 1))}
          ${_statRow('Raspberry Pi CPU Temp', st.pi_temp_c != null ? fmtTemp(st.pi_temp_c, 1) : '--')}
        </div>
      </div>
      <div class="kpi-stat-section">
        <h4>Today, 30-Day &amp; All-Time Load</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Today Home Load', `${Number(today.load_kwh || 0).toFixed(2)} kWh`)}
          ${_statRow('Peak Load Today', `${Math.round(peakLoadToday)} W (${(peakLoadToday / 1000).toFixed(2)} kW)`)}
          ${_statRow('Last 30 Days Load', `${Number(d30.load_kwh || 0).toFixed(1)} kWh`)}
          ${_statRow('All-Time Load Total', `${Number(all.load_kwh || 0).toFixed(1)} kWh`)}
          ${_statRow('All-Time Peak Load', `${Math.round(rec.peak_load_w || 0)} W (${rec.peak_load_date || '--'})`)}
        </div>
      </div>
      <div class="kpi-stat-section">
        <h4>Per-Inverter Load &amp; Heatsink Temp</h4>
        <div class="kpi-stats-grid">${perInvHtml}</div>
      </div>
    `;
  }
}

function onLanguageChange(code) {
  if (window.applyLanguage) window.applyLanguage(code);
  api('/api/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ system: { language: code } }),
  }).catch(() => {});
  showToast('Language updated');
}

function onTempUnitChange(unit) {
  tempUnit = String(unit || 'C').toUpperCase() === 'F' ? 'F' : 'C';
  localStorage.setItem('openicm_temp_unit', tempUnit);
  api('/api/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ system: { temp_unit: tempUnit } }),
  }).catch(() => {});
  if (latestTelemetry) {
    renderDashboardInverterCards(latestTelemetry);
    if (activeTab === 'inverters') renderInverterDeepDive(latestTelemetry);
  }
  if (latestBms && activeTab === 'bms') renderBmsPanel(latestBms);
  if (lastHistoryData) renderTemperatureHistoryChart(lastHistoryData);
  showToast(`Temperature unit set to ${tempUnitLabel()}`);
}

// ---------- Init ----------
(async function init() {
  applyChartAnimationPref(localStorage.getItem('openicm_reduced_motion') === '1');
  document.body.classList.toggle('force-scroll-dock', localStorage.getItem('openicm_force_scroll') === '1');
  const savedLang = localStorage.getItem('openicm_lang') || 'en';
  if (window.populateLanguageSelector) window.populateLanguageSelector($('setLanguage'), savedLang);
  if (window.applyLanguage) window.applyLanguage(savedLang);
  const savedTheme = localStorage.getItem('openicm_theme');
  applyTheme(savedTheme === 'dark');
  const authed = await checkAuthState();
  if (authed) {
    await bootAuthenticatedApp();
  }

  // Cleanly re-fit & rebuild active charts on mobile portrait <-> landscape orientation change or window resize
  let _resizeTimer = null;
  const onViewportResize = () => {
    clearTimeout(_resizeTimer);
    // Clear stale wide inline canvas widths immediately so portrait rotation never squashes text
    document.querySelectorAll('.chart-wrap canvas').forEach(c => { c.style.width = '100%'; });
    _resizeTimer = setTimeout(() => {
      requestAnimationFrame(() => {
        if (activeTab === 'dashboard' && cachedLiveTrends.length) {
          if (liveChart) { try { liveChart.destroy(); } catch (_) {} liveChart = null; }
          renderLiveTrendChart();
        }
        if (activeTab === 'history') {
          if (currentHistoryItems.length) {
            renderHistoryChart();
            renderTempHistoryChart();
          }
          if (cachedDayDetail) renderDayDetailChart();
        }
        if (activeTab === 'schedule' && cachedTariffRates.length) loadTariffRates();
        if (activeTab === 'bms' && latestBms) renderBmsPanel(latestBms);
      });
    }, 260);
  };
  if (screen && screen.orientation && screen.orientation.addEventListener) {
    screen.orientation.addEventListener('change', onViewportResize);
  }
  window.addEventListener('orientationchange', onViewportResize);
  window.addEventListener('resize', onViewportResize);

  // Register PWA Service Worker for full-screen Android/iOS Home Screen install
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
})();
