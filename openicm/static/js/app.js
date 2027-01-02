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
let currentHistoryChartType = localStorage.getItem('openicm_hist_chart') || 'area';
let currentLiveChartType = localStorage.getItem('openicm_live_chart') || 'area';
let currentHistoryMetric = 'energy';
let currentDayMetrics = (() => {
  try {
    const saved = JSON.parse(localStorage.getItem('openicm_day_metrics') || 'null');
    if (Array.isArray(saved) && saved.length) return saved;
  } catch (_) {}
  return ['pv', 'batt_w', 'grid_w', 'load_w'];
})();
let calViewYear = new Date().getFullYear();
let calViewMonth = new Date().getMonth();
let historyMinYear = new Date().getFullYear() - 4;
let tempToggles = { inv: true, pi: true, batt: true };
let tempInvMode = 'avg';
let tempWindowDays = Math.max(1, Math.min(30, parseInt(localStorage.getItem('openicm_temp_window_days') || '30', 10) || 30));
let tempPanEndIdx = null;
let selectedAutoMode = 'scheduled';
let _historyLoadSeq = 0;
let _battMetaStates = ['Idle'];
let _battMetaIdx = 0;
let _battMetaFadeTimer = null;
let _pvMetaStates = ['Max 11.0 kW'];
let _pvMetaIdx = 0;
let _pvMetaFadeTimer = null;
let _gridMetaStates = ['Grid Present'];
let _gridMetaIdx = 0;
let _gridMetaFadeTimer = null;
let _loadMetaStates = ['Max temp: --'];
let _loadMetaIdx = 0;
let _loadMetaFadeTimer = null;
let latestStatusData = null;
let tempUnit = (localStorage.getItem('openicm_temp_unit') || 'C').toUpperCase() === 'F' ? 'F' : 'C';
let energyUnit = (localStorage.getItem('openicm_energy_unit') || 'kwh').toLowerCase() === 'ah' ? 'ah' : 'kwh';

function isAhMode() {
  return energyUnit === 'ah';
}

function fmtEnergyPrimary(kwh, dec = 1) {
  const k = Number(kwh || 0);
  if (isAhMode()) return `${Math.round(kwhToAh(k))} Ah`;
  return `${k.toFixed(dec)} kWh`;
}

function fmtEnergySecondary(kwh, dec = 1) {
  const k = Number(kwh || 0);
  if (isAhMode()) return `(${k.toFixed(dec)} kWh)`;
  return `(${Math.round(kwhToAh(k))} Ah)`;
}

function syncEnergyUnitLabels() {
  if ($('setEnergyUnit')) $('setEnergyUnit').value = energyUnit;
  const sel = $('historyMetricSelect');
  if (sel) {
    const opt = sel.querySelector('option[value="energy"]');
    if (opt) opt.textContent = isAhMode() ? 'Energy (Ah)' : 'Energy (kWh)';
  }
  // Sync Amber Coulomb / Learned Capacity labels & input box units
  if ($('socCoulombDesc')) {
    $('socCoulombDesc').textContent = isAhMode()
      ? 'Tracks Amp-Hours (Ah) drawn out of the battery and Amp-Hours put back in from grid or solar.'
      : 'Tracks Energy (kWh) drawn out of the battery and energy put back in from grid or solar.';
  }
  if ($('socCoulombCapLabel')) {
    $('socCoulombCapLabel').innerHTML = isAhMode()
      ? 'Battery Bank Capacity (Ah) <span class="muted">(Day-1 guide — Auto/Hybrid replaces this once learned)</span>'
      : 'Battery Bank Capacity (kWh) <span class="muted">(Day-1 guide — Auto/Hybrid replaces this once learned)</span>';
  }
  const capInp = $('socCoulombAh');
  if (capInp) {
    capInp.step = isAhMode() ? '10' : '0.5';
    capInp.placeholder = isAhMode() ? 'e.g. 200, 400, 725 (0 = Auto)' : 'e.g. 10, 20, 37 (0 = Auto)';
    if (currentSettings && currentSettings.bms && document.activeElement !== capInp) {
      const storedAh = Number(currentSettings.bms.coulomb_capacity_ah || 0);
      capInp.value = storedAh > 0 ? (isAhMode() ? Math.round(storedAh) : Number(ahToKwh(storedAh).toFixed(1))) : '';
    }
  }
  if ($('socCoulombHybridLabel')) {
    $('socCoulombHybridLabel').textContent = isAhMode()
      ? 'Auto / Hybrid Learning — learns real usable Ah between Back-to-Battery & Back-to-Grid'
      : 'Auto / Hybrid Learning — learns real usable kWh between Back-to-Battery & Back-to-Grid';
  }
}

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

function getBattNomV() {
  const liveV = Number((latestTelemetry && latestTelemetry.battery_voltage) || 0);
  if (liveV >= 10 && liveV <= 600) return liveV;
  const specV = Number((activeModelSpec && activeModelSpec.battery_nominal_v) || 0);
  if (specV >= 10) return specV;
  return 51.2;
}

function kwhToAh(kwh) {
  const v = getBattNomV();
  return v > 0 ? (Number(kwh || 0) * 1000) / v : 0;
}

function ahToKwh(ah) {
  return (Number(ah || 0) * getBattNomV()) / 1000;
}

function fmtKwhAh(kwh, dec = 2) {
  const k = Number(kwh || 0);
  if (isAhMode()) return `${Math.round(kwhToAh(k))} Ah (${k.toFixed(dec)} kWh)`;
  return `${k.toFixed(dec)} kWh (${Math.round(kwhToAh(k))} Ah)`;
}

function fmtAhKwh(ah, dec = 0) {
  const a = Number(ah || 0);
  if (!isAhMode()) return `${ahToKwh(a).toFixed(1)} kWh (${a.toFixed(dec)} Ah)`;
  return `${a.toFixed(dec)} Ah (${ahToKwh(a).toFixed(1)} kWh)`;
}

function fmtEtaHours(hours) {
  if (!Number.isFinite(hours) || hours <= 0) return '';
  if (hours > 99) return '>99h';
  const totalMins = Math.round(hours * 60);
  const h = Math.floor(totalMins / 60);
  const m = totalMins % 60;
  return h > 0 ? `~${h}h ${m}m` : `~${m}m`;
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

const VIEWER_ALLOWED_TABS = ['dashboard', 'powerflow', 'history'];

function switchTab(tabName) {
  if (currentUser && currentUser.role === 'viewer' && !VIEWER_ALLOWED_TABS.includes(tabName)) {
    return;
  }
  activeTab = tabName;
  document.querySelectorAll('.nav-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === tabName));
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.toggle('active', p.id === `tab-${tabName}`));
  if (tabName === 'dashboard') {
    if (latestTelemetry) renderDashboardInverterCards(latestTelemetry);
    loadLiveTrends();
  }
  if (tabName === 'powerflow' && latestStatusData) {
    renderPowerFlow(latestStatusData);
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
  if (data.energy_unit) {
    const srvUnit = String(data.energy_unit).toLowerCase() === 'ah' ? 'ah' : 'kwh';
    if (srvUnit !== energyUnit) {
      energyUnit = srvUnit;
      localStorage.setItem('openicm_energy_unit', energyUnit);
    }
  }
  syncEnergyUnitLabels();
  if (data.active_model) activeModelSpec = data.active_model;
  updateRawConsoleForFamily();
  updateDynamicInverterButtons();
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

  // Tariff / Scheduler Pill (Option B: Scheduler: Off / Scheduler: Timed / Live Tariff Rate / Override)
  const tPill = $('pillTariff');
  const autoOn = data.automation_enabled !== false;
  const dec = data.decision || {};
  if (data.override) {
    tPill.classList.remove('pill-disabled');
    tPill.textContent = `Override: ${data.override.output_mode}`;
    lastTariffTooltip = `Manual override active (${data.override.output_mode} / ${data.override.charger_mode}) until ${data.override.expires_at}`;
  } else if (!autoOn || dec.source === 'disabled') {
    tPill.classList.add('pill-disabled');
    tPill.textContent = 'Scheduler: Off';
    lastTariffTooltip = 'Scheduler is off: OpenICM is monitoring without changing inverter settings.';
  } else if (data.current_tariff && String(dec.source || '').startsWith('tariff')) {
    tPill.classList.remove('pill-disabled');
    tPill.textContent = `${Number(data.current_tariff.unit_rate_pence).toFixed(2)} ${data.tariff_unit || 'p/kWh'}`;
    lastTariffTooltip = `Scheduler (Tariff API): Using live dynamic tariff (${Number(data.current_tariff.unit_rate_pence).toFixed(2)} ${data.tariff_unit || 'p/kWh'}) — ${dec.reason || ''}`;
  } else {
    tPill.classList.remove('pill-disabled');
    tPill.textContent = data.current_tariff
      ? `Scheduler: Timed (${Number(data.current_tariff.unit_rate_pence).toFixed(1)}p)`
      : 'Scheduler: Timed';
    lastTariffTooltip = `Scheduler (Timed): Using the 48 half-hour static schedule (${dec.reason || 'Active'}).`;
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
  const todayPvStr = fmtEnergyPrimary(ts.pv_kwh || 0, 1);
  _pvMetaStates = [
    `Max ${(pvMaxW / 1000).toFixed(1)} kW`,
    `Peak today: ${peakStr}`,
    `Today: ${todayPvStr}`,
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
  const waitingForBms = !!(data.soc_method && data.soc_method.waiting_for_bms);
  const socPct = Math.max(0, Math.min(100, Number(tel.battery_soc || 0)));
  const battSocEl = $('kpiBattSoc');
  if (waitingForCycle) {
    battSocEl.textContent = 'Waiting for full charge/discharge cycle';
    battSocEl.classList.add('kpi-value-waiting');
    setKpiBar('kpiBattBar', 0, 'rgba(245, 158, 11, 0.16)');
  } else if (waitingForBms) {
    battSocEl.textContent = 'Waiting for accurate battery...';
    battSocEl.classList.add('kpi-value-waiting');
    setKpiBar('kpiBattBar', 0, 'rgba(16, 185, 129, 0.14)');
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
  const liveBattAmps = Number(tel.battery_amps || 0);
  if (remAh !== null && capAh !== null) {
    if (battState === 'Discharging') {
      const remLabel = isAhMode()
        ? `${Math.max(0, Math.round(remAh))} Ah remaining`
        : `${Math.max(0, ahToKwh(remAh)).toFixed(1)} kWh remaining`;
      states.push(remLabel);
      if (liveBattAmps <= -1.0 && remAh > 0) {
        const eta = fmtEtaHours(remAh / Math.abs(liveBattAmps));
        if (eta) states.push(`${eta} to empty`);
      }
    } else if (battState === 'Charging') {
      const toGo = Math.max(0, capAh - remAh);
      const toGoLabel = isAhMode()
        ? `${Math.round(toGo)} Ah to go`
        : `${ahToKwh(toGo).toFixed(1)} kWh to go`;
      states.push(toGoLabel);
      if (liveBattAmps >= 1.0 && toGo > 0) {
        const eta = fmtEtaHours(toGo / liveBattAmps);
        if (eta) states.push(`${eta} to full`);
      }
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
  const gridBaseState = tel.total_grid_w > 20 ? 'Importing' : (tel.total_grid_w < -20 ? 'Exporting' : (tel.grid_voltage > 100 ? 'Grid Present' : 'Offline'));
  _gridMetaStates = [
    gridBaseState,
    `Today: ${fmtEnergyPrimary(ts.grid_kwh || 0, 1)}`,
  ];
  if (_gridMetaIdx >= _gridMetaStates.length) _gridMetaIdx = 0;
  const gridMetaEl = $('kpiGridMeta');
  if (gridMetaEl && !gridMetaEl.classList.contains('meta-fade-out')) {
    gridMetaEl.textContent = _gridMetaStates[_gridMetaIdx] || gridBaseState;
  }
  $('kpiGridV').textContent = `${tel.grid_voltage.toFixed(1)} V`;
  $('kpiGridA').textContent = `${gridAmps.toFixed(1)} A`;
  $('kpiGridHz').textContent = `${tel.grid_frequency.toFixed(1)} Hz`;
  setKpiBar('kpiGridBar', gridPct, getGridBarColor(gridPct));

  // 4. Home Load right-hand Volts/Amps/Hertz column + progressive pastel utilization bar
  // Exclude charger_only units from the load % denominator so standalone chargers don't dilute Home Load %
  $('kpiLoadW').textContent = `${Math.round(tel.total_load_w)} W`;
  _loadMetaStates = [
    `Max temp: ${fmtTemp(tel.max_temp_c, 0)}`,
    `Today: ${fmtEnergyPrimary(ts.load_kwh || 0, 1)}`,
  ];
  if (_loadMetaIdx >= _loadMetaStates.length) _loadMetaIdx = 0;
  const loadMetaEl = $('kpiLoadMeta');
  if (loadMetaEl && !loadMetaEl.classList.contains('meta-fade-out')) {
    loadMetaEl.textContent = _loadMetaStates[_loadMetaIdx] || _loadMetaStates[0];
  }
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

  // Mandatory-Action Blue Banner: Tailscale Key Expiry (<= 14 days left; visible to ALL roles including Viewer!)
  const tsExp = data.tailscale_expiry || {};
  const tsBanner = $('tailscaleExpiryBanner');
  if (tsBanner) {
    const showTsWarn = !!(
      tsExp.connected
      && !tsExp.key_expiry_disabled
      && tsExp.days_until_expiry != null
      && Number(tsExp.days_until_expiry) <= 14
    );
    tsBanner.classList.toggle('hidden', !showTsWarn);
    if (showTsWarn && $('tailscaleExpiryBannerText')) {
      const dLeft = Number(tsExp.days_until_expiry);
      const dayTxt = dLeft <= 0 ? 'today / expired' : `in ${dLeft} day${dLeft === 1 ? '' : 's'}`;
      $('tailscaleExpiryBannerText').textContent = `Remote Access (Tailscale) key expires ${dayTxt}${tsExp.key_expiry_date ? ' (' + tsExp.key_expiry_date + ')' : ''} — re-authenticate or disable key expiry in Tailscale Admin.`;
    }
  }

  // Mandatory-Action Blue Banner: Low SD Card Storage (< 1 GB free; visible to ALL roles)
  const stg = data.storage || {};
  const diskBanner = $('lowDiskBanner');
  if (diskBanner) {
    const showDiskWarn = !!stg.low_disk;
    diskBanner.classList.toggle('hidden', !showDiskWarn);
    if (showDiskWarn && $('lowDiskBannerText')) {
      $('lowDiskBannerText').textContent = `SD card storage low (${Math.round(stg.free_mb || 0)} MB free · DB ${Number(stg.db_size_mb || 0).toFixed(1)} MB) — OpenICM auto-trims oldest 15s trends below 500 MB (daily/hourly history is preserved).`;
    }
  }
  if ($('storageSummaryText') && stg.total_mb > 0) {
    const freeGb = (Number(stg.free_mb || 0) / 1024).toFixed(1);
    const totGb = (Number(stg.total_mb || 0) / 1024).toFixed(1);
    $('storageSummaryText').textContent = `${freeGb} GB free of ${totGb} GB (${Number(stg.used_pct || 0).toFixed(0)}% used) · OpenICM DB: ${Number(stg.db_size_mb || 0).toFixed(1)} MB`;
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
  if (activeTab === 'powerflow') {
    renderPowerFlow(data);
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

let _lastPfArtKey = '';
let pfGenDisplayMode = localStorage.getItem('openicm_pf_gen_mode') || 'auto';
let pfAuxDisplayMode = localStorage.getItem('openicm_pf_aux_mode') || 'auto';

function onPfCardModeChange(which, val) {
  const mode = (val === 'show' || val === 'hide') ? val : 'auto';
  if (which === 'gen') {
    pfGenDisplayMode = mode;
    localStorage.setItem('openicm_pf_gen_mode', mode);
  } else {
    pfAuxDisplayMode = mode;
    localStorage.setItem('openicm_pf_aux_mode', mode);
  }
  if (latestStatusData) renderPowerFlow(latestStatusData);
  showToast('Power Flow display preference saved');
}

function getInverterCartoonSvg(family) {
  const f = String(family || 'voltronic_pi30max').toLowerCase();
  if (f === 'deye_modbus') {
    // Stylized Deye / SunSynk / Sol-Ark: white chassis, angled charcoal hood, color touchscreen LCD, side fins
    return `
      <rect x="6" y="18" width="6" height="90" rx="2" fill="#94a3b8"/>
      <rect x="96" y="18" width="6" height="90" rx="2" fill="#94a3b8"/>
      <rect x="12" y="8" width="84" height="114" rx="12" fill="#f8fafc" stroke="#334155" stroke-width="2.5"/>
      <path d="M12 20 Q12 8 24 8 L84 8 Q96 8 96 20 L96 40 L12 52 Z" fill="#1e293b"/>
      <rect x="54" y="54" width="34" height="24" rx="4" fill="#0ea5e9" stroke="#0369a1" stroke-width="1.8"/>
      <rect x="58" y="58" width="12" height="6" rx="1.5" fill="#fde047"/>
      <rect x="73" y="58" width="11" height="6" rx="1.5" fill="#34d399"/>
      <rect x="58" y="67" width="26" height="7" rx="1.5" fill="#e0f2fe"/>
      <circle cx="28" cy="66" r="6" fill="#10b981" stroke="#047857" stroke-width="1.6"/>
      <rect x="22" y="92" width="64" height="12" rx="4" fill="#e2e8f0"/>
      <rect x="28" y="122" width="10" height="7" rx="2" fill="#ef4444"/>
      <rect x="49" y="122" width="10" height="7" rx="2" fill="#334155"/>
      <rect x="70" y="122" width="10" height="7" rx="2" fill="#0284c7"/>
    `;
  }
  if (f === 'growatt_modbus') {
    // Stylized Growatt SPF / SPH: white chassis, vibrant orange top accent + glossy black vertical strip
    return `
      <rect x="12" y="8" width="84" height="114" rx="13" fill="#ffffff" stroke="#475569" stroke-width="2.5"/>
      <path d="M12 21 Q12 8 25 8 L83 8 Q96 8 96 21 L96 32 L12 32 Z" fill="#f97316"/>
      <rect x="38" y="32" width="32" height="88" rx="4" fill="#0f172a"/>
      <rect x="42" y="44" width="24" height="18" rx="3" fill="#38bdf8" stroke="#0284c7" stroke-width="1.4"/>
      <line x1="46" y1="53" x2="62" y2="53" stroke="#ffffff" stroke-width="2" stroke-linecap="round"/>
      <circle cx="54" cy="76" r="5" fill="#22c55e"/>
      <circle cx="46" cy="92" r="2.2" fill="#94a3b8"/>
      <circle cx="54" cy="92" r="2.2" fill="#94a3b8"/>
      <circle cx="62" cy="92" r="2.2" fill="#94a3b8"/>
      <rect x="28" y="122" width="10" height="7" rx="2" fill="#ef4444"/>
      <rect x="49" y="122" width="10" height="7" rx="2" fill="#334155"/>
      <rect x="70" y="122" width="10" height="7" rx="2" fill="#0284c7"/>
    `;
  }
  if (f === 'voltronic_pi30') {
    // Stylized Axpert King / MKS / VM / PIP: crisp white body + iconic royal-blue front panel + green/cyan LCD
    return `
      <rect x="12" y="8" width="84" height="114" rx="11" fill="#f8fafc" stroke="#334155" stroke-width="2.5"/>
      <rect x="18" y="14" width="72" height="58" rx="8" fill="#1d4ed8"/>
      <rect x="28" y="24" width="52" height="24" rx="4" fill="#bae6fd" stroke="#0284c7" stroke-width="1.8"/>
      <line x1="34" y1="33" x2="62" y2="33" stroke="#0369a1" stroke-width="2.2" stroke-linecap="round"/>
      <line x1="34" y1="41" x2="54" y2="41" stroke="#0284c7" stroke-width="1.8" stroke-linecap="round"/>
      <circle cx="34" cy="60" r="3" fill="#4ade80"/>
      <circle cx="48" cy="60" r="3" fill="#fbbf24"/>
      <circle cx="62" cy="60" r="3" fill="#94a3b8"/>
      <circle cx="74" cy="60" r="3" fill="#94a3b8"/>
      <g stroke="#cbd5e1" stroke-width="2.5" stroke-linecap="round">
        <line x1="24" y1="86" x2="84" y2="86"/><line x1="24" y1="95" x2="84" y2="95"/><line x1="24" y1="104" x2="84" y2="104"/>
      </g>
      <rect x="28" y="122" width="10" height="7" rx="2" fill="#ef4444"/>
      <rect x="49" y="122" width="10" height="7" rx="2" fill="#334155"/>
      <rect x="70" y="122" width="10" height="7" rx="2" fill="#0284c7"/>
    `;
  }
  if (f === 'voltronic_pi18' || f === 'voltronic_pi17' || f === 'voltronic_pi16') {
    // Stylized InfiniSolar / MPI Hybrid: tall silver-white cabinet, dark charcoal visor, wide blue LCD
    return `
      <rect x="8" y="16" width="5" height="94" rx="2" fill="#94a3b8"/>
      <rect x="95" y="16" width="5" height="94" rx="2" fill="#94a3b8"/>
      <rect x="13" y="8" width="82" height="114" rx="12" fill="#f1f5f9" stroke="#334155" stroke-width="2.5"/>
      <rect x="19" y="16" width="70" height="44" rx="7" fill="#1e293b"/>
      <rect x="27" y="24" width="54" height="20" rx="3" fill="#38bdf8"/>
      <line x1="33" y1="34" x2="75" y2="34" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round"/>
      <circle cx="34" cy="52" r="2.5" fill="#34d399"/>
      <circle cx="48" cy="52" r="2.5" fill="#fbbf24"/>
      <circle cx="62" cy="52" r="2.5" fill="#60a5fa"/>
      <rect x="24" y="72" width="60" height="36" rx="6" fill="#e2e8f0" stroke="#cbd5e1" stroke-width="1.5"/>
      <rect x="28" y="122" width="10" height="7" rx="2" fill="#ef4444"/>
      <rect x="49" y="122" width="10" height="7" rx="2" fill="#334155"/>
      <rect x="70" y="122" width="10" height="7" rx="2" fill="#0284c7"/>
    `;
  }
  // Default: Voltronic PI30MAX (Axpert MAX II / MAX E / MKS2-11000 / Ultra)
  // Iconic curved white vertical chassis + signature glowing RGB LED ring around round dark LCD!
  return `
    <rect x="12" y="8" width="84" height="114" rx="16" fill="#ffffff" stroke="#334155" stroke-width="2.5"/>
    <path d="M18 16 Q54 10 90 16 L90 112 Q54 118 18 112 Z" fill="#f1f5f9"/>
    <circle cx="54" cy="52" r="28" fill="none" stroke="url(#pfRgbRing)" stroke-width="5.5"/>
    <circle cx="54" cy="52" r="22" fill="#0f172a" stroke="#334155" stroke-width="1.5"/>
    <rect x="38" y="42" width="32" height="15" rx="3" fill="#0ea5e9"/>
    <line x1="43" y1="49.5" x2="65" y2="49.5" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round"/>
    <circle cx="44" cy="64" r="2.2" fill="#4ade80"/>
    <circle cx="54" cy="64" r="2.2" fill="#fbbf24"/>
    <circle cx="64" cy="64" r="2.2" fill="#38bdf8"/>
    <g stroke="#cbd5e1" stroke-width="2.4" stroke-linecap="round">
      <line x1="28" y1="90" x2="80" y2="90"/>
      <line x1="32" y1="98" x2="76" y2="98"/>
      <line x1="36" y1="106" x2="72" y2="106"/>
    </g>
    <rect x="28" y="122" width="10" height="7" rx="2" fill="#ef4444"/>
    <rect x="49" y="122" width="10" height="7" rx="2" fill="#334155"/>
    <rect x="70" y="122" width="10" height="7" rx="2" fill="#0284c7"/>
  `;
}

function renderPowerFlow(data) {
  if (!data || !data.telemetry) return;
  const tel = data.telemetry;
  const invs = tel.inverters || [];
  const connected = invs.filter(i => i.connected);
  const ts = data.today_solar || {};
  const socInfo = data.soc_method || {};
  const bank = data.bms || latestBms;

  const setText = (id, txt) => { const el = $(id); if (el) el.textContent = txt; };

  // Center Inverter node (with dynamic stylized cartoon artwork matching active family)
  const family = (activeModelSpec && activeModelSpec.family) || 'voltronic_pi30max';
  if (_lastPfArtKey !== family) {
    _lastPfArtKey = family;
    const artEl = $('pfInvArtwork');
    if (artEl) artEl.innerHTML = getInverterCartoonSvg(family);
  }
  const shortModel = (activeModelSpec && activeModelSpec.name)
    ? String(activeModelSpec.name).split('(')[0].split('/')[0].trim().slice(0, 18)
    : 'INVERTER';
  setText('pfModePill', tel.system_mode || '--');
  setText('pfInvMode', `${shortModel} · ${(tel.system_mode || 'ONLINE').toUpperCase()}`);
  setText('pfInvOnline', `${connected.length}/${invs.length} Inverters Online`);
  setText('pfInvTemp', `Max Temp: ${fmtTemp(tel.max_temp_c || 0, 0)}`);

  // Top Solar node
  const pvW = Math.round(tel.total_pv_w || 0);
  const peakW = Math.max(Number(ts.peak_pv_w || 0), pvW);
  const pvTodayKwh = Number(ts.pv_kwh || 0);
  setText('pfSolarW', `${pvW} W`);
  setText('pfSolarPeak', `Peak: ${peakW >= 1000 ? (peakW / 1000).toFixed(2) + ' kW' : Math.round(peakW) + ' W'}`);
  setText('pfSolarToday', `Today: ${fmtKwhAh(pvTodayKwh, 1)}`);

  // Left Grid node (supports bi-directional Grid Export on hybrid inverters!)
  const gridW = Math.round(tel.total_grid_w || 0);
  const gridExporting = gridW < -20;
  setText('pfGridW', gridExporting ? `-${Math.abs(gridW)} W` : `${gridW} W`);
  setText('pfGridMeta', `${Number(tel.grid_voltage || 0).toFixed(1)} V · ${Number(tel.grid_frequency || 0).toFixed(1)} Hz${gridExporting ? ' · Exporting' : ''}`);
  const autoOn = data.automation_enabled !== false;
  const dec = data.decision || {};
  let gridSchedTxt = 'Scheduler: Timed';
  if (data.override) {
    gridSchedTxt = `Override: ${data.override.output_mode}`;
  } else if (!autoOn || dec.source === 'disabled') {
    gridSchedTxt = 'Scheduler: Off';
  } else if (data.current_tariff && String(dec.source || '').startsWith('tariff')) {
    gridSchedTxt = `Tariff: ${Number(data.current_tariff.unit_rate_pence).toFixed(2)} ${data.tariff_unit || 'p/kWh'}`;
  }
  setText('pfGridTariff', gridSchedTxt);
  const gridKwh = Number(ts.grid_kwh || 0);
  setText('pfGridToday', `Today: ${fmtEnergyPrimary(gridKwh, 1)}`);
  setText('pfGridTodayAh', fmtEnergySecondary(gridKwh, 1));

  // Capability-gated Generator (Dual AC Input) & Non-Critical / Smart Load (Dual AC Output)
  // Default 'auto': only shown when live AC In 2 / AC Out 2 activity is detected, with manual Show/Hide override!
  const hasDualAcIn = !!(activeModelSpec && activeModelSpec.features && activeModelSpec.features.dual_ac_input);
  const genLiveW = invs.reduce((s, i) => s + Number(i.gen_watts || i.ac_in2_watts || 0), 0);
  const showGen = hasDualAcIn && (pfGenDisplayMode === 'show' || (pfGenDisplayMode === 'auto' && genLiveW > 20));
  ['pfGenGroup', 'pfTrackGen', 'pfFlowGen'].forEach(id => {
    const el = $(id);
    if (el) el.classList.toggle('hidden', !showGen);
  });
  if (showGen) {
    setText('pfGenW', genLiveW > 20 ? `${Math.round(genLiveW)} W` : 'Standby');
    setText('pfGenMeta', genLiveW > 20 ? 'Generator Active' : 'Dual AC Input Ready');
  }

  const hasDualAcOut = !!(activeModelSpec && activeModelSpec.features && activeModelSpec.features.dual_ac_output);
  const auxLiveW = invs.reduce((s, i) => s + Number(i.ac_out2_watts || i.smart_load_watts || 0), 0);
  const showAux = hasDualAcOut && (pfAuxDisplayMode === 'show' || (pfAuxDisplayMode === 'auto' && auxLiveW > 20));
  ['pfAuxLoadGroup', 'pfTrackAuxLoad', 'pfFlowAuxLoad'].forEach(id => {
    const el = $(id);
    if (el) el.classList.toggle('hidden', !showAux);
  });
  if (showAux) {
    setText('pfAuxLoadW', auxLiveW > 20 ? `${Math.round(auxLiveW)} W` : 'AC Out 2');
    setText('pfAuxLoadMeta', auxLiveW > 20 ? 'Non-Critical Output Active' : 'Dual AC Output Ready');
  }

  // Bottom Battery node (with BMS online count moved cleanly into Battery Bank!)
  const battW = Math.round(tel.total_battery_w || 0);
  const battSign = battW > 0 ? '+' : '';
  const battState = battW > 40 ? 'Charging' : battW < -40 ? 'Discharging' : 'Idle';
  const waitingSoc = !!(socInfo.waiting_for_cycle || socInfo.waiting_for_bms);
  const socPct = Math.max(0, Math.min(100, Number(tel.battery_soc || 0)));
  setText('pfBattSocIcon', waitingSoc ? '--%' : `${socPct.toFixed(0)}%`);
  if (bank && bank.total_packs > 0) {
    setText('pfBattOnline', `${bank.connected_count || 0}/${bank.total_packs} Packs Online`);
  } else {
    setText('pfBattOnline', '');
  }
  const fillEl = $('pfBattFill');
  if (fillEl) {
    // Battery inner height: y=15 (top) to y=111 (bottom) -> max height 96
    const h = waitingSoc ? 14 : Math.max(6, Math.round((socPct / 100) * 96));
    fillEl.setAttribute('y', String(111 - h));
    fillEl.setAttribute('height', String(h));
  }
  setText('pfBattW', `${battSign}${battW} W`);
  setText('pfBattVA', `${Number(tel.battery_voltage || 0).toFixed(1)} V · ${Number(tel.battery_amps || 0) > 0 ? '+' : ''}${Number(tel.battery_amps || 0).toFixed(1)} A · ${battState}`);
  let remAh = null;
  if (socInfo.mode === 'rs485' && bank && bank.connected_count > 0) remAh = Number(bank.total_remaining_ah || 0);
  else if (socInfo.mode === 'coulomb' && !socInfo.waiting_for_cycle) remAh = Number(socInfo.remaining_ah || 0);
  setText('pfBattAh', remAh != null ? `Remaining: ${fmtAhKwh(remAh, 0)}` : `SOC: ${waitingSoc ? 'Waiting...' : socPct.toFixed(0) + '%'}`);
  const chgToday = Number(ts.battery_charge_kwh || 0);
  const disToday = Number(ts.battery_discharge_kwh || 0);
  setText(
    'pfBattToday',
    isAhMode()
      ? `Today: +${Math.round(kwhToAh(chgToday))} / -${Math.round(kwhToAh(disToday))} Ah`
      : `Today: +${chgToday.toFixed(1)} / -${disToday.toFixed(1)} kWh`,
  );

  // Right Home Load node (kWh & Ah on clean non-overflowing lines!)
  const loadW = Math.round(tel.total_load_w || 0);
  const loadInvs = connected.filter(i => i.role !== 'charger_only');
  const activeLoad = loadInvs.length ? loadInvs : connected;
  const loadPct = activeLoad.length ? activeLoad.reduce((s, i) => s + (i.load_percent || 0), 0) / activeLoad.length : 0;
  const loadV = activeLoad.length ? activeLoad.reduce((s, i) => s + (i.ac_output_voltage || 0), 0) / activeLoad.length : 0;
  const loadA = loadV > 10 ? (loadW / loadV) : 0;
  const loadKwh = Number(ts.load_kwh || 0);
  setText('pfLoadW', `${loadW} W`);
  setText('pfLoadPct', `${loadPct.toFixed(0)}% Load`);
  setText('pfLoadVA', `${loadV.toFixed(1)} V · ${loadA.toFixed(1)} A`);
  setText('pfLoadToday', `Today: ${fmtEnergyPrimary(loadKwh, 1)}`);
  setText('pfLoadTodayAh', fmtEnergySecondary(loadKwh, 1));

  // Animated flow paths
  const setFlow = (id, active, reverse = false, extraCls = null) => {
    const el = $(id);
    if (!el) return;
    el.classList.toggle('active', !!active);
    el.classList.toggle('reverse', !!reverse);
    if (extraCls) el.classList.toggle(extraCls, !!reverse);
  };
  setFlow('pfFlowSolar', pvW > 20, false);
  setFlow('pfFlowGrid', Math.abs(gridW) > 20, gridExporting, 'exporting');
  if (showGen) setFlow('pfFlowGen', genLiveW > 20, false);
  if (showAux) setFlow('pfFlowAuxLoad', auxLiveW > 20, false);

  // Source-colored & blended Inverter <-> Battery flow pills:
  // Discharging: Green upward (Battery -> Inverter)
  // Charging: Orange (Solar), Red (Grid), or Orange+Red interspersed downward (Inverter -> Battery)
  const battDischarging = battW < -30;
  const battCharging = battW > 30;
  const battDisEl = $('pfFlowBattDis');
  if (battDisEl) {
    battDisEl.classList.toggle('active', battDischarging);
    battDisEl.classList.toggle('reverse', battDischarging);
  }
  const chgSources = [];
  if (battCharging) {
    if (pvW > 30) chgSources.push('pfFlowBattChgSolar');
    if (gridW > 30) chgSources.push('pfFlowBattChgGrid');
    if (chgSources.length === 0) chgSources.push('pfFlowBattChgSolar');
  }
  ['pfFlowBattChgSolar', 'pfFlowBattChgGrid'].forEach((id) => {
    const el = $(id);
    if (!el) return;
    const idx = chgSources.indexOf(id);
    const active = idx !== -1;
    el.classList.toggle('active', active);
    el.classList.toggle('blend-2', active && chgSources.length >= 2);
    el.style.animationDelay = (active && chgSources.length >= 2) ? `${(-idx * 0.52).toFixed(2)}s` : '';
  });

  // Home Load output flow: color-coded by live energy source(s) & interspersed when blending!
  // Physical Grid Bypass / Line mode accuracy: if Grid is carrying the full load while Solar charges Battery, show Red straight through.
  const sysModeLow = String(tel.system_mode || '').toLowerCase();
  const isBypassLine = (sysModeLow.includes('line') || sysModeLow.includes('bypass'))
    && gridW >= loadW * 0.85
    && battCharging
    && pvW <= battW + 120;
  const loadActiveSources = [];
  if (loadW > 20) {
    if (isBypassLine) {
      loadActiveSources.push('pfFlowLoadGrid');
    } else {
      if (pvW > 30) loadActiveSources.push('pfFlowLoadSolar');
      if (battDischarging) loadActiveSources.push('pfFlowLoadBatt');
      if (gridW > 30) loadActiveSources.push('pfFlowLoadGrid');
      if (loadActiveSources.length === 0) {
        loadActiveSources.push(gridW >= pvW ? 'pfFlowLoadGrid' : 'pfFlowLoadSolar');
      }
    }
  }
  const allLoadPaths = ['pfFlowLoadSolar', 'pfFlowLoadBatt', 'pfFlowLoadGrid'];
  const nSrc = loadActiveSources.length;
  allLoadPaths.forEach((id) => {
    const el = $(id);
    if (!el) return;
    const idx = loadActiveSources.indexOf(id);
    const active = idx !== -1;
    el.classList.toggle('active', active);
    el.classList.toggle('blend-2', active && nSrc === 2);
    el.classList.toggle('blend-3', active && nSrc >= 3);
    if (active && nSrc >= 2) {
      el.style.animationDelay = `${(-idx * (1.05 / nSrc)).toFixed(2)}s`;
    } else {
      el.style.animationDelay = '';
    }
  });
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
    const modeLabel = inv.connected ? inv.work_mode : 'OFFLINE';
    const parallelStackHtml = inv.via_parallel_bus
      ? `<div class="inv-comms-via">comms via</div><span class="pill pill-parallel-via">Parallel</span>`
      : '';
    return `
    <div class="inv-card" onclick="inspectInverter(${inv.inverter_id})">
      <div class="inv-card-head">
        <div>
          <strong>${inv.name}</strong> ${roleTag}
          <div class="muted">${inv.parallel_role || 'Parallel'} · ${inv.firmware_main || 'N/A'}</div>
        </div>
        <div class="inv-head-stack">
          <div class="inv-head-right">
            <span class="pill">${modeLabel}</span>
            <span class="inv-status-dot ${usbOnline ? 'online' : ''}" title="${statusDotTitle}"></span>
          </div>
          ${parallelStackHtml}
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
  const bankRemAh = Number(bank.total_remaining_ah || 0);
  const bankCapAh = Number(bank.total_capacity_ah || 0);
  $('bmsBankAh').textContent = isAhMode()
    ? `${bankRemAh.toFixed(0)} / ${bankCapAh.toFixed(0)} Ah (${ahToKwh(bankRemAh).toFixed(1)} / ${ahToKwh(bankCapAh).toFixed(1)} kWh)`
    : `${ahToKwh(bankRemAh).toFixed(1)} / ${ahToKwh(bankCapAh).toFixed(1)} kWh (${bankRemAh.toFixed(0)} / ${bankCapAh.toFixed(0)} Ah)`;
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
  const pRemAh = Number(bms.remaining_ah || 0);
  const pCapAh = Number(bms.capacity_ah || 0);
  $('bmsRemAh').textContent = isAhMode()
    ? `${pRemAh.toFixed(0)} / ${pCapAh.toFixed(0)} Ah (${ahToKwh(pRemAh).toFixed(1)} kWh · ${bms.cycles || 0} cyc)`
    : `${ahToKwh(pRemAh).toFixed(1)} / ${ahToKwh(pCapAh).toFixed(1)} kWh (${pRemAh.toFixed(0)} Ah · ${bms.cycles || 0} cyc)`;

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

function getSelectedInverterName() {
  const invs = (latestTelemetry && latestTelemetry.inverters) || [];
  const inv = invs.find(i => i.inverter_id === selectedInverterId) || invs[0];
  return (inv && inv.name) ? inv.name : `Inverter ${selectedInverterId || 1}`;
}

function updateDynamicInverterButtons() {
  const invName = getSelectedInverterName();
  const scope = $('ctrlTargetScope') ? $('ctrlTargetScope').value : 'all';
  const scopeLabels = {
    all: 'All Inverters',
    main: 'Main Bank',
    charger_only: 'Charger-Only Units',
    selected: invName,
  };
  const scopeTarget = scopeLabels[scope] || invName;
  if ($('btnResetSelectedUsb')) $('btnResetSelectedUsb').textContent = `↻ Reset ${invName} USB`;
  if ($('applyParamsBtn')) $('applyParamsBtn').textContent = `Apply Parameters to ${scopeTarget} (2-Step Confirm)`;
  if ($('applyModelFeatBtn')) $('applyModelFeatBtn').textContent = `Apply Model Features to ${scopeTarget} (2-Step Confirm)`;
  if ($('sendRawCmdBtn')) $('sendRawCmdBtn').textContent = `Send to ${invName}`;
  if ($('rawTargetPill')) $('rawTargetPill').textContent = `Target: ${invName}`;
  // Show Battery Calibration Wizard button ONLY for Voltronic/Axpert families
  const calBtn = $('btnBattCalWizard');
  if (calBtn) {
    const fam = getActiveDriverFamily();
    const isVoltronic = fam.startsWith('voltronic_');
    const bmsOnline = !!(latestBms && Number(latestBms.connected_count || 0) > 0);
    calBtn.classList.toggle('hidden', !isVoltronic);
    calBtn.disabled = !bmsOnline;
    calBtn.textContent = `🎯 Calibrate ${invName} Voltage`;
    calBtn.title = bmsOnline
      ? `Calibrate ${invName}'s ADC voltage against your live BMS bank (supported Voltronic firmwares only)`
      : 'Connect a live RS485 or Bluetooth BMS first to use the Battery Calibration Wizard';
  }
}

function selectInverterChip(invId) {
  selectedInverterId = invId;
  syncedParamSnapshot = null;
  updateDynamicInverterButtons();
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
    if ($('ctrlOutputPrio')) $('ctrlOutputPrio').value = inv.output_priority || 'SBU';
    if ($('ctrlChargerPrio')) $('ctrlChargerPrio').value = inv.charger_priority || 'SOLAR_ONLY';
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
      output_priority: inv.output_priority || 'SBU',
      charger_priority: inv.charger_priority || 'SOLAR_ONLY',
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
  updateDynamicInverterButtons();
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

function onLiveChartTypeChange(val) {
  currentLiveChartType = val || 'line';
  localStorage.setItem('openicm_live_chart', currentLiveChartType);
  if (liveChart) {
    try { liveChart.destroy(); } catch (_) {}
    liveChart = null;
  }
  renderLiveTrendChart();
}

const GLOBAL_FALLBACK_TIMEZONES = [
  'Africa/Accra', 'Africa/Cairo', 'Africa/Johannesburg', 'Africa/Lagos', 'Africa/Nairobi',
  'America/Anchorage', 'America/Bogota', 'America/Buenos_Aires', 'America/Chicago', 'America/Denver',
  'America/Halifax', 'America/Los_Angeles', 'America/Mexico_City', 'America/New_York', 'America/Phoenix',
  'America/Sao_Paulo', 'America/Toronto', 'America/Vancouver',
  'Asia/Bangkok', 'Asia/Colombo', 'Asia/Dhaka', 'Asia/Dubai', 'Asia/Hong_Kong', 'Asia/Jakarta',
  'Asia/Karachi', 'Asia/Kathmandu', 'Asia/Kolkata', 'Asia/Kuala_Lumpur', 'Asia/Manila', 'Asia/Riyadh',
  'Asia/Seoul', 'Asia/Shanghai', 'Asia/Singapore', 'Asia/Taipei', 'Asia/Tehran', 'Asia/Tokyo',
  'Australia/Adelaide', 'Australia/Brisbane', 'Australia/Darwin', 'Australia/Melbourne', 'Australia/Perth', 'Australia/Sydney',
  'Europe/Amsterdam', 'Europe/Athens', 'Europe/Berlin', 'Europe/Brussels', 'Europe/Dublin', 'Europe/Helsinki',
  'Europe/Istanbul', 'Europe/Lisbon', 'Europe/London', 'Europe/Madrid', 'Europe/Paris', 'Europe/Rome',
  'Europe/Stockholm', 'Europe/Vienna', 'Europe/Warsaw', 'Europe/Zurich',
  'Pacific/Auckland', 'Pacific/Fiji', 'Pacific/Honolulu', 'UTC',
];

let _tzPopulated = false;
function populateGlobalTimezones() {
  const sel = $('setTimezone');
  if (!sel || _tzPopulated) return;
  _tzPopulated = true;
  let zones = GLOBAL_FALLBACK_TIMEZONES;
  try {
    if (typeof Intl !== 'undefined' && typeof Intl.supportedValuesOf === 'function') {
      const all = Intl.supportedValuesOf('timeZone');
      if (Array.isArray(all) && all.length > 50) {
        zones = [...all, 'UTC'].filter((v, i, a) => a.indexOf(v) === i).sort();
      }
    }
  } catch (_) {}
  const groups = {};
  zones.forEach(z => {
    const region = z.includes('/') ? z.split('/')[0] : 'Other';
    if (!groups[region]) groups[region] = [];
    groups[region].push(z);
  });
  Object.keys(groups).sort().forEach(region => {
    const og = document.createElement('optgroup');
    og.label = region;
    groups[region].forEach(z => {
      const opt = document.createElement('option');
      opt.value = z;
      opt.textContent = z === 'Europe/London' ? 'Europe/London (UK — GMT/BST)'
        : (z === 'Asia/Kolkata' ? 'Asia/Kolkata (India — IST)'
          : (z === 'Africa/Accra' ? 'Africa/Accra (Ghana — GMT)' : z));
      og.appendChild(opt);
    });
    sel.appendChild(og);
  });
}

function onTimezoneSelectChange(val) {
  if (val === '__browser__') {
    matchBrowserTimezone();
  }
}

function renderLiveTrendChart() {
  if ($('liveChartType')) $('liveChartType').value = currentLiveChartType;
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

  const isBar = currentLiveChartType === 'bar' || currentLiveChartType === 'stacked';
  const isStacked = currentLiveChartType === 'stacked';
  const isArea = currentLiveChartType === 'area';
  const chartJsType = isBar ? 'bar' : 'line';

  if (liveChart && liveChart.canvas && liveChart.canvas.isConnected && liveChart.config.type === chartJsType) {
    try {
      liveChart.data.labels = labels;
      seriesData.forEach((arr, idx) => {
        if (liveChart.data.datasets[idx]) {
          liveChart.data.datasets[idx].data = arr;
          liveChart.data.datasets[idx].fill = isArea;
        }
      });
      if (liveChart.data.datasets[3]) liveChart.data.datasets[3].borderColor = th.loadColor;
      liveChart.options.plugins.legend.labels.color = th.text;
      liveChart.options.scales.x.stacked = isStacked;
      liveChart.options.scales.y.stacked = isStacked;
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
  const mkDs = (label, data, color, areaFill) => ({
    label,
    data,
    borderColor: color,
    backgroundColor: !isBar ? areaFill : color,
    fill: isArea,
    tension: 0.25,
    pointRadius: 0,
    hidden: !!hiddenTrendSeries[label],
  });
  liveChart = createChartSafe('liveTrendChart', {
    type: chartJsType,
    data: {
      labels,
      datasets: [
        mkDs('Solar PV (W)', seriesData[0], '#f59e0b', 'rgba(245, 158, 11, 0.20)'),
        mkDs('Battery (W)', seriesData[1], '#10b981', 'rgba(16, 185, 129, 0.20)'),
        mkDs('Grid (W)', seriesData[2], '#ef4444', 'rgba(239, 68, 68, 0.20)'),
        mkDs('Home Load (W)', seriesData[3], th.loadColor, 'rgba(124, 58, 237, 0.18)'),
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
        x: { stacked: isStacked, ticks: { color: th.tick, maxTicksLimit: 12 }, grid: { color: th.grid } },
        y: { stacked: isStacked, ticks: { color: th.tick }, grid: { color: th.grid } },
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
    const firstChg = scheduleSlots.find(s => s.output_mode === 'GRID' && s.charger_mode !== 'SOLAR_ONLY');
    if ($('schedGridAmps')) {
      const a = firstChg && firstChg.ac_charge_amps ? Number(firstChg.ac_charge_amps) : 0;
      $('schedGridAmps').value = String([0, 10, 20, 30, 40, 50, 60, 80, 100].includes(a) ? a : 0);
    }
    renderSlotGrid();
  } catch (e) { showToast(e.message, true); }
}

function getSelectedScheduleAmps() {
  const v = $('schedGridAmps') ? parseInt($('schedGridAmps').value, 10) : 0;
  return v > 0 ? v : null;
}

function applyScheduleGridAmps(val) {
  const amps = parseInt(val, 10) > 0 ? parseInt(val, 10) : null;
  scheduleSlots.forEach(s => {
    if (s.output_mode === 'GRID' && s.charger_mode !== 'SOLAR_ONLY') {
      s.ac_charge_amps = amps;
    }
  });
  renderSlotGrid();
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
    s.output_mode = 'GRID'; s.charger_mode = 'UTILITY_AND_SOLAR'; s.ac_charge_amps = getSelectedScheduleAmps();
  } else if (s.output_mode === 'GRID' && s.charger_mode !== 'SOLAR_ONLY') {
    s.output_mode = 'GRID'; s.charger_mode = 'SOLAR_ONLY'; s.ac_charge_amps = null;
  } else {
    s.output_mode = 'SBU'; s.charger_mode = 'SOLAR_ONLY'; s.ac_charge_amps = null;
  }
  renderSlotGrid();
}

function presetSchedule(kind) {
  const amps = getSelectedScheduleAmps();
  scheduleSlots.forEach((s, idx) => {
    if (kind === 'offpeak' && idx < 12) {
      s.output_mode = 'GRID'; s.charger_mode = 'UTILITY_AND_SOLAR'; s.ac_charge_amps = amps;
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
    histBtnWeek: period === 'daily' && days <= 7,
    histBtnMonth: period === 'daily' && days > 7 && days <= 31,
    histBtnQuarter: period === 'daily' && days > 31,
    histBtnYear: period === 'monthly',
    histBtnAllTime: period === 'yearly',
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
  if ($('historyMetricSelect')) $('historyMetricSelect').value = currentHistoryMetric;
  renderHistoryChart();
}

function selectDayMetric(metric) {
  if (metric === 'power') currentDayMetrics = ['pv', 'batt_w', 'grid_w', 'load_w'];
  else if (metric) currentDayMetrics = [metric];
  syncDayMetricsUi();
  renderDayDetailChart();
}

function toggleDayMetricsMenu(evt) {
  if (evt) evt.stopPropagation();
  closePrettyCalendar();
  const menu = $('dayMetricsMenu');
  if (!menu) return;
  syncDayMetricsUi();
  menu.classList.toggle('hidden');
}

function closeDayMetricsMenu() {
  const menu = $('dayMetricsMenu');
  if (menu) menu.classList.add('hidden');
}

function syncDayMetricsUi() {
  document.querySelectorAll('#dayMetricsMenu input[data-dchk]').forEach(chk => {
    chk.checked = currentDayMetrics.includes(chk.dataset.dchk);
  });
  if ($('dayMetricsBtn')) {
    $('dayMetricsBtn').textContent = `📊 Metrics (${currentDayMetrics.length}) ▾`;
  }
}

function onDayMetricToggle() {
  const sel = [];
  document.querySelectorAll('#dayMetricsMenu input[data-dchk]').forEach(chk => {
    if (chk.checked) sel.push(chk.dataset.dchk);
  });
  currentDayMetrics = sel;
  localStorage.setItem('openicm_day_metrics', JSON.stringify(currentDayMetrics));
  syncDayMetricsUi();
  renderDayDetailChart();
}

function setDayMetricsPreset(preset) {
  if (preset === 'power') currentDayMetrics = ['pv', 'batt_w', 'grid_w', 'load_w'];
  else if (preset === 'all') currentDayMetrics = ['pv', 'batt_w', 'grid_w', 'load_w', 'batt_soc', 'batt_v', 'batt_a', 'grid_v', 'grid_a', 'pv_v', 'pv_a', 'inv_temp'];
  else currentDayMetrics = [];
  localStorage.setItem('openicm_day_metrics', JSON.stringify(currentDayMetrics));
  syncDayMetricsUi();
  renderDayDetailChart();
}

// ---------- Pretty Custom Calendar Popover (No Future Years, Centered Year Selector) ----------
function setDayPickerValue(dateStr) {
  if ($('dayPicker')) $('dayPicker').value = dateStr || '';
  if ($('dayPickerBtn')) $('dayPickerBtn').textContent = dateStr ? `📅 ${dateStr}` : '📅 Select Date';
}

function togglePrettyCalendar(evt) {
  if (evt) evt.stopPropagation();
  closeDayMetricsMenu();
  const pop = $('prettyCalPopover');
  if (!pop) return;
  const opening = pop.classList.contains('hidden');
  if (opening) {
    const cur = ($('dayPicker') && $('dayPicker').value) || new Date().toISOString().slice(0, 10);
    const parts = cur.split('-').map(Number);
    if (parts.length === 3 && parts[0] >= 2000) {
      calViewYear = Math.min(new Date().getFullYear(), parts[0]);
      calViewMonth = Math.max(0, Math.min(11, parts[1] - 1));
    }
    renderPrettyCalendar();
    pop.classList.remove('hidden');
  } else {
    pop.classList.add('hidden');
  }
}

function closePrettyCalendar() {
  const pop = $('prettyCalPopover');
  if (pop) pop.classList.add('hidden');
}

function renderPrettyCalendar() {
  const now = new Date();
  const maxYear = now.getFullYear();
  const maxMonth = now.getMonth();
  const todayStr = now.toISOString().slice(0, 10);
  const selectedStr = ($('dayPicker') && $('dayPicker').value) || '';

  if (calViewYear > maxYear) calViewYear = maxYear;
  if (calViewYear === maxYear && calViewMonth > maxMonth) calViewMonth = maxMonth;

  // Quick year pills: 4 previous years + current year (no future years!)
  const pillStart = Math.max(2018, maxYear - 4);
  const pillsEl = $('calYearPills');
  if (pillsEl) {
    const yrs = [];
    for (let y = pillStart; y <= maxYear; y++) yrs.push(y);
    pillsEl.innerHTML = yrs.map(y =>
      `<button type="button" class="cal-year-pill ${y === calViewYear ? 'active' : ''}" onclick="onCalYearChange(${y})">${y}</button>`
    ).join('');
  }
  const selEl = $('calYearSelect');
  if (selEl) {
    const minY = Math.min(historyMinYear, maxYear - 4);
    const opts = [];
    for (let y = maxYear; y >= minY; y--) {
      opts.push(`<option value="${y}" ${y === calViewYear ? 'selected' : ''}>${y}</option>`);
    }
    selEl.innerHTML = opts.join('');
  }

  const monthNames = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  if ($('calMonthLabel')) $('calMonthLabel').textContent = `${monthNames[calViewMonth]} ${calViewYear}`;
  if ($('calNextMonthBtn')) {
    $('calNextMonthBtn').disabled = (calViewYear > maxYear) || (calViewYear === maxYear && calViewMonth >= maxMonth);
  }

  const grid = $('calDaysGrid');
  if (!grid) return;
  const firstDay = new Date(Date.UTC(calViewYear, calViewMonth, 1));
  const startOffset = (firstDay.getUTCDay() + 6) % 7; // Monday = 0
  const daysInMonth = new Date(Date.UTC(calViewYear, calViewMonth + 1, 0)).getUTCDate();
  let html = '';
  for (let i = 0; i < startOffset; i++) html += '<span></span>';
  for (let d = 1; d <= daysInMonth; d++) {
    const ds = `${calViewYear}-${String(calViewMonth + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
    const isFuture = ds > todayStr;
    const cls = ['cal-day', ds === todayStr ? 'today' : '', ds === selectedStr ? 'selected' : ''].filter(Boolean).join(' ');
    html += `<button type="button" class="${cls}" ${isFuture ? 'disabled' : `onclick="selectCalDate('${ds}')"`}>${d}</button>`;
  }
  grid.innerHTML = html;
}

function onCalYearChange(y) {
  const maxY = new Date().getFullYear();
  calViewYear = Math.min(maxY, parseInt(y, 10) || maxY);
  renderPrettyCalendar();
}

function nudgeCalMonth(delta) {
  calViewMonth += delta;
  if (calViewMonth < 0) { calViewMonth = 11; calViewYear -= 1; }
  if (calViewMonth > 11) { calViewMonth = 0; calViewYear += 1; }
  renderPrettyCalendar();
}

function selectCalDate(dateStr) {
  setDayPickerValue(dateStr);
  closePrettyCalendar();
  onDayPickerChange(dateStr);
}

function selectCalToday() {
  selectCalDate(new Date().toISOString().slice(0, 10));
}

document.addEventListener('click', () => {
  closePrettyCalendar();
  closeDayMetricsMenu();
});

function nudgeDayPicker(deltaDays) {
  const todayStr = new Date().toISOString().slice(0, 10);
  const cur = ($('dayPicker') && $('dayPicker').value) || todayStr;
  const base = new Date(`${cur}T12:00:00Z`);
  base.setUTCDate(base.getUTCDate() + deltaDays);
  const nextStr = base.toISOString().slice(0, 10);
  if (nextStr > todayStr) return;
  setDayPickerValue(nextStr);
  onDayPickerChange(nextStr);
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

function updateTempSliderUi(totalItems) {
  const n = Math.max(0, totalItems || 0);
  const win = Math.max(1, Math.min(30, tempWindowDays));
  if ($('tempScaleSlider')) $('tempScaleSlider').value = String(win);
  if ($('tempScaleLabel')) $('tempScaleLabel').textContent = `${win}d`;
  const isFull = n <= win;
  const maxEnd = Math.max(0, n - 1);
  const minEnd = Math.min(maxEnd, Math.max(0, win - 1));
  if (tempPanEndIdx === null || tempPanEndIdx > maxEnd) tempPanEndIdx = maxEnd;
  if (tempPanEndIdx < minEnd) tempPanEndIdx = minEnd;
  const panWrap = $('tempPanWrap');
  if (panWrap) panWrap.classList.toggle('pan-inactive', isFull);
  if ($('tempPanSlider')) {
    $('tempPanSlider').disabled = isFull;
    $('tempPanSlider').min = String(minEnd);
    $('tempPanSlider').max = String(Math.max(minEnd, maxEnd));
    $('tempPanSlider').value = String(tempPanEndIdx);
  }
  const startIdx = Math.max(0, tempPanEndIdx - win + 1);
  const all = currentHistoryItems || [];
  if ($('tempPanLabel')) {
    if (isFull || !all.length) {
      $('tempPanLabel').textContent = `Full ${n || win}d`;
    } else {
      const sLbl = (all[startIdx] && all[startIdx].label) ? String(all[startIdx].label).slice(5) : '';
      const eLbl = (all[tempPanEndIdx] && all[tempPanEndIdx].label) ? String(all[tempPanEndIdx].label).slice(5) : '';
      $('tempPanLabel').textContent = `${sLbl} → ${eLbl}`;
    }
  }
}

function onTempScaleSlide(val) {
  tempWindowDays = Math.max(1, Math.min(30, parseInt(val, 10) || 30));
  localStorage.setItem('openicm_temp_window_days', String(tempWindowDays));
  renderTempHistoryChart();
}

function onTempPanSlide(val) {
  tempPanEndIdx = parseInt(val, 10);
  renderTempHistoryChart();
}

function nudgeTempPan(delta) {
  const n = (currentHistoryItems || []).length;
  const cur = tempPanEndIdx === null ? Math.max(0, n - 1) : tempPanEndIdx;
  tempPanEndIdx = cur + delta;
  renderTempHistoryChart();
}

function renderTempHistoryChart() {
  const canvas = $('tempHistoryChart');
  if (!canvas) return;
  const th = getChartTheme();
  const isLine = currentHistoryChartType === 'line' || currentHistoryChartType === 'area' || true;
  const fill = currentHistoryChartType === 'area';
  const allItems = currentHistoryItems || [];
  updateTempSliderUi(allItems.length);
  const win = Math.max(1, Math.min(30, tempWindowDays));
  const endIdx = tempPanEndIdx === null ? Math.max(0, allItems.length - 1) : Math.min(allItems.length - 1, tempPanEndIdx);
  const startIdx = Math.max(0, endIdx - win + 1);
  const items = allItems.length ? allItems.slice(startIdx, endIdx + 1) : [];
  const ptRad = (arr) => arr.filter(v => v != null).length <= 2 ? 5 : 2;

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
    const battArr = items.map(it => it.max_batt_temp != null ? Number(toDisplayTemp(it.max_batt_temp).toFixed(1)) : null);
    datasets.push({
      label: `Battery Temp (${tempUnitLabel()})`,
      data: battArr,
      borderColor: '#10b981',
      backgroundColor: fill ? 'rgba(16,185,129,0.16)' : '#10b981',
      fill,
      tension: 0.25,
      spanGaps: true,
      pointRadius: ptRad(battArr),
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
  const u = isAhMode() ? 'Ah' : 'kWh';
  const conv = (arr) => isAhMode() ? arr.map(v => Math.round(kwhToAh(v))) : arr;
  const mk = (label, data, color, fillColor) => ({
    label,
    data: conv(data),
    borderColor: color,
    backgroundColor: isLine ? fillColor : color,
    fill,
    tension: 0.25,
    pointRadius: isLine ? 2 : 0,
  });
  return [
    mk(`Solar PV (${u})`, pvArr, '#f59e0b', 'rgba(245, 158, 11, 0.18)'),
    mk(`Batt Chg (${u})`, battArr, '#10b981', 'rgba(16, 185, 129, 0.18)'),
    mk(`Grid (${u})`, gridArr, '#ef4444', 'rgba(239, 68, 68, 0.18)'),
    mk(`Home Load (${u})`, loadArr, th.loadColor, 'rgba(124, 58, 237, 0.16)'),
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
          setDayPickerValue(label);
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
    const setHistTile = (id, val) => {
      const k = Number(val || 0);
      if ($(id)) $(id).textContent = fmtEnergyPrimary(k, 1);
      if ($(`${id}Ah`)) $(`${id}Ah`).textContent = fmtEnergySecondary(k, 1);
    };
    setHistTile('histTotGrid', t.grid_kwh);
    setHistTile('histTotLoad', t.load_kwh);
    setHistTile('histTotPv', t.pv_kwh);
    setHistTile('histTotChg', t.battery_charge_kwh);
    setHistTile('histTotDis', t.battery_discharge_kwh);
    if ($('histSelfSuffPill')) {
      const totLoad = Number(t.load_kwh || 0);
      const totGrid = Number(t.grid_kwh || 0);
      const totPv = Number(t.pv_kwh || 0);
      const offGridPct = totLoad > 0.1 ? Math.max(0, Math.min(100, Math.round((1 - (totGrid / totLoad)) * 100))) : 0;
      const numDays = Math.max(1, currentHistoryItems.length);
      const avgPvVal = isAhMode()
        ? `${Math.round(kwhToAh(totPv / numDays))} Ah/d`
        : `${(totPv / numDays).toFixed(1)} kWh/d`;
      const avgPv = (period === 'daily') ? ` · Avg ${avgPvVal} Solar` : '';
      $('histSelfSuffPill').textContent = `${offGridPct}% Off-Grid${avgPv}`;
    }
    tempPanEndIdx = null;

    const b = res.bounds || {};
    if (b.min_date && b.min_date.length >= 4) {
      const y = parseInt(b.min_date.slice(0, 4), 10);
      if (y >= 2015) historyMinYear = y;
    }
    $('histRangeNote').textContent = b.count
      ? `Showing ${res.start_date} to ${res.end_date} (${b.count} total days in database: ${b.min_date} → ${b.max_date}). Tap any daily bar for 24h breakdown.`
      : 'No historical data yet. Import ICMSolar.db in Settings or let OpenICM record live data.';

    renderHistoryChart();
    renderTempHistoryChart();

    if (!skipAutoDay && period === 'daily' && currentHistoryItems.length > 0) {
      const latestDay = currentHistoryItems[currentHistoryItems.length - 1].label;
      setDayPickerValue(latestDay);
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
  syncDayMetricsUi();
  const hrs = cachedDayDetail.hourly || [];
  const startH = dayStartHour;
  const endH = Math.min(24, dayStartHour + dayWindowHours);

  const th = getChartTheme();
  const isLine = currentHistoryChartType === 'line' || currentHistoryChartType === 'area';
  const isStacked = currentHistoryChartType === 'stacked';
  const fill = currentHistoryChartType === 'area';
  const canvas = $('dayHourlyChart');
  if (!canvas) return;

  const sel = currentDayMetrics || [];
  const powerKeys = ['pv', 'batt_w', 'grid_w', 'load_w'];
  const auxKeys = ['batt_soc', 'batt_v', 'batt_a', 'grid_v', 'grid_a', 'pv_v', 'pv_a', 'inv_temp'];
  const hasPower = sel.some(k => powerKeys.includes(k));
  const hasAux = sel.some(k => auxKeys.includes(k));

  // Filter minute-level trend_samples in the active scan window
  const tList = (cachedDayTrends || []).filter(t => {
    const hh = parseInt(String(t.ts || '').slice(11, 13), 10);
    return !Number.isNaN(hh) && hh >= startH && hh < endH;
  });

  // Use minute-level trends whenever electrical/temp metrics are ticked OR user zoomed < 24h
  if ((hasAux || dayWindowHours < 24) && tList.length >= 2) {
    const datasets = [];
    const mkLine = (label, data, color, yAxisID = 'y', dashed = false) => ({
      label,
      data,
      borderColor: color,
      backgroundColor: `${color}24`,
      fill: yAxisID === 'y' ? fill : false,
      tension: 0.25,
      pointRadius: 0,
      yAxisID,
      borderDash: dashed ? [5, 4] : [],
    });
    if (sel.includes('pv')) datasets.push(mkLine('Solar PV (W)', tList.map(t => Math.round(t.pv_w || 0)), '#f59e0b', 'y'));
    if (sel.includes('batt_w')) datasets.push(mkLine('Battery (W)', tList.map(t => Math.round(t.battery_w || 0)), '#10b981', 'y'));
    if (sel.includes('grid_w')) datasets.push(mkLine('Grid (W)', tList.map(t => Math.round(t.grid_w || 0)), '#ef4444', 'y'));
    if (sel.includes('load_w')) datasets.push(mkLine('Home Load (W)', tList.map(t => Math.round(t.load_w || 0)), th.loadColor, 'y'));

    const auxAxis = hasPower ? 'y1' : 'y';
    if (sel.includes('batt_soc')) datasets.push(mkLine('Battery SOC (%)', tList.map(t => Number(t.battery_soc || 0)), '#eab308', auxAxis, hasPower));
    if (sel.includes('batt_v')) datasets.push(mkLine('Battery Volts (V)', tList.map(t => Number(t.battery_v || 0)), '#059669', auxAxis, hasPower));
    if (sel.includes('batt_a')) datasets.push(mkLine('Battery Amps (A)', tList.map(t => Number(t.battery_a || 0)), '#0284c7', auxAxis, hasPower));
    if (sel.includes('grid_v')) datasets.push(mkLine('Grid Volts (V)', tList.map(t => t.grid_v != null ? Number(t.grid_v) : null), '#e11d48', auxAxis, hasPower));
    if (sel.includes('grid_a')) datasets.push(mkLine('Grid Amps (A)', tList.map(t => {
      const gv = Number(t.grid_v || 0);
      const gw = Number(t.grid_w || 0);
      return gv > 10 ? +(gw / gv).toFixed(1) : +(gw / 230).toFixed(1);
    }), '#dc2626', auxAxis, hasPower));
    if (sel.includes('pv_v')) datasets.push(mkLine('Solar Volts (V)', tList.map(t => t.pv_v != null ? Number(t.pv_v) : null), '#d97706', auxAxis, hasPower));
    if (sel.includes('pv_a')) datasets.push(mkLine('Solar Amps (A)', tList.map(t => t.pv_a != null ? Number(t.pv_a) : null), '#fb923c', auxAxis, hasPower));
    if (sel.includes('inv_temp')) datasets.push(mkLine(`Inverter Temp (${tempUnitLabel()})`, tList.map(t => t.inv_temp != null ? Number(toDisplayTemp(t.inv_temp).toFixed(1)) : null), '#ea580c', auxAxis, hasPower));

    const scales = {
      x: { ticks: { color: th.tick, maxTicksLimit: 12 }, grid: { display: false } },
      y: { type: 'linear', position: 'left', ticks: { color: th.tick }, grid: { color: th.grid } },
    };
    if (hasPower && hasAux) {
      scales.y1 = { type: 'linear', position: 'right', ticks: { color: th.tick }, grid: { drawOnChartArea: false } };
    }
    dayHourlyChart = createChartSafe('dayHourlyChart', {
      type: 'line',
      data: {
        labels: tList.map(t => String(t.ts || '').slice(11, 16)),
        datasets,
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        plugins: { legend: { labels: { color: th.text } } },
        scales,
      },
    });
    return;
  }

  // Full 24h Power/Energy view from hourly_totals (filtered to ticked power metrics!)
  const slicedHrs = hrs.filter(h => h.hour >= startH && h.hour < endH);
  const mkE = (label, data, color, fillColor) => ({
    label,
    data,
    borderColor: color,
    backgroundColor: isLine ? fillColor : color,
    fill,
    tension: 0.25,
    pointRadius: isLine ? 2 : 0,
  });
  const hourlyDatasets = [];
  if (sel.includes('pv')) hourlyDatasets.push(mkE('Solar PV (kWh)', slicedHrs.map(h => +(h.pv_kwh || 0).toFixed(2)), '#f59e0b', 'rgba(245, 158, 11, 0.18)'));
  if (sel.includes('batt_w')) hourlyDatasets.push(mkE('Batt Chg (kWh)', slicedHrs.map(h => +(h.charge_kwh || 0).toFixed(2)), '#10b981', 'rgba(16, 185, 129, 0.18)'));
  if (sel.includes('grid_w')) hourlyDatasets.push(mkE('Grid (kWh)', slicedHrs.map(h => +(h.grid_kwh || 0).toFixed(2)), '#ef4444', 'rgba(239, 68, 68, 0.18)'));
  if (sel.includes('load_w')) hourlyDatasets.push(mkE('Home Load (kWh)', slicedHrs.map(h => +(h.load_kwh || 0).toFixed(2)), th.loadColor, 'rgba(124, 58, 237, 0.16)'));

  dayHourlyChart = createChartSafe('dayHourlyChart', {
    type: isLine ? 'line' : 'bar',
    data: {
      labels: slicedHrs.map(h => `${String(h.hour).padStart(2, '0')}:00`),
      datasets: hourlyDatasets,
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
    const setDayTile = (id, val) => {
      const k = Number(val || 0);
      if ($(id)) $(id).textContent = fmtEnergyPrimary(k, 2);
      if ($(`${id}Ah`)) $(`${id}Ah`).textContent = fmtEnergySecondary(k, 2);
    };
    setDayTile('dayTotGrid', dayGrid);
    setDayTile('dayTotLoad', dayLoad);
    setDayTile('dayTotPv', dayPv);
    setDayTile('dayTotChg', dayChg);
    setDayTile('dayTotDis', dayDis);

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
        <td>${formatAlarmSource(a.inverter_id, true)}</td>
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
    selected: getSelectedInverterName(),
    main: 'Main / Parallel Bank',
    charger_only: 'Charger-Only Units',
    all: 'All Inverters',
  };
  const targetLabel = labels[scope] || 'Inverters';

  // Compute diff-only payload so unchanged settings are NEVER needlessly rewritten
  const nextVals = {
    output_priority: $('ctrlOutputPrio') ? $('ctrlOutputPrio').value : undefined,
    charger_priority: $('ctrlChargerPrio') ? $('ctrlChargerPrio').value : undefined,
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
  ['ATE1', 'CAUTION: Enables removable-display passthrough / factory test mode — can disrupt normal control & parallel sync, and ATE0 often returns NAK, leaving a full dead power-down & reboot as the only exit!'],
  ['ATE0', 'Attempts to exit ATE1 display passthrough mode — on many newer removable-display firmwares this returns NAK (Not Acknowledged); the only way to clear ATE1 is to power the inverter completely off (dead) and reboot it.'],
];

const MODBUS_DEYE_QUICK = [
  ['READ 3 5', 'Serial (READ 3 5)'],
  ['READ 182 10', 'Batt & PV (READ 182 10)'],
  ['READ 166 14', 'Grid & Load (READ 166 14)'],
  ['READ 142 3', 'Work Mode (READ 142 3)'],
  ['READ 133 1', 'GEN / Smart (READ 133 1)'],
  ['READ 59 1', 'Run State (READ 59 1)'],
  ['READ 90 2', 'Temps (READ 90 2)'],
];
const MODBUS_DEYE_ADV_READ = [
  ['READ 3 5', 'Inverter Serial Number (5 ASCII regs)'],
  ['READ 59 1', 'Run State (0=Standby, 2=Normal, 4=Fault)'],
  ['READ 90 2', 'DC-DC & IGBT Heatsink Temperatures (0.1°C - 100)'],
  ['READ 133 1', 'GEN / Smart Load Port Mode'],
  ['READ 142 3', 'Work Mode, Solar Export & Zero-Export Limit'],
  ['READ 157 1', 'AC Output Voltage (0.1 V)'],
  ['READ 166 14', 'Grid Voltage, Grid W, Inverter W, Load W, Grid Hz'],
  ['READ 182 10', 'Battery Temp, Voltage, SOC, PV1/PV2 W, Batt W & A'],
  ['READ 200 20', 'Battery Charge Voltages, Currents & Shutdown Thresholds'],
  ['READ 230 15', 'Grid Charge Current, Enable & Energy Pattern'],
];
const MODBUS_DEYE_ADV_WRITE = [
  ['READ 243 1', 'Read Energy Pattern (0=Batt First, 1=Load First)'],
  ['READ 232 1', 'Read Grid Charge Enable (0=Off, 1=On)'],
  ['READ 230 1', 'Read Max AC Grid Charge Current (A)'],
  ['READ 210 1', 'Read Max Total Battery Charge Current (A)'],
];
const MODBUS_DEYE_ADV_CAUTION = [
  ['READ 201 3', 'Verify Float (201) & Absorption (202) Voltage Regs (0.01 V)'],
  ['READ 218 2', 'Verify Low Battery / Back-to-Grid Voltage Regs'],
];

const MODBUS_GROWATT_QUICK = [
  ['READ 23 5', 'Serial (READ 23 5)'],
  ['READ_IN 0 37', 'SPF Live Block (READ_IN 0 37)'],
  ['READ 0 10', 'Priorities & Limits (READ 0 10)'],
  ['READ 34 6', 'Charge Amps & Volts (READ 34 6)'],
];
const MODBUS_GROWATT_ADV_READ = [
  ['READ 23 5', 'Inverter Serial Number (Holding Regs 23..27)'],
  ['READ_IN 0 16', 'Status, PV1/PV2 V & W, Load W & VA (Input Regs 0..15)'],
  ['READ_IN 17 20', 'Battery V/SOC, Grid V/Hz, Out V/Hz, Temp, Load %, Grid W'],
  ['READ_IN 0 37', 'Full SPF Live Telemetry Block (Input Regs 0..36)'],
  ['READ 0 10', 'Output Priority (1), Charge Priority (2), Back-to-Grid/Batt (4..5)'],
  ['READ 34 6', 'Max Total Amps (34), Bulk V (35), Float V (36), Max AC Amps (38)'],
];
const MODBUS_GROWATT_ADV_WRITE = [
  ['READ 1 1', 'Read Output Priority (0=SBU, 1=SOL, 2=UTI, 3=SUB)'],
  ['READ 2 1', 'Read Charger Priority (0=CSO, 1=SNU, 2=OSO)'],
  ['READ 38 1', 'Read Max AC Charge Current (A)'],
];
const MODBUS_GROWATT_ADV_CAUTION = [
  ['READ 35 2', 'Verify Bulk (35) & Float (36) Voltages (0.1 V)'],
  ['READ 4 2', 'Verify Back-to-Grid (4) & Back-to-Batt (5) Voltages (0.1 V)'],
];

const VOLTRONIC_QUICK = [
  ['QID', 'QID'], ['QVFW', 'QVFW'], ['QVFW3', 'QVFW3'], ['QMOD', 'QMOD'],
  ['QPIGS', 'QPIGS'], ['QPIGS2', 'QPIGS2'], ['QPIWS', 'QPIWS'], ['QPIRI', 'QPIRI'], ['QPGS0', 'QPGS0'],
];

const DEYE_REG_MAP = {
  59: { name: 'Run State', fmt: v => ({ 0: '0 (Standby)', 1: '1 (Self-Check)', 2: '2 (Normal)', 3: '3 (Alarm)', 4: '4 (Fault)' }[v] || String(v)) },
  90: { name: 'DC-DC Temp', fmt: v => `${((v - 1000) / 10).toFixed(1)} °C` },
  91: { name: 'IGBT Heatsink Temp', fmt: v => `${((v - 1000) / 10).toFixed(1)} °C` },
  133: { name: 'GEN / Smart Load Mode', fmt: v => ({ 0: '0 (Generator)', 1: '1 (Smart Load)', 2: '2 (Micro-Inv)' }[v] || String(v)) },
  142: { name: 'Work Mode', fmt: v => ({ 0: '0 (Selling First)', 1: '1 (Zero Export Load)', 2: '2 (Zero Export CT)' }[v] || String(v)) },
  143: { name: 'Solar Export Enable', fmt: v => v ? '1 (Enabled)' : '0 (Disabled)' },
  144: { name: 'Max Export Power', fmt: v => `${v} W` },
  157: { name: 'AC Output Voltage', fmt: v => `${(v / 10).toFixed(1)} V` },
  166: { name: 'Grid Voltage', fmt: v => `${(v / 10).toFixed(1)} V` },
  169: { name: 'Grid Power (Signed)', fmt: v => `${v > 32767 ? v - 65536 : v} W` },
  175: { name: 'Inverter Power (Signed)', fmt: v => `${v > 32767 ? v - 65536 : v} W` },
  178: { name: 'Home Load Power', fmt: v => `${v > 32767 ? v - 65536 : v} W` },
  179: { name: 'Grid Frequency', fmt: v => `${(v / 100).toFixed(2)} Hz` },
  182: { name: 'Battery Temp', fmt: v => `${((v - 1000) / 10).toFixed(1)} °C` },
  183: { name: 'Battery Voltage', fmt: v => `${(v / 100).toFixed(2)} V` },
  184: { name: 'Battery SOC', fmt: v => `${v} %` },
  186: { name: 'PV1 Power', fmt: v => `${v} W` },
  187: { name: 'PV2 Power', fmt: v => `${v} W` },
  190: { name: 'Battery Power (Signed)', fmt: v => `${v > 32767 ? v - 65536 : v} W` },
  191: { name: 'Battery Current (Signed)', fmt: v => `${((v > 32767 ? v - 65536 : v) / 100).toFixed(2)} A` },
  201: { name: 'Float Voltage', fmt: v => `${(v / 100).toFixed(2)} V` },
  202: { name: 'Absorption / Bulk Voltage', fmt: v => `${(v / 100).toFixed(2)} V` },
  210: { name: 'Max Charge Current', fmt: v => `${v} A` },
  218: { name: 'Back-to-Grid / Low Batt V', fmt: v => `${(v / 100).toFixed(2)} V` },
  230: { name: 'Max AC Grid Charge A', fmt: v => `${v} A` },
  232: { name: 'Grid Charge Enable', fmt: v => v ? '1 (Enabled)' : '0 (Disabled)' },
  243: { name: 'Energy Pattern', fmt: v => v === 0 ? '0 (Battery First)' : '1 (Load First)' },
};

const GROWATT_IN_REG_MAP = {
  0: { name: 'Inverter Status', fmt: v => String(v) },
  1: { name: 'PV1 Voltage', fmt: v => `${(v / 10).toFixed(1)} V` },
  2: { name: 'PV2 Voltage', fmt: v => `${(v / 10).toFixed(1)} V` },
  4: { name: 'PV1 Power (Lo)', fmt: v => `${(v / 10).toFixed(1)} W` },
  6: { name: 'PV2 Power (Lo)', fmt: v => `${(v / 10).toFixed(1)} W` },
  10: { name: 'Home Load Power (Lo)', fmt: v => `${(v / 10).toFixed(1)} W` },
  12: { name: 'Apparent Load (Lo)', fmt: v => `${(v / 10).toFixed(1)} VA` },
  17: { name: 'Battery Voltage', fmt: v => `${(v / 100).toFixed(2)} V` },
  18: { name: 'Battery SOC', fmt: v => `${v} %` },
  20: { name: 'Grid Voltage', fmt: v => `${(v / 10).toFixed(1)} V` },
  21: { name: 'Grid Frequency', fmt: v => `${(v / 100).toFixed(2)} Hz` },
  22: { name: 'AC Output Voltage', fmt: v => `${(v / 10).toFixed(1)} V` },
  23: { name: 'AC Output Frequency', fmt: v => `${(v / 100).toFixed(2)} Hz` },
  25: { name: 'Inverter Temp', fmt: v => `${((v > 32767 ? v - 65536 : v) / 10).toFixed(1)} °C` },
  27: { name: 'Load Percent', fmt: v => `${(v / 10).toFixed(1)} %` },
  36: { name: 'Grid Import Power (Lo)', fmt: v => `${(v / 10).toFixed(1)} W` },
};

const GROWATT_HOLD_REG_MAP = {
  1: { name: 'Output Priority', fmt: v => ({ 0: '0 (SBU)', 1: '1 (SOL)', 2: '2 (UTI)', 3: '3 (SUB)' }[v] || String(v)) },
  2: { name: 'Charger Priority', fmt: v => ({ 0: '0 (CSO)', 1: '1 (SNU)', 2: '2 (OSO)' }[v] || String(v)) },
  4: { name: 'Back-to-Grid Voltage', fmt: v => `${(v / 10).toFixed(1)} V` },
  5: { name: 'Back-to-Batt Voltage', fmt: v => `${(v / 10).toFixed(1)} V` },
  34: { name: 'Max Total Charge Amps', fmt: v => `${v} A` },
  35: { name: 'Bulk Voltage', fmt: v => `${(v / 10).toFixed(1)} V` },
  36: { name: 'Float Voltage', fmt: v => `${(v / 10).toFixed(1)} V` },
  38: { name: 'Max AC Charge Amps', fmt: v => `${v} A` },
};

const VOLTRONIC_CMD_SCHEMAS = {
  QPIGS: [
    ['Grid Voltage', 'V'], ['Grid Frequency', 'Hz'], ['AC Output Voltage', 'V'], ['AC Output Frequency', 'Hz'],
    ['AC Apparent Power', 'VA'], ['AC Active Load', 'W'], ['Load Percent', '%'], ['DC Bus Voltage', 'V'],
    ['Battery Voltage', 'V'], ['Battery Charge Current', 'A'], ['Battery SOC', '%'], ['Heatsink Temp', '°C'],
    ['PV1 Current', 'A'], ['PV1 Voltage', 'V'], ['SCC Battery Voltage', 'V'], ['Battery Discharge Current', 'A'],
    ['Device Status Bits', ''], ['Battery Offset (10mV)', ''], ['EEPROM Version', ''], ['PV1 Power', 'W'], ['Device Status 2', ''],
  ],
  QPIGS2: [['PV2 Current', 'A'], ['PV2 Voltage', 'V'], ['PV2 Power', 'W']],
  QPIRI: [
    ['Grid Rating Voltage', 'V'], ['Grid Rating Current', 'A'], ['AC Out Rating Voltage', 'V'], ['AC Out Rating Freq', 'Hz'],
    ['AC Out Rating Current', 'A'], ['AC Out Apparent Rating', 'VA'], ['AC Out Active Rating', 'W'], ['Battery Rating Voltage', 'V'],
    ['Back-to-Grid Voltage', 'V'], ['Battery Cut-Off Voltage', 'V'], ['Bulk Voltage', 'V'], ['Float Voltage', 'V'],
    ['Battery Type', ''], ['Max AC Charge Current', 'A'], ['Max Total Charge Current', 'A'], ['Input Voltage Range', ''],
    ['Output Source Priority', ''], ['Charger Source Priority', ''], ['Parallel Max Units', ''], ['Machine Type', ''],
    ['Topology', ''], ['Output Mode', ''], ['Back-to-Discharge Voltage', 'V'], ['PV OK Condition', ''], ['PV Power Balance', ''],
  ],
  QPGS: [
    ['Parallel Exists', ''], ['Serial Number', ''], ['Work Mode', ''], ['Fault Code', ''],
    ['Grid Voltage', 'V'], ['Grid Frequency', 'Hz'], ['AC Output Voltage', 'V'], ['AC Output Frequency', 'Hz'],
    ['AC Apparent Power', 'VA'], ['AC Active Load', 'W'], ['Load Percent', '%'], ['Battery Voltage', 'V'],
    ['Battery Charge Current', 'A'], ['Battery SOC', '%'], ['PV1 Voltage', 'V'], ['Total Charge Current', 'A'],
    ['Total Apparent Power', 'VA'], ['Total Active Power', 'W'], ['Total Load Percent', '%'], ['Inverter Status Bits', ''],
    ['Output Mode', ''], ['Charger Priority', ''], ['Max Charge Current', 'A'], ['Max Range', ''], ['Max AC Charge Current', 'A'],
    ['PV1 Current', 'A'], ['Battery Discharge Current', 'A'], ['PV2 Voltage', 'V'], ['PV2 Current', 'A'],
  ],
  QMOD: [['Operating Mode', '']],
  QID: [['Serial Number', '']],
  QSID: [['Extended Serial Number', '']],
  QVFW: [['Main CPU Firmware', '']],
  QVFW2: [['Secondary / SCC Firmware', '']],
  QVFW3: [['Remote Panel Firmware', '']],
  QMN: [['Inverter Model Name', '']],
  QPI: [['Protocol ID', '']],
  QFLAG: [['Feature Flags (E=On, D=Off)', '']],
  QPIWS: [['Warning / Fault Bitfield', '']],
};

let _lastRawConsoleFamily = null;
function getActiveDriverFamily() {
  return (activeModelSpec && activeModelSpec.family)
    || ($('setDriver') && $('setDriver').value)
    || 'voltronic_pi30';
}

function updateRawConsoleForFamily() {
  const family = getActiveDriverFamily();
  if (family === _lastRawConsoleFamily) return;
  _lastRawConsoleFamily = family;
  const quickRow = $('rawQuickBtns');
  const inp = $('rawPi30Input');
  const isDeye = family === 'deye_modbus';
  const isGrowatt = family === 'growatt_modbus';
  if (quickRow) {
    const btns = isDeye ? MODBUS_DEYE_QUICK : (isGrowatt ? MODBUS_GROWATT_QUICK : VOLTRONIC_QUICK);
    quickRow.innerHTML = btns.map(([cmd, label]) =>
      `<button class="btn btn-sm btn-secondary" onclick="sendQuickRawCmd('${cmd}')">${label}</button>`
    ).join('');
  }
  if (inp) {
    inp.placeholder = (isDeye || isGrowatt)
      ? 'Select a Modbus preset above, or type a register read (e.g. READ 182 10 or READ_IN 0 37)...'
      : 'Select a quick command above, or type a raw inverter command here (e.g. QVFW3, QFLAG, QMN)...';
  }
  _advCmdRendered = false;
  if ($('advCmdRefPanel') && !$('advCmdRefPanel').classList.contains('hidden')) {
    renderAdvancedCmdRefContent();
  }
}

function renderAdvancedCmdRefContent() {
  const family = getActiveDriverFamily();
  const isDeye = family === 'deye_modbus';
  const isGrowatt = family === 'growatt_modbus';
  const readList = isDeye ? MODBUS_DEYE_ADV_READ : (isGrowatt ? MODBUS_GROWATT_ADV_READ : ADV_CMD_READ);
  const writeList = isDeye ? MODBUS_DEYE_ADV_WRITE : (isGrowatt ? MODBUS_GROWATT_ADV_WRITE : ADV_CMD_WRITE);
  const cautionList = isDeye ? MODBUS_DEYE_ADV_CAUTION : (isGrowatt ? MODBUS_GROWATT_ADV_CAUTION : ADV_CMD_CAUTION);
  const render = (elId, list, cls) => {
    const el = $(elId);
    if (!el) return;
    el.innerHTML = list.map(([c, desc]) => {
      const fillCmd = (isDeye || isGrowatt) ? c : c.split(' ')[0];
      return `<button type="button" class="cmd-ref-btn ${cls}" onclick="prefillRawCmd('${fillCmd}')"><code>${c}</code><small>${desc}</small></button>`;
    }).join('');
  };
  render('advCmdReadGrid', readList, '');
  render('advCmdWriteGrid', writeList, '');
  render('advCmdCautionGrid', cautionList, 'cmd-caution');
  _advCmdRendered = true;
}

function renderRawDecodedBoxes(cmd, response, ok) {
  const grid = $('rawDecodedGrid');
  if (!grid) return;
  if (!ok || !response || /^NAK$/i.test(String(response).trim())) {
    grid.classList.add('hidden');
    grid.innerHTML = '';
    return;
  }
  const respStr = String(response).trim();
  const cmdUp = String(cmd || '').trim().toUpperCase();
  const family = getActiveDriverFamily();
  const cards = [];

  // 1. Modbus RTU response: "Reg 182..191 (FC03): [5240, 88, ...]"
  const modMatch = respStr.match(/^Reg\s+(\d+)\.\.(\d+)\s+\(FC0([34])\):\s*\[([^\]]*)\]/i);
  if (modMatch) {
    const startAddr = parseInt(modMatch[1], 10);
    const fc = parseInt(modMatch[3], 10);
    const vals = modMatch[4].split(',').map(s => parseInt(s.trim(), 10)).filter(n => Number.isFinite(n));
    const regMap = family === 'growatt_modbus'
      ? (fc === 4 ? GROWATT_IN_REG_MAP : GROWATT_HOLD_REG_MAP)
      : DEYE_REG_MAP;

    // Decode ASCII serial blocks automatically (Deye 3..7, Growatt 23..27)
    if (vals.length === 5 && ((family === 'deye_modbus' && startAddr === 3) || (family === 'growatt_modbus' && startAddr === 23))) {
      let sn = '';
      vals.forEach(r => {
        const hi = (r >> 8) & 0xFF, lo = r & 0xFF;
        if (hi >= 32 && hi <= 126) sn += String.fromCharCode(hi);
        if (lo >= 32 && lo <= 126) sn += String.fromCharCode(lo);
      });
      cards.push({ lbl: `Regs ${startAddr}..${startAddr + 4} · Serial Number`, val: sn.trim() || '--', sub: 'ASCII decoded', known: true });
    }

    vals.forEach((v, idx) => {
      const addr = startAddr + idx;
      const meta = regMap[addr];
      const hex = `0x${(v & 0xFFFF).toString(16).toUpperCase().padStart(4, '0')}`;
      const s16 = v > 32767 ? v - 65536 : v;
      if (meta) {
        cards.push({ lbl: `Reg ${addr} · ${meta.name}`, val: meta.fmt(v), sub: `raw: ${v} (${hex})`, known: true });
      } else {
        const subStr = s16 !== v ? `signed: ${s16} · ${hex}` : hex;
        cards.push({ lbl: `Reg ${addr} (Unmapped)`, val: String(v), sub: subStr, known: false });
      }
    });
  } else {
    // 2. Voltronic / Axpert ASCII response (strip leading '(' or PI18 '^Dxxx')
    let clean = respStr.replace(/^\(/, '').replace(/^\^D\d{3}/, '').trim();
    const tokens = clean.includes(',')
      ? clean.split(',').map(t => t.trim()).filter(t => t.length > 0)
      : clean.split(/\s+/).filter(t => t.length > 0);

    const schemaKey = cmdUp.startsWith('QPGS') ? 'QPGS' : cmdUp;
    const schema = VOLTRONIC_CMD_SCHEMAS[schemaKey] || null;

    if (tokens.length > 0) {
      tokens.forEach((tok, idx) => {
        if (schema && schema[idx]) {
          const [name, unit] = schema[idx];
          const displayVal = unit ? `${tok} ${unit}` : tok;
          cards.push({ lbl: `#${idx + 1} · ${name}`, val: displayVal, sub: '', known: true });
        } else {
          cards.push({ lbl: `Field #${idx + 1}`, val: tok, sub: schema ? 'extra field' : 'unmapped', known: false });
        }
      });
    }
  }

  if (!cards.length) {
    grid.classList.add('hidden');
    grid.innerHTML = '';
    return;
  }
  grid.innerHTML = '<div class="raw-decoded-hdr">Decoded Fields</div>' + cards.map(c => `
    <div class="raw-field-box ${c.known ? '' : 'raw-field-unknown'}">
      <span class="raw-field-lbl">${c.lbl}</span>
      <span class="raw-field-val">${c.val}</span>
      ${c.sub ? `<span class="raw-field-sub">${c.sub}</span>` : ''}
    </div>
  `).join('');
  grid.classList.remove('hidden');
}

// Terminal-style command history (Up/Down arrow + Enter) for Raw Command Console
let _rawCmdHistory = (() => {
  try {
    const arr = JSON.parse(localStorage.getItem('openicm_raw_cmd_history') || '[]');
    return Array.isArray(arr) ? arr.slice(0, 30) : [];
  } catch (_) { return []; }
})();
let _rawCmdHistIdx = -1;

function recordRawCmdHistory(cmd) {
  const c = String(cmd || '').trim();
  if (!c) return;
  _rawCmdHistory = [c, ..._rawCmdHistory.filter(x => x !== c)].slice(0, 30);
  _rawCmdHistIdx = -1;
  try { localStorage.setItem('openicm_raw_cmd_history', JSON.stringify(_rawCmdHistory)); } catch (_) {}
}

function onRawCmdKeyDown(ev) {
  const inp = $('rawPi30Input');
  if (!inp) return;
  if (ev.key === 'ArrowUp') {
    if (!_rawCmdHistory.length) return;
    ev.preventDefault();
    _rawCmdHistIdx = Math.min(_rawCmdHistory.length - 1, _rawCmdHistIdx + 1);
    inp.value = _rawCmdHistory[_rawCmdHistIdx];
    setSendRawEnabled(true);
  } else if (ev.key === 'ArrowDown') {
    if (_rawCmdHistIdx <= -1) return;
    ev.preventDefault();
    _rawCmdHistIdx -= 1;
    inp.value = _rawCmdHistIdx >= 0 ? _rawCmdHistory[_rawCmdHistIdx] : '';
    setSendRawEnabled(inp.value.trim().length > 0);
  } else if (ev.key === 'Enter') {
    if (inp.value.trim().length > 0) {
      ev.preventDefault();
      sendRawPi30();
    }
  }
}

// ---------- Guided Voltronic Battery Voltage Calibration Wizard ----------
let _battCalDirty = false;
let _battCalBusy = false;

function openBattCalWizard() {
  const modal = $('battCalModal');
  if (!modal) return;
  _battCalDirty = false;
  _battCalBusy = false;
  if ($('btnCalSave')) $('btnCalSave').disabled = true;
  if ($('battCalTitle')) $('battCalTitle').textContent = `🎯 Calibrate ${getSelectedInverterName()} Voltage`;
  if ($('battCalInvLbl')) $('battCalInvLbl').textContent = getSelectedInverterName();
  if ($('battCalLog')) $('battCalLog').textContent = 'Ready. Wait until battery current is near idle (< 5 A) so cable voltage drop does not skew calibration.';
  refreshBattCalReadings();
  modal.classList.remove('hidden');
}

function closeBattCalWizard() {
  if ($('battCalModal')) $('battCalModal').classList.add('hidden');
}

function refreshBattCalReadings() {
  const invs = (latestTelemetry && latestTelemetry.inverters) || [];
  const inv = invs.find(i => i.inverter_id === selectedInverterId) || invs[0];
  const invV = inv ? Number(inv.battery_voltage || 0) : 0;
  const bmsV = latestBms && Number(latestBms.connected_count || 0) > 0 ? Number(latestBms.avg_voltage || 0) : 0;
  const bmsA = latestBms && Number(latestBms.connected_count || 0) > 0 ? Number(latestBms.total_current || 0) : Number((latestTelemetry && latestTelemetry.battery_amps) || 0);
  if ($('battCalInvV')) $('battCalInvV').textContent = invV > 0 ? `${invV.toFixed(2)} V` : '-- V';
  if ($('battCalBmsV')) $('battCalBmsV').textContent = bmsV > 0 ? `${bmsV.toFixed(2)} V` : 'Offline';
  if ($('battCalDelta')) {
    if (invV > 0 && bmsV > 0) {
      const diff = invV - bmsV;
      $('battCalDelta').textContent = `${diff >= 0 ? '+' : ''}${diff.toFixed(2)} V`;
    } else {
      $('battCalDelta').textContent = '-- V';
    }
  }
  const warn = $('battCalCurrentWarn');
  if (warn) {
    if (Math.abs(bmsA) > 5.0) {
      warn.textContent = `⚠ High battery current (${bmsA.toFixed(1)} A). Wait until battery is near idle (< 5 A) so cable voltage drop isn't baked into the inverter calibration.`;
      warn.classList.remove('hidden');
    } else {
      warn.classList.add('hidden');
    }
  }
  return { invV, bmsV, bmsA };
}

async function battCalStep(dir) {
  if (_battCalBusy) return false;
  const cmd = dir > 0 ? 'BTA+01' : 'BTA-01';
  const log = $('battCalLog');
  _battCalBusy = true;
  if (log) log.textContent = `Sending ${cmd} to ${getSelectedInverterName()}...`;
  try {
    const res = await api('/api/inverter/raw-command', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ command: cmd, inverter_id: selectedInverterId || 1 }),
    });
    const resp = String(res.response || '').trim();
    if (!res.ok || /^NAK$/i.test(resp)) {
      if (log) log.textContent = `✗ ${cmd} returned ${resp || 'ERROR'} — this inverter's firmware or removable display does not support software BTA voltage calibration over USB.`;
      return false;
    }
    _battCalDirty = true;
    if ($('btnCalSave')) $('btnCalSave').disabled = false;
    if (log) log.textContent = `✓ ${cmd} -> ${resp} (temporary RAM nudge applied; tap Save Permanently to EEPROM once matched).`;
    await new Promise(r => setTimeout(r, 1200));
    const st = await api('/api/status');
    renderStatus(st);
    refreshBattCalReadings();
    return true;
  } catch (e) {
    if (log) log.textContent = `✗ ${e.message}`;
    return false;
  } finally {
    _battCalBusy = false;
  }
}

async function battCalAutoMatch() {
  if (_battCalBusy) return;
  const log = $('battCalLog');
  const maxSteps = 25; // Hard safety cap (~1.25 V)
  for (let i = 0; i < maxSteps; i++) {
    const { invV, bmsV } = refreshBattCalReadings();
    if (invV <= 0 || bmsV <= 0) {
      if (log) log.textContent = '✗ Both inverter and live BMS voltage must be online to auto-match.';
      return;
    }
    const diff = invV - bmsV;
    if (Math.abs(diff) <= 0.05) {
      if (log) log.textContent = `✓ Matched within ±0.05 V (${invV.toFixed(2)} V vs BMS ${bmsV.toFixed(2)} V). Click Save Permanently to EEPROM (PSAVE) to keep across reboots.`;
      return;
    }
    const ok = await battCalStep(diff > 0 ? -1 : 1);
    if (!ok) return;
  }
  if (log) log.textContent = 'Stopped at ±1.25 V safety limit. Review readings before saving.';
}

async function battCalSaveEeprom() {
  if (!_battCalDirty || _battCalBusy) return;
  if (!confirm(`Save the new battery voltage calibration permanently to ${getSelectedInverterName()}'s EEPROM (PSAVE)?`)) return;
  const log = $('battCalLog');
  _battCalBusy = true;
  try {
    const res = await api('/api/inverter/raw-command', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ command: 'PSAVE', inverter_id: selectedInverterId || 1 }),
    });
    const resp = String(res.response || '').trim();
    if (res.ok && !/^NAK$/i.test(resp)) {
      _battCalDirty = false;
      if ($('btnCalSave')) $('btnCalSave').disabled = true;
      if (log) log.textContent = `✓ PSAVE -> ${resp}. Calibration saved permanently to EEPROM!`;
      showToast('Battery voltage calibration saved to inverter EEPROM');
    } else {
      if (log) log.textContent = `✗ PSAVE returned ${resp || 'ERROR'}.`;
    }
  } catch (e) {
    if (log) log.textContent = `✗ ${e.message}`;
  } finally {
    _battCalBusy = false;
  }
}

let _advCmdRendered = false;
function toggleAdvancedCmdRef() {
  const panel = $('advCmdRefPanel');
  const btn = $('advCmdToggleBtn');
  if (!panel) return;
  const willShow = panel.classList.contains('hidden');
  panel.classList.toggle('hidden', !willShow);
  if (btn) btn.textContent = willShow ? 'Advanced Command Reference ▴' : 'Advanced Command Reference ▾';
  if (willShow && !_advCmdRendered) {
    renderAdvancedCmdRefContent();
  }
}

async function sendRawPi30(explicitCmd = null) {
  const cmd = (explicitCmd != null ? explicitCmd : ($('rawPi30Input').value || '')).trim();
  if (!cmd) return showToast('Enter an inverter command first', true);
  recordRawCmdHistory(cmd);
  setSendRawEnabled(false);
  const out = $('rawPi30Output');
  out.classList.remove('hidden');
  out.textContent = `Sending '${cmd}' to Inverter ${selectedInverterId}...`;
  if ($('rawDecodedGrid')) { $('rawDecodedGrid').classList.add('hidden'); $('rawDecodedGrid').innerHTML = ''; }
  try {
    const res = await api('/api/inverter/raw-command', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ command: cmd, inverter_id: selectedInverterId || 1 }),
    });
    out.textContent = `[Inv ${res.inverter_id}] ${res.command} -> (${res.ok ? 'OK' : 'ERROR'})\n${res.response}`;
    renderRawDecodedBoxes(res.command, res.response, !!res.ok);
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
    $('socLearnedCapVal').textContent = learned >= 20 ? fmtAhKwh(learned, 1) : 'Learning...';
  }
  if ($('socStatTracked')) {
    const estTag = info.capacity_is_estimated ? ' (Auto/Est)' : '';
    const remAh = Number(info.remaining_ah || 0);
    const capAh = Number(info.effective_capacity_ah || 0);
    const trackedStr = isAhMode()
      ? `${remAh.toFixed(1)} / ${capAh.toFixed(0)} Ah (${ahToKwh(remAh).toFixed(1)} / ${ahToKwh(capAh).toFixed(1)} kWh)`
      : `${ahToKwh(remAh).toFixed(1)} / ${ahToKwh(capAh).toFixed(1)} kWh (${remAh.toFixed(0)} / ${capAh.toFixed(0)} Ah)`;
    $('socStatTracked').textContent = `${trackedStr}${estTag} (${Number(info.coulomb_soc || 0).toFixed(1)}%)`;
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
  const rawCap = (!isNaN(capVal) && capVal >= 0) ? capVal : 0;
  // Convert kWh input back to Ah for consistent backend storage
  const capAh = isAhMode() ? rawCap : Math.round(kwhToAh(rawCap));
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
      const storedAh = Number(bmsCfg.coulomb_capacity_ah || 0);
      $('socCoulombAh').value = storedAh > 0
        ? (isAhMode() ? Math.round(storedAh) : Number(ahToKwh(storedAh).toFixed(1)))
        : '';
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
      populateGlobalTimezones();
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
    energyUnit = String(sys.energy_unit || localStorage.getItem('openicm_energy_unit') || 'kwh').toLowerCase() === 'ah' ? 'ah' : 'kwh';
    localStorage.setItem('openicm_energy_unit', energyUnit);
    syncEnergyUnitLabels();
    if ($('setTrendRetention')) $('setTrendRetention').value = String(sys.trend_retention_days || 0);
    if ($('uiReducedMotion')) $('uiReducedMotion').checked = localStorage.getItem('openicm_reduced_motion') === '1';
    if ($('uiForceScrollDock')) $('uiForceScrollDock').checked = localStorage.getItem('openicm_force_scroll') === '1';
    const hw = s.hardware || {};
    const drvVal = (hw.driver === 'simulator' && !isDevMode) ? 'voltronic_pi30' : (hw.driver || 'voltronic_pi30');
    if ($('setDriver')) $('setDriver').value = drvVal;
    activeModelId = hw.model || 'mks_5k';
    if ($('setModelId')) $('setModelId').value = activeModelId;
    updateSelectedModelBanner();
    $('setUsbWatchdog').checked = hw.usb_watchdog_enabled !== false;
    if ($('setSingleUsbParallel')) $('setSingleUsbParallel').checked = !!hw.single_usb_parallel;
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
    loadTailscaleStatus();
  } catch (e) { console.error(e); }
}

let _tsPollTimer = null;
let _lastTailscaleUrl = '';

function openTailscaleCard() {
  if (currentUser && currentUser.role === 'viewer') {
    showToast('Please ask the system administrator to renew or disable Tailscale key expiry in Tailscale Admin.');
    return;
  }
  switchTab('settings');
  setTimeout(() => {
    const el = $('tailscaleCard');
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, 80);
}

async function loadTailscaleStatus() {
  const pill = $('tsStatusPill');
  const txt = $('tsStatusText');
  const expEl = $('tsExpiryText');
  const urlBox = $('tsRemoteUrlBox');
  const urlLink = $('tsRemoteUrlLink');
  const btnInst = $('btnTsInstall');
  const btnConn = $('btnTsConnect');
  const btnDisc = $('btnTsDisconnect');
  const linkBox = $('tsAuthLinkBox');
  if (!pill || !txt) return;
  try {
    const st = await api('/api/system/tailscale/status');
    const stepInstall = $('tsStepInstall');
    if (stepInstall) stepInstall.classList.toggle('hidden', !!st.installed);
    const stepConnect = $('tsStepConnect');
    if (stepConnect) stepConnect.classList.toggle('hidden', !!st.connected);
    if (st.connected && _tsPollTimer) {
      clearInterval(_tsPollTimer);
      _tsPollTimer = null;
    }
    if (!st.installed) {
      pill.textContent = 'Not Installed';
      txt.textContent = st.is_linux === false
        ? 'Tailscale management is available on Linux / Raspberry Pi installations.'
        : 'Tailscale is not installed on this machine yet. Click Install Tailscale below (takes ~30–60s).';
      if (btnInst) btnInst.classList.toggle('hidden', st.is_linux === false);
      if (btnConn) btnConn.classList.add('hidden');
      if (btnDisc) btnDisc.classList.add('hidden');
      if (urlBox) urlBox.classList.add('hidden');
      if (expEl) expEl.classList.add('hidden');
      if (linkBox) linkBox.classList.add('hidden');
    } else if (st.connected) {
      pill.textContent = 'Connected';
      const ipStr = (st.ips && st.ips.length) ? st.ips[0] : (st.ip || '');
      const hostStr = st.hostname || ipStr;
      _lastTailscaleUrl = `http://${ipStr || hostStr}:8080`;
      txt.textContent = `✓ Remote access active (${hostStr}${ipStr && hostStr !== ipStr ? ' · ' + ipStr : ''}). Open your private link from any device running the Tailscale app.`;
      if (urlBox && urlLink) {
        urlLink.href = _lastTailscaleUrl;
        urlLink.textContent = _lastTailscaleUrl;
        urlBox.classList.remove('hidden');
      }
      if (expEl) {
        if (st.key_expiry_disabled) {
          expEl.textContent = '✓ Key expiry disabled — this device will stay connected permanently.';
        } else if (st.days_until_expiry != null) {
          const d = Number(st.days_until_expiry);
          expEl.innerHTML = `⏱ Key expires in <strong>${d} day${d === 1 ? '' : 's'}</strong>${st.key_expiry_date ? ' (' + st.key_expiry_date + ')' : ''}. Tip for unattended/overseas Pis: open <a href="https://login.tailscale.com/admin/machines" target="_blank" rel="noopener noreferrer">Tailscale Admin</a> → <code>···</code> → <strong>Disable key expiry</strong>.`;
        } else {
          expEl.textContent = 'Tip: Disable key expiry in Tailscale Admin so remote access never expires after 180 days.';
        }
        expEl.classList.remove('hidden');
      }
      if (linkBox) linkBox.classList.add('hidden');
      if (btnInst) btnInst.classList.add('hidden');
      if (btnConn) btnConn.classList.add('hidden');
      if (btnDisc) btnDisc.classList.remove('hidden');
    } else {
      pill.textContent = st.backend_state || 'Not Connected';
      txt.textContent = 'Tailscale is installed and ready. Click Connect to Tailscale to sign in with your free Tailscale account.';
      if (urlBox) urlBox.classList.add('hidden');
      if (expEl) expEl.classList.add('hidden');
      if (btnInst) btnInst.classList.add('hidden');
      if (btnConn) btnConn.classList.remove('hidden');
      if (btnDisc) btnDisc.classList.add('hidden');
    }
  } catch (e) {
    pill.textContent = 'Unavailable';
    txt.textContent = `Tailscale check skipped: ${e.message}`;
  }
}

function copyTailscaleUrl() {
  if (!_lastTailscaleUrl) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(_lastTailscaleUrl).then(() => showToast('Remote URL copied to clipboard!')).catch(() => showToast(_lastTailscaleUrl));
  } else {
    showToast(_lastTailscaleUrl);
  }
}

async function installTailscale() {
  const txt = $('tsStatusText');
  if (txt) txt.textContent = 'Installing Tailscale (this takes 30–60 seconds on a Raspberry Pi)...';
  try {
    const res = await api('/api/system/tailscale/install', { method: 'POST' });
    showToast(res.message || 'Tailscale installed!');
    loadTailscaleStatus();
  } catch (e) {
    if (txt) txt.innerHTML = `✗ ${e.message}<br><span class="muted">Manual Linux fallback: <code>curl -fsSL https://tailscale.com/install.sh | sudo sh</code></span>`;
    showToast(e.message, true);
  }
}

function updateTailscaleAppStoreBtn() {
  const el = $('btnTsAppStore');
  if (!el) return;
  const ua = navigator.userAgent || '';
  const isIOS = /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const isAndroid = /Android/i.test(ua);
  if (isIOS) {
    el.href = 'https://apps.apple.com/app/tailscale/id1470499037';
    el.textContent = '📱 Get Tailscale (App Store) ↗';
  } else if (isAndroid) {
    el.href = 'https://play.google.com/store/apps/details?id=com.tailscale.ipn';
    el.textContent = '📱 Get Tailscale (Google Play) ↗';
  } else {
    el.href = 'https://tailscale.com/download';
    el.textContent = '💻 Download Tailscale App ↗';
  }
}

async function connectTailscale() {
  const txt = $('tsStatusText');
  const linkBox = $('tsAuthLinkBox');
  if (txt) txt.textContent = 'Requesting Tailscale login link...';
  try {
    const res = await api('/api/system/tailscale/up', { method: 'POST' });
    if (res.auth_url && linkBox) {
      linkBox.innerHTML = `Sign in on any phone or PC to authorise this OpenICM device:<br><a href="${res.auth_url}" target="_blank" rel="noopener noreferrer" style="color:var(--accent);font-weight:700;word-break:break-all">${res.auth_url}</a>`;
      linkBox.classList.remove('hidden');
      if (txt) txt.textContent = 'Waiting for Tailscale authorisation (auto-checking every 3 seconds)...';
      if (_tsPollTimer) clearInterval(_tsPollTimer);
      let tries = 0;
      _tsPollTimer = setInterval(() => {
        tries += 1;
        loadTailscaleStatus();
        if (tries >= 40 && _tsPollTimer) {
          clearInterval(_tsPollTimer);
          _tsPollTimer = null;
        }
      }, 3000);
    } else {
      showToast('Tailscale connected!');
      loadTailscaleStatus();
    }
  } catch (e) {
    if (txt) txt.innerHTML = `✗ ${e.message}<br><span class="muted">Manual Linux fallback: <code>curl -fsSL https://tailscale.com/install.sh | sudo sh</code></span>`;
    showToast(e.message, true);
  }
}

function updateTailscaleAppStoreBtn() {
  const el = $('btnTsAppStore');
  if (!el) return;
  const ua = navigator.userAgent || '';
  const isIOS = /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const isAndroid = /Android/i.test(ua);
  if (isIOS) {
    el.href = 'https://apps.apple.com/app/tailscale/id1470499037';
    el.textContent = '📱 Get Tailscale (App Store) ↗';
  } else if (isAndroid) {
    el.href = 'https://play.google.com/store/apps/details?id=com.tailscale.ipn';
    el.textContent = '📱 Get Tailscale (Google Play) ↗';
  } else {
    el.href = 'https://tailscale.com/download';
    el.textContent = '💻 Download Tailscale App ↗';
  }
}

async function disconnectTailscale() {
  if (!confirm('Disconnect Tailscale remote access on this device?')) return;
  try {
    await api('/api/system/tailscale/down', { method: 'POST' });
    showToast('Tailscale disconnected');
    loadTailscaleStatus();
  } catch (e) {
    showToast(e.message, true);
  }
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
          <select class="touch-input" onchange="fleetConfig[${idx}].transport = this.value; if (this.value === 'parallel_bus') fleetConfig[${idx}].port = 'parallel_bus'; renderFleetRows();">
            <option value="serial" ${inv.transport === 'serial' ? 'selected' : ''}>Serial</option>
            <option value="hidraw" ${inv.transport === 'hidraw' ? 'selected' : ''}>HID</option>
            <option value="parallel_bus" ${inv.transport === 'parallel_bus' ? 'selected' : ''}>Parallel Bus (No USB)</option>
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
          trend_retention_days: $('setTrendRetention') ? (parseInt($('setTrendRetention').value, 10) || 0) : 0,
        },
        hardware: {
          driver: $('setDriver').value,
          model: $('setModelId') ? $('setModelId').value : activeModelId,
          usb_watchdog_enabled: $('setUsbWatchdog').checked,
          single_usb_parallel: $('setSingleUsbParallel') ? $('setSingleUsbParallel').checked : false,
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
      const totStr = isAhMode()
        ? `${Math.round(totalAh)} Ah (${ahToKwh(totalAh).toFixed(1)} kWh)`
        : `${ahToKwh(totalAh).toFixed(1)} kWh (${Math.round(totalAh)} Ah)`;
      badge.textContent = `${bmsPacksConfig.length} Pack${bmsPacksConfig.length === 1 ? '' : 's'} (${totStr} Total)`;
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
      <input type="number" class="touch-input" step="${isAhMode() ? '10' : '0.1'}" value="${isAhMode() ? Math.round(p.capacity_ah || 280) : Number(ahToKwh(p.capacity_ah || 280).toFixed(1))}" onchange="const v = parseFloat(this.value) || 0; bmsPacksConfig[${idx}].capacity_ah = isAhMode() ? (v || 280) : Math.round(kwhToAh(v) || 280); renderBmsPackRows();" title="${isAhMode() ? 'Capacity (Ah)' : 'Capacity (kWh)'}" />
      <input type="number" class="touch-input" value="${isBle ? 0 : p.address}" min="0" max="15" ${isBle ? 'disabled style="opacity:0.45;"' : ''} onchange="bmsPacksConfig[${idx}].address = parseInt(this.value,10)||0" title="${isBle ? 'Not used for Bluetooth BLE' : 'RS485 Addr'}" />
      <button class="btn btn-sm btn-danger" onclick="removeBmsPackRow(${idx})">✕</button>
    </div>
  `;
  }).join('');
}

// ---------- Bluetooth BLE BMS Scanner & Pause/Resume ----------
function renderBleStatus(ble) {
  const bar = $('bleControlBar');
  const resetBadge = $('bleResetsBadge');
  if (resetBadge) {
    if (ble && ble.ble_pack_count > 0) {
      const resets = Number(ble.resets_today || 0);
      const nextSec = ble.next_reset_in_sec != null ? Number(ble.next_reset_in_sec) : null;
      resetBadge.classList.remove('hidden', 'pill-bt-warn', 'pill-bt-countdown');
      if (nextSec != null && nextSec > 0) {
        const m = Math.floor(nextSec / 60);
        const s = nextSec % 60;
        resetBadge.textContent = `BT reset in ${m}m ${String(s).padStart(2, '0')}s (${resets} today)`;
        resetBadge.classList.add(resets >= 5 ? 'pill-bt-warn' : 'pill-bt-countdown');
        resetBadge.title = 'All BLE packs offline — automatic Bluetooth recovery countdown active';
      } else if (resets >= 5) {
        resetBadge.textContent = `BT resets today: ${resets} — Try USB BT dongle or RS485`;
        resetBadge.classList.add('pill-bt-warn');
        resetBadge.title = 'Frequent built-in Pi Bluetooth lockups detected. Plugging in a USB Bluetooth 5.0 dongle (selectable below) or switching to wired RS485 eliminates this.';
      } else {
        resetBadge.textContent = `BT resets today: ${resets}`;
        resetBadge.title = 'Automatic Raspberry Pi Bluetooth service recoveries today';
      }
    } else {
      resetBadge.classList.add('hidden');
    }
  }
  // Multi-Adapter Bluetooth Selector (hidden when <= 1 adapter exists)
  const adWrap = $('bleAdapterWrap');
  const adSel = $('bmsBleAdapter');
  if (adWrap && adSel && ble) {
    const adapters = Array.isArray(ble.adapters) ? ble.adapters : [];
    if (adapters.length > 1) {
      adWrap.classList.remove('hidden');
      const sig = adapters.map(a => `${a.id}:${a.label}`).join('|');
      if (adSel.dataset.sig !== sig) {
        adSel.dataset.sig = sig;
        adSel.innerHTML = '<option value="">System Default (Auto)</option>' +
          adapters.map(a => `<option value="${a.id}">${a.label}</option>`).join('');
      }
      if (document.activeElement !== adSel) {
        adSel.value = ble.selected_adapter || '';
      }
    } else {
      adWrap.classList.add('hidden');
    }
  }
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
    const energyDevs = devs.filter(d => !!(d.is_likely_bms || d.likely_bms));
    const otherDevs = devs.filter(d => !(d.is_likely_bms || d.likely_bms));
    const renderBleRow = (d, isBms) => {
      const safeName = String(d.name || 'Unnamed BLE').replace(/</g, '&lt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
      const safeAddr = String(d.address || '').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
      const drv = d.suggested_driver || 'jk_ble';
      const badge = isBms
        ? `<span class="pill" style="background:rgba(16,185,129,0.16);color:#059669;">${driverLabels[drv] || drv}</span>`
        : '<span class="pill">Other BLE</span>';
      return `
        <div class="ble-scan-item">
          <div>
            <strong>${safeName}</strong> ${badge}
            <div class="muted" style="font-size:0.8rem;">MAC: <code>${safeAddr}</code>${d.rssi != null ? ` · Signal: ${d.rssi} dBm` : ''}</div>
          </div>
          <button type="button" class="btn btn-sm ${isBms ? 'btn-primary' : 'btn-secondary'}" onclick="addScannedBlePack('${safeAddr}', '${safeName}', '${drv}')">+ Add Pack</button>
        </div>
      `;
    };
    box.innerHTML = `
      <div class="muted" style="margin-bottom:6px;font-size:0.84rem;">Found ${devs.length} Bluetooth device(s) — sorted by strongest signal first:</div>
      <div class="ble-section-hdr">🔋 Likely Home Energy / Battery Devices (${energyDevs.length})</div>
      ${energyDevs.length ? energyDevs.map(d => renderBleRow(d, true)).join('') : '<div class="muted" style="font-size:0.84rem;margin-bottom:8px;">No recognised battery BMS detected yet — check Other Devices below if your BMS uses an unnamed dongle.</div>'}
      ${otherDevs.length ? `
        <div class="ble-section-hdr">📡 Other Bluetooth Devices (${otherDevs.length})</div>
        <div class="ble-other-group">${otherDevs.map(d => renderBleRow(d, false)).join('')}</div>
      ` : ''}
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
          ble_adapter: $('bmsBleAdapter') ? $('bmsBleAdapter').value : '',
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
  updateRawConsoleForFamily();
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
  if ($('pfAuxModeSelect')) $('pfAuxModeSelect').value = pfAuxDisplayMode;
  if ($('pfGenModeSelect')) $('pfGenModeSelect').value = pfGenDisplayMode;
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
  if (role === 'viewer' && !VIEWER_ALLOWED_TABS.includes(activeTab)) {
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
      const gridMetaEl = $('kpiGridMeta');
      if (gridMetaEl && _gridMetaStates.length > 1) {
        gridMetaEl.classList.add('meta-fade-out');
        clearTimeout(_gridMetaFadeTimer);
        _gridMetaFadeTimer = setTimeout(() => {
          _gridMetaIdx = (_gridMetaIdx + 1) % _gridMetaStates.length;
          gridMetaEl.textContent = _gridMetaStates[_gridMetaIdx] || _gridMetaStates[0];
          gridMetaEl.classList.remove('meta-fade-out');
        }, 560);
      }
      const loadMetaEl = $('kpiLoadMeta');
      if (loadMetaEl && _loadMetaStates.length > 1) {
        loadMetaEl.classList.add('meta-fade-out');
        clearTimeout(_loadMetaFadeTimer);
        _loadMetaFadeTimer = setTimeout(() => {
          _loadMetaIdx = (_loadMetaIdx + 1) % _loadMetaStates.length;
          loadMetaEl.textContent = _loadMetaStates[_loadMetaIdx] || _loadMetaStates[0];
          loadMetaEl.classList.remove('meta-fade-out');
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
    const perTodayPv = stats.per_inv_today_pv_kwh || {};
    const per30dPv = stats.per_inv_30d_pv_kwh || {};
    const perInvHtml = invs.map(i => {
      const k = String(i.inverter_id);
      const tKwh = Number(perTodayPv[k] || 0);
      const mKwh = Number(per30dPv[k] || 0);
      return `
      <div class="kpi-stat-section">
        <h4>${i.name} ${i.connected ? '' : '(Offline)'}</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Total PV', `${Math.round(i.total_pv_watts || 0)} W`)}
          ${_statRow('Today Solar', fmtKwhAh(tKwh, 2))}
          ${_statRow('30-Day Running Total', fmtKwhAh(mKwh, 1))}
          ${_statRow('MPPT 1', `${Number(i.pv1_voltage || 0).toFixed(1)} V · ${Number(i.pv1_current || 0).toFixed(1)} A · ${Math.round(i.pv1_watts || 0)} W`)}
          ${_statRow('MPPT 2', `${Number(i.pv2_voltage || 0).toFixed(1)} V · ${Number(i.pv2_current || 0).toFixed(1)} A · ${Math.round(i.pv2_watts || 0)} W`)}
          ${_statRow('Rated PV Max', `${((i.max_pv_w || 11000) / 1000).toFixed(1)} kW`)}
        </div>
      </div>
    `;
    }).join('');
    body.innerHTML = `
      <div class="kpi-stat-section">
        <h4>Live &amp; Today (${today.record_date || 'Today'})</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Live Solar PV', `${Math.round(tel.total_pv_w || 0)} W (${((Number(tel.total_pv_w || 0) / pvMaxW) * 100).toFixed(1)}%)`)}
          ${_statRow('Combined Rated Max', `${(pvMaxW / 1000).toFixed(1)} kW`)}
          ${_statRow('Today Cumulative', fmtKwhAh(today.pv_kwh, 2))}
          ${_statRow('Peak Solar Today', `${Math.round(peakTodayW)} W (${(peakTodayW / 1000).toFixed(2)} kW)`)}
        </div>
      </div>
      <div class="kpi-stat-section">
        <h4>30-Day &amp; All-Time Records (${all.days || 0} logged days${all.first_date ? ' since ' + all.first_date : ''})</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Last 30 Days Solar', fmtKwhAh(d30.pv_kwh, 1))}
          ${_statRow('All-Time Solar Total', fmtKwhAh(all.pv_kwh, 1))}
          ${_statRow('All-Time Peak Power', `${Math.round(rec.peak_pv_w || 0)} W (${rec.peak_pv_date || '--'})`)}
          ${_statRow('Best Solar Day', `${fmtKwhAh(rec.best_pv_kwh, 2)} (${rec.best_pv_date || '--'})`)}
        </div>
      </div>
      ${perInvHtml}
    `;
  } else if (kind === 'battery') {
    const soc = st.soc_method || {};
    const bank = st.bms || latestBms;
    const liveA = Number(tel.battery_amps || 0);
    let etaLabel = 'Est. Time Remaining';
    let etaVal = 'Idle';
    let rAh = null, cAh = null;
    if (soc.mode === 'rs485' && bank && bank.connected_count > 0 && Number(bank.total_capacity_ah || 0) > 0) {
      rAh = Number(bank.total_remaining_ah || 0);
      cAh = Number(bank.total_capacity_ah || 0);
    } else if (soc.mode === 'coulomb' && !soc.waiting_for_cycle && Number(soc.effective_capacity_ah || 0) > 0) {
      rAh = Number(soc.remaining_ah || 0);
      cAh = Number(soc.effective_capacity_ah || 0);
    }
    if (rAh !== null && cAh !== null) {
      if (liveA <= -1.0 && rAh > 0) {
        etaLabel = 'Est. Time to Empty';
        etaVal = `${fmtEtaHours(rAh / Math.abs(liveA))} (at ${Math.abs(liveA).toFixed(1)} A)`;
      } else if (liveA >= 1.0 && cAh > rAh) {
        etaLabel = 'Est. Time to Full';
        etaVal = `${fmtEtaHours((cAh - rAh) / liveA)} (at +${liveA.toFixed(1)} A)`;
      }
    }
    const bmsHtml = (bank && bank.total_packs > 0) ? `
      <div class="kpi-stat-section">
        <h4>BMS Bank (${bank.connected_count || 0} / ${bank.total_packs || 0} Online)</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Weighted Bank SOC', `${Number(bank.weighted_soc || 0).toFixed(1)}%`)}
          ${_statRow('Remaining / Capacity', `${Number(bank.total_remaining_ah || 0).toFixed(1)} / ${Number(bank.total_capacity_ah || 0).toFixed(0)} Ah (${ahToKwh(bank.total_remaining_ah).toFixed(1)} / ${ahToKwh(bank.total_capacity_ah).toFixed(1)} kWh)`)}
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
          ${_statRow(etaLabel, etaVal)}
          ${_statRow('Active SOC Source', soc.source_label || soc.mode || '--')}
          ${_statRow('Tracked / Effective Ah', `${Number(soc.remaining_ah || 0).toFixed(1)} / ${Number(soc.effective_capacity_ah || 0).toFixed(1)} Ah (${ahToKwh(soc.remaining_ah).toFixed(1)} / ${ahToKwh(soc.effective_capacity_ah).toFixed(1)} kWh)`)}
          ${_statRow('Learned Capacity', Number(soc.learned_capacity_ah || 0) >= 20 ? fmtAhKwh(soc.learned_capacity_ah, 1) : 'Learning...')}
          ${_statRow('Observed V / A Extremes', `${soc.min_v_seen ?? '--'}–${soc.max_v_seen ?? '--'} V · ${soc.min_a_seen ?? '--'}–${soc.max_a_seen ?? '--'} A`)}
        </div>
      </div>
      ${bmsHtml}
      <div class="kpi-stat-section">
        <h4>Today, 30-Day &amp; All-Time Energy Throughput</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Today Charged', fmtKwhAh(today.battery_charge_kwh, 2))}
          ${_statRow('Today Discharged', fmtKwhAh(today.battery_discharge_kwh, 2))}
          ${_statRow('Today Min / Max Voltage', `${today.min_batt_v != null ? Number(today.min_batt_v).toFixed(2) : '--'} V / ${today.max_batt_v != null ? Number(today.max_batt_v).toFixed(2) : '--'} V`)}
          ${_statRow('Today Min / Max SOC', `${today.min_soc != null ? Number(today.min_soc).toFixed(0) : '--'}% / ${today.max_soc != null ? Number(today.max_soc).toFixed(0) : '--'}%`)}
          ${_statRow('Last 30d Charged', fmtKwhAh(d30.battery_charge_kwh, 1))}
          ${_statRow('Last 30d Discharged', fmtKwhAh(d30.battery_discharge_kwh, 1))}
          ${_statRow('All-Time Charged', fmtKwhAh(all.battery_charge_kwh, 1))}
          ${_statRow('All-Time Discharged', fmtKwhAh(all.battery_discharge_kwh, 1))}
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
          ${_statRow('Today Grid Import', fmtKwhAh(today.grid_kwh, 2))}
          ${_statRow('Today Min / Max Grid V', `${today.min_grid_v != null ? Number(today.min_grid_v).toFixed(1) : '--'} V / ${today.max_grid_v != null ? Number(today.max_grid_v).toFixed(1) : '--'} V`)}
          ${_statRow('Last 30 Days Import', fmtKwhAh(d30.grid_kwh, 1))}
          ${_statRow('All-Time Grid Import', fmtKwhAh(all.grid_kwh, 1))}
          ${_statRow('Highest Import Day', `${fmtKwhAh(rec.high_grid_kwh, 2)} (${rec.high_grid_date || '--'})`)}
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
    const perTodayLoad = stats.per_inv_today_load_kwh || {};
    const per30dLoad = stats.per_inv_30d_load_kwh || {};
    const perInvHtml = invs.map(i => {
      const k = String(i.inverter_id);
      const tKwh = Number(perTodayLoad[k] || 0);
      const mKwh = Number(per30dLoad[k] || 0);
      return `
      <div class="kpi-stat-section">
        <h4>${i.name} ${i.connected ? '' : '(Offline)'}</h4>
        <div class="kpi-stats-grid">
          ${_statRow('Live Load', `${Math.round(i.ac_output_active_w || 0)} W (${i.load_percent || 0}%)`)}
          ${_statRow('Today Load', fmtKwhAh(tKwh, 2))}
          ${_statRow('30-Day Running Total', fmtKwhAh(mKwh, 1))}
          ${_statRow('Heatsink Temp', fmtTemp(i.heatsink_temp_c || 0, 0))}
        </div>
      </div>
    `;
    }).join('');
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
          ${_statRow('Today Home Load', fmtKwhAh(today.load_kwh, 2))}
          ${_statRow('Peak Load Today', `${Math.round(peakLoadToday)} W (${(peakLoadToday / 1000).toFixed(2)} kW)`)}
          ${_statRow('Last 30 Days Load', fmtKwhAh(d30.load_kwh, 1))}
          ${_statRow('All-Time Load Total', fmtKwhAh(all.load_kwh, 1))}
          ${_statRow('All-Time Peak Load', `${Math.round(rec.peak_load_w || 0)} W (${rec.peak_load_date || '--'})`)}
        </div>
      </div>
      ${perInvHtml}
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

function onEnergyUnitChange(unit) {
  energyUnit = String(unit || 'kwh').toLowerCase() === 'ah' ? 'ah' : 'kwh';
  localStorage.setItem('openicm_energy_unit', energyUnit);
  syncEnergyUnitLabels();
  api('/api/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ system: { energy_unit: energyUnit } }),
  }).catch(() => {});
  if (latestStatusData) renderStatus(latestStatusData);
  if (latestBms) renderBmsPanel(latestBms);
  renderBmsPackRows();
  if (currentHistoryItems && currentHistoryItems.length) {
    loadHistory(currentHistoryPeriod, currentHistoryDays, currentHistoryRange.start || null, currentHistoryRange.end || null, true);
  }
  if (cachedDayDetail && $('dayPicker') && $('dayPicker').value) {
    loadDayDetail($('dayPicker').value);
  }
  showToast(`Energy unit set to ${isAhMode() ? 'Amp-Hours (Ah)' : 'Kilowatt-Hours (kWh)'}`);
}

let _deferredPwaPrompt = null;

function isRunningAsPwa() {
  return window.matchMedia('(display-mode: standalone)').matches
    || window.matchMedia('(display-mode: fullscreen)').matches
    || window.navigator.standalone === true;
}

function initPwaInstallHint() {
  const wrap = $('pwaInstallWrap');
  if (!wrap) return;
  if (isRunningAsPwa() || localStorage.getItem('openicm_pwa_dismissed') === '1') {
    wrap.classList.add('hidden');
    return;
  }
  const ua = navigator.userAgent || '';
  const isIOS = /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  // iOS Safari supports full-screen Home Screen apps even over local HTTP
  if (isIOS) {
    wrap.classList.remove('hidden');
  }
  // Android / Desktop: only show when the browser confirms a real 1-tap full-screen install is available
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    _deferredPwaPrompt = e;
    if (localStorage.getItem('openicm_pwa_dismissed') !== '1' && !isRunningAsPwa()) {
      wrap.classList.remove('hidden');
    }
  });
  window.addEventListener('appinstalled', () => {
    _deferredPwaPrompt = null;
    wrap.classList.add('hidden');
  });
}

async function triggerPwaInstall() {
  if (_deferredPwaPrompt) {
    _deferredPwaPrompt.prompt();
    try { await _deferredPwaPrompt.userChoice; } catch (_) {}
    _deferredPwaPrompt = null;
    if ($('pwaInstallWrap')) $('pwaInstallWrap').classList.add('hidden');
    return;
  }
  const ua = navigator.userAgent || '';
  const isIOS = /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  if (isIOS) {
    showToast('On iPhone/iPad Safari: tap Share (↑) → Add to Home Screen → Add for full-screen mode!');
  } else {
    showToast('Use your browser menu → Install App / Add to Home Screen.');
  }
}

function dismissPwaInstall() {
  localStorage.setItem('openicm_pwa_dismissed', '1');
  if ($('pwaInstallWrap')) $('pwaInstallWrap').classList.add('hidden');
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
    updateTailscaleAppStoreBtn();
    initPwaInstallHint();
    const urlTab = new URLSearchParams(location.search).get('tab');
    if (urlTab && document.getElementById(`tab-${urlTab}`)) {
      switchTab(urlTab);
    }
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
