// ==================== 全局状态 ====================
const state = {
  varieties: [],
  selectedVariety: null,
  selectedContract: null,
  entryDirection: null,
  currentAnalysis: null,
  macroData: null,
  gapData: null,
  burstData: null,
  fundData: null,
  chart: null,
  candleSeries: null,
  markers: [],
  equityChart: null,
  signalFilter: 'all',
  sigStatusFilter: 'all',
  trades: [],
  recommendLoaded: false,
  signalLoaded: false,
  ocrScriptLoaded: false,
};

const $ = (id) => document.getElementById(id);
const _hesc = (s) => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;');

// ==================== 走势分析: 记忆上次选择并自动恢复 ====================
const ANALYSIS_PREFS_KEY = 'futures_analysis_prefs_v1';
function getAnalysisPrefs() {
  try { const o = JSON.parse(localStorage.getItem(ANALYSIS_PREFS_KEY) || '{}'); return (o && typeof o === 'object') ? o : {}; }
  catch (e) { return {}; }
}
function saveAnalysisPrefs(patch) {
  const cur = getAnalysisPrefs();
  Object.assign(cur, patch || {});
  try { localStorage.setItem(ANALYSIS_PREFS_KEY, JSON.stringify(cur)); } catch (e) {}
}
// 记录当前品种/合约/周期/数量/开关/图层; 在各处选择变更后调用
function persistAnalysisPrefs() {
  if (typeof prefsRestoring !== 'undefined' && prefsRestoring) return;
  const periodBtn = document.querySelector('#periodGroup button.active');
  const prefs = {
    variety: state.selectedVariety ? { symbol: state.selectedVariety.symbol, name: state.selectedVariety.name } : null,
    contract: state.selectedContract ? { symbol: state.selectedContract.symbol, name: state.selectedContract.name } : null,
    period: periodBtn ? periodBtn.dataset.period : 'daily',
    limit: $('barLimit') ? $('barLimit').value : '240',
    useSmc: $('useSmc') ? $('useSmc').checked : true,
    useChan: $('useChan') ? $('useChan').checked : true,
    layers: Object.assign({}, layerState),
  };
  saveAnalysisPrefs(prefs);
}

// 恢复上次的品种/合约/周期/数量/开关/图层, 并自动跑一次分析
let prefsRestoring = false;
async function restoreAnalysisPrefs() {
  const p = getAnalysisPrefs();
  if (!p.variety || !p.variety.symbol) return;   // 首次访问无记录, 保持默认
  prefsRestoring = true;
  try {
    // 1) 恢复非品种类 UI 状态
    if (p.period) {
      const pb = document.querySelector(`#periodGroup button[data-period="${p.period}"]`);
      if (pb) { document.querySelectorAll('#periodGroup button').forEach(b => b.classList.remove('active')); pb.classList.add('active'); }
    }
    if (p.limit && $('barLimit')) $('barLimit').value = p.limit;
    if ($('useSmc') && typeof p.useSmc === 'boolean') $('useSmc').checked = p.useSmc;
    if ($('useChan') && typeof p.useChan === 'boolean') $('useChan').checked = p.useChan;
    // 图层开关: 恢复 layerState + 勾选框
    if (p.layers && typeof p.layers === 'object') {
      document.querySelectorAll('#layerControls input[type="checkbox"]').forEach(cb => {
        const v = p.layers[cb.dataset.layer];
        if (typeof v === 'boolean') { cb.checked = v; layerState[cb.dataset.layer] = v; }
      });
      if (typeof syncLayerNotes === 'function') syncLayerNotes();
    }
    // 2) 恢复品种与合约
    const v = p.variety;
    const contracts = await selectVariety(v.symbol, v.name || v.symbol);
    if (p.contract && p.contract.symbol && Array.isArray(contracts)) {
      const match = contracts.find(c => c.symbol === p.contract.symbol);
      if (match) selectContract(match.symbol, match.name);
    }
    // 3) 自动加载分析(等切页/布局稳定)
    requestAnimationFrame(() => requestAnimationFrame(() => runAnalysis()));
  } finally {
    prefsRestoring = false;
  }
}

function toast(msg, type = '') {
  const el = $('toast');
  el.textContent = msg;
  el.className = 'toast show ' + type;
  setTimeout(() => el.className = 'toast', 2600);
}

// ==================== 标签页切换 ====================
document.querySelectorAll('.tab').forEach(tab => {
  tab.addEventListener('click', () => {
    document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
    tab.classList.add('active');
    const tabKey = tab.dataset.tab;
    const target = tabKey === 'analysis' ? 'page-analysis' : (tabKey === 'scan' ? 'page-scan' : 'page-review');
    $(target).classList.add('active');
    if (tabKey === 'review') {
      loadTrades();
      ensurePlanRendered();
      if (state.recommendLoaded !== true) loadRecommendations();
      loadMarketTemp();
      loadTradeAudit();
      setTimeout(resizeCharts, 100);
    } else if (tabKey === 'scan') {
      if (!marketData) loadMarketOverview();
      loadBestPick();
      loadSectorPanorama();
    } else if (tabKey === 'analysis') {
      // 图表在容器 display:none 时 canvas 会失效, 单纯 resize 无法恢复, 需重建
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          if (state.currentAnalysis) {
            renderChart(state.currentAnalysis);
          } else if (state.chart) {
            state.chart.resize();
          }
        });
      });
    }
  });
});

function resizeCharts() {
  // LightweightCharts 的 resize() 必须传宽高; 不传会把 canvas 置为 0 导致 K 线整块消失
  const c = $('chart');
  if (state.chart && c && c.clientWidth > 0 && c.clientHeight > 0) {
    state.chart.resize(c.clientWidth, c.clientHeight, true);
  }
  const ec = $('equityChart');
  if (state.equityChart && ec && ec.clientWidth > 0 && ec.clientHeight > 0) {
    state.equityChart.resize(ec.clientWidth, ec.clientHeight, true);
  }
  if (overlay.chart && c) sizeOverlay(c, overlay.chart);
  if (overlay.canvas && overlay.state) paintOverlay();
}
window.addEventListener('resize', resizeCharts);

// ==================== 最近使用品种 (localStorage) ====================
const RECENT_KEY = 'futures_recent_varieties';
function getRecentVarieties() {
  try {
    const arr = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]');
    return Array.isArray(arr) ? arr : [];
  } catch (e) { return []; }
}
function saveRecentVariety(symbol, name) {
  let arr = getRecentVarieties().filter(v => v.symbol !== symbol);
  arr.unshift({ symbol, name });
  arr = arr.slice(0, 5);
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(arr)); } catch (e) { /* 隐私模式忽略 */ }
  renderRecentVarieties();
}
function renderRecentVarieties() {
  const wrap = $('recentVarieties');
  const box = $('recentChips');
  if (!wrap || !box) return;
  const arr = getRecentVarieties().slice(0, 5);
  if (!arr.length) { wrap.style.display = 'none'; return; }
  wrap.style.display = '';
  box.innerHTML = arr.map(v => `
    <span class="recent-chip ${state.selectedVariety && state.selectedVariety.symbol === v.symbol ? 'active' : ''}"
          data-symbol="${v.symbol}" data-name="${v.name}" title="${v.name}">${v.name}</span>
  `).join('');
  box.querySelectorAll('.recent-chip').forEach(chip => {
    chip.addEventListener('click', () => {
      $('varietySearch').value = '';
      closeVarietyDropdown();
      selectVariety(chip.dataset.symbol, chip.dataset.name);
    });
  });
}

// ==================== 品种列表 ====================
async function loadVarieties() {
  try {
    const res = await fetch('/api/varieties');
    const data = await res.json();
    state.varieties = data.varieties || [];
    _syncVarietiesOnce();   // 同步品种表给同花顺悬浮辅助(识别用)
    // 搜索下拉默认不展开: 仅在点击搜索框后才渲染候选
    closeVarietyDropdown();
    renderRecentVarieties();
    refreshPlanDatalist();
    $('dataStatus').textContent = `数据源：新浪期货 · ${state.varieties.length} 个品种`;
    restoreAnalysisPrefs();   // 恢复上次选择并自动加载
  } catch (e) {
    $('varietyList').innerHTML = '<div class="loading">加载失败，请刷新重试</div>';
  }
}

function renderVarieties(list) {
  const box = $('varietyList');
  if (!list.length) {
    box.innerHTML = '<div class="loading">无匹配品种</div>';
    return;
  }
  box.innerHTML = list.map(v => `
    <div class="variety-item ${state.selectedVariety && state.selectedVariety.symbol === v.symbol ? 'active' : ''}"
         data-symbol="${v.symbol}" data-name="${v.name}">
      <span class="vname">${v.name}</span>
      <span class="vexch">${v.symbol} · ${v.exchange}</span>
    </div>
  `).join('');
  box.querySelectorAll('.variety-item').forEach(item => {
    item.addEventListener('click', () => selectVariety(item.dataset.symbol, item.dataset.name));
  });
}

// 搜索下拉: 点击/聚焦搜索框才展开候选, 输入实时过滤, 点击外部或选中后收起
function openVarietyDropdown() {
  const box = $('varietyList'); if (!box) return;
  box.classList.add('open');
  const q = ($('varietySearch').value || '').trim().toLowerCase();
  const filtered = q ? state.varieties.filter(v =>
    (v.search || v.name).toLowerCase().includes(q) || v.symbol.toLowerCase().includes(q)
  ) : state.varieties;
  renderVarieties(filtered);
}
function closeVarietyDropdown() {
  const box = $('varietyList'); if (box) box.classList.remove('open');
}
$('varietySearch').addEventListener('focus', openVarietyDropdown);
$('varietySearch').addEventListener('input', openVarietyDropdown);
document.addEventListener('click', (e) => {
  // 点击搜索框与候选列表之外时收起下拉
  if (!e.target.closest('#varietySearch') && !e.target.closest('#varietyList')) closeVarietyDropdown();
});

async function selectVariety(symbol, name) {
  state.selectedVariety = { symbol, name };
  state.selectedContract = null;
  state.entryDirection = null;
  state.entryData = null;
  $('selectedVarietyName').textContent = name;
  saveRecentVariety(symbol, name);
  syncPeriodForMarket(symbol === 'MARKET');
  persistAnalysisPrefs();
  closeVarietyDropdown(); // 选中后收起候选
  renderVarieties(state.varieties); // 刷新高亮
  renderRecentVarieties(); // 刷新最近使用高亮
  $('contractList').innerHTML = '<div class="loading">加载合约...</div>';
  // 大盘指数: 单一条目, 不带月份合约
  if (symbol === 'MARKET') {
    try {
      const res = await fetch(`/api/contracts?symbol=MARKET&name=${encodeURIComponent(name)}`);
      const data = await res.json();
      const list = data.contracts || [];
      state.contracts = list;
      renderContracts(list);
      if (list.length) selectContract(list[0].symbol, list[0].name);
      return list;
    } catch (e) {
      $('contractList').innerHTML = '<div class="loading">合约加载失败</div>';
      return [];
    }
  }
  // 默认选中主力连续
  try {
    const res = await fetch(`/api/contracts?symbol=${encodeURIComponent(symbol)}&name=${encodeURIComponent(name)}`);
    const data = await res.json();
    const contracts = data.contracts || [];
    // 找出连续合约价格, 主力连续置顶
    const cont = contracts.find(c => c.symbol === symbol);
    const continuous = { symbol: symbol, name: name + '连续', price: cont ? cont.price : 0 };
    const all = [continuous, ...contracts.filter(c => c.symbol !== symbol)];
    state.contracts = all;
    renderContracts(all);
    // 默认选中主力连续
    selectContract(symbol, name + '连续');
    return all;
  } catch (e) {
    $('contractList').innerHTML = '<div class="loading">合约加载失败</div>';
    return [];
  }
}

// 选出真正的主力合约: 排除连续合约, 取成交量最大的月份合约
function pickMainContract(contracts, varietySymbol) {
  const real = (contracts || []).filter(c => c.symbol !== varietySymbol && !c.is_continuous && (c.volume || 0) > 0);
  if (!real.length) return null;
  real.sort((a, b) => (b.volume || 0) - (a.volume || 0));
  return real[0];
}

// 从市场扫描跳转: 选中品种 → 以主力合约为基准 → 自动分析
async function jumpToVarietyMain(symbol, name) {
  // 切到分析页
  document.querySelector('.tab[data-tab="analysis"]').click();
  // 清空搜索, 保证品种列表可见
  $('varietySearch').value = '';
  renderVarieties(state.varieties);
  const contracts = await selectVariety(symbol, name);
  const main = pickMainContract(contracts, symbol);
  if (main) {
    selectContract(main.symbol, main.name);
    toast(`已定位 ${name} 主力合约 ${main.name}，正在分析...`);
  } else {
    toast(`已定位 ${name}，正在分析...`);
  }
  // 等图表容器切页后布局稳定再渲染
  requestAnimationFrame(() => requestAnimationFrame(() => runAnalysis()));
}

function renderContracts(contracts) {
  const box = $('contractList');
  box.innerHTML = contracts.map(c => {
    const price = c.price && c.price > 0 ? `<span class="chip-price">${c.price.toFixed(0)}</span>` : '';
    return `
    <div class="contract-chip ${state.selectedContract && state.selectedContract.symbol === c.symbol ? 'active' : ''}"
         data-symbol="${c.symbol}" data-name="${c.name}">${c.name}${price}</div>
  `}).join('');
  box.querySelectorAll('.contract-chip').forEach(chip => {
    chip.addEventListener('click', () => selectContract(chip.dataset.symbol, chip.dataset.name));
  });
}

function selectContract(symbol, name) {
  state.selectedContract = { symbol, name };
  document.querySelectorAll('.contract-chip').forEach(c => {
    c.classList.toggle('active', c.dataset.symbol === symbol);
  });
  persistAnalysisPrefs();
}

// 大盘指数仅提供日线K线: 选中大盘时锁定日线, 其它周期置灰
function syncPeriodForMarket(isMarket) {
  const btns = document.querySelectorAll('#periodGroup button');
  btns.forEach(b => {
    const daily = b.dataset.period === 'daily';
    b.disabled = isMarket && !daily;
    b.title = (isMarket && !daily) ? '大盘指数仅支持日线分析' : '';
  });
  if (isMarket) {
    btns.forEach(b => b.classList.toggle('active', b.dataset.period === 'daily'));
  }
}

// ==================== 周期选择 ====================
document.querySelectorAll('#periodGroup button').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#periodGroup button').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    persistAnalysisPrefs();
  });
});

// ==================== 分析 ====================
async function runAnalysis() {
  if (!state.selectedContract) {
    toast('请先选择品种和合约', 'error');
    return;
  }
  const period = document.querySelector('#periodGroup button.active').dataset.period;
  const limit = parseInt($('barLimit').value);
  const useSmc = $('useSmc').checked;
  const useChan = $('useChan').checked;
  const btn = $('analyzeBtn');
  btn.disabled = true;
  btn.textContent = '分析中...';
  // 重算前清空总闸旧投票, 避免沿用上一批结论
  state.gateVotes = {};
  state.efficiency = null;
  renderEffStrip(null);
  renderGate('分析中…');
  try {
    // 蓄势度与主动分析并行请求(基于日线, 不阻塞主流程)
    const [res, rRes] = await Promise.all([
      fetch('/api/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          symbol: state.selectedContract.symbol, period, limit, use_smc: useSmc, use_chan: useChan,
        }),
      }),
      fetch(`/api/readiness?symbol=${encodeURIComponent(state.selectedContract.symbol)}`).catch(() => null),
    ]);
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || '分析失败');
    }
    const data = await res.json();
    let rd = null;
    if (rRes && rRes.ok) {
      try { rd = (await rRes.json()).readiness || null; } catch (e) { rd = null; }
    }
    data.readiness = rd;
    state.currentAnalysis = data;
    renderQuote(data);
    renderChart(data);
    renderAnalysis(data);
    renderSignals(data);
    renderReadiness(rd);
    renderOptionsCard(rd && rd.options);
    const fundSym = (state.selectedVariety && state.selectedVariety.symbol) || state.selectedContract.symbol;
    const fundName = (state.selectedVariety && state.selectedVariety.name) || state.selectedContract.name;
    loadFundamentals(fundSym, fundName, state.selectedContract.symbol);
    // 切换K线数量后清除旧体检结果, 避免沿用上一批行情的结论
    state.entryData = null;
    const entrySub = $('entrySub');
    if (entrySub) entrySub.textContent = '';
    const entryBody = $('entryBody');
    if (entryBody) entryBody.innerHTML = '<div class="empty-hint">行情已更新，请重新点击做多 / 做空进行入场体检</div>';
    state.entryDirection = null;
    // 缝隙动能 / 交易突变(独立异步, 不阻塞主分析)
    loadGapAnalysis(state.selectedContract.symbol, state.selectedContract.name);
    loadBurstAnalysis(state.selectedContract.symbol, state.selectedContract.name, period, limit);
    loadIntradayReview(state.selectedContract.symbol, state.selectedContract.name);
    loadHistoryAnalog(state.selectedContract.symbol, state.selectedContract.name);
    loadSessionRhythm(state.selectedContract.symbol, state.selectedContract.name);
    // 宏观基本面: 加载/切换标的时自动初始化一次(静默, 不阻塞主分析)
    loadMacroAnalysis(true);
    loadDecision();
    loadTape();
    toast('分析完成', 'success');
    // 手机端: 分析完成后自动滚动到图表, 让结果立即可见
    if (window.innerWidth <= 640) {
      setTimeout(() => {
        const el = document.querySelector('.quote-bar');
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }, 100);
    }
  } catch (e) {
    toast(e.message || '分析失败，请重试', 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '开始分析';
  }
}
$('analyzeBtn').addEventListener('click', runAnalysis);
$('barLimit').addEventListener('change', () => {
  persistAnalysisPrefs();
  if (state.currentAnalysis) runAnalysis();
});
['useSmc', 'useChan'].forEach(id => {
  const el = $(id);
  if (el) el.addEventListener('change', persistAnalysisPrefs);
});

function renderQuote(data) {
  const bars = data.bars;
  if (!bars || !bars.length) return;
  const last = bars[bars.length - 1];
  const prev = bars.length > 1 ? bars[bars.length - 2] : last;
  const change = last.close - prev.close;
  const pct = prev.close ? (change / prev.close * 100) : 0;
  const up = change >= 0;
  const isIdx = state.selectedVariety && state.selectedVariety.symbol === 'MARKET';
  $('quoteBar').innerHTML = `
    <div class="quote-info">
      <div class="quote-sym">${state.selectedContract.name} <span style="font-size:11px;color:var(--text2)">${isIdx ? '商品市场大盘' : data.symbol}</span></div>
      <div class="quote-price ${up ? 'quote-up' : 'quote-down'}">${last.close.toFixed(2)}</div>
      <div class="${up ? 'quote-up' : 'quote-down'}" style="font-size:15px;font-weight:600">
        ${up ? '+' : ''}${change.toFixed(2)} (${up ? '+' : ''}${pct.toFixed(2)}%)
      </div>
      <div class="quote-meta">开 <b>${last.open.toFixed(2)}</b></div>
      <div class="quote-meta">高 <b>${last.high.toFixed(2)}</b></div>
      <div class="quote-meta">低 <b>${last.low.toFixed(2)}</b></div>
      ${isIdx ? '<div class="quote-meta">指数 · 无成交量</div>' : `<div class="quote-meta">量 <b>${(last.volume / 10000).toFixed(1)}万</b></div>`}
      <div class="quote-meta">时间 <b>${last.time}</b></div>
    </div>
  `;
  const requested = parseInt($('barLimit').value) || data.count;
  $('chartTitle').textContent = `${state.selectedContract.name} · ${data.period === 'daily' ? '日线' : data.period + '分钟'} · 请求 ${requested} 根 / 实际 ${data.count} 根`;
  $('chartTitle').title = data.count < requested ? `该合约当前仅有 ${data.count} 根历史K线，已全部加载` : `已加载 ${data.count} 根K线`;
}

// ==================== K线图表 + 信号标注 ====================
const { createChart, ColorType } = LightweightCharts;

// 时间转换器: 日线用日期字符串, 分钟线用秒级时间戳。
// 分钟线按 UTC 解析本地北京时间, 图表按 UTC 渲染, 显示值即为本地时间, 无时区偏移。
function makeTimeConverter(period) {
  if (period === 'daily') {
    return (t) => (t && t.length > 10 ? t.slice(0, 10) : t);
  }
  return (t) => {
    if (!t) return null;
    const iso = t.replace(' ', 'T') + (t.includes('Z') ? '' : 'Z');
    const ms = Date.parse(iso);
    return isNaN(ms) ? null : ms / 1000;
  };
}

// 图层显示开关状态 (初始全部关闭, 用户按需开启)
const layerState = {
  bos: false, choch: false, smctp: false, ob: false, fvg: false, liquidity: false,
  fractal: false, divergence: false, center: false,
  ma: false, volume: false, hold: false, macd: false, chips: false, readiness: false, stops: false,
  keyprice: false,
};

// MA 均线配置: [周期, 颜色]
const MA_LINES = [[5, '#f5c542'], [20, '#38bdf8'], [60, '#bc8cff']];

// 覆盖层: 用于绘制半透明矩形(中枢/订单块/缺口)。Lightweight Charts v4 无原生矩形 API,
// 故在图表容器上叠一层 canvas, 通过 priceToCoordinate/timeToCoordinate 定位, 随缩放平移重绘。
const overlay = {
  canvas: null, ctx: null, chart: null, series: null, toKey: null, state: null,
  tpPoints: {},       // markerId -> {signal, entry, stop, target, direction, timeKey}
  selectedTp: null,   // 当前选中的止损止盈方案
};
let handleChartClick = null;

function ensureOverlay(container) {
  if (!overlay.canvas) {
    overlay.canvas = document.createElement('canvas');
    overlay.canvas.className = 'chart-overlay';
    container.appendChild(overlay.canvas);
    overlay.ctx = overlay.canvas.getContext('2d');
  }
}

function sizeOverlay(container, chart) {
  if (!overlay.canvas) return;
  const dpr = window.devicePixelRatio || 1;
  const w = container.clientWidth, h = container.clientHeight;
  overlay.canvas.width = Math.round(w * dpr);
  overlay.canvas.height = Math.round(h * dpr);
  overlay.canvas.style.width = w + 'px';
  overlay.canvas.style.height = h + 'px';
  overlay.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

// 绘制覆盖层矩形。data 中携带 centers / smc.signals, 依据 layerState 决定显示。
function paintOverlay() {
  if (!overlay.canvas || !overlay.chart || !overlay.series || !overlay.state) return;
  const ctx = overlay.ctx;
  const W = overlay.canvas.clientWidth;
  ctx.clearRect(0, 0, W, overlay.canvas.clientHeight);
  const data = overlay.state;
  const ts = overlay.chart.timeScale();
  const xOf = (tk) => ts.timeToCoordinate(tk);
  const yOf = (p) => overlay.series.priceToCoordinate(p);

  // 画一个带透明填充的矩形, 支持上下沿坐标互换
  const box = (tk1, tk2, p1, p2, fill, stroke) => {
    const x1 = xOf(tk1), x2 = xOf(tk2);
    let y1 = yOf(p1), y2 = yOf(p2);
    if (x1 == null || x2 == null || y1 == null || y2 == null) return;
    if (y1 > y2) { const t = y1; y1 = y2; y2 = t; }
    const left = Math.min(x1, x2), width = Math.abs(x2 - x1);
    ctx.fillStyle = fill;
    ctx.fillRect(left, y1, width, y2 - y1);
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 1;
    ctx.strokeRect(left + 0.5, y1 + 0.5, width - 1, y2 - y1 - 1);
  };

  // 中枢: 半透明金色矩形 + 实线边框, 标注 ZG/ZD
  if (data.chan && data.chan.centers && layerState.center) {
    data.chan.centers.slice(-6).forEach(c => {
      const st = overlay.toKey(c.start), en = overlay.toKey(c.end);
      if (st == null || en == null || st >= en) return;
      box(st, en, c.zg, c.zd, 'rgba(210,153,34,.14)', 'rgba(224,170,50,.85)');
      const x1 = xOf(st), yTop = yOf(c.zg);
      if (x1 != null && yTop != null) {
        ctx.fillStyle = 'rgba(240,190,80,.95)';
        ctx.font = '10px sans-serif';
        ctx.fillText('中枢', x1 + 4, yTop - 4);
      }
    });
  }

  // 订单块 / 公允价值缺口: 以信号K线为起点向右延伸约 3 根K线宽度形成矩形
  if (data.smc && data.smc.signals) {
    const bars = data.bars || [];
    const barW = bars.length > 1 ? 1 : 1; // 通过相邻时间坐标估算
    const extendTo = (tk) => {
      // 向后取 3 个时间坐标作为矩形右边界
      const allTimes = (overlay.timeKeys || []);
      const i = allTimes.indexOf(tk);
      if (i < 0) return tk;
      return allTimes[Math.min(allTimes.length - 1, i + 3)];
    };
    data.smc.signals.forEach(s => {
      const tk = overlay.toKey(s.time);
      if (tk == null || !s.price2) return;
      const right = extendTo(tk);
      if (s.kind === 'OB' && layerState.ob) {
        const bull = s.direction === 'bull';
        box(tk, right, s.price, s.price2,
          bull ? 'rgba(188,140,255,.18)' : 'rgba(120,110,200,.18)',
          bull ? 'rgba(188,140,255,.9)' : 'rgba(130,120,210,.9)');
        const x1 = xOf(tk), yp = yOf(Math.max(s.price, s.price2));
        if (x1 != null && yp != null) {
          ctx.fillStyle = bull ? '#c9a2ff' : '#9a90e0';
          ctx.font = '10px sans-serif';
          ctx.fillText(bull ? 'OB多' : 'OB空', x1 + 3, yp - 4);
        }
      } else if (s.kind === 'FVG' && layerState.fvg) {
        const bull = s.direction === 'bull';
        box(tk, right, s.price, s.price2,
          bull ? 'rgba(57,197,207,.16)' : 'rgba(90,140,190,.16)',
          bull ? 'rgba(57,197,207,.9)' : 'rgba(100,150,200,.9)');
        const x1 = xOf(tk), yp = yOf(Math.max(s.price, s.price2));
        if (x1 != null && yp != null) {
          ctx.fillStyle = bull ? '#5fe0ea' : '#7aa8dc';
          ctx.font = '10px sans-serif';
          ctx.fillText(bull ? '缺口↑' : '缺口↓', x1 + 3, yp - 4);
        }
      }
    });
  }

  // 止损单聚集区: 横向半透明带。上方红=空头止损(上扫挤压), 下方绿=多头止损(下破踩踏)
  if (layerState.stops && overlay.stops) {
    const st = overlay.stops;
    const x1 = 2, x2 = W - 74, H = overlay.canvas.clientHeight;
    // 左侧文字(关键价格/蓄势区间)同时在图上时, 止损标签右移让开
    let baseX = 8;
    if (layerState.keyprice && overlay.keyprice) baseX = 116;
    if (layerState.readiness && data.readiness && data.readiness.available) baseX = 172;
    const used = [];
    st.zones.forEach(z => {
      let yTop = yOf(z.hi), yBot = yOf(z.lo);
      if (yTop == null || yBot == null) return;
      if (yTop > yBot) { const t = yTop; yTop = yBot; yBot = t; }
      if (yBot < 0 || yTop > H) return;
      const short = z.side === 'short';
      const fill = short ? 'rgba(255,91,110,.10)' : 'rgba(46,230,168,.09)';
      const line = short ? 'rgba(255,91,110,.55)' : 'rgba(46,230,168,.5)';
      const text = short ? '#ffb1ba' : '#8becc6';
      ctx.fillStyle = fill;
      ctx.fillRect(x1, yTop, x2 - x1, Math.max(2, yBot - yTop));
      ctx.save();
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = line;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x1, yTop + 0.5); ctx.lineTo(x2, yTop + 0.5);
      ctx.moveTo(x1, yBot - 0.5); ctx.lineTo(x2, yBot - 0.5);
      ctx.stroke();
      ctx.restore();
      // 右侧强度条: 越长代表触及次数/新鲜度越高
      ctx.fillStyle = line;
      ctx.fillRect(x2 - 2, yTop, 3, Math.max(2, yBot - yTop));
      // 标签: 简单纵向避让, 避免相邻带文字叠在一起
      const cy = (yTop + yBot) / 2;
      let ly = Math.max(11, Math.min(H - 4, cy + 3));
      let lx = baseX;
      let guard = 0;
      while (used.some(u => Math.abs(u.y - ly) < 11 && u.x === lx)
             && guard < 2 && lx + 110 < x2 - 90) { lx += 96; guard++; }
      used.push({ y: ly, x: lx });
      ctx.font = '9.5px sans-serif';
      const label = `${short ? '空头止损' : '多头止损'} ${z.stop.toFixed(2)} · ${z.score}`;
      const tw = ctx.measureText(label).width;
      ctx.fillStyle = 'rgba(8,13,24,.62)';
      ctx.fillRect(lx - 3, ly - 9, tw + 6, 13);
      ctx.fillStyle = text;
      ctx.fillText(label, lx, ly);
    });
  }

  // 关键价格: 枢轴点 P/R1-3/S1-3 + 前高前低 + 现价, 水平线 + 左侧标签(纵向避让)
  if (layerState.keyprice && overlay.keyprice) {
    const kp = overlay.keyprice;
    const x1 = 2, x2 = W - 74, H = overlay.canvas.clientHeight;
    const usedY = [];
    // 蓄势区间的文字也占左侧, 预填其标签高度让关键价格标签自动错开
    if (layerState.readiness && data.readiness && data.readiness.available) {
      const rd = data.readiness;
      const yHi = yOf(rd.range_high), yLo = yOf(rd.range_low);
      if (yHi != null && yLo != null) usedY.push(Math.max(12, Math.min(yHi, yLo) + 12));
      [rd.poc, rd.trigger_up, rd.trigger_down].forEach(p => {
        const yy = yOf(p);
        if (yy != null) usedY.push(Math.max(10, yy - 3));
      });
    }
    kp.lines.forEach(ln => {
      const y = yOf(ln.price);
      if (y == null || y < 0 || y > H) return;
      ctx.save();
      ctx.setLineDash(ln.kind === 'pivot' ? [] : (ln.kind === 'last' ? [6, 3] : [3, 3]));
      ctx.strokeStyle = ln.color + (ln.kind === 'pivot' ? '' : 'cc');
      ctx.lineWidth = ln.kind === 'pivot' ? 1.6 : 1;
      ctx.beginPath(); ctx.moveTo(x1, y + 0.5); ctx.lineTo(x2, y + 0.5); ctx.stroke();
      ctx.restore();
      // 标签放左侧, 纵向避让, 带半透明底避免压在K线上看不清
      let ly = Math.max(11, Math.min(H - 4, y - 4));
      let guard = 0;
      while (usedY.some(u => Math.abs(u - ly) < 12) && guard < 6) { ly += 13; guard++; }
      if (ly > H - 4) ly = Math.max(11, y + 13);
      usedY.push(ly);
      ctx.font = 'bold 9.5px sans-serif';
      const label = ln.label + ' ' + ln.price.toFixed(ln.price >= 1000 ? 1 : 2);
      const tw = ctx.measureText(label).width;
      ctx.fillStyle = 'rgba(8,13,24,.7)';
      ctx.fillRect(3, ly - 9, tw + 6, 12);
      ctx.fillStyle = ln.color;
      ctx.fillText(label, 6, ly);
    });
  }

  // 筹码峰: 横向柱状成本分布, 画在图表右侧。现价上方为套牢筹码(绿), 下方为获利筹码(红)
  if (layerState.chips && overlay.chips) {
    const chips = overlay.chips;
    const lastY = yOf(chips.lastPrice);
    const maxLen = Math.min(110, W * 0.26);
    const x0 = W - 72; // 右端起点(贴近价格轴左侧)
    for (let k = 0; k < chips.n; k++) {
      const price = chips.lo + (k + 0.5) * chips.step;
      const y = yOf(price);
      if (y == null || y < 0 || y > overlay.canvas.clientHeight) continue;
      const len = chips.max ? (chips.vals[k] / chips.max) * maxLen : 0;
      if (len < 1) continue;
      ctx.fillStyle = price >= chips.lastPrice ? 'rgba(63,185,80,.42)' : 'rgba(248,81,73,.42)';
      ctx.fillRect(x0 - len, y - 1.5, len, 3);
    }
    if (lastY != null) {
      ctx.fillStyle = 'rgba(56,189,248,.95)';
      ctx.font = '10px sans-serif';
      ctx.fillText('筹码峰', x0 - 46, 14);
      // 现价分界线
      ctx.save();
      ctx.setLineDash([3, 3]);
      ctx.strokeStyle = 'rgba(56,189,248,.5)';
      ctx.beginPath(); ctx.moveTo(x0 - maxLen, lastY); ctx.lineTo(x0, lastY); ctx.stroke();
      ctx.restore();
    }
  }

  // 蓄势区间: 日线级别箱体带 + POC + 双向触发价(中性紫/青, 不表示涨跌方向)
  if (layerState.readiness && data.readiness && data.readiness.available) {
    const rd = data.readiness;
    const x1 = 2, x2 = W - 74, H = overlay.canvas.clientHeight;
    const yHi = yOf(rd.range_high), yLo = yOf(rd.range_low);
    if (yHi != null && yLo != null) {
      const top = Math.max(0, Math.min(yHi, yLo));
      const bottom = Math.min(H, Math.max(yHi, yLo));
      if (bottom > top) {
        ctx.fillStyle = 'rgba(167,139,250,.07)';
        ctx.fillRect(x1, top, x2 - x1, bottom - top);
        ctx.save();
        ctx.setLineDash([4, 4]);
        ctx.strokeStyle = 'rgba(167,139,250,.6)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x1, yHi); ctx.lineTo(x2, yHi);
        ctx.moveTo(x1, yLo); ctx.lineTo(x2, yLo);
        ctx.stroke();
        ctx.restore();
        ctx.fillStyle = '#c9a2ff';
        ctx.font = '10px sans-serif';
        ctx.fillText(`蓄势箱体 ${rd.range_low} ~ ${rd.range_high}`, 6, Math.max(12, top + 12));
      }
    }
    const dashLine = (p, label, color) => {
      const y = yOf(p);
      if (y == null || y < 0 || y > H) return;
      ctx.save();
      ctx.setLineDash([2, 3]);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x1, y); ctx.lineTo(x2, y); ctx.stroke();
      ctx.restore();
      ctx.fillStyle = color;
      ctx.font = '9px sans-serif';
      ctx.fillText(label, 6, Math.max(10, y - 3));
    };
    if (rd.poc) dashLine(rd.poc, `POC ${rd.poc}`, 'rgba(56,189,248,.8)');
    if (rd.trigger_up) dashLine(rd.trigger_up, `上破 ${rd.trigger_up} → ${rd.target_up}`, 'rgba(196,181,253,.9)');
    if (rd.trigger_down) dashLine(rd.trigger_down, `下破 ${rd.trigger_down} → ${rd.target_down}`, 'rgba(196,181,253,.9)');
  }

  // 止损止盈方案: 点击背驰/买卖点后, 从信号K线向右延伸到图表末端画半透明区域
  if (overlay.selectedTp) {
    const tp = overlay.selectedTp;
    const x1 = xOf(tp.timeKey);
    const x2 = W - 74;
    if (x1 != null) {
      const yEntry = yOf(tp.entry), yStop = yOf(tp.stop), yTarget = yOf(tp.target);
      const drawBand = (ya, yb, fill, stroke, label, labelColor) => {
        if (ya == null || yb == null) return;
        const top = Math.max(0, Math.min(ya, yb));
        const bottom = Math.min(overlay.canvas.clientHeight, Math.max(ya, yb));
        const left = Math.min(x1, x2), width = Math.abs(x2 - x1);
        if (width <= 0 || bottom <= top) return;
        ctx.fillStyle = fill;
        ctx.fillRect(left, top, width, bottom - top);
        ctx.save();
        ctx.setLineDash([5, 4]);
        ctx.strokeStyle = stroke;
        ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(left, yb); ctx.lineTo(left + width, yb); ctx.stroke();
        ctx.restore();
        ctx.fillStyle = labelColor;
        ctx.font = 'bold 10px sans-serif';
        ctx.fillText(label, left + 4, (top + bottom) / 2 + 3);
      };
      // 止盈区(青绿) / 止损区(红), 买点止盈在上、止损在下; 卖点相反
      drawBand(yEntry, yTarget, 'rgba(56,189,248,.13)', 'rgba(56,189,248,.85)',
        `止盈 ${tp.target.toFixed(2)}`, '#7dd3fc');
      drawBand(yEntry, yStop, 'rgba(248,81,73,.13)', 'rgba(248,81,73,.85)',
        `止损 ${tp.stop.toFixed(2)}`, '#ff9b96');
      // 入场线 + 标签
      if (yEntry != null) {
        ctx.save();
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = 'rgba(255,255,255,.55)';
        ctx.beginPath(); ctx.moveTo(x1, yEntry); ctx.lineTo(x2, yEntry); ctx.stroke();
        ctx.restore();
        ctx.fillStyle = '#fff';
        ctx.font = 'bold 10px sans-serif';
        ctx.fillText(`${tp.label} 入场 ${tp.entry.toFixed(2)}`, x1 + 4, yEntry - 5);
      }
    }
  }
}

function calcMA(closes, n) {
  const out = [];
  let sum = 0;
  for (let i = 0; i < closes.length; i++) {
    sum += closes[i];
    if (i >= n) sum -= closes[i - n];
    out.push(i >= n - 1 ? sum / n : null);
  }
  return out;
}

function calcMACD(closes, fast = 12, slow = 26, signal = 9) {
  const ema = (arr, n) => {
    const k = 2 / (n + 1); const out = [];
    let prev = arr[0];
    for (let i = 0; i < arr.length; i++) { prev = i === 0 ? arr[0] : arr[i] * k + prev * (1 - k); out.push(prev); }
    return out;
  };
  const ef = ema(closes, fast), es = ema(closes, slow);
  const dif = ef.map((v, i) => v - es[i]);
  const dea = ema(dif, signal);
  const hist = dif.map((v, i) => (v - dea[i]) * 2);
  return { dif, dea, hist };
}

// 构造止损止盈方案: 优先用后端给出的结构位(stop/target), 否则用 ATR 兜底
function makeTp(signal, label, isBull, atr, toKey) {
  const entry = Number(signal.price);
  const stopDist = Math.max(atr * 1.5, entry * 0.005);   // 至少 0.5%
  const targetDist = Math.max(atr * 2.5, entry * 0.01);  // 至少 1%, 盈亏比约 1.7
  const bs = Number(signal.stop), bt = Number(signal.target);
  const stop = (bs > 0 && ((isBull && bs < entry) || (!isBull && bs > entry)))
    ? bs : (isBull ? entry - stopDist : entry + stopDist);
  const target = (bt > 0 && ((isBull && bt > entry) || (!isBull && bt < entry)))
    ? bt : (isBull ? entry + targetDist : entry - targetDist);
  return {
    label,
    entry,
    stop,
    target,
    direction: isBull ? 'bull' : 'bear',
    timeKey: toKey(signal.time),
    basis: (bs > 0 && bt > 0) ? '结构位' : 'ATR估算',
  };
}

// ATR(14): 用于止损止盈距离的波动度量
function calcATR(bars, n = 14) {
  if (!bars || bars.length < 2) return 0;
  const trs = [];
  for (let i = 1; i < bars.length; i++) {
    const h = bars[i].high, l = bars[i].low, pc = bars[i - 1].close;
    trs.push(Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc)));
  }
  const recent = trs.slice(-n);
  return recent.reduce((a, b) => a + b, 0) / recent.length;
}

// 筹码分布(成本分布): 将每根K线的成交量按其价格区间均匀分摊, 近期K线权重更高,
// 得到各价位的筹码密度, 用于绘制筹码峰。
function calcChips(bars) {
  if (!bars || bars.length < 5) return null;
  let lo = Infinity, hi = -Infinity;
  bars.forEach(b => { lo = Math.min(lo, b.low); hi = Math.max(hi, b.high); });
  if (hi <= lo) return null;
  const N = 90;
  const step = (hi - lo) / N;
  const vals = new Array(N).fill(0);
  const n = bars.length;
  bars.forEach((b, i) => {
    const vol = (b.volume || 1);
    const w = 0.4 + 0.6 * (i / (n - 1)); // 越近的K线筹码权重越高
    const k1 = Math.max(0, Math.floor((b.low - lo) / step));
    const k2 = Math.min(N - 1, Math.floor((b.high - lo) / step));
    const cnt = k2 - k1 + 1;
    for (let k = k1; k <= k2; k++) vals[k] += vol * w / cnt;
  });
  // 三点平滑让峰形更自然
  const sm = vals.map((v, k) => {
    let s = 0, c = 0;
    for (let d = -1; d <= 1; d++) { const j = k + d; if (j >= 0 && j < N) { s += vals[j]; c++; } }
    return s / c;
  });
  const max = Math.max(...sm);
  return { lo, step, n: N, vals: sm, max, lastPrice: bars[bars.length - 1].close };
}

// 止损单聚集区: 把「大家习惯放止损的位置」聚成带——近期摆动高/低点外侧、整数关口,
// 再用触及次数与新鲜度打分。不是真实挂单数据, 只说明突破后可能扫到哪一带。
function calcStopClusters(bars, period) {
  if (!bars || bars.length < 30) return null;
  const n = bars.length;
  const look = Math.min(n, period === 'daily' ? 160 : 240);
  const seg = bars.slice(n - look);
  const N = seg.length;
  const price = seg[N - 1].close;
  if (!price) return null;

  // ATR14
  let atr = 0, c = 0;
  for (let i = Math.max(1, N - 14); i < N; i++) {
    const b = seg[i], p = seg[i - 1];
    atr += Math.max(b.high - b.low, Math.abs(b.high - p.close), Math.abs(b.low - p.close));
    c++;
  }
  atr = c ? atr / c : price * 0.01;
  if (!isFinite(atr) || atr <= 0) atr = price * 0.01;

  const tol = Math.max(atr * 0.45, price * 0.0015);   // 同簇价格容差
  const w = period === 'daily' ? 2 : 3;              // 分型窗口
  const highs = [], lows = [];
  for (let i = w; i < N - w; i++) {
    let isH = true, isL = true;
    for (let d = 1; d <= w; d++) {
      if (!(seg[i].high > seg[i - d].high && seg[i].high >= seg[i + d].high)) isH = false;
      if (!(seg[i].low < seg[i - d].low && seg[i].low <= seg[i + d].low)) isL = false;
      if (!isH && !isL) break;
    }
    if (isH) highs.push({ p: seg[i].high, i });
    if (isL) lows.push({ p: seg[i].low, i });
  }

  const cluster = pts => {
    const arr = pts.slice().sort((a, b) => a.p - b.p);
    const out = [];
    let cur = null;
    arr.forEach(pt => {
      if (cur && pt.p - cur.anchor <= tol) {
        cur.items.push(pt);
        cur.sum += pt.p;
        cur.n++;
        cur.last = Math.max(cur.last, pt.i);
      } else {
        cur = { anchor: pt.p, items: [pt], sum: pt.p, n: 1, last: pt.i };
        out.push(cur);
      }
    });
    return out.map(g => ({
      price: g.sum / g.n,
      lo: Math.min(...g.items.map(x => x.p)),
      hi: Math.max(...g.items.map(x => x.p)),
      n: g.n,
      last: g.last,
    }));
  };

  const raw = [];
  const push = (g, side, isRound = false) => {
    const recency = N > 1 ? g.last / (N - 1) : 0.5;
    const touch = Math.min(1, g.n / 5);
    let score = 100 * (0.5 * touch + 0.32 * recency + 0.18 * (isRound ? 1 : 0));
    // 离现价太远的带参考价值递减(超过约 9 ATR 最多打 4.5 折)
    const dist = Math.abs(g.price - price);
    score *= Math.max(0.45, 1 - dist / (atr * 9));
    raw.push({ ...g, side, score: Math.round(Math.min(100, score)), round: isRound });
  };
  cluster(highs).forEach(g => push(g, 'short'));
  cluster(lows).forEach(g => push(g, 'long'));

  // 整数关口: 按价格量级取 1/2/5 阶梯, 附近有高低点则加权
  const nice = x => {
    const e = Math.pow(10, Math.floor(Math.log10(x)));
    const m = x / e;
    return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * e;
  };
  const step = nice(price * 0.01);
  const loB = Math.min(...seg.map(b => b.low)), hiB = Math.max(...seg.map(b => b.high));
  const pivots = highs.concat(lows);
  for (let lv = Math.ceil(loB / step) * step; lv <= hiB; lv += step) {
    if (Math.abs(lv - price) > atr * 14) continue;
    const near = pivots.filter(x => Math.abs(x.p - lv) <= tol * 1.4);
    if (!near.length) continue;
    push({
      price: lv, lo: lv, hi: lv, n: near.length,
      last: Math.max(...near.map(x => x.i)),
    }, lv >= price ? 'short' : 'long', true);
  }

  // 止损位放在关键位外侧约 0.22 ATR, 形成一带
  const halfW = Math.max(atr * 0.22, price * 0.0012);
  const zones = raw
    .map(g => {
      const off = g.price + (g.side === 'short' ? 1 : -1) * atr * 0.22;
      return {
        side: g.side, stop: off,
        lo: Math.min(g.lo, off) - halfW * 0.5,
        hi: Math.max(g.hi, off) + halfW * 0.5,
        score: Math.round(g.score), touches: g.n, round: g.round,
      };
    })
    .filter(z => z.score >= 52)
    .sort((a, b) => b.score - a.score);

  const kept = [];
  zones.forEach(z => {
    // 相邻/重叠的带只留最强的, 避免同一位置画两条
    const dup = kept.some(k => {
      if (k.side !== z.side) return false;
      const gap = Math.max(k.lo, z.lo) - Math.min(k.hi, z.hi);   // 负值=重叠
      return gap < halfW * 1.8;
    });
    if (dup) return;
    if (kept.filter(k => k.side === z.side).length >= 2) return;   // 每侧最多 2 条, 图面更干净
    if (kept.length >= 4) return;
    kept.push(z);
  });
  kept.sort((a, b) => b.lo - a.lo);
  return { atr, tol, zones: kept };
}

// 关键价格指标: 经典枢轴点(Pivot Points) + 现价参照 + 近端摆动前高/前低。
// 枢轴点用「上一根已完结K线」的高/低/收推算本周期 P 中枢、R1-3 阻力、S1-3 支撑,
// 是全球交易员通用的计划性参考位(不预测方向)。分钟图同样基于上一根K线, 供日内参考。
function calcKeyPrices(bars, period) {
  if (!bars || bars.length < 6) return null;
  const n = bars.length;
  const base = bars[n - 2] || bars[n - 1];
  const H = Number(base.high), L = Number(base.low), C = Number(base.close);
  const price = Number(bars[n - 1].close);
  if (![H, L, C, price].every(x => isFinite(x) && x > 0) || H <= L) return null;
  const P = (H + L + C) / 3;
  const range = H - L;
  const raw = [
    { price: H + 2 * (P - L), label: 'R3', color: '#dc2626', kind: 'res' },
    { price: P + range,       label: 'R2', color: '#f87171', kind: 'res' },
    { price: 2 * P - L,       label: 'R1', color: '#fb7185', kind: 'res' },
    { price: P,               label: '枢轴 P', color: '#f5c542', kind: 'pivot' },
    { price: 2 * P - H,       label: 'S1', color: '#34d399', kind: 'sup' },
    { price: P - range,       label: 'S2', color: '#2dd4a7', kind: 'sup' },
    { price: L - 2 * (H - P), label: 'S3', color: '#059669', kind: 'sup' },
  ];
  // 近端摆动前高/前低: 离现价最近、且不与枢轴点重合的各取一个
  const w = period === 'daily' ? 3 : 4;
  let hi = null, lo = null;
  for (let i = w; i < n - w; i++) {
    let isH = true, isL = true;
    for (let d = 1; d <= w; d++) {
      if (!(bars[i].high > bars[i - d].high && bars[i].high >= bars[i + d].high)) isH = false;
      if (!(bars[i].low < bars[i - d].low && bars[i].low <= bars[i + d].low)) isL = false;
      if (!isH && !isL) break;
    }
    if (isH && bars[i].high > price && (!hi || bars[i].high < hi.price)) hi = { price: bars[i].high };
    if (isL && bars[i].low < price && (!lo || bars[i].low > lo.price)) lo = { price: bars[i].low };
  }
  const tol = price * 0.0035;
  const addPivot = (pt, label, color, kind) => {
    if (pt && !raw.some(x => Math.abs(x.price - pt.price) < tol)) {
      raw.push({ price: pt.price, label, color, kind });
    }
  };
  addPivot(hi, '前高', '#c9a2ff', 'high');
  addPivot(lo, '前低', '#7dd3fc', 'low');
  raw.push({ price, label: '现价', color: '#e2e8f0', kind: 'last' });
  const lines = raw.filter(x => isFinite(x.price) && x.price > 0).sort((a, b) => b.price - a.price);
  return { lines, price, pivot: P };
}

function renderChart(data) {
  const container = $('chart');
  const toKey = makeTimeConverter(data.period);
  if (state.chart) {
    state.chart.remove();
    state.chart = null;
  }
  // 高度: 主图 + 持仓量副图 + MACD副图
  const showVol = layerState.volume;
  const showHold = layerState.hold && data.bars.some(b => b.hold);
  const showMacd = layerState.macd;
  const baseH = window.innerWidth <= 640 ? 340 : 440;
  const totalH = baseH + (showHold ? 90 : 0) + (showMacd ? 130 : 0);
  const chart = createChart(container, {
    width: container.clientWidth,
    height: totalH,
    layout: {
      background: { type: ColorType.Solid, color: '#0d1424' },
      textColor: '#93a4c4',
      fontSize: 11,
    },
    grid: {
      vertLines: { color: 'rgba(99,132,196,.08)' },
      horzLines: { color: 'rgba(99,132,196,.08)' },
    },
    rightPriceScale: { borderColor: 'rgba(99,132,196,.22)' },
    timeScale: {
      borderColor: 'rgba(99,132,196,.22)',
      timeVisible: data.period !== 'daily',   // 分钟线显示时分, 日线显示日期
      secondsVisible: false,
      rightOffset: 4,
      barSpacing: 7,
      minBarSpacing: 2,
    },
    crosshair: {
      vertLine: { color: '#58a6ff', width: 1, style: 3 },
      horzLine: { color: '#58a6ff', width: 1, style: 3 },
    },
    handleScale: { axisPressedMouseMove: true },
  });
  state.chart = chart;

  const candleSeries = chart.addCandlestickSeries({
    upColor: '#f85149', downColor: '#3fb950',
    borderUpColor: '#f85149', borderDownColor: '#3fb950',
    wickUpColor: '#f85149', wickDownColor: '#3fb950',
    priceLineColor: '#38bdf8',
  });
  state.candleSeries = candleSeries;

  // 副图用独立 priceScale + scaleMargins 划分垂直区域 (v4 无 pane 概念)
  // 主图 K线占上方, 成交量贴主图底部, 持仓量与 MACD 依次向下
  const hasSub = (showHold ? 1 : 0) + (showMacd ? 1 : 0);
  const mainBottom = hasSub === 2 ? 0.42 : (hasSub === 1 ? 0.28 : (showVol ? 0.18 : 0.04));
  chart.priceScale('right').applyOptions({ scaleMargins: { top: 0.04, bottom: mainBottom } });

  const volumeSeries = showVol ? chart.addHistogramSeries({
    priceFormat: { type: 'volume' }, priceScaleId: '',
  }) : null;
  if (showVol) chart.priceScale('').applyOptions({ scaleMargins: { top: 1 - mainBottom - 0.14, bottom: mainBottom - 0.02 } });

  // 数据转换
  const candleData = [], volumeData = [], holdData = [], closes = [];
  data.bars.forEach(b => {
    const timeKey = toKey(b.time);
    if (timeKey == null) return;
    candleData.push({ time: timeKey, open: b.open, high: b.high, low: b.low, close: b.close });
    volumeData.push({
      time: timeKey, value: b.volume,
      color: b.close >= b.open ? 'rgba(248,81,73,.4)' : 'rgba(63,185,80,.4)',
    });
    holdData.push({ time: timeKey, value: b.hold || 0, color: 'rgba(99,132,196,.5)' });
    closes.push(b.close);
  });
  candleSeries.setData(candleData);
  if (volumeSeries) volumeSeries.setData(volumeData);
  const barTimeSet = new Set(candleData.map(b => b.time));

  // ===== 均线 MA (主图叠加, 不在坐标轴上显示数值提示, 颜色对照见图例) =====
  if (layerState.ma) {
    MA_LINES.forEach(([n, color]) => {
      const ma = calcMA(closes, n);
      const s = chart.addLineSeries({
        color, lineWidth: 1,
        priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
      });
      s.setData(candleData.map((b, i) => ({ time: b.time, value: ma[i] })).filter(x => x.value != null));
    });
  }

  // ===== 关键价格标识 (常显): 最近支撑位 / 阻力位 =====
  const kl = data.smc && data.smc.key_levels;
  if (kl) {
    if (kl.nearest_resistance) {
      candleSeries.createPriceLine({
        price: kl.nearest_resistance, color: 'rgba(248,81,73,.75)',
        lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: '阻力 ',
      });
    }
    if (kl.nearest_support) {
      candleSeries.createPriceLine({
        price: kl.nearest_support, color: 'rgba(63,185,80,.75)',
        lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: '支撑 ',
      });
    }
  }

  // ===== 持仓量副图 =====
  if (showHold) {
    const hs = chart.addHistogramSeries({ priceFormat: { type: 'volume' }, priceScaleId: 'hold' });
    hs.setData(holdData);
    const holdTop = showMacd ? 0.60 : 0.74;
    chart.priceScale('hold').applyOptions({ scaleMargins: { top: holdTop, bottom: showMacd ? 0.26 : 0.12 } });
  }

  // ===== MACD 副图 =====
  if (showMacd) {
    const macd = calcMACD(closes);
    const difS = chart.addLineSeries({ color: '#f5c542', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, priceScaleId: 'macd' });
    const deaS = chart.addLineSeries({ color: '#38bdf8', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, priceScaleId: 'macd' });
    const histS = chart.addHistogramSeries({ priceScaleId: 'macd' });
    difS.setData(candleData.map((b, i) => ({ time: b.time, value: macd.dif[i] })));
    deaS.setData(candleData.map((b, i) => ({ time: b.time, value: macd.dea[i] })));
    histS.setData(candleData.map((b, i) => ({ time: b.time, value: macd.hist[i], color: macd.hist[i] >= 0 ? 'rgba(248,81,73,.6)' : 'rgba(63,185,80,.6)' })));
    chart.priceScale('macd').applyOptions({ scaleMargins: { top: 0.86, bottom: 0.02 } });
  }

  // ===== 信号标注 =====
  const markers = [];
  // 同一根K线同一侧若多个信号重叠, 只保留优先级最高的, 避免文字堆叠看不清
  const markerPri = (text) =>
    /买|卖/.test(text) ? 6 : text.startsWith('CHoCH') ? 5 : text.startsWith('BOS') ? 4
    : text.includes('扫单') ? 3 : text.includes('背驰') ? 3 : text.includes('流动性') ? 2 : 1;
  // 三档强度可视化: 强=饱和亮色+放大, 中=正常, 弱=半透明; 有文字的再加"强/中/弱"标签
  const S_LABEL = { 3: '强', 2: '中', 1: '弱' };
  const alphaColor = (hex, s) => {
    const a = s >= 3 ? 1 : s === 2 ? 0.82 : 0.5;
    if (hex.startsWith('rgba')) return hex.replace(/[\d.]+\)$/, a + ')');
    if (hex.startsWith('#')) {
      const h = hex.slice(1);
      const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
      return `rgba(${r},${g},${b},${a})`;
    }
    return hex;
  };
  const addMarker = (time, position, color, shape, text, size = 1, id = null, strength = null) => {
    const timeKey = toKey(time);
    if (timeKey == null || !barTimeSet.has(timeKey)) return;
    if (strength != null) {
      color = alphaColor(color, strength);
      if (text) text = `${text}·${S_LABEL[strength] || ''}`;
      if (size === 1 && strength >= 3) size = 2; // 强信号放大更醒目
    }
    const pri = markerPri(text);
    const exist = markers.find(m => m.time === timeKey && m.position === position);
    if (exist) {
      if (pri > exist._pri) {
        Object.assign(exist, { color, shape, text, size, _pri: pri, id });
      }
      return;
    }
    const m = { time: timeKey, position, color, shape, text, size, _pri: pri };
    if (id) m.id = id;
    markers.push(m);
  };
  const bullC = '#f85149', bearC = '#3fb950';

  // 计算 ATR 用于止损止盈距离
  const atr = calcATR(data.bars, 14);
  overlay.tpPoints = {};
  overlay.selectedTp = null;
  let tpMarkerId = 0;

  if (data.smc && data.smc.signals) {
    data.smc.signals.forEach(s => {
      if (s.kind === 'CHoCH' && layerState.choch) {
        // CHoCH: 市场性格转变, 用醒目菱形 + 文字标识, 可点击看止盈止损
        const up = s.direction === 'bull';
        const txt = up ? 'CHoCH转多↑' : 'CHoCH转空↓';
        const id = `tp${tpMarkerId++}`;
        addMarker(s.time, up ? 'belowBar' : 'aboveBar',
          '#ffd93d', 'diamond', txt, 2, id, 3);
        overlay.tpPoints[id] = makeTp(s, txt, up, atr, toKey);
      } else if (s.kind === 'BOS' && layerState.bos) {
        const up = s.direction === 'bull';
        const txt = up ? 'BOS↑' : 'BOS↓';
        addMarker(s.time, up ? 'belowBar' : 'aboveBar',
          up ? bullC : bearC, up ? 'arrowUp' : 'arrowDown', txt, 1, null, s.strength || 2);
      } else if (s.kind === '买卖点' && layerState.smctp) {
        // SMC 买卖点: 可点击显示止损止盈区域
        const up = s.direction === 'bull';
        const txt = s.label || (up ? 'SMC买点' : 'SMC卖点');
        const id = `tp${tpMarkerId++}`;
        addMarker(s.time, up ? 'belowBar' : 'aboveBar', up ? bullC : bearC,
          up ? 'arrowUp' : 'arrowDown', txt, 2, id, s.strength || 2);
        overlay.tpPoints[id] = makeTp(s, txt, up, atr, toKey);
      } else if (s.kind === 'SWEEP' && layerState.liquidity) {
        const up = s.direction === 'bull';
        addMarker(s.time, up ? 'belowBar' : 'aboveBar',
          '#d29922', up ? 'arrowUp' : 'arrowDown', up ? '扫单↑' : '扫单↓', 1, null, s.strength || 2);
      } else if (s.kind === 'LIQUIDITY' && layerState.liquidity) {
        addMarker(s.time, s.direction === 'bull' ? 'belowBar' : 'aboveBar',
          'rgba(210,153,34,.8)', s.direction === 'bull' ? 'arrowUp' : 'arrowDown', '流动性', 1, null, s.strength || 1);
      }
      // OB / FVG 改由 canvas 覆盖层画半透明矩形, 此处不再画细线
    });
  }
  if (data.chan && data.chan.signals) {
    data.chan.signals.forEach(s => {
      if (s.kind === '背驰' && layerState.divergence) {
        // 后端 bull=下跌背驰(底背驰), bear=上涨背驰(顶背驰)
        const up = s.direction === 'bull';
        const txt = up ? '底背驰' : '顶背驰';
        const id = `tp${tpMarkerId++}`;
        addMarker(s.time, up ? 'belowBar' : 'aboveBar', '#bc8cff', 'circle', txt, 2, id, s.strength || 2);
        overlay.tpPoints[id] = makeTp(s, txt, up, atr, toKey);
      } else if (s.kind === '买卖点' && layerState.divergence) {
        const up = s.direction === 'bull';
        const txt = s.label || (up ? '买点' : '卖点');
        const id = `tp${tpMarkerId++}`;
        addMarker(s.time, up ? 'belowBar' : 'aboveBar', up ? bullC : bearC,
          up ? 'arrowUp' : 'arrowDown', txt, 2, id, s.strength || 2);
        overlay.tpPoints[id] = makeTp(s, txt, up, atr, toKey);
      } else if (s.kind === '分型' && layerState.fractal) {
        // 分型文字为空, 仅用颜色深浅表达强度(不显示文字)
        addMarker(s.time, s.direction === 'bull' ? 'belowBar' : 'aboveBar',
          s.direction === 'bull' ? '#f85149' : '#3fb950',
          s.direction === 'bull' ? 'arrowUp' : 'arrowDown', '', 1, null, s.strength || 1);
      }
    });
    // 中枢改由 canvas 覆盖层画半透明矩形
  }

  markers.sort((a, b) => a.time < b.time ? -1 : 1);
  candleSeries.setMarkers(markers.map(({ _pri, ...m }) => m));

  // 默认只显示最近约90根, 支持横向拖动/缩放查看更早的K线 (不一次性塞满)
  const VIEW_BARS = 90;
  chart.timeScale().setVisibleLogicalRange({
    from: Math.max(0, candleData.length - VIEW_BARS),
    to: candleData.length + 4,
  });

  // 初始化覆盖层并绘制半透明矩形(中枢/订单块/缺口)与筹码峰
  ensureOverlay(container);
  sizeOverlay(container, chart);
  overlay.chart = chart;
  overlay.series = candleSeries;
  overlay.toKey = toKey;
  overlay.state = data;
  overlay.timeKeys = candleData.map(b => b.time);
  overlay.chips = layerState.chips ? calcChips(data.bars) : null;
  overlay.stops = layerState.stops ? calcStopClusters(data.bars, data.period) : null;
  overlay.keyprice = layerState.keyprice ? calcKeyPrices(data.bars, data.period) : null;
  paintOverlay();
  // 缩放/平移时矩形随坐标重绘
  chart.timeScale().subscribeVisibleLogicalRangeChange(paintOverlay);
  chart.timeScale().subscribeVisibleTimeRangeChange(paintOverlay);

  // 点击背驰/买卖点 marker: 弹出止损止盈区域; 点击空白清除
  // 用具名函数便于复用与测试
  handleChartClick = (param) => {
    const id = param && param.hoveredMarkerId;
    let picked = id && overlay.tpPoints[id] ? overlay.tpPoints[id] : null;
    // 兜底: 没直接点中 marker 时, 吸附到点击位置最近的买卖点(45px内)
    if (!picked && param && param.point) {
      const ts = chart.timeScale();
      let best = null, bestDist = 45;
      Object.values(overlay.tpPoints).forEach(tp => {
        const x = ts.timeToCoordinate(tp.timeKey);
        const y = overlay.series.priceToCoordinate(tp.entry);
        if (x == null || y == null) return;
        const d = Math.hypot(x - param.point.x, y - param.point.y);
        if (d < bestDist) { bestDist = d; best = tp; }
      });
      picked = best;
    }
    overlay.selectedTp = picked;
    if (picked) {
      toast(`${picked.label} · 止损 ${picked.stop.toFixed(2)} / 止盈 ${picked.target.toFixed(2)}（${picked.basis || 'ATR估算'}）`);
    }
    paintOverlay();
  };
  chart.subscribeClick(handleChartClick);
}

// ==================== 分析结果面板 ====================
function biasBadge(bias, score) {
  const cls = bias === '偏多' ? 'bias-bull' : (bias === '偏空' ? 'bias-bear' : 'bias-neutral');
  return `<span class="bias-badge ${cls}">${bias}</span> <span class="bias-score">净评分 ${score > 0 ? '+' : ''}${score}</span>`;
}

function renderAnalysis(data) {
  // 综合研判
  const cb = $('combinedBody');
  if (data.combined) {
    const c = data.combined;
    cb.innerHTML = `
      ${biasBadge(c.bias, c.score)}
      <div class="summary-text">${c.advice}</div>
      <div class="key-levels">
        <div style="color:var(--text2);margin-bottom:6px;font-weight:600">体系共振</div>
        <div class="kv"><span>SMC 结论</span><span>${c.smc_bias}</span></div>
        <div class="kv"><span>缠论结论</span><span>${c.chan_bias}</span></div>
        ${c.key_levels && c.key_levels.last_price ? `
          <div class="kv"><span>最新价</span><span>${c.key_levels.last_price}</span></div>
          <div class="kv"><span>最近支撑</span><span>${c.key_levels.nearest_support || '—'}</span></div>
          <div class="kv"><span>最近阻力</span><span>${c.key_levels.nearest_resistance || '—'}</span></div>
        ` : ''}
      </div>
    `;
  } else {
    cb.innerHTML = '<div class="empty-hint">未启用综合研判</div>';
  }
  const cc = data.combined;
  setChip('combinedChip', cc ? (cc.bias || '中性') : '', cc && cc.bias === '偏多' ? 'up' : cc && cc.bias === '偏空' ? 'down' : (cc ? 'flat' : ''));

  // SMC
  const sb = $('smcBody');
  if (data.smc) {
    const s = data.smc;
    const chips = Object.entries(s.counts || {}).map(([k, v]) => `<span class="count-chip">${k} <b>${v}</b></span>`).join('');
    sb.innerHTML = `${biasBadge(s.bias, s.score)}
      <div class="summary-text">${s.summary}</div>
      <div class="count-row">${chips}</div>`;
    setChip('smcChip', s.bias || '中性', s.bias === '偏多' ? 'up' : s.bias === '偏空' ? 'down' : 'flat');
  } else {
    sb.innerHTML = '<div class="empty-hint">未启用 SMC 分析</div>';
    setChip('smcChip', '', 'flat');
  }

  // 缠论
  const cb2 = $('chanBody');
  if (data.chan) {
    const c = data.chan;
    const chips = Object.entries(c.counts || {}).map(([k, v]) => `<span class="count-chip">${k} <b>${v}</b></span>`).join('');
    const centers = c.centers && c.centers.length ? `
      <div class="key-levels">
        <div style="color:var(--text2);margin-bottom:6px;font-weight:600">最近中枢</div>
        ${c.centers.slice(-2).reverse().map(ct => `
          <div class="kv"><span>${ct.start} ~ ${ct.end}</span><span>[${ct.zd}, ${ct.zg}]</span></div>
        `).join('')}
      </div>` : '';
    cb2.innerHTML = `${biasBadge(c.bias, c.score)}
      <div class="summary-text">${c.summary}</div>
      <div class="count-row">${chips}</div>${centers}`;
    setChip('chanChip', c.bias || '中性', c.bias === '偏多' ? 'up' : c.bias === '偏空' ? 'down' : 'flat');
  } else {
    cb2.innerHTML = '<div class="empty-hint">未启用缠论分析</div>';
    setChip('chanChip', '', 'flat');
  }
}

// ==================== 信号列表 ====================
document.querySelectorAll('#signalFilter button').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#signalFilter button').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    state.signalFilter = btn.dataset.filter;
    if (state.currentAnalysis) renderSignals(state.currentAnalysis);
  });
});

function renderSignals(data) {
  let allSignals = [];
  if (data.smc && data.smc.signals) {
    allSignals = allSignals.concat(data.smc.signals.map(s => ({ ...s, source: 'SMC' })));
  }
  if (data.chan && data.chan.signals) {
    allSignals = allSignals.concat(data.chan.signals.map(s => ({ ...s, source: '缠论' })));
  }
  // 数量统计: 全部 / 看多 / 看空
  const cntAll = allSignals.length;
  const cntBull = allSignals.filter(s => s.direction === 'bull').length;
  const cntBear = allSignals.filter(s => s.direction === 'bear').length;
  $('signalTotal').textContent = `共 ${cntAll}`;
  if (!cntAll) setChip('signalChip', '无信号', 'flat');
  else if (cntBull > cntBear) setChip('signalChip', `偏多 ${cntBull}`, 'up');
  else if (cntBear > cntBull) setChip('signalChip', `偏空 ${cntBear}`, 'down');
  else setChip('signalChip', '多空均衡', 'warn');
  document.querySelector('#signalFilter b[data-count="all"]').textContent = cntAll;
  document.querySelector('#signalFilter b[data-count="bull"]').textContent = cntBull;
  document.querySelector('#signalFilter b[data-count="bear"]').textContent = cntBear;
  // 过滤
  let signals = state.signalFilter === 'all' ? allSignals.slice()
    : allSignals.filter(s => s.direction === state.signalFilter);
  // 按时间倒序, 取最近40条
  signals.sort((a, b) => a.time < b.time ? 1 : -1);
  signals = signals.slice(0, 40);
  const tbody = document.querySelector('#signalsTable tbody');
  if (!signals.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty-hint">暂无信号</td></tr>';
    return;
  }
  const strengthHtml = (n) => `<span class="strength">${[1,2,3].map(i => `<i class="${i <= n ? 'on' : ''}"></i>`).join('')}</span>`;
  tbody.innerHTML = signals.map(s => `
    <tr>
      <td>${s.time}</td>
      <td>${s.source === 'SMC' ? '' : '<span style="color:var(--purple)">[缠]</span> '}${s.kind || ''}</td>
      <td class="${s.direction === 'bull' ? 'dir-bull' : s.direction === 'bear' ? 'dir-bear' : ''}">
        ${s.direction === 'bull' ? '看多 ↑' : s.direction === 'bear' ? '看空 ↓' : '中性'}
      </td>
      <td>${typeof s.price === 'number' ? s.price.toFixed(2) : s.price}</td>
      <td>${strengthHtml(s.strength || 1)}</td>
      <td style="color:var(--text2)">${s.label || s.detail || ''}</td>
    </tr>
  `).join('');
}

// ==================== 走势分析页: 板块折叠 ====================
// 每个分析面板可点击标题折叠/展开, 状态存 localStorage; 顶部按钮一键切换全部。
const FOLD_KEY = 'futures_card_fold_v1';
function getFoldState() {
  try { const o = JSON.parse(localStorage.getItem(FOLD_KEY) || '{}'); return (o && typeof o === 'object') ? o : {}; }
  catch (e) { return {}; }
}
function saveFoldState(s) { try { localStorage.setItem(FOLD_KEY, JSON.stringify(s)); } catch (e) {} }
// 图标按钮 loading 状态: 只切换 class, 不覆盖图标
function setBtnLoading(btn, on) {
  if (!btn) return;
  btn.disabled = !!on;
  btn.classList.toggle('loading', !!on);
}

// 设置卡片头部状态徽章: tone ∈ up(红/多/强) down(绿/空/弱) warn(黄/警示) info(蓝/信息) flat(灰/中性)
function setChip(id, text, tone) {
  // 总闸: 采集 12 个模块的方向投票(chip 状态)
  const gm = typeof GATE_CHIPS !== 'undefined' ? GATE_CHIPS[id] : null;
  if (gm) {
    state.gateVotes = state.gateVotes || {};
    state.gateVotes[gm] = { text: text || '', tone: tone || 'flat' };
    if (typeof scheduleGateRender === 'function') scheduleGateRender();
    if (typeof scheduleDecisionRefresh === 'function') scheduleDecisionRefresh();
  }
  const el = $(id);
  if (!el) return;
  if (!text) { el.textContent = ''; el.className = 'hd-chip'; return; }
  el.textContent = text;
  el.className = 'hd-chip ' + (['up','down','warn','info','flat'].indexOf(tone) >= 0 ? tone : 'flat');
}

// ==================== 总闸: 12 模块方向 → 唯一结论 + 参与模块 + 冲突项 ====================
// chip id -> 模块 key; 顺序即展示顺序
var GATE_CHIPS = {
  smcChip: 'smc', chanChip: 'chan', macroChip: 'macro', gapChip: 'gap',
  burstChip: 'burst', resonanceChip: 'resonance', intradayChip: 'intraday', historyChip: 'history',
  sessionChip: 'session', readinessChip: 'readiness', fundChip: 'fund', optChip: 'opt',
};
const GATE_MODULES = [
  ['smc', 'SMC 结构'], ['chan', '缠论结构'], ['macro', '宏观基本面'], ['gap', '缝隙动能'],
  ['burst', '交易突变'], ['resonance', '多周期共振'], ['intraday', '今日走势复盘'], ['history', '历史相似走势'],
  ['session', '时段规律'], ['readiness', '蓄势观察'], ['fund', '品种基本面'], ['opt', '期权定价'],
];
const GATE_DIR_TAG = { up: '偏多', down: '偏空', flat: '中性', unclear: '方向不清', na: '未加载' };
// 方向判定: 蓄势观察(只描状态不判方向) 与 期权定价(IV 贵/便宜非价格方向) 恒为「方向不清」
const _gateDirOf = (key, tone, text) => {
  if (!text) return 'na';
  if (key === 'readiness' || key === 'opt') return 'unclear';
  if (tone === 'up') return 'up';
  if (tone === 'down') return 'down';
  if (tone === 'warn') return 'unclear';
  return 'flat';
};
let __gateRaf = 0;
function scheduleGateRender() {
  if (__gateRaf) return;
  __gateRaf = requestAnimationFrame(() => { __gateRaf = 0; renderGate(); });
}
// 趋势效率 / 噪音度（考夫曼效率比 ER = 净位移 ÷ 累计路程）：通用降噪解读，不新增买卖信号
function efficiencyHtml(eff) {
  if (!eff || !eff.available) return '';
  const row = (label, d) => {
    if (!d || d.er == null) return '';
    const pct = Math.round(d.er * 100);
    const col = d.er >= 0.45 ? '#38bdf8' : d.er >= 0.28 ? '#fbbf24' : '#94a3b8';
    const net = d.net_pct > 0 ? '净涨' : d.net_pct < 0 ? '净跌' : '净平';
    return `<div class="eff-row">
      <span class="eff-lb">${label}</span>
      <span class="eff-bar" title="效率比 ${pct}% · 噪音度 ${d.noise}%"><i style="width:${pct}%;background:${col}"></i></span>
      <b style="color:${col}">${pct}%</b>
      <em class="eff-tag">${_hesc(d.tag)}</em>
      <small>${net} ${Math.abs(d.net_pct).toFixed(1)}% · 走 ${d.path_pct.toFixed(1)}%</small>
    </div>`;
  };
  return `<div class="eff-box" title="${_hesc(eff.method || '')}">
    <div class="eff-head">趋势效率 / 噪音度 <span>净位移 ÷ 累计路程 · 越满越单边，越空越磨蹭</span></div>
    <div class="eff-rows">${row('10日', eff.d10)}${row('20日', eff.d20)}</div>
    <div class="eff-note">${_hesc(eff.note || '')}</div>
  </div>`;
}
function renderEffStrip(eff) {
  const strip = $('effStrip');
  if (strip) strip.innerHTML = efficiencyHtml(eff);
}
// 推进效率 / 吸收预警（分钟线估算代理，非逐笔订单流）
function absorptionHtml(ab) {
  if (!ab || !ab.available) return '';
  const tone = ab.level === 'strong' ? 'abs-strong' : ab.level === 'mild' ? 'abs-mild' : 'abs-none';
  const effPct = Math.max(0, Math.min(100, Math.round((ab.eff_ratio || 0) * 100)));
  const volPct = Math.max(0, Math.min(100, Math.round((ab.vol_ratio || 0) * 100)));
  return `<div class="eff-box abs-box ${tone}" title="${_hesc(ab.method || '')}">
    <div class="eff-head">推进效率 / 吸收预警 <span>分钟线估算代理 · 非逐笔订单流</span></div>
    <div class="eff-rows">
      <div class="eff-row"><span class="eff-lb">推进</span><span class="eff-bar"><i style="width:${effPct}%;background:${ab.absorbed ? '#fbbf24' : '#38bdf8'}"></i></span><b>${(ab.eff_ratio || 0).toFixed(2)}×</b><em class="eff-tag">后6根 / 前6根</em></div>
      <div class="eff-row"><span class="eff-lb">量能</span><span class="eff-bar"><i style="width:${volPct}%;background:#a78bfa"></i></span><b>${(ab.vol_ratio || 0).toFixed(2)}×</b><em class="eff-tag">放量滞涨 ${ab.stall_count}/10</em></div>
    </div>
    <div class="eff-note">${_hesc(ab.note || '')}</div>
  </div>`;
}
// 建仓段（日线估算代理）: 增仓上涨波段 + 成本线 + 现价位置 + 高位套牢盘
function accumulationHtml(acc) {
  if (!acc || !acc.available) return '';
  const n = v => { const x = Number(v); if (!isFinite(x)) return '—'; return Math.abs(x) >= 1000 ? String(Math.round(x)) : String(Math.round(x * 100) / 100); };
  const low = Number(acc.low), high = Number(acc.high), cost = Number(acc.cost), price = Number(acc.price);
  const W = 340, H = 82, padX = 10;
  const mn = Math.min(low, cost, price), mx = Math.max(high, cost, price);
  const pad = (mx - mn || 1) * 0.05;
  const xOf = v => padX + (v - (mn - pad)) / ((mx + pad) - (mn - pad)) * (W - padX * 2);
  const xl = xOf(low), xh = xOf(high), xc = xOf(cost), xp = xOf(price);
  const distCol = acc.from_high_pct < 0 ? '#34d399' : acc.from_high_pct > 0 ? '#ff7b72' : '#94a3b8';
  const vsCol = acc.vs_cost_pct < 0 ? '#34d399' : '#ff7b72';
  const bandY = 26, bandH = 16;
  const svg = `<svg class="acc-map" viewBox="0 0 ${W} ${H}" role="img" aria-label="建仓段成本区间示意">
    <text x="${padX}" y="12" fill="#cbd5e1" font-size="9" font-family="sans-serif">建仓区 ${n(low)} ~ ${n(high)}</text>
    <text x="${W - padX}" y="12" text-anchor="end" fill="${distCol}" font-size="9.5" font-weight="700" font-family="sans-serif">距高点 ${acc.from_high_pct > 0 ? '+' : ''}${acc.from_high_pct.toFixed(1)}%</text>
    <rect x="${xl.toFixed(1)}" y="${bandY}" width="${Math.max(3, xh - xl).toFixed(1)}" height="${bandH}" rx="3" fill="rgba(251,191,36,.15)" stroke="#fbbf24" stroke-width=".9"/>
    <line x1="${xc.toFixed(1)}" y1="${bandY - 4}" x2="${xc.toFixed(1)}" y2="${bandY + bandH + 4}" stroke="#fbbf24" stroke-width="1.1" stroke-dasharray="2 2"/>
    <text x="${Math.max(padX + 28, Math.min(W - padX - 28, xc)).toFixed(1)}" y="58" text-anchor="middle" fill="#fbbf24" font-size="9" font-weight="600" font-family="sans-serif">成本 ${n(cost)}</text>
    <path d="M${xp.toFixed(1)} 18 l4.5 6 h-9 z" fill="#58a6ff"/>
    <line x1="${xp.toFixed(1)}" y1="${bandY}" x2="${xp.toFixed(1)}" y2="${bandY + bandH}" stroke="rgba(88,166,255,.6)" stroke-width="1" stroke-dasharray="1.5 2"/>
    <text x="${Math.max(padX + 42, Math.min(W - padX - 42, xp)).toFixed(1)}" y="72" text-anchor="middle" fill="#7cc4ff" font-size="9.5" font-weight="700" font-family="sans-serif">现价 ${n(price)} · ${acc.vs_cost_pct > 0 ? '+' : ''}${acc.vs_cost_pct.toFixed(1)}%</text>
  </svg>`;
  return `<div class="eff-box acc-box acc-${_hesc(acc.status)}" title="${_hesc(acc.note || '')}">
    <div class="eff-head">建仓段（估算） <span>增仓上涨波段 · 成本=段内成交均价 · 不参与打分</span></div>
    <div class="acc-kpi">
      <span>${_hesc(String(acc.start).slice(5))} → ${_hesc(String(acc.end).slice(5))} · ${acc.bars} 根</span>
      <span>涨 <b>+${Number(acc.gain_pct).toFixed(1)}%</b> · 持仓 <b>${acc.oi_pct > 0 ? '+' : ''}${Number(acc.oi_pct).toFixed(1)}%</b> · 量能 <b>${Number(acc.vol_ratio || 0).toFixed(2)}×</b></span>
    </div>
    ${svg}
    <div class="acc-foot">
      <span class="acc-tag acc-${_hesc(acc.status)}">${_hesc(acc.status_cn)}</span>
      <span>高位套牢盘 <b>${Number(acc.trap_pct || 0).toFixed(0)}%</b><small>近60根换手在现价上方</small></span>
    </div>
    <div class="eff-note">${_hesc(acc.note || '')}</div>
  </div>`;
}
// 边界试探三分法：吃掉 / 挡住 / 撤掉（日线 OHLCV 估算代理）
function probeTrichotomyHtml(t) {
  if (!t || !t.available) return '';
  const cell = (cls, name, n) => `<span class="tri-cell ${cls}"><b>${n}</b>${name}</span>`;
  return `<div class="eff-box tri-box" title="${_hesc(t.method || '')}">
    <div class="eff-head">边界三分法 · 吃掉 / 挡住 / 撤掉 <span>日线估算代理 · 不参与打分</span></div>
    <div class="tri-cells">
      ${cell('tri-eat', '吃掉·击穿', t.eaten)}
      ${cell('tri-block', '挡住·有量挡回', t.blocked)}
      ${cell('tri-pull', '撤掉·无量假碰', t.pulled)}
    </div>
    <div class="eff-note">${_hesc(t.note || '')}</div>
  </div>`;
}
function renderGate(pendingText) {
  const body = $('gateBody'), vd = $('gateVerdict'), sub = $('gateSub');
  if (!body) return;
  const votes = state.gateVotes || {};
  const mods = GATE_MODULES.map(([key, name]) => {
    const v = votes[key] || {};
    return { key, name, text: v.text || '', tone: v.tone || 'flat', dir: _gateDirOf(key, v.tone || 'flat', v.text || '') };
  });
  const loaded = mods.filter(m => m.dir !== 'na');
  const ups = loaded.filter(m => m.dir === 'up');
  const downs = loaded.filter(m => m.dir === 'down');
  const flats = loaded.filter(m => m.dir === 'flat');
  const unclears = loaded.filter(m => m.dir === 'unclear');
  const names = arr => arr.map(m => m.name).join('、');

  // ① 唯一结论(总闸规则): 多空对撞→观望; 单边≥2且方向不清少→偏多/偏空; 方向不清过多→降级
  let verdict = pendingText || '等待分析', vcls = 'flat', note = '';
  if (!pendingText) {
    if (!loaded.length) { verdict = '等待分析'; }
    else if (ups.length && downs.length) { verdict = '观望 · 多空冲突'; vcls = 'warn'; note = '明确偏多与偏空同时存在，先不站队，等方向收敛'; }
    else if (ups.length && !downs.length) {
      if (ups.length >= 2 && unclears.length <= 1) { verdict = '偏多 · 等回调做多'; vcls = 'up'; }
      else if (ups.length >= 2) { verdict = '偏多 · 轻仓/等确认'; vcls = 'up'; note = `仍有 ${unclears.length} 个模块方向不清，仓位与入场需等确认`; }
      else { verdict = '谨慎偏多 · 等确认'; vcls = 'up'; note = '仅 1 个模块明确偏多，证据链偏薄'; }
    } else if (downs.length && !ups.length) {
      if (downs.length >= 2 && unclears.length <= 1) { verdict = '偏空 · 等反弹做空'; vcls = 'down'; }
      else if (downs.length >= 2) { verdict = '偏空 · 轻仓/等确认'; vcls = 'down'; note = `仍有 ${unclears.length} 个模块方向不清，仓位与入场需等确认`; }
      else { verdict = '谨慎偏空 · 等确认'; vcls = 'down'; note = '仅 1 个模块明确偏空，证据链偏薄'; }
    } else { verdict = '观望 · 方向不清'; vcls = 'flat'; note = '没有模块给出明确方向'; }
  }
  if (vd) { vd.textContent = verdict; vd.className = 'gate-verdict ' + vcls; }
  if (sub) sub.textContent = pendingText ? '' : (loaded.length ? `已加载 ${loaded.length}/${mods.length} · 多 ${ups.length} / 空 ${downs.length} / 中性 ${flats.length} / 不清 ${unclears.length}` : '');

  // ② 只展示「参与判决」的模块(给出明确方向: 偏多/偏空); 中性/方向不清不占版面, 仅在冲突项中按名出现
  const dirMods = mods.filter(m => m.dir === 'up' || m.dir === 'down');
  const showAll = !!state.gateShowAll;
  const shown = (showAll || !dirMods.length) ? loaded : dirMods;
  const modHtml = shown.map(m => {
    const tag = GATE_DIR_TAG[m.dir];
    const tip = m.text ? `${m.name}：${m.text}（点击跳转到该板块）` : `${m.name}：暂无数据`;
    return `<span class="gate-mod ${m.dir} gate-jump" data-key="${m.key}" role="button" tabindex="0" title="${_hesc(tip)}"><b>${_hesc(m.name)}</b><em>${_hesc(tag)}</em></span>`;
  }).join('');
  const canToggle = dirMods.length && loaded.length > dirMods.length;
  const toggleBtn = canToggle
    ? (showAll
        ? `<button type="button" class="gate-all-btn" data-gate-all="0">仅看参与判决的 ${dirMods.length} 个</button>`
        : `<button type="button" class="gate-all-btn" data-gate-all="1">全部 ${loaded.length} 个模块</button>`)
    : '';


  // ③ 冲突项(显式列出, 如“时段规律偏多 vs 期权定价方向不清 → 冲突, 降级为观望”), 模块名可点击跳转
  const nm = m => `<span class="gate-name gate-jump" data-key="${m.key}" title="跳转到 ${_hesc(m.name)}">${_hesc(m.name)}</span>`;
  const namesHtml = arr => arr.map(nm).join('、');
  const conflicts = [];
  const watching = verdict.indexOf('观望') === 0;
  if (ups.length && downs.length) {
    conflicts.push({ txt: `偏多（${namesHtml(ups)}） vs 偏空（${namesHtml(downs)}） → 冲突，降级为观望`, warn: true });
  }
  if ((ups.length || downs.length) && unclears.length) {
    const dirArr = ups.length ? ups : downs;
    const dirWord = ups.length ? '偏多' : '偏空';
    const tail = watching ? '冲突，降级为观望' : '冲突项，已计入降级（等确认/轻仓）';
    conflicts.push({ txt: `${namesHtml(dirArr)} ${dirWord} vs ${namesHtml(unclears)} 方向不清 → ${tail}`, warn: true });
  }
  const flatsTxt = flats.length ? `（中性 ${flats.length} 项：${namesHtml(flats)}）` : '';
  if (!conflicts.length && loaded.length) {
    if (ups.length) conflicts.push({ txt: `✓ 无反向冲突：${loaded.length} 个模块已加载，明确偏多 ${ups.length} / 偏空 0 / 中性 ${flats.length} / 不清 ${unclears.length}${flatsTxt}`, warn: false });
    else if (downs.length) conflicts.push({ txt: `✓ 无反向冲突：${loaded.length} 个模块已加载，明确偏空 ${downs.length} / 偏多 0 / 中性 ${flats.length} / 不清 ${unclears.length}${flatsTxt}`, warn: false });
    else conflicts.push({ txt: `⚠ 无明确方向：中性 ${flats.length} · 方向不清 ${unclears.length} → 观望`, warn: true });
  }

  body.innerHTML = `
    <div class="gate-final">
      <b class="gate-final-val ${vcls}">${_hesc(pendingText || verdict)}</b>
      ${note ? `<span class="gate-final-note">${_hesc(note)}</span>` : ''}
    </div>
    <div class="gate-section-t">参与判决的模块及方向 <small>共 ${shown.length} 个 · 点击跳转至对应板块</small>${toggleBtn}</div>
    <div class="gate-mods">${modHtml || '<span class="gate-none">暂无给出明确方向的模块</span>'}</div>
    ${conflicts.length ? `<div class="gate-section-t">冲突项 <small>显式列出，不藏分歧 · 点名模块可点击跳转</small></div>
      <div class="gate-conflicts">${conflicts.map(c => `<div class="gate-conflict ${c.warn ? 'warn' : 'ok'}">${c.txt}</div>`).join('')}</div>` : ''}`;
}

// 总闸模块 -> 页面板块(卡片)的定位锚点
const GATE_TARGETS = {
  smc: '#smcBody', chan: '#chanBody', macro: '#macroCard', gap: '#gapCard', burst: '#burstCard',
  resonance: '#resonanceCard', intraday: '#intradayCard', history: '#historyCard', session: '#sessionCard',
  readiness: '#readinessCard', fund: '#fundCard', opt: '#optCard',
};
function jumpToGateModule(key) {
  const sel = GATE_TARGETS[key];
  if (!sel) return;
  const anchor = document.querySelector(sel);
  if (!anchor) return;
  // 当前不在走势分析页时先切过去
  if (!document.querySelector('#page-analysis.active')) {
    const tabBtn = document.querySelector('.tab[data-tab="analysis"]');
    if (tabBtn) tabBtn.click();
  }
  const card = anchor.closest('.foldable') || anchor.closest('.analysis-card, .macro-card, .signals-card') || anchor;
  // 折叠的卡片先展开再定位
  if (card.classList.contains('collapsed')) toggleCardFold(card);
  // 找最近的滚动容器: 桌面是 .content, 手机是整页
  let sc = null, p = card.parentElement;
  while (p && p !== document.body) {
    const cs = getComputedStyle(p);
    if (/(auto|scroll)/.test(cs.overflowY) && p.scrollHeight > p.clientHeight + 4) { sc = p; break; }
    p = p.parentElement;
  }
  const go = () => {
    if (sc) {
      const top = sc.scrollTop + card.getBoundingClientRect().top - sc.getBoundingClientRect().top - 6;
      sc.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
    } else {
      window.scrollTo({ top: Math.max(0, window.scrollY + card.getBoundingClientRect().top - 8), behavior: 'smooth' });
    }
  };
  requestAnimationFrame(go);
  setTimeout(go, 60);   // 展开后布局变化再校准一次
  if (typeof resizeCharts === 'function') setTimeout(resizeCharts, 80);
  // 目标卡片高亮闪烁
  card.classList.remove('gate-flash');
  void card.offsetWidth;
  card.classList.add('gate-flash');
  clearTimeout(card._gateFlashT);
  card._gateFlashT = setTimeout(() => card.classList.remove('gate-flash'), 1900);
}
(function initGateJump() {
  const body = $('gateBody');
  if (!body) return;
  body.addEventListener('click', (e) => {
    const all = e.target.closest('.gate-all-btn');
    if (all) { state.gateShowAll = all.dataset.gateAll === '1'; renderGate(); return; }
    const j = e.target.closest('.gate-jump');
    if (j && j.dataset.key) { e.preventDefault(); jumpToGateModule(j.dataset.key); }
  });
  body.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const j = e.target.closest('.gate-jump');
    if (j && j.dataset.key) { e.preventDefault(); jumpToGateModule(j.dataset.key); }
  });
})();

function initCardFolds() {
  // 各页面里带标题 + body 的面板容器(走势分析页各卡片 + 复盘市场温度 + 扫描页大盘概览/临界观察/品种洞察)
  const selectors = [
    '#page-analysis .content .analysis-card',
    '#page-analysis .content > .macro-card',
    '#page-analysis .content > .signals-card',
    '#planCard', '#recommendCard', '#signalCard',  // 交易复盘 · 明日规划/推荐/策略验证
    '#marketTempCard',                 // 交易复盘 · 市场温度(大盘情况)
    '#marketOverview',                 // 市场扫描 · 大盘概览
    '#watchCard', '#insightCard',      // 市场扫描 · 临界观察 / 品种洞察
    '#gateCard',                       // 走势分析 · 总闸(唯一结论), 默认折叠
    '#decisionCard', '#tapeCard',      // 走势分析 · 拍板/逆向/风控 + 盘口拆解
    '#sectorCard',                     // 市场扫描 · 全局布局·板块全景
    '#auditCard',                      // 交易复盘 · 逐笔复盘·决策对账
  ];
  const cards = Array.from(document.querySelectorAll(selectors.join(',')));
  const state = getFoldState();
  cards.forEach((card, idx) => {
    // 不同的卡片头部/bodies 选择器
    let head = card.querySelector(':scope > .card-head') || card.querySelector('.card-head');
    let bodies = [];
    if (card.id === 'marketOverview') {
      head = card.querySelector(':scope > .mo-head');
      bodies = [card.querySelector(':scope > .mo-grid'), card.querySelector(':scope > .macro-sim')].filter(Boolean);
    } else if (card.id === 'gateCard') {
      head = card.querySelector(':scope > .gate-head');
      bodies = [card.querySelector(':scope > .gate-body')].filter(Boolean);
    } else if (card.classList.contains('signals-card')) {
      bodies = [card.querySelector(':scope > .signals-table-wrap')].filter(Boolean);
    } else {
      bodies = [card.querySelector(':scope > .card-body')].filter(Boolean);
    }
    if (!head || !bodies.length) return;
    const key = card.id || ('fold_' + (head.textContent || '').trim().replace(/\s+/g, '').slice(0, 10) + '_' + idx);
    card.dataset.foldKey = key;
    card.classList.add('foldable');
    if (!head.querySelector('.fold-caret')) {
      const caret = document.createElement('span');
      caret.className = 'fold-caret';
      caret.textContent = '▾';
      head.appendChild(caret);
    }
    // 首次访问(无保存状态)默认折叠; 之后尊重用户上次的选择
    const collapsed = state[key] === undefined ? true : state[key] === true;
    card.classList.toggle('collapsed', collapsed);
    // 点标题折叠, 但忽略标题内的按钮/输入(刷新、筛选等)与可点击指数行
    head.addEventListener('click', (e) => {
      if (e.target.closest('button, input, select, a, .signal-filter, .prm-date-row, .mo-clickable')) return;
      toggleCardFold(card);
    });
  });
  syncFoldAllBtn();
}
function toggleCardFold(card) {
  const key = card.dataset.foldKey;
  const nowCollapsed = !card.classList.contains('collapsed');
  card.classList.toggle('collapsed', nowCollapsed);
  const s = getFoldState(); s[key] = nowCollapsed; saveFoldState(s);
  // 折叠面板若内部有图表, 展开后触发一次resize
  if (!nowCollapsed) setTimeout(resizeCharts, 30);
  syncFoldAllBtn();
}
function syncFoldAllBtn() {
  const btn = $('foldAllBtn'); if (!btn) return;
  const cards = Array.from(document.querySelectorAll('#page-analysis .content .foldable'));
  const allCollapsed = cards.length > 0 && cards.every(c => c.classList.contains('collapsed'));
  btn.textContent = allCollapsed ? '展开全部' : '折叠全部';
  btn.dataset.allCollapsed = allCollapsed ? '1' : '';
}
(function initFoldToolbar() {
  const btn = $('foldAllBtn');
  if (btn) btn.addEventListener('click', () => {
    const cards = Array.from(document.querySelectorAll('#page-analysis .content .foldable'));
    const allCollapsed = cards.length > 0 && cards.every(c => c.classList.contains('collapsed'));
    const s = getFoldState();
    cards.forEach(c => { c.classList.toggle('collapsed', !allCollapsed); s[c.dataset.foldKey] = !allCollapsed; });
    saveFoldState(s);
    syncFoldAllBtn();
    if (allCollapsed) setTimeout(resizeCharts, 30);
  });
  initCardFolds();
})();

// ==================== 复盘: 图片上传 ====================
// 上传与录入默认折叠, 点标题展开, 避免长期占屏
document.querySelectorAll('.card-head.collapsible').forEach(h => {
  h.addEventListener('click', () => {
    const card = h.closest('.review-card');
    if (card) card.classList.toggle('collapsed');
    if (card && card.id === 'reportCard' && !card.classList.contains('collapsed')) _redrawEquityChart();
  });
});
function expandReviewCard(id) {
  const c = $(id);
  if (c) c.classList.remove('collapsed');
  if (id === 'reportCard') _redrawEquityChart();
}
function _redrawEquityChart() {
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      if (state.lastCumulative) renderEquityChart(state.lastCumulative);
      if (state.equityChart) state.equityChart.resize($('equityChart').clientWidth, 180, true);
    });
  });
}
$('uploadZone').addEventListener('click', () => $('fileInput').click());
$('fileInput').addEventListener('change', (e) => {
  if (e.target.files[0]) handleImage(e.target.files[0]);
});

let currentImageUrl = '';
let currentFile = null;
async function handleImage(file) {
  currentFile = file;
  const formData = new FormData();
  formData.append('file', file);
  try {
    const res = await fetch('/api/upload', { method: 'POST', body: formData });
    const data = await res.json();
    currentImageUrl = data.url;
    $('previewImg').src = data.url;
    $('imagePreview').hidden = false;
    $('ocrBtn').hidden = false;
    $('fImage').value = data.filename;
    $('ocrResult').hidden = true;
    toast('图片上传成功', 'success');
  } catch (e) {
    toast('图片上传失败', 'error');
  }
}

// 图片预处理: 提升OCR识别率 —— 放大2倍、深色背景反色、灰度对比度拉伸
function preprocessForOcr(url) {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      try {
        const scale = Math.min(3, Math.max(2, 1200 / img.width));
        const c = document.createElement('canvas');
        c.width = Math.round(img.width * scale);
        c.height = Math.round(img.height * scale);
        const ctx = c.getContext('2d');
        ctx.drawImage(img, 0, 0, c.width, c.height);
        const d = ctx.getImageData(0, 0, c.width, c.height);
        const px = d.data;
        // 采样判断背景明暗
        let sum = 0, n = 0;
        for (let i = 0; i < px.length; i += 40 * 4) { sum += px[i] + px[i + 1] + px[i + 2]; n += 3; }
        const avg = sum / n;
        const invert = avg < 110; // 深色背景APP截图 → 反色成黑字白底
        for (let i = 0; i < px.length; i += 4) {
          let g = 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
          if (invert) g = 255 - g;
          // 对比度拉伸: 以中值128拉伸1.4倍
          g = Math.max(0, Math.min(255, (g - 128) * 1.4 + 128));
          px[i] = px[i + 1] = px[i + 2] = g;
        }
        ctx.putImageData(d, 0, 0);
        resolve(c.toDataURL('image/png'));
      } catch (e) {
        resolve(url); // 预处理失败退回原图
      }
    };
    img.onerror = () => resolve(url);
    img.src = url;
  });
}

// OCR 识别: 优先服务端 RapidOCR(中文精度高), 失败回退浏览器端 Tesseract
$('ocrBtn').addEventListener('click', async () => {
  if (!currentImageUrl) return;
  const btn = $('ocrBtn');
  btn.textContent = '识别中...';
  btn.disabled = true;
  const resetBtn = () => { btn.textContent = '🔍 OCR 识别成交记录'; btn.disabled = false; };
  // ---- 1) 服务端 OCR ----
  try {
    if (currentFile) {
      const fd = new FormData();
      fd.append('file', currentFile);
      const res = await fetch('/api/ocr', { method: 'POST', body: fd });
      if (res.ok) {
        const data = await res.json();
        if (data.rows && data.rows.length) {
          showPnlImport(data);
          $('pnlPasteBox').hidden = false;
          $('ocrResult').hidden = true;
          toast(`服务端识别到 ${data.rows.length} 笔流水, 请校对后导入`, 'success');
          resetBtn();
          return;
        }
      }
      // 服务端不可用或未识别到 → 回退本地引擎
    }
  } catch (e) { /* 回退 */ }
  // ---- 2) 浏览器端 Tesseract ----
  try {
    if (!state.ocrScriptLoaded) {
      try {
        await loadScript('/static/tesseract/tesseract.min.js');
      } catch (e1) {
        // 本地脚本异常时退回CDN
        await loadScript('https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js');
      }
      state.ocrScriptLoaded = true;
    }
    const image = await preprocessForOcr(currentImageUrl);
    // 本地引擎优先, 失败自动回退CDN
    const mkWorker = (paths) => Tesseract.createWorker('eng+chi_sim', 1, {
      logger: m => {
        if (m.status === 'recognizing text') {
          btn.textContent = `识别中... ${Math.round(m.progress * 100)}%`;
        }
      },
      ...paths,
    });
    let worker;
    try {
      worker = await mkWorker({
        workerPath: '/static/tesseract/worker.min.js',
        corePath: '/static/tesseract/',
        langPath: '/static/tesseract/',
      });
    } catch (e1) {
      console.warn('本地OCR引擎失败, 回退CDN:', e1);
      worker = await mkWorker({});
    }
    const { data } = await worker.recognize(image);
    await worker.terminate();
    const text = (data.text || '').trim();
    $('ocrResult').textContent = text || '未识别到文字。可直接在下方粘贴流水文本解析。';
    $('ocrResult').hidden = false;
    const parsed = parseOcrToForm(text);
    // OCR 完成: 无论解析成功与否都展示手动粘贴兜底区
    $('pnlPasteBox').hidden = false;
    if (parsed) {
      toast('OCR 识别完成，请校对流水后导入', 'success');
    } else {
      $('ocrResult').textContent += '\n\n⚠ 未能自动匹配流水行。可核对下方原始文本后, 复制正确的流水行粘贴到「粘贴流水文本」框解析。';
      toast('OCR 完成, 但未匹配到流水行, 请用下方粘贴解析', 'warn');
    }
  } catch (e) {
    $('ocrResult').textContent = 'OCR 识别失败：' + e.message + '。可在下方直接粘贴流水文本解析。';
    $('ocrResult').hidden = false;
    $('pnlPasteBox').hidden = false;
    toast('OCR 失败, 请用「粘贴流水文本」方式导入', 'error');
  } finally {
    resetBtn();
  }
});

function loadScript(src) {
  return new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = src;
    s.onload = resolve;
    s.onerror = () => reject(new Error('引擎加载失败，请检查网络'));
    document.head.appendChild(s);
  });
}

// 从 OCR 文本中提取数字填入表单 (简单启发式)
function parseOcrToForm(text) {
  const lines = text.split('\n').map(l => l.trim()).filter(Boolean);
  const numbers = text.match(/\d+[\.,]?\d*/g) || [];
  if (numbers.length >= 2) {
    // 猜测最大的两个数为开仓价和平仓价(按出现顺序)
    const nums = numbers.map(n => parseFloat(n.replace(',', '.'))).filter(n => !isNaN(n));
    if (nums.length >= 2) {
      // 过滤掉明显是日期/时间的数字
      const prices = nums.filter(n => n > 100 && n < 1000000);
      if (prices.length >= 2) {
        if (!$('fOpenPrice').value) $('fOpenPrice').value = prices[0];
        if (!$('fClosePrice').value) $('fClosePrice').value = prices[1];
      }
    }
  }
  // 识别方向关键词
  if (/买入|做多|多头|buy|long/i.test(text)) $('fDirection').value = 'long';
  if (/卖出|做空|空头|sell|short/i.test(text)) $('fDirection').value = 'short';
  // 尝试解析"平仓流水"格式(国金期货CTP等APP成交记录截图)
  const stmt = parsePnlStatements(text);
  if (stmt.rows.length >= 1) {
    showPnlImport(stmt);
    return true;
  }
  return false;
}

// ==================== 平仓流水识别与批量导入 ====================
let pnlRows = [];   // {symbol, duration, pnl, pnl_market}
let pnlTotal = null; // {count, pnl, market}

function parsePnlStatements(text) {
  const lines = text.split('\n').map(l => l.trim()).filter(Boolean);
  const rows = [];
  let total = null;
  const num = s => parseFloat(String(s).replace(/,/g, '')) || 0;
  for (const line of lines) {
    // 合计行: 合计(55) -4840 -6240 (OCR 可能识别成 台计/全计)
    const tm = line.match(/(?:合|台|全|仝)\s*计\s*[（(]?(\d+)?[）)]?\s+(-?\d[\d,\.]*)\s*(-?\d[\d,\.]*)?/);
    if (tm) {
      total = {
        count: tm[1] ? parseInt(tm[1]) : null,
        pnl: num(tm[2]),
        market: tm[3] ? num(tm[3]) : null,
      };
      continue;
    }
    // 流水行: 合约名 时间/时长 盈亏1 盈亏2, 如 "燃油2703 0:36 -580 -860"
    // OCR 常把中文合约名误读成数字开头(如 燃油2703→002703), 因此首字符放宽到数字
    const m = line.match(/^([^\s]{1,14})\s+(\d{1,2})[:：.](\d{1,2})\s+([+-]?\d[\d,\.]*)\s+([+-]?\d[\d,\.]*)\s*$/);
    if (m) {
      const sym = m[1];
      // 排除价格类干扰(含小数点/过长纯数字), 其余均可接受(可在表格中改)
      const isNoise = sym.includes('.') || /^\d{1,3}$/.test(sym) || /^-?\d[\d,]*\.\d+$/.test(sym);
      if (!isNoise) {
        rows.push({
          symbol: sym,
          duration: `${m[2]}:${m[3].padStart(2, '0')}`,
          pnl: num(m[4]),
          pnl_market: num(m[5]),
        });
      }
    }
  }
  return { rows, total };
}

function showPnlImport(stmt) {
  pnlRows = stmt.rows.map(r => ({
    ...r,
    pnl: r.pnl == null ? null : r.pnl,
    pnl_market: r.pnl_market == null ? null : r.pnl_market,
    include: r.has_pnl !== false,
  }));
  pnlTotal = stmt.total;
  $('pnlImport').hidden = false;
  $('pnlDate').value = new Date().toISOString().slice(0, 10);
  renderPnlTable();
  $('pnlImport').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  const nInc = pnlRows.filter(r => r.include).length;
  toast(`识别到 ${pnlRows.length} 行流水(其中 ${nInc} 笔含盈亏), 请校对后导入`, 'success');
}

function renderPnlTable() {
  const tbody = $('pnlTableBody');
  tbody.innerHTML = pnlRows.map((r, i) => {
    const noPnl = r.pnl == null && r.pnl_market == null;
    const dis = noPnl ? ' title="未识别到盈亏(可能是开仓记录), 默认不导入"' : '';
    return `
    <tr class="${noPnl ? 'pnl-norow' : ''}">
      <td class="pnl-inc"><input type="checkbox" class="pnl-chk" data-i="${i}" ${r.include ? 'checked' : ''}${dis}></td>
      <td><input class="pnl-in" data-i="${i}" data-k="symbol" value="${r.symbol}"></td>
      <td><input class="pnl-in" data-i="${i}" data-k="duration" value="${r.duration}" style="width:52px"></td>
      <td><input class="pnl-in pnl-num ${r.pnl > 0 ? 'pos' : r.pnl < 0 ? 'neg' : ''}" data-i="${i}" data-k="pnl" value="${r.pnl == null ? '' : r.pnl}" placeholder="—"></td>
      <td><input class="pnl-in pnl-num ${r.pnl_market > 0 ? 'pos' : r.pnl_market < 0 ? 'neg' : ''}" data-i="${i}" data-k="pnl_market" value="${r.pnl_market == null ? '' : r.pnl_market}" placeholder="—"></td>
      <td><button class="pnl-del" data-i="${i}" title="删除此行">✕</button></td>
    </tr>`;
  }).join('');
  // 勾选
  tbody.querySelectorAll('.pnl-chk').forEach(cb => {
    cb.addEventListener('change', () => {
      pnlRows[+cb.dataset.i].include = cb.checked;
      updatePnlCheck();
    });
  });
  // 编辑
  tbody.querySelectorAll('.pnl-in').forEach(inp => {
    inp.addEventListener('change', () => {
      const i = +inp.dataset.i, k = inp.dataset.k;
      if (k === 'pnl' || k === 'pnl_market') pnlRows[i][k] = inp.value.trim() === '' ? null : (parseFloat(inp.value) || 0);
      else pnlRows[i][k] = inp.value.trim();
      renderPnlTable();
    });
  });
  tbody.querySelectorAll('.pnl-del').forEach(b => {
    b.addEventListener('click', () => {
      pnlRows.splice(+b.dataset.i, 1);
      renderPnlTable();
    });
  });
  updatePnlCheck();
}

function updatePnlCheck() {
  const el = $('pnlCheck');
  const inc = pnlRows.filter(r => r.include);
  const sum = inc.reduce((a, r) => a + (r.pnl || 0), 0);
  const sumM = inc.reduce((a, r) => a + (r.pnl_market || 0), 0);
  let html = `共 ${pnlRows.length} 行 · 将导入 <b>${inc.length}</b> 笔 · 逐笔合计 <b>${sum > 0 ? '+' : ''}${sum.toFixed(0)}</b> · 盯市合计 <b>${sumM > 0 ? '+' : ''}${sumM.toFixed(0)}</b>`;
  if (pnlTotal) {
    if (pnlTotal.count != null && pnlTotal.count !== pnlRows.length) {
      html += ` · <span class="pnl-warn">⚠ 截图合计 ${pnlTotal.count} 行, 当前 ${pnlRows.length} 行</span>`;
    } else if (Math.abs(pnlTotal.pnl - sum) <= Math.max(2, Math.abs(pnlTotal.pnl) * 0.01)) {
      html += ` · <span class="pnl-ok">✓ 与截图合计 ${pnlTotal.pnl} 一致</span>`;
    } else {
      html += ` · <span class="pnl-warn">⚠ 截图合计 ${pnlTotal.pnl}, 差异 ${(pnlTotal.pnl - sum).toFixed(0)} (可核对红字行后修正)</span>`;
    }
  }
  el.innerHTML = html;
}

async function importPnlTrades() {
  const inc = pnlRows.filter(r => r.include);
  if (!inc.length) {
    toast('没有勾选任何行', 'error');
    return;
  }
  const date = $('pnlDate').value || new Date().toISOString().slice(0, 10);
  const image = $('fImage').value || '';
  const payload = {
    trades: inc.map(r => ({
      symbol: r.symbol,
      direction: 'long', // 流水无方向信息, 默认占位
      close_time: date,
      open_price: 0, close_price: 0,
      pnl: r.pnl || 0, pnl_market: r.pnl_market || 0,
      note: `APP平仓流水 · 持仓时长 ${r.duration}`,
    })),
    image,
    note: '',
  };
  const btn = $('pnlImportBtn');
  btn.disabled = true;
  btn.textContent = '导入中...';
  try {
    const res = await fetch('/api/trades/batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error('导入失败');
    const d = await res.json();
    toast(`已导入 ${d.imported} 笔平仓流水`, 'success');
    $('pnlImport').hidden = true;
    pnlRows = []; pnlTotal = null;
    loadTrades();
    loadPerformance();
  } catch (e) {
    toast(e.message || '导入失败', 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '✅ 确认导入全部';
  }
}

$('pnlImportBtn').addEventListener('click', importPnlTrades);
$('pnlCancelBtn').addEventListener('click', () => {
  $('pnlImport').hidden = true;
  pnlRows = []; pnlTotal = null;
});

// 手动粘贴流水文本解析
$('pnlPasteBtn').addEventListener('click', () => {
  const text = $('pnlPasteText').value.trim();
  if (!text) {
    toast('请先粘贴流水文本', 'error');
    return;
  }
  const stmt = parsePnlStatements(text);
  if (stmt.rows.length >= 1) {
    showPnlImport(stmt);
  } else {
    toast('未匹配到流水行, 请检查格式: 每行「合约 时长 盈亏1 盈亏2」', 'error');
  }
});

// ==================== 复盘: 交易 CRUD ====================
$('tradeForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const id = $('tradeId').value;
  const payload = {
    symbol: $('fSymbol').value.trim(),
    direction: $('fDirection').value,
    open_time: $('fOpenTime').value,
    close_time: $('fCloseTime').value,
    open_price: parseFloat($('fOpenPrice').value) || 0,
    close_price: parseFloat($('fClosePrice').value) || 0,
    qty: parseInt($('fQty').value) || 1,
    multiplier: parseFloat($('fMultiplier').value) || 1,
    fee: parseFloat($('fFee').value) || 0,
    image: $('fImage').value,
    note: $('fNote').value,
    tags: [],
  };
  if (!payload.symbol || !payload.open_price || !payload.close_price) {
    toast('请填写品种、开仓价和平仓价', 'error');
    return;
  }
  try {
    const url = id ? `/api/trades/${id}` : '/api/trades';
    const method = id ? 'PUT' : 'POST';
    const res = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    if (!res.ok) throw new Error('保存失败');
    toast(id ? '交易已更新' : '交易已保存', 'success');
    resetForm();
    loadTrades();
    loadPerformance();
  } catch (e) {
    toast('保存失败：' + e.message, 'error');
  }
});

function resetForm() {
  $('tradeForm').reset();
  $('tradeId').value = '';
  $('fQty').value = 1;
  $('fMultiplier').value = 10;
  $('fFee').value = 0;
  $('formTitle').textContent = '录入交易';
}

$('resetFormBtn').addEventListener('click', resetForm);

async function loadTrades() {
  try {
    const res = await fetch('/api/trades');
    const data = await res.json();
    state.trades = data.trades || [];
    renderTrades();
    loadPerformance();
  } catch (e) {
    console.error(e);
  }
}

function renderTrades() {
  const tbody = document.querySelector('#tradesTable tbody');
  $('tradeCount').textContent = state.trades.length;
  if (!state.trades.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="empty-hint">暂无交易记录</td></tr>';
    return;
  }
  const sorted = [...state.trades].reverse();
  tbody.innerHTML = sorted.map(t => {
    const pnl = t.pnl || 0;
    const cls = pnl >= 0 ? 'dir-bull' : 'dir-bear';
    const isPnl = t.mode === 'pnl';
    const dirHtml = t.direction === 'long' ? '多' : t.direction === 'short' ? '空' : '—';
    return `
      <tr>
        <td>${t.symbol}</td>
        <td class="${t.direction === 'long' ? 'dir-bull' : 'dir-bear'}">${dirHtml}</td>
        <td>${isPnl ? '<span style="color:var(--text3)">流水</span>' : t.open_price}</td>
        <td>${isPnl ? '<span style="color:var(--text3)">流水</span>' : t.close_price}</td>
        <td>${t.qty}</td>
        <td class="${cls}">${pnl > 0 ? '+' : ''}${pnl}</td>
        <td>
          <button class="btn-edit" data-id="${t.id}">编辑</button>
          <button class="btn-del" data-id="${t.id}">删除</button>
        </td>
      </tr>
    `;
  }).join('');
  tbody.querySelectorAll('.btn-edit').forEach(b => b.addEventListener('click', () => editTrade(b.dataset.id)));
  tbody.querySelectorAll('.btn-del').forEach(b => b.addEventListener('click', () => deleteTrade(b.dataset.id)));
}

function editTrade(id) {
  const t = state.trades.find(x => x.id === id);
  if (!t) return;
  $('tradeId').value = t.id;
  $('fSymbol').value = t.symbol;
  $('fDirection').value = t.direction;
  $('fOpenTime').value = (t.open_time || '').replace(' ', 'T').slice(0, 16);
  $('fCloseTime').value = (t.close_time || '').replace(' ', 'T').slice(0, 16);
  $('fOpenPrice').value = t.open_price;
  $('fClosePrice').value = t.close_price;
  $('fQty').value = t.qty;
  $('fMultiplier').value = t.multiplier || 10;
  $('fFee').value = t.fee;
  $('fImage').value = t.image || '';
  $('fNote').value = t.note || '';
  $('formTitle').textContent = '编辑交易';
  expandReviewCard('tradeFormCard');
  document.querySelector('.trade-form-card').scrollIntoView({ behavior: 'smooth' });
}

async function deleteTrade(id) {
  if (!confirm('确认删除这笔交易？')) return;
  try {
    await fetch(`/api/trades/${id}`, { method: 'DELETE' });
    toast('已删除', 'success');
    loadTrades();
  } catch (e) {
    toast('删除失败', 'error');
  }
}

// ==================== 复盘: 绩效统计 ====================
async function loadPerformance() {
  try {
    const res = await fetch('/api/performance');
    const p = await res.json();
    $('stTotal').textContent = p.total;
    $('stWinRate').textContent = p.win_rate + '%';
    $('stPnl').textContent = p.total_pnl;
    $('stPnl').className = 'stat-value ' + (p.total_pnl >= 0 ? 'pos' : 'neg');
    $('stPayoff').textContent = p.payoff_ratio >= 999 ? '∞' : p.payoff_ratio;
    $('stPF').textContent = p.profit_factor;
    $('stDD').textContent = p.max_drawdown;
    $('stDD').className = 'stat-value ' + (p.max_drawdown < 0 ? 'neg' : '');
    renderEquityChart(p.cumulative || []);
  } catch (e) {
    console.error(e);
  }
}

function renderEquityChart(cumulative) {
  const container = $('equityChart');
  state.lastCumulative = Array.isArray(cumulative) ? cumulative : (state.lastCumulative || []);
  if (state.equityChart) {
    try { state.equityChart.remove(); } catch (e) {}
    state.equityChart = null;
  }
  if (!container) return;
  // 没有数据或卡片处于折叠(容器宽 0)时隐藏, 避免留下 175px 空白; 展开后由 _redrawEquityChart 重画
  if (!state.lastCumulative.length) { container.style.display = 'none'; return; }
  container.style.display = '';
  if (container.clientWidth < 10) { container.style.display = 'none'; return; }
  const chart = createChart(container, {
    width: container.clientWidth, height: 180,
    layout: { background: { type: ColorType.Solid, color: '#0d1424' }, textColor: '#93a4c4', fontSize: 10 },
    grid: { vertLines: { color: 'rgba(99,132,196,.08)' }, horzLines: { color: 'rgba(99,132,196,.08)' } },
    rightPriceScale: { borderColor: 'rgba(99,132,196,.22)' },
    timeScale: { borderColor: 'rgba(99,132,196,.22)', visible: false },
  });
  state.equityChart = chart;
  const area = chart.addAreaSeries({
    lineColor: '#58a6ff', topColor: 'rgba(88,166,255,.3)', bottomColor: 'rgba(88,166,255,.02)',
  });
  const data = state.lastCumulative.map((v, i) => ({ time: i + 1, value: v }));
  if (data.length) {
    area.setData(data);
    chart.timeScale().fitContent();
  }
}

// ==================== 复盘: 市场温度仪表 ====================
// 复用扫描结果(日缓存), 不额外请求行情; 与扫描页共用涨跌家数与异动品种口径。
let marketTempLoaded = false;
let marketTempLoading = false;
function _tempScanValid(d) {
  return !!(d && d.breadth && d.breadth.available !== false
    && (d.breadth.total || 0) > 0 && Array.isArray(d.all_results) && d.all_results.length);
}
async function _fetchTempScan(refresh) {
  const res = await fetch(`/api/scan${refresh ? '?refresh=1' : ''}`, { cache: 'no-store' });
  if (!res.ok) throw new Error('HTTP ' + res.status);
  return res.json();
}
async function loadMarketTemp(force = false) {
  const body = $('marketTempBody');
  if (!body) return;
  if (marketTempLoaded && !force) return;
  if (marketTempLoading) return;
  marketTempLoading = true;
  const btn = $('tempRefreshBtn');
  setBtnLoading(btn, true);
  if (force) body.innerHTML = '<div class="rec-loading"><span class="rec-spin"></span>正在清除缓存重新扫描全市场...</div>';
  try {
    let d = await _fetchTempScan(force);
    // 命中的缓存内容不完整/为空(如上次扫描失败、旧缓存缺 breadth): 自动清缓存重新请求一次
    if (!_tempScanValid(d) && !force) {
      d = await _fetchTempScan(true);
    }
    if (!_tempScanValid(d)) throw new Error('扫描结果为空');
    renderMarketTemp(d);
    marketTempLoaded = true;
  } catch (e) {
    marketTempLoaded = false;
    body.innerHTML = `<div class="temp-empty">市场温度暂不可用（${escHtml(e.message || '请求失败')}）<button type="button" class="temp-retry" id="tempRetryBtn">清除缓存重试</button></div>`;
    const rb = $('tempRetryBtn');
    if (rb) rb.addEventListener('click', () => loadMarketTemp(true));
    const timeEl = $('tempTime');
    if (timeEl) timeEl.textContent = '加载失败 · 点 ↻ 重新拉取';
  } finally {
    marketTempLoading = false;
    setBtnLoading(btn, false);
  }
}
if ($('tempRefreshBtn')) {
  $('tempRefreshBtn').addEventListener('click', () => loadMarketTemp(true));
}
function renderMarketTemp(d) {
  const body = $('marketTempBody');
  if (!body) return;
  const b = d.breadth || {};
  const rows = (d.all_results || d.results || []).filter(r => (r.activity ?? 0) >= 30);
  const up = b.up ?? 0, down = b.down ?? 0, flat = b.flat ?? 0;
  const upRatio = b.up_ratio != null ? b.up_ratio : (up + down > 0 ? Math.round(up / (up + down) * 100) : 50);
  const mood = b.mood || (upRatio >= 58 ? 'bull' : upRatio <= 42 ? 'bear' : 'neutral');
  const moodCn = b.mood_cn || ({ bull: '偏多', bear: '偏空', neutral: '震荡' }[mood]);
  const moodCls = mood === 'bull' ? 'bull' : mood === 'bear' ? 'bear' : 'neutral';
  // 异动品种: 取 1 周涨跌幅绝对值最大的前 5 个(已过滤低活跃)
  const movers = rows.filter(r => r.ret_1w != null)
    .sort((a, z) => Math.abs(z.ret_1w) - Math.abs(a.ret_1w)).slice(0, 5);
  const moverHtml = movers.length
    ? movers.map(r => {
        const v = r.ret_1w, upM = v > 0;
        return `<span class="temp-mover ${upM ? 'up' : 'down'}" data-sym="${r.symbol}" data-name="${escHtml(r.name)}">${escHtml(r.name)}<b>${upM ? '+' : ''}${v.toFixed(1)}%</b></span>`;
      }).join('')
    : '<span class="temp-empty">无明显异动</span>';
  body.innerHTML = `
    <div class="temp-top">
      <div class="temp-gauge">
        <div class="temp-gauge-head"><b>市场情绪</b><span class="temp-mood ${moodCls}">${moodCn} · 涨占比 ${upRatio}%</span></div>
        <div class="temp-bar"><span class="temp-marker" style="left:calc(${upRatio}% - 1px)"></span></div>
        <div class="temp-scale"><span>普跌</span><span>均衡</span><span>普涨</span></div>
      </div>
      <div class="temp-stats">
        <div class="temp-chip"><div class="tc-label">上涨</div><div class="tc-val up">${up}</div></div>
        <div class="temp-chip"><div class="tc-label">下跌</div><div class="tc-val down">${down}</div></div>
        <div class="temp-chip"><div class="tc-label">平盘</div><div class="tc-val">${flat}</div></div>
        <div class="temp-chip"><div class="tc-label">强涨/强跌</div><div class="tc-val"><span class="up">${b.strong_up ?? '—'}</span> / <span class="down">${b.strong_down ?? '—'}</span></div></div>
      </div>
    </div>
    <div class="temp-movers"><span class="tm-label">本周异动：</span>${moverHtml}</div>`;
  const timeEl = $('tempTime');
  if (timeEl) timeEl.textContent = d.scan_time ? `数据截至 ${d.scan_time}` : '全市场情绪 · 收盘后更新';
  body.querySelectorAll('.temp-mover').forEach(el => {
    el.style.cursor = 'pointer';
    el.addEventListener('click', () => jumpToVarietyMain(el.dataset.sym, el.dataset.name));
  });
}

// ==================== 复盘: 明日规划 ====================
const PLAN_SLOTS = [
  ['09:00', '早盘开盘'], ['09:30', '早盘前段'], ['10:00', '早盘中段'], ['10:30', '早盘尾段'], ['11:00', '上午收盘前'],
  ['13:30', '午盘开盘'], ['14:00', '午盘中段'], ['14:30', '尾盘'],
  ['21:00', '夜盘开盘'], ['21:30', '夜盘中段'], ['22:00', '夜盘后段'], ['22:30', '夜盘尾段'], ['23:00', '夜盘深夜'],
];
const PLAN_KEY = 'futures_plan_v1';
function _localDateStr(d) {
  const x = d || new Date();
  return `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;
}
function _todayStr() { return _localDateStr(new Date()); }
// 日期标签: 今天 / 明天 / 后天 / 12-21 周一
function _planDateLabel(ds) {
  if (!ds) return '未设日期';
  const [y, m, d] = ds.split('-').map(Number);
  if (!y || !m || !d) return ds;
  const target = new Date(y, m - 1, d);
  const now = new Date();
  const t0 = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const diff = Math.round((target.getTime() - t0.getTime()) / 86400000);
  const wk = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][target.getDay()];
  const rel = diff === 0 ? '今天' : diff === 1 ? '明天' : diff === 2 ? '后天' : diff === -1 ? '昨天' : '';
  const base = `${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')} ${wk}`;
  return rel ? `${base}（${rel}）` : base;
}
function _planAlarmPast(p, slot) {
  // 检查某个提醒时刻(时段前10分钟)是否已经过去
  try {
    const ds = p && p.date; if (!ds) return false;
    const alarm = _slotMinus10(slot);
    const [y, m, d] = ds.split('-').map(Number);
    const [hh, mm] = alarm.split(':').map(Number);
    return new Date(y, m - 1, d, hh, mm, 0).getTime() < Date.now();
  } catch (e) { return false; }
}
// 一条规划是否已"过期或已提醒完" → 可自动删除。
// 规则: 有明确日期时, 日期早于今天=过期; 日期=今天但所有时段闹铃(时段前10分钟)都已过=已提醒完。
// 无日期的旧数据保持"每日顺延"兼容, 不自动删。
function _planFinished(p) {
  try {
    const ds = p && p.date; if (!ds) return false;
    const [y, m, d] = ds.split('-').map(Number);
    if (!y || !m || !d) return false;
    const day = new Date(y, m - 1, d);
    const today = new Date(); today.setHours(0, 0, 0, 0);
    if (day.getTime() < today.getTime()) return true;   // 日期早于今天
    if (day.getTime() > today.getTime()) return false;  // 未来日期, 保留
    // 今天: 所有时段的闹铃时刻都过了才算提醒完
    const slots = (p.slots || []).filter(Boolean);
    if (!slots.length) return true;  // 无时段视为失效
    return slots.every(k => _planAlarmPast(p, k));
  } catch (e) { return false; }
}
// 自动清理已完成规划: 返回被清理条数; 有清理则持久化并重新同步 App(重排闹钟/桌面卡片)
let _pruneRunning = false;
function _pruneFinishedPlans(opts) {
  if (_pruneRunning) return 0;
  _pruneRunning = true;
  try {
    const before = (state.planList || []).length;
    const kept = (state.planList || []).filter(p => !_planFinished(p));
    const removed = before - kept.length;
    if (removed > 0) {
      const aliveIds = new Set(kept.map(p => String(p.id)));
      Object.keys(state.planEval || {}).forEach(k => { if (!aliveIds.has(k)) delete state.planEval[k]; });
      Object.keys(state.planOpen || {}).forEach(k => { if (!aliveIds.has(k)) delete state.planOpen[k]; });
      state.planList = kept;
      _planSave();  // 保存 localStorage + 同步 App
      if (!opts || !opts.silent) toast(`已自动清理 ${removed} 条过期/已提醒的闹钟`);
    }
    return removed;
  } finally { _pruneRunning = false; }
}
state.planEval = state.planEval || {};
state.planOpen = state.planOpen || {};  // 时间轴节点展开状态
if (!state.planList) {
  try { state.planList = JSON.parse(localStorage.getItem(PLAN_KEY) || '[]') || []; } catch (e) { state.planList = []; }
}
// 旧数据没有日期: 补默认今天(闹钟提醒默认今天)
(function(){
  let changed = false;
  (state.planList || []).forEach(p => { if (!p.date) { p.date = _todayStr(); changed = true; } });
  if (changed) { try { localStorage.setItem(PLAN_KEY, JSON.stringify(state.planList)); } catch (e) {} }
})();
const planForm = { direction: 'long', slots: [], date: _todayStr() };
let planFormOpen = false;  // 闹钟提醒填写表单默认折叠

function _planSyncNative() {
  // Android 壳内: 同步明日规划到原生侧, 用于刷新桌面卡片; 网页端无 AndroidPlan 时静默跳过
  // 同时在每条规划上补 alarms(闹铃时刻=时段前10分钟), 供「闹铃规划」卡片显示
  try {
    if (window.AndroidPlan && typeof window.AndroidPlan.syncPlan === 'function') {
      const enriched = (state.planList || []).map(p => {
        const o = Object.assign({}, p);
        if (!o.date) o.date = _todayStr();
        o.alarms = (p.slots || []).map(_slotMinus10);
        return o;
      });
      window.AndroidPlan.syncPlan(JSON.stringify(enriched));
    }
  } catch (e) {}
}

// 同步明日推荐品种到 Android 桌面「明日推荐」卡片
function _recSyncNative() {
  try {
    if (!window.AndroidPlan || typeof window.AndroidPlan.syncRecommend !== 'function') return;
    const cache = _getRecCache(true);
    const items = (cache && cache.data && cache.data.items) ? cache.data.items : [];
    // 推荐项本身没有时段字段, 借用在「闹钟提醒」里为同品种设的最早闹铃时刻作为排序依据。
    // 没设闹钟的品种 alarm_time 为空, 桌面卡片排到最后。
    const alarmBySymbol = {};
    (state.planList || []).forEach(p => {
      const sym = String(p.symbol || '').toUpperCase();
      if (!sym) return;
      const als = (p.alarms || (p.slots || []).map(_slotMinus10)).slice().sort();
      if (!als.length) return;
      if (!alarmBySymbol[sym] || als[0] < alarmBySymbol[sym]) alarmBySymbol[sym] = als[0];
    });
    const slim = items.map(x => ({
      name: x.name, symbol: x.symbol,
      direction: x.direction, direction_cn: x.direction_cn,
      entry_price: x.entry_price, stop_price: x.stop_price, target_price: x.target_price,
      score: x.score, state_cn: x.state_cn, tag: x.tag,
      alarm_time: alarmBySymbol[String(x.symbol || '').toUpperCase()] || ''
    }));
    window.AndroidPlan.syncRecommend(JSON.stringify(slim));
  } catch (e) {}
}

let __planSyncTimer = 0;
function _planSyncNativeDebounced() {
  // 止损/止盈输入会连续触发保存，合并后再同步给 Android 侧，避免每敲一个字都重排闹铃
  clearTimeout(__planSyncTimer);
  __planSyncTimer = setTimeout(_planSyncNative, 350);
}
function _planSave(deferSync) {
  try { localStorage.setItem(PLAN_KEY, JSON.stringify(state.planList)); } catch (e) {}
  if (deferSync) {
    _planSyncNativeDebounced();
  } else {
    clearTimeout(__planSyncTimer);
    _planSyncNative();
  }
}
// 页面打开时先自动清理过期/已提醒完的闹钟, 再同步给 Android 桌面卡片
_pruneFinishedPlans({ silent: true });
_planSyncNative();
// 页面停留期间每分钟检查一次: 到点提醒过后自动移除该条(无需用户手动删)
setInterval(() => {
  try {
    const removed = _pruneFinishedPlans({ silent: false });
    if (removed > 0) {
      const box = $('planBox');
      if (box && box.dataset.ready) { renderPlan(); renderPlanList(); }
      const panel = $('planRemindPanel');
      if (panel && !panel.hidden) _renderPlanRemind();
    }
  } catch (e) {}
}, 60000);
// 安卓安装包下载入口保留 sharecode 等查询参数
(function(){ try { var l = document.getElementById('appDownloadLink'); if (l && location.search) l.href = '/download' + location.search; } catch (e) {} })();

function _planResolve(raw) {
  const s = String(raw || '').trim();
  if (!s) return null;
  const vs = (state.varieties || []).filter(v => !v.is_index);
  const up = s.toUpperCase();
  let hit = vs.find(v => String(v.symbol || '').toUpperCase() === up);
  if (hit) return hit;
  hit = vs.find(v => String(v.name || '') === s);
  if (hit) return hit;
  const base = up.replace(/[0-9]+$/, '');
  hit = vs.find(v => String(v.symbol || '').toUpperCase().replace(/[0-9]+$/, '') === base);
  if (hit) return hit;
  hit = vs.find(v => {
    if (String(v.name || '').includes(s) || s.includes(String(v.name || ''))) return true;
    const toks = String(v.search || '').split('|').filter(Boolean);
    return toks.some(t => t === s || t === up || t.toUpperCase() === base);
  });
  return hit || null;
}

function refreshPlanDatalist() {
  const dl = $('planSymbolList');
  if (!dl) return;
  const vs = (state.varieties || []).filter(v => !v.is_index);
  dl.innerHTML = vs.map(v => `<option value="${_hesc(v.name)}">${_hesc(v.symbol)} · ${_hesc(v.exchange || '')}</option>`).join('');
}

function ensurePlanRendered() {
  const box = $('planBox');
  if (!box) return;
  // 进入复盘页时先清理过期/已提醒的闹钟, 再渲染
  const removed = _pruneFinishedPlans({ silent: true });
  if (!box.dataset.ready || removed > 0) { renderPlan(); box.dataset.ready = '1'; }
  refreshPlanDatalist();
}

function renderPlan() {
  const box = $('planBox');
  if (!box) return;
  box.innerHTML = `
    <div class="plan-head">
      <div class="plan-head-note">选日期 + 品种 + 方向 + 交易时段，到点由 App 通知栏提醒（各时段前 10 分钟）；评估后看评分、POC 与入场时机</div>
      <div class="plan-head-ops">
        <button id="planFormToggle" class="btn-icon plan-form-toggle" title="${planFormOpen ? '收起填写表单' : '添加规划'}">${planFormOpen ? '−' : '＋'}</button>
        ${state.planList.length ? `<button id="planEvalAllBtn" class="btn-icon" title="评估全部规划">▶</button>` : ''}
        ${state.planList.length ? `<button id="planRemindBtn" class="btn-icon plan-remind-btn" title="查看 App 内置提醒（提前10分钟通知）">⏰</button>` : ''}
        <button id="planClearAllBtn" class="btn-icon plan-clear" title="清空全部规划与已选条件">🗑</button>
      </div>
    </div>
    <div id="planFormBox" class="plan-form${planFormOpen ? '' : ' collapsed'}">
      <div class="plan-field">
        <label>标的 <small>先选品种，再选合约（与走势分析一致）</small></label>
        <div class="plan-symbol-row">
          <input id="planSymbol" list="planSymbolList" placeholder="输入品种名或代码，如 铜 / CU0" autocomplete="off">
          <select id="planContract" class="plan-contract" title="选择具体合约"><option value="">先选品种</option></select>
        </div>
        <datalist id="planSymbolList"></datalist>
      </div>
      <div class="plan-field plan-field-dir">
        <label>方向</label>
        <div class="plan-dir-group">
          <button type="button" class="plan-dir-btn up${planForm.direction === 'long' ? ' active' : ''}" data-dir="long">▲ 做多</button>
          <button type="button" class="plan-dir-btn down${planForm.direction === 'short' ? ' active' : ''}" data-dir="short">▼ 做空</button>
        </div>
      </div>
      <div class="plan-field plan-field-wide">
        <label>提醒日期 <small>默认今天 · 可选之后交易日（周末也能先设好周一）</small></label>
        <div class="plan-date-row">
          <input type="date" id="planDate" class="plan-date" value="${_hesc(planForm.date || _todayStr())}">
          <span class="plan-date-hint" id="planDateHint">${_hesc(_planDateLabel(planForm.date || _todayStr()))}</span>
        </div>
      </div>
      <div class="plan-field plan-field-wide">
        <label>交易时段 <small>可多选 · 30 分钟槽，与「时段规律」同口径</small></label>
        <div class="plan-slots" id="planSlots">
          ${PLAN_SLOTS.map(([k, l]) => `<button type="button" class="plan-slot${planForm.slots.includes(k) ? ' sel' : ''}" data-slot="${k}"><b>${k}</b><span>${l}</span></button>`).join('')}
        </div>
      </div>
      <div class="plan-field plan-field-wide">
        <label>止盈止损（可选） <small>加入前可先填价格；留空则评估后按参考方案自动填入，也能在条目里随时改</small></label>
        <div class="plan-risk-inputs">
          <input id="planStop" type="number" step="any" inputmode="decimal" placeholder="止损价">
          <input id="planTarget" type="number" step="any" inputmode="decimal" placeholder="止盈价">
        </div>
      </div>
      <div class="plan-form-foot">
        <button id="planAddBtn" class="btn-mini plan-add">＋ 加入闹钟提醒</button>
        <span id="planFormHint" class="plan-hint"></span>
      </div>
    </div>
    <div id="planList" class="plan-list"></div>
    <div id="planRemindPanel" class="plan-remind-panel" hidden></div>`;
  refreshPlanDatalist();
  bindPlanForm();
  renderPlanList();
}

function bindPlanForm() {
  const box = $('planBox');
  if (!box) return;
  const toggle = $('planFormToggle');
  if (toggle) toggle.addEventListener('click', () => {
    planFormOpen = !planFormOpen;
    const f = $('planFormBox');
    if (f) f.classList.toggle('collapsed', !planFormOpen);
    toggle.textContent = planFormOpen ? '−' : '＋';
    toggle.title = planFormOpen ? '收起填写表单' : '添加规划';
    if (planFormOpen && $('planSymbol')) $('planSymbol').focus();
  });
  box.querySelectorAll('.plan-dir-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      planForm.direction = btn.dataset.dir;
      box.querySelectorAll('.plan-dir-btn').forEach(b => b.classList.toggle('active', b === btn));
    });
  });
  box.querySelectorAll('.plan-slot').forEach(btn => {
    btn.addEventListener('click', () => {
      const k = btn.dataset.slot;
      const i = planForm.slots.indexOf(k);
      if (i >= 0) { planForm.slots.splice(i, 1); btn.classList.remove('sel'); }
      else { planForm.slots.push(k); btn.classList.add('sel'); }
    });
  });
  const dateInp = $('planDate');
  if (dateInp) {
    const onDate = () => {
      planForm.date = dateInp.value || _todayStr();
      const hint = $('planDateHint');
      if (hint) hint.textContent = _planDateLabel(planForm.date);
    };
    dateInp.addEventListener('change', onDate);
    dateInp.addEventListener('input', onDate);
  }
  const addBtn = $('planAddBtn');
  if (addBtn) addBtn.addEventListener('click', addPlanItem);
  const clearBtn = $('planClearAllBtn');
  if (clearBtn) clearBtn.addEventListener('click', clearAllPlan);
  const evalAll = $('planEvalAllBtn');
  if (evalAll) evalAll.addEventListener('click', () => {
    state.planList.forEach(p => evalPlan(p.id));
  });
  const remindBtn = $('planRemindBtn');
  if (remindBtn) remindBtn.addEventListener('click', openPlanRemind);
  const inp = $('planSymbol');
  if (inp) {
    inp.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); addPlanItem(); } });
    inp.addEventListener('input', onPlanSymbolInput);
    inp.addEventListener('change', onPlanSymbolInput);
  }
}

let __planContracts = { symbol: '', list: [], reqId: 0 };
async function loadPlanContracts(v) {
  const sel = $('planContract');
  if (!sel) return;
  const reqId = ++__planContracts.reqId;
  __planContracts.symbol = v.symbol;
  sel.innerHTML = '<option value="">加载合约中…</option>';
  try {
    const res = await fetch(`/api/contracts?symbol=${encodeURIComponent(v.symbol)}&name=${encodeURIComponent(v.name)}`);
    const data = await res.json();
    if (reqId !== __planContracts.reqId) return;
    const list = data.contracts || [];
    const cont = list.find(c => c.symbol === v.symbol);
    const continuous = { symbol: v.symbol, name: v.name + '连续', price: cont ? cont.price : 0, is_continuous: true };
    const all = [continuous, ...list.filter(c => c.symbol !== v.symbol)];
    __planContracts.list = all;
    const main = pickMainContract(list, v.symbol);
    const defSym = main ? main.symbol : v.symbol;
    sel.innerHTML = all.map(c =>
      `<option value="${_hesc(c.symbol)}" data-name="${_hesc(c.name)}"${c.symbol === defSym ? ' selected' : ''}>${_hesc(c.name)}${c.price ? ' · ' + Math.round(c.price) : ''}</option>`
    ).join('');
  } catch (e) {
    if (reqId !== __planContracts.reqId) return;
    sel.innerHTML = `<option value="${_hesc(v.symbol)}" data-name="${_hesc(v.name + '连续')}">${_hesc(v.name)}连续 · ${_hesc(v.symbol)}</option>`;
  }
}

function onPlanSymbolInput() {
  const inp = $('planSymbol');
  const sel = $('planContract');
  if (!inp || !sel) return;
  const v = _planResolve(inp.value);
  if (!v) {
    __planContracts.symbol = '';
    sel.innerHTML = '<option value="">先选品种</option>';
    return;
  }
  if (v.symbol !== __planContracts.symbol) loadPlanContracts(v);
}

function _planToNum(v) {
  if (v == null || v === '') return null;
  const n = Number(v);
  return isFinite(n) && n > 0 ? n : null;
}

function _planCalcRR(p, ev) {
  const pl = (ev && ev.available && ev.plan) || {};
  const entry = (p.entry != null && p.entry !== '') ? Number(p.entry)
    : (pl.entry != null ? Number(pl.entry) : null);
  const stop = (p.stop != null && p.stop !== '') ? Number(p.stop) : null;
  const target = (p.target != null && p.target !== '') ? Number(p.target) : null;
  if (entry == null || !isFinite(entry) || stop == null || !isFinite(stop)
    || target == null || !isFinite(target)) {
    return { ok: false, txt: '待填', sub: '止损 / 止盈' };
  }
  const long = p.direction !== 'short';
  const valid = long ? (stop < entry && target > entry) : (stop > entry && target < entry);
  if (!valid) return { ok: false, txt: '方向反了', sub: long ? '做多需 止损<入场<止盈' : '做空需 止损>入场<止盈' };
  const risk = Math.abs(entry - stop), reward = Math.abs(target - entry);
  if (risk <= 0) return { ok: false, txt: '—', sub: '' };
  const rr = reward / risk;
  return {
    ok: true, rr: Math.round(rr * 100) / 100, txt: rr.toFixed(2),
    sub: `风险 ${(risk / entry * 100).toFixed(2)}% · 空间 ${(reward / entry * 100).toFixed(2)}%`,
  };
}

function _planRound(v) {
  if (v == null || v === '' || !isFinite(Number(v))) return null;
  const n = Number(v), a = Math.abs(n);
  if (a >= 1000) return Math.round(n * 100) / 100;
  if (a >= 10) return Math.round(n * 1000) / 1000;
  return Math.round(n * 10000) / 10000;
}

function _planFillFromEval(p, ev) {
  if (!ev || !ev.available) return;
  const pl = ev.plan || {};
  if (p.entry == null && pl.entry != null) p.entry = _planRound(pl.entry);
  if (!p.entryZone && pl.entry != null) p.entryZone = pl.entry_zone || _pgNum(pl.entry);
  if (pl.stop != null && (p.stop == null || p._autoStop)) { p.stop = _planRound(pl.stop); p._autoStop = true; }
  if (pl.target != null && (p.target == null || p._autoTarget)) { p.target = _planRound(pl.target); p._autoTarget = true; }
  if ((p.poc == null || p._autoPoc) && ev.poc && ev.poc.poc != null) {
    p.poc = ev.poc.poc; p._autoPoc = true;
  }
  if ((p.pocPrice == null || p._autoPoc) && ev.poc && ev.poc.price != null) p.pocPrice = ev.poc.price;
  if ((p.pocDist == null || p._autoPoc) && ev.poc && ev.poc.dist_pct != null) p.pocDist = ev.poc.dist_pct;
  if (!p.timing && ev.timing && ev.timing.when) p.timing = ev.timing.when;
  if (!p.timingNote && ev.timing && ev.timing.text) p.timingNote = ev.timing.text;
}

function planMetaHtml(p, ev) {
  const e = ev && ev.available ? ev : null;
  const pl = (e && e.plan) || {};
  const entry = (p.entry != null && p.entry !== '') ? Number(p.entry)
    : (pl.entry != null ? Number(pl.entry) : null);
  const entryRaw = p.entryZone || (entry != null ? _pgNum(entry) : '—');
  const entryTxt = _hesc(entryRaw);
  const rr = _planCalcRR(p, ev);
  const rrCls = rr.ok ? (rr.rr < 1.2 ? 'weak' : 'good') : 'bad';
  const pocObj = e && e.poc ? e.poc : null;
  const pocVal = (pocObj && pocObj.poc != null) ? pocObj.poc : p.poc;
  const pocPrice = (pocObj && pocObj.price != null) ? pocObj.price : p.pocPrice;
  const pocDist = (pocObj && pocObj.dist_pct != null) ? pocObj.dist_pct : p.pocDist;
  const pocRole = pocObj && pocObj.role ? pocObj.role : '';
  const pocNote = (pocObj && pocObj.text) ? pocObj.text : (p.pocNote || '');
  const distTxt = pocDist == null ? '' : `${pocDist > 0 ? '+' : ''}${pocDist}%`;
  const timingObj = e && e.timing ? e.timing : null;
  const timingWhen = (timingObj && timingObj.when) ? timingObj.when : (p.timing || '');
  const timingText = (timingObj && timingObj.text) ? timingObj.text : (p.timingNote || '');
  const foot = [];
  if (p.source) foot.push(`<span class="plan-src">来源：${_hesc(p.source)}</span>`);
  if (p.target2 != null && p.target2 !== '') foot.push(`<span class="plan-src">目标2 <b>${_pgNum(p.target2)}</b></span>`);
  if (p.rr != null && p.rr !== '') foot.push(`<span class="plan-src">体检参考盈亏比 <b>${_pgNum(p.rr)}</b></span>`);
  return `
    <div class="plan-risk-row">
      <div class="plan-risk-cell entry"><span>入场参考</span><b title="${_hesc(entryRaw)}">${entryTxt}</b></div>
      <div class="plan-risk-cell stop"><span>止损 <i>可改</i></span><input type="number" step="any" inputmode="decimal" class="plan-risk-input" data-risk="stop" value="${p.stop == null ? '' : p.stop}" placeholder="待填"></div>
      <div class="plan-risk-cell target"><span>止盈 <i>可改</i></span><input type="number" step="any" inputmode="decimal" class="plan-risk-input" data-risk="target" value="${p.target == null ? '' : p.target}" placeholder="待填"></div>
      <div class="plan-risk-cell rr"><span>盈亏比</span><b class="plan-rr-val ${rrCls}">${rr.txt}</b><small>${_hesc(rr.sub)}</small></div>
    </div>
    <div class="plan-info-grid">
      <div class="plan-info poc">
        <div class="plan-info-top"><i>当前 POC</i>${pocVal != null ? `<b>${_pgNum(pocVal)}</b>` : '<b class="dim">评估后显示</b>'}
          ${pocDist != null ? `<em class="${pocDist >= 0 ? 'up' : 'down'}">${distTxt}</em>` : ''}
          ${pocRole ? `<span class="plan-poc-role">${_hesc(pocRole)}</span>` : ''}
          ${pocPrice != null ? `<small>现价 ${_pgNum(pocPrice)}</small>` : ''}</div>
        ${pocNote ? `<div class="plan-info-text">${_hesc(pocNote)}</div>` : ''}
      </div>
      <div class="plan-info timing">
        <div class="plan-info-top"><i>入场时机</i>${timingWhen ? `<b>${_hesc(timingWhen)}</b>` : '<b class="dim">评估后显示</b>'}</div>
        ${timingText ? `<div class="plan-info-text">${_hesc(timingText)}</div>` : ''}
      </div>
    </div>
    ${foot.length ? `<div class="plan-meta-foot">${foot.join('')}</div>` : ''}`;
}

function bindPlanRiskInputs(scope) {
  if (!scope) return;
  scope.querySelectorAll('.plan-risk-input').forEach(inp => {
    inp.addEventListener('input', () => {
      const item = inp.closest('.plan-item');
      const id = item && item.dataset.id;
      const p = state.planList.find(x => x.id === id);
      if (!p) return;
      const key = inp.dataset.risk === 'target' ? 'target' : 'stop';
      p[key] = _planToNum(inp.value);
      if (key === 'stop') p._autoStop = false;
      if (key === 'target') p._autoTarget = false;
      _planSave(true);  // 连续输入时合并同步，松手后 350ms 内重排提醒
      const rr = _planCalcRR(p, state.planEval[id]);
      const el = item.querySelector('.plan-rr-val');
      const sub = item.querySelector('.plan-risk-cell.rr small');
      if (el) {
        el.textContent = rr.txt;
        el.className = 'plan-rr-val ' + (rr.ok ? (rr.rr < 1.2 ? 'weak' : 'good') : 'bad');
      }
      if (sub) sub.textContent = rr.sub;
    });
  });
}

function addPlanItem() {
  const inp = $('planSymbol');
  const hint = $('planFormHint');
  const raw = inp ? inp.value : '';
  const v = _planResolve(raw);
  if (!v) {
    if (hint) hint.textContent = raw.trim() ? `没找到「${raw.trim()}」，请从下拉里选品种` : '请先选择标的';
    if (inp) inp.focus();
    return;
  }
  if (!planForm.slots.length) {
    if (hint) hint.textContent = '请至少选择一个交易时段';
    return;
  }
  if (state.planList.length >= 30) {
    if (hint) hint.textContent = '最多 30 条规划，可先删除或一键清除';
    return;
  }
  const sortedSlots = PLAN_SLOTS.map(x => x[0]).filter(k => planForm.slots.includes(k));
  const dirLabel = planForm.direction === 'long' ? '做多' : '做空';
  const pdate = planForm.date || _todayStr();
  // 合约: 取下拉所选; 若尚未加载完成则回退为品种连续
  const sel = $('planContract');
  let csym = v.symbol;
  let cname = v.name + '连续';
  if (sel && sel.value) {
    csym = sel.value;
    const opt = sel.options[sel.selectedIndex];
    cname = (opt && opt.dataset.name) || csym;
  }
  const dup = state.planList.find(p => p.symbol === csym && p.direction === planForm.direction
    && p.slots.join(',') === sortedSlots.join(',') && (p.date || _todayStr()) === pdate);
  if (dup) {
    if (hint) hint.textContent = '同日期同品种同方向同时段的闹钟已经在列表里了';
    return;
  }
  const id = 'p' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
  const stopIn = _planToNum(($('planStop') || {}).value);
  const targetIn = _planToNum(($('planTarget') || {}).value);
  state.planList.unshift({
    id, date: pdate, symbol: csym, name: v.name, contract: cname,
    direction: planForm.direction, slots: sortedSlots,
    stop: stopIn, target: targetIn,
    _autoStop: false, _autoTarget: false,
  });
  _planSave();
  // 重置表单: 清空品种与时段, 方向保留, 日期回到今天
  planForm.slots = [];
  planForm.date = _todayStr();
  __planContracts.symbol = '';
  if (inp) inp.value = '';
  renderPlan();
  const h = $('planFormHint');
  if (h) h.textContent = `已加入：${_planDateLabel(pdate)} · ${v.name} ${cname} · ${dirLabel}`;
}

// 供其它页面调用(如走势分析页的时段规律): 直接加入一条规划
function addPlanEntry(entry) {
  const sym = String((entry && entry.symbol) || '').trim();
  const dir = entry && entry.direction === 'short' ? 'short' : 'long';
  if (!sym) { toast('缺少合约代码', 'error'); return false; }
  const sl = (entry && entry.slots) || [];
  const sorted = PLAN_SLOTS.map(x => x[0]).filter(k => sl.includes(k));
  if (!sorted.length) { toast('请先选择交易时段', 'error'); return false; }
  if (!state.planList) state.planList = [];
  if (state.planList.length >= 30) { toast('最多 30 条闹钟提醒，可先删除或清除', 'error'); return false; }
  const pdate = (entry && entry.date) || _todayStr();
  const dup = state.planList.find(p => p.symbol === sym && p.direction === dir
    && p.slots.join(',') === sorted.join(',') && (p.date || _todayStr()) === pdate);
  if (dup) { toast('这条闹钟提醒已在列表中（同日期/合约/方向/时段）', ''); return false; }
  const id = 'p' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
  const n = v => _planToNum(v);
  state.planList.unshift({
    id, date: pdate, symbol: sym, name: (entry && entry.name) || sym,
    contract: (entry && entry.contract) || '', direction: dir, slots: sorted,
    source: (entry && entry.source) || '',
    entry: n(entry && entry.entry),
    entryZone: (entry && entry.entryZone) || '',
    stop: n(entry && entry.stop),
    target: n(entry && entry.target),
    target2: n(entry && entry.target2),
    rr: n(entry && entry.rr),
    poc: n(entry && entry.poc),
    pocPrice: n(entry && entry.pocPrice),
    pocDist: (entry && entry.pocDist != null && entry.pocDist !== '') ? Number(entry.pocDist) : null,
    pocNote: (entry && entry.pocNote) || '',
    timing: (entry && entry.timing) || '',
    timingNote: (entry && entry.timingNote) || '',
    _autoStop: false, _autoTarget: false, _autoPoc: false,
  });
  _planSave();
  const box = $('planBox');
  if (box && box.dataset.ready) renderPlan();
  // 加入后展开「闹钟提醒」折叠卡, 保证用户能看到新加入的条目
  const planCard = $('planCard');
  if (planCard && planCard.classList.contains('collapsed')) {
    planCard.classList.remove('collapsed');
    const st = getFoldState(); st[planCard.dataset.foldKey || 'planCard'] = false; saveFoldState(st);
  }
  return true;
}

function clearAllPlan() {
  state.planList = [];
  state.planEval = {};
  planForm.slots = [];
  planForm.direction = 'long';
  planForm.date = _todayStr();
  planFormOpen = false;
  _planSave();
  const inp = $('planSymbol');
  if (inp) inp.value = '';
  renderPlan();
  toast('已清除全部闹钟提醒');
}

// ============ 闹钟提醒 → App 内置提醒（提前10分钟，Android 通知栏） ============
function _slotMinus10(k) {
  const [h, m] = k.split(':').map(Number);
  let t = h * 60 + m - 10;
  if (t < 0) t += 1440;
  return `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`;
}
function _appReminderStatus() {
  // Android 壳返回: ok / no_notif(未开通知权限) / inexact(未开精确闹钟) / ''(旧版 App 无此接口)
  try {
    if (window.AndroidPlan && typeof window.AndroidPlan.reminderStatus === 'function') {
      return String(window.AndroidPlan.reminderStatus() || '');
    }
  } catch (e) {}
  return '';
}
function _planRemindTotal() {
  return state.planList.reduce((n, p) => n + (p.slots || []).length, 0);
}
function _renderPlanRemind() {
  const panel = $('planRemindPanel');
  if (!panel) return;
  const inApp = !!(window.AndroidPlan && typeof window.AndroidPlan.syncPlan === 'function');
  const status = inApp ? _appReminderStatus() : '';
  const items = state.planList.slice().sort((a, b) => ((a.date || '') + ((a.slots || [])[0] || '')).localeCompare((b.date || '') + ((b.slots || [])[0] || ''))).map(p => {
    const dirTxt = p.direction === 'long' ? '做多' : '做空';
    const times = (p.slots || []).map(k => {
      const past = _planAlarmPast(p, k);
      return `<span class="prm-time${past ? ' past' : ''}"><b>${_slotMinus10(k)}</b> 提醒<i>${_hesc(k)} 时段${past ? ' · 已过' : ''}</i></span>`;
    }).join('');
    return `<div class="prm-item">
      <div class="prm-item-head"><b>${_hesc(p.name)} ${_hesc(p.symbol)}</b>
        <label class="prm-date prm-date-edit" title="点击修改这条提醒的日期">
          <input type="date" class="prm-date-input" data-id="${_hesc(p.id)}" value="${_hesc(p.date || _todayStr())}" aria-label="修改提醒日期">
          <span>${_hesc(_planDateLabel(p.date))}</span>
        </label>
        <span class="plan-dir-chip ${p.direction === 'long' ? 'up' : 'down'}">${dirTxt}</span>
        <span class="prm-adv">提前 10 分钟</span></div>
      <div class="prm-item-slots">${times || '<span class="prm-none">未选时段</span>'}</div>
    </div>`;
  }).join('');
  const totalEvents = _planRemindTotal();
  const dlLink = `/download${location.search || ''}`;
  let statusHtml;
  if (!inApp) {
    statusHtml = `<div class="prm-status warn">当前是浏览器页面，关闭后无法到点提醒；用 Android App 打开会自动同步为 App 内置通知。<a href="${dlLink}" target="_blank" rel="noopener">下载 App →</a></div>`;
  } else if (!status) {
    statusHtml = `<div class="prm-status warn">当前安装的 App 版本较旧，升级到 v1.7.0 后可按所选日期到点提醒（系统通知）。</div>`;
  } else if (status === 'no_notif') {
    statusHtml = `<div class="prm-status warn">通知权限未开启，到点不会弹出提醒。<button type="button" class="btn-mini prm-settings">去开启通知</button></div>`;
  } else if (status === 'inexact') {
    statusHtml = `<div class="prm-status warn">系统未允许精确提醒，通知可能延迟几分钟。<button type="button" class="btn-mini prm-settings">去开启精确闹钟</button></div>`;
  } else {
    statusHtml = `<div class="prm-status ok">✓ 已同步到 App 闹钟提醒：按所选日期，在各时段前 10 分钟由系统通知栏提醒。</div>`;
  }
  panel.innerHTML = `
    <div class="prm-head"><b>⏰ 闹钟提醒（提前10分钟）</b>
      <button type="button" class="prm-close" title="关闭">✕</button></div>
    ${statusHtml}
    <div class="prm-quick-date">
      <label>新增提醒的日期 <small>默认今天 · 选好后点右上「＋」添加</small></label>
      <div class="prm-quick-date-row">
        <input type="date" class="prm-quick-date-input" value="${_hesc(planForm.date || _todayStr())}" aria-label="选择新增提醒日期">
        <span class="prm-quick-date-hint">${_hesc(_planDateLabel(planForm.date || _todayStr()))}</span>
        <button type="button" class="btn-mini prm-quick-add">＋ 用这个日期添加</button>
      </div>
    </div>
    <div class="prm-list">${items || '<div class="prm-none">还没有闹钟提醒，先在右上「＋」里添加日期、标的与交易时段。</div>'}</div>
    <div class="prm-foot">
      <button type="button" class="btn-icon prm-sync-all" title="重新同步到 App 提醒">↻</button>
      <span class="prm-tip">共 ${state.planList.length} 条提醒 · ${totalEvents} 个时刻 · 点日期可修改 · 按日期在时段前 10 分钟通知</span>
    </div>`;
  panel.querySelector('.prm-close').addEventListener('click', () => { panel.hidden = true; });
  // 面板顶部: 选择"新增提醒日期", 同步到填写表单并记住
  const qdInp = panel.querySelector('.prm-quick-date-input');
  const onQD = () => {
    if (!qdInp) return;
    planForm.date = qdInp.value || _todayStr();
    const hint = panel.querySelector('.prm-quick-date-hint');
    if (hint) hint.textContent = _planDateLabel(planForm.date);
    const formInp = $('planDate');
    if (formInp) formInp.value = planForm.date;
    const formHint = $('planDateHint');
    if (formHint) formHint.textContent = _planDateLabel(planForm.date);
  };
  if (qdInp) {
    qdInp.addEventListener('change', onQD);
    qdInp.addEventListener('input', onQD);
  }
  const qdAdd = panel.querySelector('.prm-quick-add');
  if (qdAdd) qdAdd.addEventListener('click', () => {
    onQD();
    planFormOpen = true;
    const formBox = $('planFormBox');
    if (formBox) formBox.classList.remove('collapsed');
    const toggle = $('planFormToggle');
    if (toggle) { toggle.textContent = '−'; toggle.title = '收起填写表单'; }
    panel.hidden = true;
    if ($('planSymbol')) $('planSymbol').focus();
  });
  // 每条提醒: 直接点日期修改该条提醒日期, 保存 + 重同步 App
  panel.querySelectorAll('.prm-date-input').forEach(inp => {
    const onChange = () => {
      const p = state.planList.find(x => String(x.id) === String(inp.dataset.id));
      if (!p) return;
      const ds = inp.value || _todayStr();
      if ((p.date || '') === ds) return;
      p.date = ds;
      _planSave();
      _renderPlanRemind();
      renderPlanList();
      toast(`已改提醒日期：${_planDateLabel(ds)}`, 'success');
    };
    inp.addEventListener('change', onChange);
    inp.addEventListener('input', onChange);
  });
  const settingsBtn = panel.querySelector('.prm-settings');
  if (settingsBtn) settingsBtn.addEventListener('click', () => {
    try {
      if (window.AndroidPlan && typeof window.AndroidPlan.openReminderSettings === 'function') {
        window.AndroidPlan.openReminderSettings();
        return;
      }
    } catch (e) {}
    toast('请到系统设置 → 应用 → 期货复盘 → 通知 中开启', '');
  });
  const syncBtn = panel.querySelector('.prm-sync-all');
  if (syncBtn) syncBtn.addEventListener('click', () => {
    _planSyncNative();
    _renderPlanRemind();
    const s = inApp ? _appReminderStatus() : '';
    if (!inApp) toast('已保存闹钟提醒；请在 Android App 内打开以启用到点通知', '');
    else if (s === 'no_notif') toast('已同步，但通知权限未开启，请点「去开启通知」', 'error');
    else if (s === 'inexact') toast('已同步，建议开启精确闹钟保证准点提醒', '');
    else if (!s) toast('已同步，但当前 App 版本过旧，请升级到 v1.7.0', 'error');
    else toast(`已同步 ${totalEvents} 个闹钟提醒（按日期，提前10分钟通知）`, 'success');
  });
}
function openPlanRemind() {
  const panel = $('planRemindPanel');
  if (!panel) return;
  panel.hidden = !panel.hidden;
  if (!panel.hidden) _renderPlanRemind();
}

function _ptlTime(p) {
  // 时间轴节点时间: 取所选时段里最早的一个
  const k = (p.slots || [])[0] || '';
  return k || '待定';
}
function _ptlVerdict(ev) {
  if (!ev || !ev.available) return { cls: 'na', txt: '未评估' };
  const map = { go: ['go', '可做'], caution: ['caution', '审慎'], watch: ['watch', '观察'], avoid: ['avoid', '回避'] };
  const v = map[ev.verdict] || ['watch', '观察'];
  return { cls: v[0], txt: `${ev.score} · ${v[1]}` };
}

function renderPlanList() {
  const box = $('planList');
  if (!box) return;
  if (!state.planList.length) {
    box.innerHTML = `<div class="plan-empty">还没有闹钟提醒。点右上「＋」展开表单，选好日期、标的、方向与时段后加入，到点由 App 通知栏提醒；再点节点展开详情查看评分与执行方案。</div>`;
    return;
  }
  // 先按日期、再按首个时段排序, 让时间轴按时间推进
  const order = PLAN_SLOTS.map(x => x[0]);
  const sorted = state.planList.slice().sort((a, b) => {
    const da = a.date || _todayStr(), db = b.date || _todayStr();
    if (da !== db) return da < db ? -1 : 1;
    const ia = order.indexOf(_ptlTime(a)), ib = order.indexOf(_ptlTime(b));
    return (ia < 0 ? 999 : ia) - (ib < 0 ? 999 : ib);
  });
  box.innerHTML = `<div class="ptl">${sorted.map(p => {
    const slotTxt = (p.slots || []).map(k => {
      const sl = PLAN_SLOTS.find(x => x[0] === k);
      return `${k}${sl ? ' ' + sl[1] : ''}`;
    }).join('、');
    const ev = state.planEval[p.id];
    const dirCls = p.direction === 'long' ? 'up' : 'down';
    const dirTxt = p.direction === 'long' ? '▲ 做多' : '▼ 做空';
    const vf = _ptlVerdict(ev);
    const open = !!(state.planOpen && state.planOpen[p.id]);
    return `<section class="ptl-node${open ? ' open' : ''}" data-id="${p.id}">
      <button type="button" class="ptl-head" data-toggle="${p.id}" aria-expanded="${open}">
        <span class="ptl-axis"><i class="ptl-dot ${dirCls}"></i></span>
        <span class="ptl-time">${_hesc(_ptlTime(p))}</span>
        <span class="ptl-main">
          <span class="ptl-name" title="${_hesc(p.contract || p.symbol)}">${_hesc(p.name)} <small>${_hesc(p.symbol)}</small></span>
          <span class="ptl-sub"><em class="ptl-date">${_hesc(_planDateLabel(p.date))}</em> · ${_hesc(slotTxt)}</span>
        </span>
        <span class="plan-dir-chip ${dirCls}">${dirTxt}</span>
        <span class="ptl-verdict ${vf.cls}">${_hesc(vf.txt)}</span>
        <span class="ptl-caret">${open ? '▾' : '▸'}</span>
      </button>
      <div class="ptl-detail" id="ptlDetail-${p.id}"${open ? '' : ' hidden'}>
        <div class="ptl-detail-inner">
          <div class="ptl-detail-ops">
            <button class="btn-mini plan-eval-btn" data-id="${p.id}">${ev ? '重新评估' : '评估'}</button>
            <button type="button" class="btn-mini plan-kline-btn" data-id="${p.id}" title="弹出该合约K线并标注执行方案">📈 K线图文</button>
            <button class="btn-mini plan-del-btn" data-id="${p.id}" title="删除这条规划">✕</button>
          </div>
          <div class="plan-meta" id="planMeta-${p.id}">${planMetaHtml(p, ev)}</div>
          <div class="plan-eval" id="planEval-${p.id}">${ev ? planEvalHtml(ev) : ''}</div>
        </div>
      </div>
    </section>`;
  }).join('')}</div>`;
  bindPlanRiskInputs(box);
  box.querySelectorAll('.ptl-head').forEach(h => {
    h.addEventListener('click', () => {
      const id = h.dataset.toggle;
      state.planOpen = state.planOpen || {};
      const now = !state.planOpen[id];
      state.planOpen[id] = now;
      const node = h.closest('.ptl-node');
      const detail = $('ptlDetail-' + id);
      node.classList.toggle('open', now);
      h.setAttribute('aria-expanded', String(now));
      h.querySelector('.ptl-caret').textContent = now ? '▾' : '▸';
      if (detail) detail.hidden = !now;
    });
  });
  box.querySelectorAll('.plan-eval-btn').forEach(btn => {
    btn.addEventListener('click', e => { e.stopPropagation(); evalPlan(btn.dataset.id); });
  });
  box.querySelectorAll('.plan-kline-btn').forEach(btn => {
    btn.addEventListener('click', e => { e.stopPropagation(); openPlanKline(btn.dataset.id); });
  });
  box.querySelectorAll('.plan-del-btn').forEach(btn => {
    btn.addEventListener('click', e => {
      e.stopPropagation();
      const id = btn.dataset.id;
      state.planList = state.planList.filter(p => p.id !== id);
      delete state.planEval[id];
      if (state.planOpen) delete state.planOpen[id];
      _planSave();
      renderPlan();
      toast('已删除该条规划');
    });
  });
}

async function evalPlan(id) {
  const p = state.planList.find(x => x.id === id);
  if (!p) return;
  const box = $('planEval-' + id);
  const btn = document.querySelector(`.plan-eval-btn[data-id="${id}"]`);
  // 点评估时自动展开对应时间轴节点
  const node = document.querySelector(`.ptl-node[data-id="${id}"]`);
  if (node && !node.classList.contains('open')) {
    state.planOpen = state.planOpen || {};
    state.planOpen[id] = true;
    node.classList.add('open');
    const head = node.querySelector('.ptl-head');
    if (head) { head.setAttribute('aria-expanded', 'true'); const c = head.querySelector('.ptl-caret'); if (c) c.textContent = '▾'; }
    const detail = $('ptlDetail-' + id);
    if (detail) detail.hidden = false;
  }
  if (box) box.innerHTML = '<div class="plan-loading"><span class="rec-spin"></span>正在评估：日线结构 + 所选时段规律…</div>';
  if (btn) { btn.disabled = true; btn.textContent = '评估中...'; }
  try {
    const qs = new URLSearchParams({
      symbol: p.symbol, name: p.name, direction: p.direction, slots: p.slots.join(','),
    });
    const res = await fetch('/api/plan-eval?' + qs.toString());
    const ev = await res.json();
    state.planEval[id] = ev;
    if (ev && ev.available) {
      _planFillFromEval(p, ev);
      _planSave();
    }
    const meta = $('planMeta-' + id);
    if (meta) {
      meta.innerHTML = planMetaHtml(p, ev);
      bindPlanRiskInputs(meta);
    }
    if (box) box.innerHTML = planEvalHtml(ev);
    const vb = document.querySelector(`.ptl-node[data-id="${id}"] .ptl-verdict`);
    if (vb) { const vf = _ptlVerdict(ev); vb.className = 'ptl-verdict ' + vf.cls; vb.textContent = vf.txt; }
  } catch (e) {
    if (box) box.innerHTML = `<div class="empty-hint">${_hesc(e.message || '评估失败')}，请稍后重试</div>`;
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '重新评估'; }
  }
}

function planEvalHtml(ev) {
  if (!ev || !ev.available) {
    return `<div class="empty-hint">${_hesc((ev && ev.reason) || '评估不可用')}</div>`;
  }
  const vcls = { go: 'go', caution: 'caution', watch: 'watch', avoid: 'avoid' }[ev.verdict] || 'watch';
  const dims = (ev.dims || []).map(d => {
    const pct = d.max ? Math.max(0, Math.min(100, d.score / d.max * 100)) : 0;
    return `<div class="plan-dim">
      <div class="plan-dim-top">
        <span class="plan-dim-label">${_hesc(d.label)}</span>
        <span class="plan-dim-tag">${_hesc(d.tag || '')}</span>
        <b>${d.score}<small>/${d.max}</small></b>
      </div>
      <div class="plan-dim-bar"><i style="width:${pct.toFixed(0)}%"></i></div>
      <div class="plan-dim-text">${_hesc(d.text || '')}</div>
    </div>`;
  }).join('');
  const slotRows = (ev.slot_eval || []).map(s => {
    const bits = [];
    if (s.dir_rate != null) bits.push(`方向同向 ${s.dir_rate}%`);
    if (s.active_rate != null) bits.push(`异变出现率 ${s.active_rate}%`);
    if (s.calm_freq != null) bits.push(`盘整 ${s.calm_freq}%`);
    return `<div class="plan-slot-row ${_hesc(s.tag || 'neutral')}">
      <div class="plan-slot-row-top">
        <b>${_hesc(s.key)} ${_hesc(s.label || '')}</b>
        <span class="plan-slot-tag ${_hesc(s.tag || 'neutral')}">${_hesc(s.tag_cn || '')}</span>
        <em>${s.score} 分</em>
        <small>${bits.length ? _hesc(bits.join(' · ')) : ''}</small>
      </div>
      <div class="plan-slot-text">${_hesc(s.text || '')}</div>
    </div>`;
  }).join('');
  const pl = ev.plan || {};
  const risks = (ev.risks || []).length
    ? ev.risks.map(r => `<div class="plan-risk"><b>!</b><span>${_hesc(r)}</span></div>`).join('')
    : '<div class="plan-risk ok"><b>✓</b><span>未发现明显的结构冲突，仍请严格按止损与时段执行。</span></div>';
  return `<div class="plan-res">
    <div class="plan-score-row">
      <div class="plan-score ${vcls}"><b>${ev.score}</b><small>/100</small></div>
      <div class="plan-verdict-wrap">
        <span class="plan-verdict ${vcls}">${_hesc(ev.verdict_cn)}</span>
        <div class="plan-summary">${_hesc(ev.summary)}</div>
        <div class="plan-quote">${_hesc(ev.date || '')} 收盘价 <b>${ev.price ?? '—'}</b> · 日线趋势${_hesc((ev.trend || {}).label || '')} · 结构口径 ${_hesc(ev.analysis_symbol || ev.symbol || '')}</div>
      </div>
    </div>
    <div class="plan-dims">${dims}</div>
    ${slotRows ? `<div class="plan-slot-eval"><div class="plan-sec-title">所选时段适配 <span>按「时段规律 + 趋势趋同」口径逐时段评估</span></div>${slotRows}</div>` : ''}
    <div class="plan-exec">
      <div class="plan-sec-title">参考执行方案 <span>不是指令，请按自己的仓位与风控调整</span></div>
      <div class="plan-exec-grid">
        <div><i>参考入场</i><b>${pl.entry ?? '—'}</b></div>
        <div><i>参考止损</i><b>${pl.stop ?? '—'}</b></div>
        <div><i>第一目标</i><b>${pl.target ?? '—'}</b></div>
        <div><i>盈亏比</i><b>${pl.rr ?? '—'}</b></div>
      </div>
      <div class="plan-exec-lines">
        <div><b>入场</b><span>${_hesc(pl.entry_text || '')}</span></div>
        <div><b>止损</b><span>${_hesc(pl.stop_text || '')}</span></div>
        <div><b>执行</b><span>${_hesc(pl.trigger || '')}</span></div>
        <div><b>放弃</b><span>${_hesc(pl.invalid || '')}</span></div>
        <div><b>目标</b><span>${_hesc(pl.target_text || '')}</span></div>
      </div>
    </div>
    <div class="plan-risks"><div class="plan-sec-title">风险提示</div>${risks}</div>
    <div class="plan-note">${_hesc(ev.note || '')}</div>
  </div>`;
}

// ==================== 复盘: 明日观察推荐 ====================
// 推荐结果缓存到浏览器本地: 日常进入秒开, 只有手动点「刷新推荐」才强制重算并回写缓存。
const REC_CACHE_KEY = 'futures_recommend_cache_v1';
const REC_CACHE_MAX_AGE_MS = 24 * 60 * 60 * 1000;  // 最多缓存 1 天, 过期或跨自然日自动重扫
function _localDayKey(ts) {
  const d = new Date(ts);
  return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
}
function _getRecCache(allowStale = false) {
  try {
    const o = JSON.parse(localStorage.getItem(REC_CACHE_KEY) || 'null');
    if (!o || !o.data || !o.ts) return null;
    const stale = (Date.now() - o.ts) > REC_CACHE_MAX_AGE_MS ||
                  _localDayKey(o.ts) !== _localDayKey(Date.now());
    if (stale) {
      if (!allowStale) localStorage.removeItem(REC_CACHE_KEY);
      return allowStale ? o : null;
    }
    return o;
  } catch (e) {}
  return null;
}
function _setRecCache(data) {
  try { localStorage.setItem(REC_CACHE_KEY, JSON.stringify({ ts: Date.now(), data })); } catch (e) {}
}
if ($('recRefreshBtn')) {
  $('recRefreshBtn').addEventListener('click', () => loadRecommendations(true));
}

async function loadRecommendations(force = false) {
  const body = $('recommendBody');
  if (!body) return;
  if (state.recommendLoaded && !force) return;
  // 非强制: 优先吃本地缓存, 不发请求, 秒开; 手动刷新才重算
  if (!force) {
    const cache = _getRecCache();
    if (cache) {
      renderRecommendations(cache.data, cache.ts);
      state.recommendLoaded = true;
      return;
    }
  }
  const btn = $('recRefreshBtn');
  setBtnLoading(btn, true);
  body.innerHTML = `<div class="rec-loading"><span class="rec-spin"></span>${force ? '正在重新扫描全市场并对照你的交易记录，约需 20 秒...' : '缓存已超过 1 天，正在重新扫描全市场，约需 20 秒...'}</div>`;
  try {
    // 后端日缓存 + 前端本地缓存双层; 只有手动点「刷新推荐」才带 refresh=1 强制重算
    const res = await fetch('/api/watch-recommend?limit=6' + (force ? '&refresh=1' : ''));
    if (!res.ok) throw new Error('推荐生成失败');
    const d = await res.json();
    const ts = Date.now();
    _setRecCache(d);
    renderRecommendations(d, ts);
    state.recommendLoaded = true;
  } catch (e) {
    body.innerHTML = `<div class="empty-hint">${e.message || '推荐生成失败'}，请稍后点「刷新推荐」重试</div>`;
    if (!state.signalLoaded) loadSignalStats();
  } finally {
    setBtnLoading(btn, false);
  }
}

function renderRecommendations(d, cacheTs) {
  const body = $('recommendBody');
  if (!body) return;
  const items = d.items || [];
  // 无论网页还是 Android 壳, 有推荐就同步一次给桌面「明日推荐」卡片
  _recSyncNative();
  if (!items.length) {
    body.innerHTML = `<div class="empty-hint">当前没有同时满足条件的品种（已剔除活跃度<${d.activity_floor || 30} 的冷门合约），明天先观察，不强行找机会。</div>`;
    return;
  }
  const tagCls = { ready: 'rec-ready', trend: 'rec-trend', entry: 'rec-entry', extreme: 'rec-extreme', familiar: 'rec-familiar' };
  // 明日宏观事件对所有品种相同, 提到清单标题下方统一展示一次, 不在每张卡片里重复
  const isCommonEvent = f => /^明日\s*\d+\s*条高影响事件：/.test(f || '');
  const commonEvents = [];
  items.forEach(x => (x.risk_flags || []).forEach(f => {
    if (isCommonEvent(f) && !commonEvents.includes(f)) commonEvents.push(f);
  }));
  const cards = items.map((x, i) => {
    const up = x.direction === 'up';
    const dirCls = up ? 'rec-up' : 'rec-down';
    const metricHtml = (x.metrics || []).filter(([k]) => k !== '活跃度')
      .map(([k, v]) => `<span class="rec-metric"><i>${k}</i><b>${v == null ? '—' : v}</b></span>`).join('');
    const fam = x.familiar ? `<span class="rec-fam">复盘 ${x.familiar.count} 笔 · ${x.familiar.pnl > 0 ? '+' : ''}${Math.round(x.familiar.pnl)}</span>` : '';
    const fund = x.fundamentals || {};
    const fundChips = [];
    if (fund.inventory && fund.inventory.available) fundChips.push(`库存${fund.inventory.trend} · ${fund.inventory.percentile}%分位`);
    if (fund.term && fund.term.available) fundChips.push(fund.term.label + ' ' + fund.term.spread_pct + '%');
    if (fund.receipt && fund.receipt.available) fundChips.push(`仓单 ${fund.receipt.change > 0 ? '+' : ''}${fund.receipt.change}`);
    // 期权/外盘冲突已由下方专用提示条(optChip/extChip)展示, risk_flags 里同一条不再重复渲染
    const isDupCheckFlag = f => /^⚠\s*(期权|外盘)/.test(String(f || ''));
    const flags = (x.risk_flags || []).filter(f => !isCommonEvent(f) && !isDupCheckFlag(f)).slice(0, 2);
    const oc = x.option_check || {};
    const pcrTxt = oc.pcr != null ? ` PCR ${oc.pcr}` : '';
    const optChip = oc.available
      ? (oc.conflict
        ? `<div class="rec-opt rec-opt-bad" title="${_hesc(oc.text || '')}">⚠ 期权方向冲突：${_hesc(oc.label || '')}${pcrTxt}（已降权）</div>`
        : oc.aligned
          ? `<div class="rec-opt rec-opt-ok" title="${_hesc(oc.text || '')}">✓ 期权同向：${_hesc(oc.label || '')}${pcrTxt}</div>`
          : `<div class="rec-opt rec-opt-neutral" title="${_hesc(oc.text || '')}">期权中性${pcrTxt}（不构成方向确认）</div>`)
      : '';
    const ec = x.ext_check || {};
    const extChip = ec.available
      ? (ec.conflict
        ? `<div class="rec-opt rec-ext-bad" title="${_hesc(ec.summary || '')}">⚠ ${_hesc(ec.note || '外盘方向与本次信号相反')}</div>`
        : ec.aligned
          ? `<div class="rec-opt rec-ext-ok" title="${_hesc(ec.summary || '')}">✓ ${_hesc(ec.note || '外盘同向')}</div>`
          : `<div class="rec-opt rec-ext-neutral" title="${_hesc(ec.summary || '')}">${_hesc(ec.note || '外盘中性，不构成方向确认')}</div>`)
      : '';
    const stateCls = x.state === 'armed' ? 'rec-state-armed' : 'rec-state-watch';
    const act = x.activity;
    const actChip = act == null ? '' :
      `<span class="rec-act${act < 45 ? ' rec-act-low' : ''}" title="全市场活跃度分位 ${act}（${x.activity_label || ''}）· 低于 ${d.activity_floor || 30} 不进本清单">活跃 ${act}</span>`;
    return `
      <article class="rec-item ${tagCls[x.tag_key] || 'rec-trend'}" data-idx="${i}" data-symbol="${x.symbol}" data-name="${x.name}" tabindex="0" role="button" aria-label="查看 ${x.name} 明日观察K线图">
        <div class="rec-item-top">
          <span class="rec-tag">${x.tag}</span>
          <span class="rec-state ${stateCls}" title="${x.state_action || ''}">${x.state_cn || '观察中'}</span>
          <span class="rec-rank">0${i + 1}</span>
          <span class="rec-score">${x.score}</span>
        </div>
        <div class="rec-name-row">
          <span class="rec-name">${x.name}<small>${x.symbol}</small><small class="rec-sector">${x.sector || ''}</small></span>
          ${actChip}
          <span class="rec-dir ${dirCls}">${up ? '▲' : '▼'} ${x.direction_cn}</span>
        </div>
        <div class="rec-reasons">${(x.reasons || []).slice(0, 3).map(r => `<div>${r}</div>`).join('')}</div>
        <div class="rec-metrics">${metricHtml}${fam}</div>
        ${fundChips.length ? `<div class="rec-funds">${fundChips.map(t => `<span>${t}</span>`).join('')}</div>` : ''}
        ${optChip}
        ${extChip}
        <div class="rec-action rec-action-click"><div class="rec-action-head"><b>明天看什么 <i>${x.state_action || ''}</i></b><em class="rec-kline-btn" title="弹K线图看触发/失效/目标点位">📈 看图</em></div><span>${x.trigger}</span></div>
        ${flags.length ? `<div class="rec-flags">${flags.map(f => `<div>${f}</div>`).join('')}</div>` : ''}
        <div class="rec-plan-strip">
          <div class="rec-plan-prices"><span>挂单 <b>${x.entry_price != null ? x.entry_price : '—'}</b></span><span>止损 <b>${x.stop_price != null ? x.stop_price : '—'}</b></span><span>止盈 <b>${x.target_price != null ? x.target_price : '—'}</b></span></div>
          <button type="button" class="btn-mini rec-add-plan" data-idx="${i}" title="把该挂单价加入闹钟提醒并设置 App 通知">⏰ 加入提醒</button>
        </div>
        <div class="rec-foot"><span class="rec-invalid">✕ ${x.invalid}</span><span class="rec-go rec-go-analysis" title="跳转到走势分析页">查看走势 →</span></div>
      </article>`;
  }).join('');

  const avoid = d.avoid
    ? `<div class="rec-avoid"><b>复盘避雷</b>${d.avoid.text}<span>不是永久排除，等结构重新确认再考虑</span></div>` : '';
  const exposure = (d.exposure_warnings && d.exposure_warnings.length)
    ? `<div class="rec-exposure">${d.exposure_warnings.map(x => `<div><b>风险簇提示</b>${x}</div>`).join('')}</div>` : '';
  const commonHtml = commonEvents.length
    ? `<div class="rec-common-events"><b>明日宏观事件</b>${commonEvents.map(f => `<span>${_hesc(f)}</span>`).join('')}</div>`
    : '';
  body.innerHTML = `
    ${commonHtml}
    <div class="rec-summary">
      <span>扫描 ${d.total_scanned} 个品种 · 依据 ${d.basis}</span>
      <span>${cacheTs ? `本机缓存 ${new Date(cacheTs).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })}（最多存 1 天 · 点「刷新推荐」立即重扫） · ` : ''}${(d.cache_info && d.cache_info.as_of) ? `数据截至 ${d.cache_info.as_of} · ` : ''}${d.filtered_low_activity ? `已剔除 ${d.filtered_low_activity} 个活跃度<${d.activity_floor || 30} 的品种 · ` : ''}${d.filtered_low_space ? `已剔除 ${d.filtered_low_space} 个剩余空间<${d.space_floor || 5}% 的品种（贴近极值、收益天花板有限） · ` : ''}${d.ledger && d.ledger.added ? '已写入台账 ' + d.ledger.added + ' 条 · ' : ''}${d.scan_time ? '本次取数 ' + d.scan_time : ''}</span>
    </div>
    <div class="rec-grid">${cards}</div>
    ${exposure}
    ${avoid}
    <div class="rec-disclaimer">${d.disclaimer}</div>`;

  body.querySelectorAll('.rec-item').forEach(el => {
    const openChart = () => openRecommendKline(items[Number(el.dataset.idx)]);
    // 卡片主体/回车 → 弹K线图(标注点位 + 明天看什么文字说明)
    el.addEventListener('click', e => {
      if (e.target.closest('.rec-go-analysis')) return;  // 走势分析入口单独处理
      openChart();
    });
    el.addEventListener('keydown', e => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openChart(); }
    });
    // 「查看走势」→ 跳走势分析页(与K线弹窗并存)
    const goBtn = el.querySelector('.rec-go-analysis');
    if (goBtn) goBtn.addEventListener('click', e => {
      e.stopPropagation();
      jumpToVarietyMain(el.dataset.symbol, el.dataset.name);
    });
    // 「加入规划·设提醒」→ 内联展开时段选择
    const addBtn = el.querySelector('.rec-add-plan');
    if (addBtn) addBtn.addEventListener('click', e => {
      e.stopPropagation();
      _toggleRecPlanPanel(el, items[Number(el.dataset.idx)]);
    });
  });
  loadSignalStats(true);
}

// 推荐卡: 展开「加入明日规划 + 设提醒」内联面板(挂单价是价格触发, 提醒需绑定时段)
function _toggleRecPlanPanel(card, x) {
  let panel = card.querySelector('.rec-plan-panel');
  if (panel) { panel.remove(); return; }
  // 收起其它卡片已展开的面板
  document.querySelectorAll('.rec-plan-panel').forEach(p => p.remove());
  const methodCn = x.trigger_type === 'pullback' ? '回踩挂单' :
                   x.trigger_type === 'breakout' ? '突破挂单' : '按方案入场';
  const dirCn = x.direction === 'up' ? '做多' : '做空';
  // 默认时段: 有夜盘习惯先看夜盘开盘, 否则早盘开盘(用户可改)
  const nightSymbols = /^(RB|HC|I|J|JM|AG|AU|CU|AL|ZN|PB|NI|SN|SC|FU|BU|RU|TA|MA|EG|PP|L|V|Y|P|M|RM|OI|SR|CF|FG|SA|SP)/i;
  const defSlot = nightSymbols.test(x.symbol || '') ? '21:00' : '09:00';
  panel = document.createElement('div');
  panel.className = 'rec-plan-panel';
  panel.innerHTML = `
    <div class="rpp-head">设提醒日期与时段 <small>挂单价写入闹钟提醒</small></div>
    <div class="rpp-brief"><b>${_hesc(x.name)} ${_hesc(x.symbol)}</b> · ${dirCn} · ${methodCn} · 挂单 <b>${x.entry_price != null ? x.entry_price : '—'}</b> / 止损 <b>${x.stop_price != null ? x.stop_price : '—'}</b> / 止盈 <b>${x.target_price != null ? x.target_price : '—'}</b></div>
    <div class="rpp-date-row"><label>提醒日期</label><input type="date" class="rpp-date" value="${_todayStr()}"><span class="rpp-date-hint">${_hesc(_planDateLabel(_todayStr()))}</span></div>
    <div class="rpp-slots">${PLAN_SLOTS.map(([k, l]) => `<button type="button" class="plan-slot${k === defSlot ? ' sel' : ''}" data-slot="${k}"><b>${k}</b><span>${l}</span></button>`).join('')}</div>
    <div class="rpp-foot"><button type="button" class="btn-mini rpp-ok">确认加入并设提醒</button><button type="button" class="btn-mini rpp-cancel">取消</button></div>`;
  card.appendChild(panel);
  panel.addEventListener('click', e => e.stopPropagation());
  panel.querySelectorAll('.plan-slot').forEach(b => b.addEventListener('click', () => b.classList.toggle('sel')));
  const rd = panel.querySelector('.rpp-date');
  if (rd) rd.addEventListener('change', () => {
    const h = panel.querySelector('.rpp-date-hint'); if (h) h.textContent = _planDateLabel(rd.value || _todayStr());
  });
  panel.querySelector('.rpp-cancel').addEventListener('click', () => panel.remove());
  panel.querySelector('.rpp-ok').addEventListener('click', () => {
    const slots = [...panel.querySelectorAll('.plan-slot.sel')].map(b => b.dataset.slot);
    if (!slots.length) { toast('请至少选一个提醒时段', 'error'); return; }
    const pdate = (rd && rd.value) || _todayStr();
    const ok = addPlanEntry({
      symbol: x.symbol, name: x.name, contract: x.symbol,
      direction: x.direction === 'up' ? 'long' : 'short', slots, date: pdate,
      source: `明日观察推荐·${x.tag || ''}`,
      entry: x.entry_price, stop: x.stop_price, target: x.target_price,
      timing: methodCn,
      timingNote: x.trigger || '',
    });
    if (!ok) return;
    panel.remove();
    toast(`已加入闹钟提醒：${_planDateLabel(pdate)} ${x.name} ${dirCn} · ${slots.join('、')} · 到点前10分钟通知`, 'success');
    // 滚到明日规划并打开提醒面板
    const box = $('planBox');
    if (box) box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    const rp = $('planRemindPanel');
    if (rp && rp.hidden) setTimeout(() => openPlanRemind(), 350);
  });
}

// ==================== 复盘: 策略体检 / 前向验证 ====================
if ($('signalRefreshBtn')) {
  $('signalRefreshBtn').addEventListener('click', () => loadSignalStats(true));
}

async function loadSignalStats(force = false) {
  const body = $('signalBody');
  if (!body) return;
  if (state.signalLoaded && !force) return;
  const btn = $('signalRefreshBtn');
  setBtnLoading(btn, true);
  try {
    const res = await fetch('/api/signal-stats?refresh=1&limit=200');
    if (!res.ok) throw new Error('统计失败');
    const d = await res.json();
    state.signalData = d;
    state.sigDateFilter = null;   // 默认日期由 renderSignalStats 按最近有记录的一天决定
    renderSignalStats(d);
    state.signalLoaded = true;
    // 方案A：把信号台账 recent 传给原生，对比快照，状态变化则发通知（网页端静默跳过）
    try {
      if (window.AndroidPlan && typeof window.AndroidPlan.checkSignalChanges === 'function') {
        window.AndroidPlan.checkSignalChanges(JSON.stringify(d.recent || []));
      }
    } catch (e) {}
  } catch (e) {
    body.innerHTML = `<div class="empty-hint">${e.message || '统计失败'}</div>`;
  } finally {
    setBtnLoading(btn, false);
  }
}

function renderSignalStats(d) {
  const body = $('signalBody');
  if (!body) return;
  const o = d.overall || {};
  if (!o.total) {
    body.innerHTML = '<div class="empty-hint">还没有台账记录。打开「明日观察推荐」后会自动记录，次日开始回填结果。</div>';
    return;
  }
  const fmt = (v, suffix = '') => (v == null ? '—' : `${v}${suffix}`);
  const tile = (label, value, note, cls = '') => `
    <div class="sig-tile ${cls}"><span>${label}</span><b>${value}</b><small>${note}</small></div>`;
  const statusCls = s => ({ waiting: 'sw', active: 'sa', success: 'ss', failed: 'sf', expired: 'se', skipped: 'sx' }[s] || 'sw');
  const retHtml = v => `<span class="sig-ret ${(v || 0) >= 0 ? 'pos' : 'neg'}">${v == null ? '—' : (v > 0 ? '+' : '') + v + '%'}</span>`;
  // ---- 整体收益 + 收益率曲线(等权单利累计, 仅已闭合) ----
  const eq = d.equity || {};
  const eqPts = (eq.points || []).filter(x => x && isFinite(x.cum));
  const eqTotal = eq.total_return != null ? eq.total_return : (o.total_return != null ? o.total_return : 0);
  const eqSvg = (() => {
    if (eqPts.length < 1) return '';
    const W = 600, H = 150, PT = 16, PB = 12, PX = 6;
    const vals = [0].concat(eqPts.map(p => +p.cum));
    const n = vals.length;
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (hi === lo) { hi += 0.5; lo -= 0.5; }
    const span = hi - lo;
    const xOf = i => PX + (i / Math.max(1, n - 1)) * (W - PX * 2);
    const yOf = v => PT + (1 - (v - lo) / span) * (H - PT - PB);
    const pts = vals.map((v, i) => ({ x: xOf(i), y: yOf(v) }));
    const zeroY = yOf(0).toFixed(1);
    // 平滑曲线: 用水平切线三次贝塞尔连接相邻点(类似 ECharts smooth), 折线不再有尖角
    let lineD = `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
    for (let i = 1; i < pts.length; i++) {
      const p0 = pts[i - 1], p1 = pts[i];
      const hx = (p1.x - p0.x) / 2;
      lineD += ` C${(p0.x + hx).toFixed(1)},${p0.y.toFixed(1)} ${(p1.x - hx).toFixed(1)},${p1.y.toFixed(1)} ${p1.x.toFixed(1)},${p1.y.toFixed(1)}`;
    }
    const area = `${lineD} L${pts[pts.length - 1].x.toFixed(1)},${zeroY} L${pts[0].x.toFixed(1)},${zeroY} Z`;
    const col = eqTotal >= 0 ? '#ff5b6e' : '#2ee6a8';
    const lastX = pts[pts.length - 1].x.toFixed(1), lastY = pts[pts.length - 1].y.toFixed(1);
    return `<svg class="sig-eq-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="收益率曲线">
      <defs><linearGradient id="sigEqGrad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="${col}" stop-opacity=".28"/><stop offset="100%" stop-color="${col}" stop-opacity=".02"/>
      </linearGradient></defs>
      <line x1="${PX}" y1="${zeroY}" x2="${W - PX}" y2="${zeroY}" stroke="rgba(148,163,184,.35)" stroke-width="1" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>
      <path d="${area}" fill="url(#sigEqGrad)"/>
      <path d="${lineD}" fill="none" stroke="${col}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
      <circle cx="${lastX}" cy="${lastY}" r="4" fill="${col}" stroke="#0b1220" stroke-width="2"/>
    </svg>`;
  })();
  const sgn = v => (v > 0 ? '+' : '') + (v == null ? '—' : v) + '%';
  const eqCls = eqTotal > 0 ? 'pos' : eqTotal < 0 ? 'neg' : 'flat';
  const eqBlock = `<div class="sig-eq">
    <div class="sig-sub-title">整体收益 <span>${_hesc(eq.label || '仅已闭合交易 · 等权单利累计')}</span></div>
    <div class="sig-eq-top">
      <div class="sig-eq-metrics">
        <div><span>盈亏比</span><b>${o.payoff == null ? '—' : o.payoff}</b><small>均盈 / 均亏</small></div>
        <div><span>平均盈利</span><b class="pos">${o.avg_win == null ? '—' : sgn(o.avg_win)}</b><small>${o.wins || 0} 笔</small></div>
        <div><span>平均亏损</span><b class="neg">${o.avg_loss == null ? '—' : sgn(o.avg_loss)}</b><small>${(o.closed || 0) - (o.wins || 0)} 笔</small></div>
        <div><span>最大回撤</span><b class="neg">${eq.max_drawdown == null ? '—' : eq.max_drawdown + '%'}</b><small>净值峰谷</small></div>
        <div><span>持有中浮动</span><b class="${(eq.active_return || 0) >= 0 ? 'pos' : 'neg'}">${sgn(eq.active_return || 0)}</b><small>${eq.active_count || 0} 笔未平</small></div>
      </div>
    </div>
    ${eqSvg ? `<div class="sig-eq-chart">${eqSvg}<div class="sig-eq-axis"><span>${_hesc((eqPts[0] && eqPts[0].date || '').slice(5))}</span><span>虚线 = 0% 基准 · 红盈绿亏</span><span>${_hesc((eqPts[eqPts.length - 1] && eqPts[eqPts.length - 1].date || '').slice(5))}</span></div></div>` : '<div class="sig-eq-empty">暂无已闭合交易，无法绘制收益曲线</div>'}
  </div>`;
  const diagBlock = (d.diagnosis && d.diagnosis.length)
    ? `<div class="sig-diag"><div class="sig-diag-title">🩺 胜率诊断 · 为什么低 / 整体有没有赚钱</div>${d.diagnosis.map(x => `<p>${_hesc(x)}</p>`).join('')}</div>` : '';
  const tags = (d.by_tag || []).map((t, ti) => {
    const wr = t.win_rate == null ? '—' : t.win_rate + '%';
    const hits = t.hit_list || [];
    const hitHtml = hits.length
      ? hits.map(c => `<div class="sig-closed-item">
          <span class="sig-date">${(c.closed_date || c.triggered_date || '').slice(5)}</span>
          <span class="sig-name">${c.name}<small>${c.symbol}</small></span>
          <span class="sig-dir ${c.direction === 'up' ? 'up' : 'down'}">${c.direction === 'up' ? '多' : '空'}</span>
          <span class="sig-status ${statusCls(c.status)}">${c.status_cn || c.status}</span>
          ${retHtml(c.return_pct)}
          <span class="sig-mae">${c.days_held != null ? '持有' + c.days_held + '天' : '—'}</span>
        </div>`).join('')
      : '<div class="sig-closed-empty">该类别暂无已触发记录</div>';
    return `<div class="sig-tag-item">
      <div class="sig-tag-row sig-tag-toggle" data-tag="${ti}" title="点开查看该类别命中的标的与收益">
        <span class="sig-tag-name">${t.tag} <i class="sig-caret">▸</i></span>
        <span class="sig-tag-bar"><i style="width:${t.trigger_rate || 0}%"></i></span>
        <span class="sig-tag-num">触发 ${t.trigger_rate == null ? '—' : t.trigger_rate + '%'}</span>
        <span class="sig-tag-num" title="${t.active_count ? '另有 ' + t.active_count + ' 笔持有中浮盈，未计入胜率' : '胜率按已闭合交易计算'}">胜率 ${wr}${t.active_count ? ` <i class="sig-floating">+${t.active_count}浮盈</i>` : ''}</span>
        <span class="sig-tag-total">${t.total} 条${t.skipped_count ? ` <i class="sig-skip">${t.skipped_count}放弃</i>` : ''}</span>
      </div>
      <div class="sig-tag-detail" data-tag-detail="${ti}" hidden>
        <div class="sig-tag-detail-head">触发命中 ${hits.length} 个标的 · 闭合按目标/止损结算，持有中为当前浮盈（红涨绿跌）${t.skipped_count ? ' · ' + t.skipped_count + ' 笔跳空放弃未入场，不计入胜率' : ''}</div>
        ${hitHtml}
      </div>
    </div>`;
  }).join('');
  // 日期下拉: 后端给出所有"有活动"的日期(创建/触发/闭合/逐日收益), 可回溯任意历史日
  const today = d.today || new Date().toISOString().slice(0, 10);
  const dateSet = new Set((d.date_list || []).filter(Boolean));
  (d.recent || []).forEach(r => {
    ['created_date', 'triggered_date', 'closed_date'].forEach(k => {
      const v = (r[k] || '').slice(0, 10); if (v) dateSet.add(v);
    });
  });
  // 今天只有在确有活动时才加入下拉, 避免默认落到空的一天
  const todayHasActivity = (d.recent || []).some(r =>
    ['created_date', 'triggered_date', 'closed_date'].some(k => (r[k] || '').slice(0, 10) === today));
  if (todayHasActivity) dateSet.add(today);
  const dateList = [...dateSet].sort((a, b) => b.localeCompare(a));
  // 默认落到最近有活动的日期
  const latestDate = dateList[0] || today;
  // 夜盘归属下一交易日: 若日期晚于自然日(today), 说明是今晚 21:00 起的夜盘, 提示里用自然日"12-16晚"避免误以为到了明天
  const _prevDate = dt => {
    const [y, m, dd] = dt.split('-').map(Number);
    const d2 = new Date(Date.UTC(y, m - 1, dd - 1));
    return d2.toISOString().slice(0, 10);
  };
  const _dateLabel = dt => (dt > today
    ? `今晚夜盘 · ${_prevDate(dt).slice(5)}`
    : `${dt === today ? '今天 · ' : (dt === latestDate ? '最近 · ' : '')}${dt.slice(5)}`);
  const dateOpts = dateList.map(dt => `<option value="${dt}">${_dateLabel(dt)}</option>`).join('')
    + '<option value="all">全部记录</option>';
  // 评分分层: 每行可点开看该档闭合记录明细
  const bands = (d.by_score || []).map((x, bi) => {
    const cl = x.closed_list || [];
    const closedHtml = cl.length
      ? cl.map(c => `<div class="sig-closed-item">
          <span class="sig-date">${(c.closed_date || '').slice(5)}</span>
          <span class="sig-name">${c.name}<small>${c.symbol}</small></span>
          <span class="sig-dir ${c.direction === 'up' ? 'up' : 'down'}">${c.direction === 'up' ? '多' : '空'}</span>
          <span class="sig-status ${c.status_cn === '已达目标' ? 'ss' : 'sf'}">${c.status_cn}</span>
          ${retHtml(c.return_pct)}
          <span class="sig-mae">持有${c.days_held ?? '—'}天</span>
        </div>`).join('')
      : '<div class="sig-closed-empty">该档暂无闭合记录</div>';
    return `<div class="sig-band-item">
      <div class="sig-band-row sig-band-toggle" data-band="${bi}" title="点开查看该档闭合记录">
        <span class="sig-band-name">${x.band} <i class="sig-caret">▸</i></span>
        <span>${x.total} 条</span>
        <span>闭合 ${x.closed}</span>
        <span>胜率 ${x.win_rate == null ? '—' : x.win_rate + '%'}</span>
        <span>均收益 ${x.avg_return == null ? '—' : x.avg_return + '%'}</span>
      </div>
      <div class="sig-band-closed" data-band-closed="${bi}" hidden>${closedHtml}</div>
    </div>`;
  }).join('');
  body.innerHTML = `
    <div class="sig-summary">
      <span>已记录 ${o.total} 笔${d.raw_total && d.raw_total !== o.total ? '（原始 ' + d.raw_total + ' 条，同一笔交易跨日重复推荐已合并）' : ''} · 已触发 ${o.trigger_rate == null ? '—' : o.trigger_rate}% · ${d.horizon || 10} 个交易日内未触发视为失效</span>
      <span>${o.reliable ? '样本已足够，可参考' : '已闭合 ' + (o.closed || 0) + ' 笔，样本不足 5 笔前只看过程不下结论'}</span>
    </div>
    <div class="sig-notify-row" id="sigNotifyRow">
      <span class="sig-notify-label">🔔 信号动态通知 <small>入场/止损/止盈时提醒</small></span>
      <label class="sig-switch"><input type="checkbox" id="sigPollToggle"><span class="sig-switch-track"></span></label>
      <span class="sig-notify-tip" id="sigNotifyTip">网页端无系统通知，请在 App 内开启</span>
    </div>
    <div class="sig-tiles">
      ${tile('已闭合', o.closed || 0, '达到目标或止损')}
      ${tile('胜率', fmt(o.win_rate, '%'), `仅闭合交易 · 另有 ${o.active_count || 0} 笔浮盈未平` + (o.skipped_count ? ` · ${o.skipped_count} 跳空放弃` : ''), o.reliable ? 'main' : 'muted')}
      ${tile('平均收益', fmt(o.avg_return, '%'), '按目标/止损结算')}
      ${tile('平均 MFE', fmt(o.avg_mfe, '%'), '持仓期间最大有利波动')}
      ${tile('平均 MAE', fmt(o.avg_mae, '%'), '入场后最大不利波动')}
      <div class="sig-tile sig-equity-hero ${eqCls}"><span>累计收益 ${_hesc(eq.label ? eq.label.split(' · ')[0] : '等权单利')}</span><b>${sgn(eqTotal)}</b><small>${o.closed || 0} 笔闭合 · ${eqPts.length} 个交易日</small></div>
    </div>
    ${eqBlock}
    ${diagBlock}
    ${tags ? `<div class="sig-tags"><div class="sig-sub-title">分类别表现</div>${tags}</div>` : ''}
    ${bands ? `<div class="sig-bands"><div class="sig-sub-title">评分分层检验 <span>分数高是否真的更准 · 点档位看闭合明细</span></div>${bands}</div>` : ''}
    <div class="sig-recent">
      <div class="sig-recent-head">
        <div class="sig-sub-title">最近记录 <span>点行看K线点位 · 点 ▾ 看逐日收益</span></div>
        <div class="sig-recent-tools">
          <select id="sigStatusFilter" class="sig-date-sel" title="按状态筛选最近记录">
            <option value="all">全部状态</option>
            <option value="active">持有中</option>
            <option value="waiting">等待触发</option>
            <option value="failed">已止损</option>
            <option value="success">已达目标</option>
            <option value="expired">已失效</option>
            <option value="skipped">跳空放弃</option>
          </select>
          <select id="sigDateFilter" class="sig-date-sel" title="选择查看哪一天创建的记录">
            ${dateOpts}
          </select>
        </div>
      </div>
      <div class="sig-recent-count" id="sigRecentCount"></div>
      <div id="sigRecentRows"></div>
    </div>
    <div class="sig-note">${d.note || ''}</div>`;
  // 分类别展开: 查看该类命中的标的与收益
  body.querySelectorAll('.sig-tag-toggle').forEach(el => {
    el.addEventListener('click', () => {
      const ti = el.dataset.tag;
      const box = body.querySelector(`[data-tag-detail="${ti}"]`);
      if (!box) return;
      const willOpen = box.hidden;
      box.hidden = !willOpen;
      const caret = el.querySelector('.sig-caret');
      if (caret) caret.textContent = willOpen ? '▾' : '▸';
    });
  });
  // 评分档位展开
  body.querySelectorAll('.sig-band-toggle').forEach(el => {
    el.addEventListener('click', () => {
      const bi = el.dataset.band;
      const box = body.querySelector(`[data-band-closed="${bi}"]`);
      if (!box) return;
      const willOpen = box.hidden;
      box.hidden = !willOpen;
      const caret = el.querySelector('.sig-caret');
      if (caret) caret.textContent = willOpen ? '▾' : '▸';
    });
  });
  const sel = $('sigDateFilter');
  if (sel) {
    const valid = dateList.includes(state.sigDateFilter) || state.sigDateFilter === 'all';
    // 默认落到最近有记录的一天(去重后今天可能为空); "全部"或用户已选的有效值保持
    state.sigDateFilter = valid ? state.sigDateFilter : latestDate;
    sel.value = state.sigDateFilter;
    sel.addEventListener('change', () => { state.sigDateFilter = sel.value; renderSigRecent(); });
  }
  const stSel = $('sigStatusFilter');
  if (stSel) {
    stSel.value = state.sigStatusFilter || 'all';
    stSel.addEventListener('change', () => { state.sigStatusFilter = stSel.value; renderSigRecent(); });
  }
  renderSigRecent();
}

// 最近记录: 按日期筛选 + 逐行展开逐日收益
function _isNightTrigger(r) {
  const t = r && r.trigger_time ? String(r.trigger_time).replace('~', '') : '';
  const h = parseInt(t.split(':')[0], 10);
  return isFinite(h) && (h >= 20 || h < 3);
}

// 夜盘归属下一交易日: 21:00 后的夜盘发生在交易日的前一自然日晚上
function _triggerCalDate(r) {
  const td = (r && r.triggered_date ? String(r.triggered_date) : '').slice(0, 10);
  if (!td) return '';
  const t = r.trigger_time ? String(r.trigger_time).replace('~', '') : '';
  const h = parseInt(t.split(':')[0], 10);
  if (isFinite(h) && h >= 20) {
    const [y, m, d] = td.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d - 1)).toISOString().slice(0, 10);
  }
  return td;
}

function renderSigRecent() {
  const box = $('sigRecentRows');
  if (!box || !state.signalData) return;
  const d = state.signalData;
  const all = d.recent || [];
  const today = d.today || new Date().toISOString().slice(0, 10);
  const selDate = state.sigDateFilter || today;
  const isAll = selDate === 'all';
  // 某日有活动 = 当天创建 / 触发 / 闭合(只认实质事件, 不把"当天有逐日收益"的所有持仓都拉进来)。
  // 这样选 12-14 既能看到当天新建的等待单, 也能看到 11 号创建、14 号止损的棕榈油。
  const activeOn = (r, dt) => {
    if ((r.created_date || '').slice(0, 10) === dt) return true;
    if ((r.triggered_date || '').slice(0, 10) === dt) return true;
    if ((r.closed_date || '').slice(0, 10) === dt) return true;
    return false;
  };
  // 除当日新建/触发/闭合外, 今天视图还纳入"当前仍在持有"的早期记录,
  // 避免分类别表现里有持仓、最近记录(今天)里却找不到的错觉。
  const heldNow = r => r.status === 'active' && !isAll && selDate === today;
  const dateRows = isAll ? all : all.filter(r => activeOn(r, selDate) || heldNow(r));
  const statusFilter = state.sigStatusFilter || 'all';
  const statusLabels = { all: '全部状态', active: '持有中', waiting: '等待触发', failed: '已止损', success: '已达目标', expired: '已失效', skipped: '跳空放弃' };
  const rows = statusFilter === 'all' ? dateRows : dateRows.filter(r => (r.status || '') === statusFilter);
  const _prevDate2 = dt => {
    const [y, m, dd] = dt.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, dd - 1)).toISOString().slice(0, 10);
  };
  const dayLabel = selDate === today
    ? '今天（' + today.slice(5) + '）'
    : (selDate > today ? `今晚夜盘（${_prevDate2(selDate).slice(5)}晚 · 计入${selDate.slice(5)}交易日）` : selDate.slice(5));
  const cnt = $('sigRecentCount');
  if (cnt) cnt.textContent = `${isAll ? '全部' : dayLabel} ${rows.length} 条${statusFilter !== 'all' ? ' · 筛选：' + (statusLabels[statusFilter] || statusFilter) : ''} · 含当日新建/触发/闭合` + (!isAll && selDate === today ? '及当前持仓' : '') + (!isAll ? ' · 下拉可切换其它日期或看全部' : '');
  const statusCls = s => ({ waiting: 'sw', active: 'sa', success: 'ss', failed: 'sf', expired: 'se', skipped: 'sx' }[s] || 'sw');
  const retHtml = v => `<span class="sig-ret ${(v || 0) >= 0 ? 'pos' : 'neg'}">${v == null ? '—' : (v > 0 ? '+' : '') + v + '%'}</span>`;
  if (!rows.length) {
    box.innerHTML = dateRows.length
      ? `<div class="sig-closed-empty">该日期下没有「${statusLabels[statusFilter] || statusFilter}」的记录，可切换状态或日期筛选</div>`
      : `<div class="sig-closed-empty">该日期暂无记录，可在下拉选择其它日期或「全部记录」</div>`;
    return;
  }
  box.innerHTML = rows.map(r => {
    const daily = r.daily_returns || [];
    const dailyHtml = daily.length
      ? daily.map((x, i) => `<div class="sig-daily-item">
          <span class="sig-daily-day">D${i + 1}<small>${(x.date || '').slice(5)}</small></span>
          <span class="sig-daily-px">${x.close ?? '—'}</span>
          ${retHtml(x.ret)}
        </div>`).join('')
      : '<div class="sig-closed-empty">尚未触发，暂无逐日收益</div>';
    // 持续时长: 等待触发的看"已观察N天 + 剩余有效窗口", 已触发的看"持有N天"(同时给出观察总数)
    const horizon = d.horizon || 10;
    const watch = r.watch_days ?? r.days_held ?? 0;
    const held = r.days_held ?? 0;
    const isSkipped = r.status === 'skipped';
    const isWaiting = r.status === 'waiting' || r.status === 'expired' || isSkipped;
    const remain = Math.max(0, horizon - watch);
    // 入场时刻(精确到分): 已触发记录用后端基于5分钟K线定位的 trigger_time
    const tt = r.trigger_time;
    const ttTxt = tt ? (tt.startsWith('~') ? `约 ${tt.slice(1)}（估算）` : tt) : '—';
    const entryLine = isSkipped
      ? `<div class="sig-detail-extra cond">跳空放弃：<b>${_hesc(r.closed_reason || '开盘越过止损，未入场')}</b>（未产生交易，不计收益）</div>`
      : isWaiting
        ? `<div class="sig-detail-extra cond">触发条件：<b>${_hesc(r.trigger_condition || '—')}</b></div>`
        : `<div class="sig-detail-extra entry">入场时刻：<b>${_hesc(ttTxt)}</b>${r.triggered_date ? ` <small>（${_hesc(_triggerCalDate(r).slice(5))}${_isNightTrigger(r) ? '夜盘' : ''}）</small>` : ''} · 成交价 <b>${r.trigger_price ?? '—'}</b>${r.entry_basis === 'minute_est' ? ' <span class="sig-est-tag" title="当日日线尚未入库，已用5分钟线开盘价提前结算；收盘后日线入库会自动复核，结果不变">当日分钟线估算</span>' : ''}</div>`;
    const durLine = isWaiting
      ? `已观察 <b>${watch}</b> 个交易日 · 尚余 <b>${remain}</b> 天有效窗口 · 触发价 ${r.trigger_price ?? '—'}`
      : `持有 <b>${held}</b> 个交易日（自推荐起观察 ${watch} 天）· 触发价 ${r.trigger_price ?? '—'} · MFE ${r.mfe_pct == null ? '—' : r.mfe_pct + '%'} / MAE ${r.mae_pct == null ? '—' : r.mae_pct + '%'}`;
    const closeLine = (!isWaiting && r.closed_reason)
      ? `<div class="sig-detail-extra ${r.status === 'success' ? 'win' : 'loss'}">离场原因：<b>${_hesc(r.closed_reason)}</b>${r.closed_date ? ` <small>（${_hesc(r.closed_date.slice(5))}）</small>` : ''}</div>`
      : '';
    return `<div class="sig-rec-wrap">
      <div class="sig-row" data-id="${r.id || ''}" title="点击看K线触发点位">
        <span class="sig-date">${(r.created_date || '').slice(5)}</span>
        <span class="sig-name">${r.name}<small>${r.symbol}</small></span>
        <span class="sig-dir ${r.direction === 'up' ? 'up' : 'down'}">${r.direction === 'up' ? '多' : '空'}</span>
        <span class="sig-status ${statusCls(r.status)}">${r.status_cn || r.status}</span>
        ${isSkipped ? '<span class="sig-ret">—</span>' : retHtml(r.return_pct)}
        <span class="sig-mae" title="${isWaiting ? '已观察' : '持有'}天数">${isWaiting ? '观' : '持'}${isWaiting ? watch : held}天</span>
        <span class="sig-expand" title="展开逐日收益">▾</span>
      </div>
      <div class="sig-rec-detail" hidden>
        <div class="sig-detail-head">${durLine}</div>
        ${entryLine}
        ${closeLine}
        <div class="sig-daily-list">${dailyHtml}</div>
      </div>
    </div>`;
  }).join('');
  // 展开逐日 (点 ▾) 与 弹K线 (点行) 分开处理, 避免冲突
  box.querySelectorAll('.sig-rec-wrap').forEach(wrap => {
    const row = wrap.querySelector('.sig-row');
    const detail = wrap.querySelector('.sig-rec-detail');
    const expand = wrap.querySelector('.sig-expand');
    if (expand) expand.addEventListener('click', e => {
      e.stopPropagation();
      const willOpen = detail.hidden;
      detail.hidden = !willOpen;
      expand.textContent = willOpen ? '▴' : '▾';
    });
    if (row) row.addEventListener('click', () => {
      const r = (state.signalData.recent || []).find(x => (x.id || '') === row.dataset.id);
      if (r) openSignalKline(r);
    });
  });
  // 方案B：信号动态通知开关（仅 App 内有效）
  (function bindSignalPoll(){
    const tog = $('sigPollToggle');
    const tip = $('sigNotifyTip');
    if (!tog) return;
    const isApp = !!(window.AndroidPlan && typeof window.AndroidPlan.getSignalPoll === 'function');
    if (!isApp) {
      tog.disabled = true;
      if (tip) tip.textContent = '网页端无系统通知，请在 App 内开启';
      return;
    }
    let on = false;
    try { on = !!window.AndroidPlan.getSignalPoll(); } catch (e) {}
    tog.checked = on;
    if (tip) tip.textContent = on ? '已开启 · 每天收盘后检查，有变化会通知' : '开启后每天收盘后自动检查，有变化会通知';
    tog.addEventListener('change', () => {
      try { window.AndroidPlan.setSignalPoll(tog.checked); } catch (e) {}
      if (tip) tip.textContent = tog.checked ? '已开启 · 每天收盘后检查，有变化会通知' : '已关闭';
    });
  })();
}

// ==================== 复盘: 报告 ====================
$('genReportBtn').addEventListener('click', async (ev) => {
  ev.stopPropagation(); // 不要触发所在标题的折叠
  expandReviewCard('reportCard'); // 生成后自动展开报告
  try {
    const res = await fetch('/api/report');
    const data = await res.json();
    let diagHtml = '';
    const dg = data.diagnosis;
    if (dg && dg.available) {
      const sevCls = { high: 'dg-high', medium: 'dg-medium', low: 'dg-low' };
      const sevTxt = { high: '严重', medium: '注意', low: '提示' };
      // 做得好的地方(正面优先)
      const goodHtml = (dg.strengths && dg.strengths.length) ? `
        <div class="diag-box diag-box-good">
          <div class="diag-title">✅ 做得好的地方 · 请坚持 <span>${dg.strengths.length} 项优势</span></div>
          ${dg.strengths.map(s => `
            <div class="diag-item dg-good">
              <div class="diag-item-head"><span class="diag-sev">优势</span><b>${s.title}</b></div>
              <div class="diag-detail">${s.detail}</div>
              <div class="diag-evidence">依据：${s.evidence}</div>
            </div>`).join('')}
        </div>` : '';
      const errHtml = (dg.errors && dg.errors.length) ? `
        <div class="diag-box">
          <div class="diag-title">🔍 错误诊断 <span>${dg.summary}</span></div>
          ${dg.errors.map(e => `
            <div class="diag-item ${sevCls[e.severity] || ''}">
              <div class="diag-item-head"><span class="diag-sev">${sevTxt[e.severity] || '提示'}</span><b>${e.title}</b></div>
              <div class="diag-detail">${e.detail}</div>
              <div class="diag-evidence">依据：${e.evidence}</div>
            </div>`).join('')}
          <div class="diag-advice-title">📚 SMC / 缠论改进建议</div>
          ${dg.advice.map(a => `<div class="diag-advice">${a}</div>`).join('')}
        </div>` : `
        <div class="diag-box">
          <div class="diag-title">🔍 错误诊断 <span>${dg.summary || '未发现明显错误'}</span></div>
        </div>`;
      diagHtml = goodHtml + errHtml;
    }
    $('reportContent').innerHTML = diagHtml + markdownToHtml(data.report);
    toast('报告已生成', 'success');
  } catch (e) {
    toast('生成报告失败', 'error');
  }
});

function markdownToHtml(md) {
  let html = md
    .replace(/^### (.*$)/gm, '<h3>$1</h3>')
    .replace(/^## (.*$)/gm, '<h2>$1</h2>')
    .replace(/^# (.*$)/gm, '<h1>$1</h1>')
    .replace(/\*\*(.*?)\*\*/g, '<b>$1</b>')
    .replace(/^- (.*$)/gm, '<li>$1</li>')
    .replace(/\n/g, '<br>');
  html = html.replace(/(<li>.*?<\/li>(<br>)?)+/gs, m => '<ul>' + m.replace(/<br>/g, '') + '</ul>');
  return html;
}

// ==================== 宏观分析 ====================
$('loadIntradayBtn').addEventListener('click', () => {
  if (!state.selectedContract) {
    toast('请先选择品种和合约', 'error');
    return;
  }
  loadIntradayReview(state.selectedContract.symbol, state.selectedContract.name, true);
});

$('loadHistoryBtn').addEventListener('click', () => {
  if (!state.selectedContract) {
    toast('请先选择品种和合约', 'error');
    return;
  }
  loadHistoryAnalog(state.selectedContract.symbol, state.selectedContract.name, true);
});

let __macroReq = 0;
async function loadMacroAnalysis(silent) {
  if (!state.selectedContract) {
    if (!silent) toast('请先选择品种和合约', 'error');
    return;
  }
  const btn = $('loadMacroBtn');
  const reqId = ++__macroReq;
  if (!silent) setBtnLoading(btn, true);
  $('macroBody').innerHTML = '<div class="loading">正在获取库存、持仓等宏观数据...</div>';
  try {
    const sym = state.selectedContract.symbol;
    const name = state.selectedVariety ? state.selectedVariety.name : '';
    const [resM, resE] = await Promise.all([
      fetch(`/api/macro?symbol=${encodeURIComponent(sym)}&name=${encodeURIComponent(name)}`),
      fetch(`/api/external?symbol=${encodeURIComponent(sym)}&name=${encodeURIComponent(name)}`).catch(() => null),
    ]);
    if (reqId !== __macroReq) return;   // 标的已切换, 丢弃过期响应
    const m = await resM.json();
    let ext = null;
    if (resE && resE.ok) { try { ext = await resE.json(); } catch (_) { ext = null; } }
    state.macroData = m;
    state.externalData = ext;
    renderMacro(m, ext);
    if (!silent) toast('宏观数据已加载', 'success');
  } catch (e) {
    if (reqId !== __macroReq) return;
    $('macroBody').innerHTML = '<div class="empty-hint">宏观数据加载失败</div>';
    setChip('macroChip', '', 'flat');
    if (!silent) toast('加载失败', 'error');
  } finally {
    if (!silent) setBtnLoading(btn, false);
  }
}
$('loadMacroBtn').addEventListener('click', () => loadMacroAnalysis(false));

function renderMacro(m, extArg) {
  if (!m.available) {
    $('macroBody').innerHTML = `<div class="empty-hint">${m.reason || '暂无宏观数据'}</div>`;
    setChip('macroChip', '', 'flat');
    return;
  }
  const ext = extArg || m.external || {};
  const t = m.trend || {};
  const inv = m.inventory || {};
  const hold = m.holdings || {};
  const biasCls = m.bias === '偏多' ? 'bias-bull' : (m.bias === '偏空' ? 'bias-bear' : 'bias-neutral');
  // 相对动量: 标的自身动能 - 大盘动能(商品指数1周%)。红涨绿跌语义: 跑赢=红, 跑输=绿。
  const mg = m.momentum_gap || {};
  const mgHtml = mg.available ? `
    <div class="macro-item rel-mom ${mg.tone || ''}">
      <div class="macro-item-title">📊 相对动量 <span class="macro-tag tag-${mg.tone === 'up' ? 'bull' : mg.tone === 'down' ? 'bear' : 'neutral'}">${_hesc(mg.label)}</span></div>
      <div class="macro-item-value ${mg.tone || ''}">${mg.gap > 0 ? '+' : ''}${mg.gap} <span class="macro-unit">个百分点 · 标的−大盘</span></div>
      <div class="rel-mom-bars">
        <div class="macro-bar"><span>标的</span><i style="width:${Math.min(100, Math.abs(mg.symbol_mom || 0) * 10)}%;background:${(mg.symbol_mom || 0) >= 0 ? 'var(--up)' : 'var(--down)'}"></i><b>${mg.symbol_mom > 0 ? '+' : ''}${mg.symbol_mom}%</b></div>
        <div class="macro-bar"><span>大盘</span><i style="width:${Math.min(100, Math.abs(mg.market_mom || 0) * 10)}%;background:${(mg.market_mom || 0) >= 0 ? 'var(--up)' : 'var(--down)'}"></i><b>${mg.market_mom > 0 ? '+' : ''}${mg.market_mom}%</b></div>
      </div>
      <div class="macro-note">${_hesc(mg.note)}</div>
    </div>` : '';

  // 库存历史迷你折线
  let invChart = '';
  if (inv.available && inv.history && inv.history.length > 1) {
    const vals = inv.history.map(h => h.value);
    const mn = Math.min(...vals), mx = Math.max(...vals);
    const pts = vals.map((v, i) => `${(i/(vals.length-1)*100).toFixed(1)},${(30 - (v-mn)/Math.max(1e-9,mx-mn)*26).toFixed(1)}`).join(' ');
    invChart = `<svg class="inv-spark" viewBox="0 0 100 32" preserveAspectRatio="none"><polyline points="${pts}" fill="none" stroke="var(--neon-cyan)" stroke-width="1.5"/></svg>`;
  }
  const invHtml = inv.available ? `
    <div class="macro-item">
      <div class="macro-item-title">📦 库存 <span class="macro-tag ${inv.bias === 'bull' ? 'tag-bull' : inv.bias === 'bear' ? 'tag-bear' : ''}">${inv.trend}</span></div>
      <div class="macro-item-value">${inv.current.toLocaleString()} <span class="macro-unit">${inv.date}</span></div>
      <div class="macro-detail">周环比 ${inv.pct_1w > 0 ? '+' : ''}${inv.pct_1w}% · 月环比 ${inv.pct_1m > 0 ? '+' : ''}${inv.pct_1m}% · 历史 ${inv.percentile}% 分位</div>
      ${invChart}
      <div class="macro-note">${inv.summary}</div>
    </div>` : `<div class="macro-item"><div class="macro-item-title">📦 库存</div><div class="macro-note">${inv.reason || '暂无数据'}</div></div>`;
  const holdHtml = hold.available ? `
    <div class="macro-item">
      <div class="macro-item-title">💼 持仓量</div>
      <div class="macro-item-value">${hold.current.toLocaleString()} <span class="macro-unit">手</span></div>
      <div class="macro-detail">周环比 ${hold.change_1w_pct > 0 ? '+' : ''}${hold.change_1w_pct}% · 月环比 ${hold.change_1m_pct > 0 ? '+' : ''}${hold.change_1m_pct}%</div>
      <div class="macro-note">${hold.relation}</div>
    </div>` : `<div class="macro-item"><div class="macro-item-title">💼 持仓量</div><div class="macro-note">暂无持仓数据</div></div>`;

  // 资金动向: 持仓量变化×价格估算, 1/3/7日净额与多空方向(与排行榜共用周期)
  const ff = m.fundflow || {};
  let fundHtml = `<div class="macro-item"><div class="macro-item-title">💰 资金动向</div><div class="macro-note">${ff.reason || '暂无资金数据'}</div></div>`;
  if (ff.available) {
    const cur = ff[`d${fundPeriod}`] || ff.d7;
    const long = cur.direction === 'long';
    const col = long ? 'var(--up)' : cur.direction === 'short' ? 'var(--down)' : 'var(--text3)';
    const periodTag = fundPeriod === 1 ? '今日' : fundPeriod === 3 ? '近3日' : '近7日';
    const mini = [1, 3, 7].map(d => {
      const x = ff[`d${d}`]; if (!x) return '';
      const c = x.direction === 'long' ? 'var(--up)' : x.direction === 'short' ? 'var(--down)' : 'var(--text3)';
      const w = Math.min(100, Math.abs(x.strength) * 2.5);
      const on = d === fundPeriod ? ' on' : '';
      return `<div class="ff-mini${on}"><span>${d}日</span><i class="ff-track"><b style="width:${w}%;background:${c}"></b></i><em style="color:${c}">${x.net_yi>0?'+':''}${x.net_yi}亿</em></div>`;
    }).join('');
    const arrow = long ? '↗ 多头占优' : cur.direction === 'short' ? '↘ 空头占优' : '→ 多空均衡';
    fundHtml = `
      <div class="macro-item fund-macro">
        <div class="macro-item-title">💰 资金动向 <span class="macro-tag ${long ? 'tag-bull' : cur.direction === 'short' ? 'tag-bear' : ''}">${cur.label}</span></div>
        <div class="macro-item-value" style="color:${col}">${cur.net_yi > 0 ? '+' : ''}${cur.net_yi} <span class="macro-unit">亿元 · ${periodTag}净额</span></div>
        <div class="macro-detail">${arrow} · 资金强度 ${cur.strength > 0 ? '+' : ''}${cur.strength}%（相对持仓金额）</div>
        <div class="ff-mini-wrap">${mini}</div>
        <div class="macro-note">增仓×价格估算；红=多头资金流入，绿=空头资金流入。切换排行榜资金流向周期可同步此处。</div>
      </div>`;
  }

  // 历史价格区间
  const pp = m.price_position || {};
  const posColor = (pp.position_pct || 0) >= 80 ? 'var(--up)' : (pp.position_pct || 0) <= 20 ? 'var(--down)' : 'var(--neon-cyan)';
  const posHtml = pp.available ? `
    <div class="macro-item">
      <div class="macro-item-title">📍 历史价格区间 <span class="macro-tag tag-neutral">${pp.zone}</span></div>
      <div class="macro-item-value">${pp.current} <span class="macro-unit">现价</span></div>
      <div class="price-range">
        <div class="price-range-track"><i class="price-range-dot" style="left:${pp.position_pct}%;background:${posColor}"></i></div>
        <div class="price-range-labels"><span>低 ${pp.low}</span><span>${pp.position_pct}% 位置 · ${pp.percentile}% 分位</span><span>高 ${pp.high}</span></div>
      </div>
      <div class="macro-note">近 ${pp.bars_used} 根日线 · 高点 ${pp.high_date} / 低点 ${pp.low_date}</div>
    </div>` : `<div class="macro-item"><div class="macro-item-title">📍 历史价格区间</div><div class="macro-note">数据不足</div></div>`;

  // 市场情绪 超买超卖
  const sent = m.sentiment || {};
  const sentCls = sent.state === 'overbought' ? 'tag-bear' : sent.state === 'oversold' ? 'tag-bull' : '';
  const rsi = sent.rsi14 || 50;
  const rsiColor = rsi >= 70 ? 'var(--up)' : rsi <= 30 ? 'var(--down)' : 'var(--neon-cyan)';
  const sentHtml = sent.available ? `
    <div class="macro-item">
      <div class="macro-item-title">🌡️ 市场情绪 <span class="macro-tag ${sentCls}">${sent.label}</span></div>
      <div class="macro-item-value">RSI ${sent.rsi14} <span class="macro-unit">/ RSI6 ${sent.rsi6}</span></div>
      <div class="rsi-gauge"><div class="rsi-bar"><i style="left:${Math.min(100, rsi)}%;background:${rsiColor}"></i><span class="rsi-zone low">超卖</span><span class="rsi-zone high">超买</span></div></div>
      <div class="macro-note">${sent.note}</div>
    </div>` : `<div class="macro-item"><div class="macro-item-title">🌡️ 市场情绪</div><div class="macro-note">数据不足</div></div>`;

  // 趋势延续性
  const cont = m.continuity || {};
  const contCls = cont.level === 'high' ? 'tag-bull' : cont.level === 'low' ? 'tag-bear' : '';
  const contHtml = cont.available ? `
    <div class="macro-item">
      <div class="macro-item-title">🔗 趋势延续性 <span class="macro-tag ${contCls}">${cont.label}</span></div>
      <div class="macro-item-value">${cont.score} <span class="macro-unit">/ 100 分</span></div>
      <div class="cont-bars">
        <div class="macro-bar"><span>ADX</span><i style="width:${Math.min(100, (cont.adx || 0) * 2)}%;background:var(--neon-cyan)"></i><b>${cont.adx}</b></div>
        <div class="macro-bar"><span>量比</span><i style="width:${Math.min(100, (cont.vol_ratio || 0) * 40)}%;background:${cont.vol_confirm ? 'var(--up)' : 'var(--text3)'}"></i><b>${cont.vol_ratio}</b></div>
      </div>
      <div class="macro-note">${cont.note}</div>
    </div>` : `<div class="macro-item"><div class="macro-item-title">🔗 趋势延续性</div><div class="macro-note">数据不足</div></div>`;

  // 近期影响最大的三个事件
  const ev = m.events || {};
  let evHtml = '';
  if (ev.available && ev.events && ev.events.length) {
    evHtml = `
    <div class="macro-events">
      <div class="macro-events-title">📰 近期影响事件 <span class="macro-unit">近期优先 · 来源：财联社/东财/同花顺/SHMET</span></div>
      ${ev.events.map((e, i) => `
        <div class="macro-event">
          <div class="macro-event-head"><span class="event-rank">${i + 1}</span><span class="event-title">${e.title}</span></div>
          <div class="macro-event-meta"><span class="event-time">🕘 ${e.time || '时间未知'}</span><span class="event-src">${e.source}</span></div>
          <div class="macro-event-summary">${e.summary}</div>
        </div>`).join('')}
    </div>`;
  } else {
    evHtml = `<div class="macro-events"><div class="macro-events-title">📰 近期影响事件</div><div class="empty-hint">${ev.reason || '近期无相关快讯'}</div></div>`;
  }

  // 外盘联动: 对应外盘基准的实时方向/拐点, 以及是否与内盘结构相反
  let extHtml = '';
  if (ext && ext.available) {
    const extBad = ext.direction === 'bull' ? 'tag-bull' : ext.direction === 'bear' ? 'tag-bear' : 'tag-neutral';
    const pdir = ext.turn === '转强' ? 'bull' : ext.turn === '转弱' ? 'bear' : ext.direction;
    const tdir = t.direction || '';
    let clash = '';
    if (tdir === 'down' && pdir === 'bull') clash = `<div class="ext-clash bad">⚠ 内盘结构偏空，但${ext.turn ? '外盘' + ext.turn : '外盘偏强'}：留意空单被外盘带动反抽，空单减仓/收紧止损</div>`;
    else if (tdir === 'up' && pdir === 'bear') clash = `<div class="ext-clash bad">⚠ 内盘结构偏多，但${ext.turn ? '外盘' + ext.turn : '外盘偏弱'}：留意多单被外盘拖累回落，多单减仓/收紧止损</div>`;
    else if ((tdir === 'down' && pdir === 'bear') || (tdir === 'up' && pdir === 'bull')) clash = `<div class="ext-clash ok">✓ 外盘与内盘结构同向，顺着原方向执行</div>`;
    const refsHtml = (ext.refs || []).map(r => {
      const c1 = r.chg_1d == null ? '—' : `${r.chg_1d > 0 ? '+' : ''}${r.chg_1d}%`;
      const c5 = r.chg_5d == null ? '—' : `${r.chg_5d > 0 ? '+' : ''}${r.chg_5d}%`;
      const c10 = r.chg_10d == null ? '—' : `${r.chg_10d > 0 ? '+' : ''}${r.chg_10d}%`;
      const col1 = (r.chg_1d || 0) >= 0 ? 'var(--up)' : 'var(--down)';
      const col5 = (r.chg_5d || 0) >= 0 ? 'var(--up)' : 'var(--down)';
      const dCls = r.direction === 'bull' ? 'tag-bull' : r.direction === 'bear' ? 'tag-bear' : 'tag-neutral';
      return `<div class="ext-ref">
        <div class="ext-ref-head"><b>${_hesc(r.name)}</b><span class="macro-tag ${dCls}">${r.direction_cn}${r.turn ? ' · ' + r.turn : ''}</span>${r.stale ? '<span class="ext-stale">日线代理</span>' : ''}</div>
        <div class="ext-ref-price"><b>${r.price}</b><span style="color:${col1}">当日 ${c1}</span></div>
        <div class="ext-ref-mom"><span>近5日 <b style="color:${col5}">${c5}</b></span><span>近10日 ${c10}</span><span>距MA20 ${r.ma20_dist == null ? '—' : (r.ma20_dist > 0 ? '+' : '') + r.ma20_dist + '%'}</span></div>
      </div>`;
    }).join('');
    extHtml = `
      <div class="macro-item ext-macro">
        <div class="macro-item-title">🌏 外盘联动 <span class="macro-tag ${extBad}">${ext.direction_cn}${ext.turn ? ' · ' + ext.turn : ''}</span></div>
        <div class="ext-refs">${refsHtml}</div>
        ${clash}
        <div class="macro-note">内盘定价常跟随对应外盘；外盘实时变动会先反映在夜盘/次日开盘。数据：新浪外盘实时 + AKShare 日线</div>
      </div>`;
  } else if (ext && ext.mapped === false) {
    extHtml = `
      <div class="macro-item ext-macro">
        <div class="macro-item-title">🌏 外盘联动 <span class="macro-tag tag-neutral">无对应外盘</span></div>
        <div class="macro-note">${_hesc(ext.reason || '该品种以国内供需定价为主，无直接外盘基准')}</div>
      </div>`;
  } else if (ext && ext.mapped) {
    extHtml = `
      <div class="macro-item ext-macro">
        <div class="macro-item-title">🌏 外盘联动 <span class="macro-tag tag-neutral">暂不可用</span></div>
        <div class="macro-note">${_hesc(ext.reason || '外盘行情源暂时取不到，稍后刷新重试')}</div>
      </div>`;
  }

  const macroChipTone = m.bias === '偏多' ? 'up' : m.bias === '偏空' ? 'down' : 'flat';
  setChip('macroChip', m.bias || '中性', macroChipTone);

  $('macroBody').innerHTML = `
    <div class="macro-summary">
      <span class="bias-badge ${biasCls}">${m.bias}</span>
      <span class="bias-score">宏观评分 ${m.score > 0 ? '+' : ''}${m.score}</span>
    </div>
    <div class="macro-grid">
      ${extHtml}
      <div class="macro-item">
        <div class="macro-item-title">📈 趋势强度 <span class="macro-tag tag-neutral">${t.strength_label || '—'}</span></div>
        <div class="macro-item-value">ADX ${t.adx || '—'}</div>
        <div class="macro-detail">均线: ${t.ma_align || '—'} · 价格位置 ${t.pos_20d || '—'}%（20日区间）</div>
        <div class="macro-bars">
          <div class="macro-bar"><span>1周</span><i style="width:${Math.min(100,Math.abs((t.ret_1w||0))*5)}%;background:${(t.ret_1w||0)>=0?'var(--up)':'var(--down)'}"></i><b>${t.ret_1w||0}%</b></div>
          <div class="macro-bar"><span>1月</span><i style="width:${Math.min(100,Math.abs((t.ret_1m||0))*3)}%;background:${(t.ret_1m||0)>=0?'var(--up)':'var(--down)'}"></i><b>${t.ret_1m||0}%</b></div>
          <div class="macro-bar"><span>3月</span><i style="width:${Math.min(100,Math.abs((t.ret_3m||0))*2)}%;background:${(t.ret_3m||0)>=0?'var(--up)':'var(--down)'}"></i><b>${t.ret_3m||0}%</b></div>
        </div>
      </div>
      ${mgHtml}
      ${invHtml}
      ${holdHtml}
      ${fundHtml}
      ${posHtml}
      ${sentHtml}
      ${contHtml}
    </div>
    ${evHtml}
    <div class="macro-reasons"><b>综合研判：</b>${(m.reasons || []).join('；')}</div>
  `;
}

// ==================== 大盘概览 ====================
let marketData = null;

function sparklineSvg(values, up) {
  if (!values || values.length < 2) return '';
  const w = 90, h = 26, min = Math.min(...values), max = Math.max(...values);
  const range = max - min || 1;
  const pts = values.map((v, i) => `${(i / (values.length - 1) * w).toFixed(1)},${(h - (v - min) / range * (h - 4) - 2).toFixed(1)}`).join(' ');
  const color = up ? '#f85149' : '#3fb950';
  return `<svg class="mo-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.6" stroke-linejoin="round"/></svg>`;
}

function renderMarketOverview() {
  if (!marketData) return;
  const d = marketData;
  const oc = d.overall || 'neutral';
  const badge = $('moOverall');
  badge.textContent = d.overall_cn || '—';
  badge.className = 'mo-badge mo-' + oc;
  $('moTime').textContent = d.update_time ? `更新 ${d.update_time}` : '';

  const cards = [];
  // 商品指数
  const ci = d.commodity_index;
  if (ci && ci.available) {
    const up = ci.change_pct >= 0;
    cards.push(`<div class="mo-card mo-clickable" data-idx="cci" data-name="${ci.name}" title="点击查看详细K线">
      <div class="mo-card-name">${ci.name} <span class="mo-zoom">⤢</span></div>
      <div class="mo-card-price ${up ? 'dir-bull' : 'dir-bear'}">${ci.price} <span>${up ? '+' : ''}${ci.change_pct}%</span></div>
      <div class="mo-card-meta">${ci.direction_cn} · ${ci.ma_align}</div>
      <div class="mo-card-meta">1周 ${ci.ret_1w > 0 ? '+' : ''}${ci.ret_1w}% · 1月 ${ci.ret_1m > 0 ? '+' : ''}${ci.ret_1m}%</div>
      ${sparklineSvg(ci.sparkline, up)}
      <div class="mo-card-dir ${ci.direction === 'up' ? 'dir-bull' : ci.direction === 'down' ? 'dir-bear' : ''}">${ci.direction_cn}</div>
    </div>`);
  }
  // 大宗商品指数
  const bi = d.broad_index;
  if (bi && bi.available) {
    const up = bi.change_pct >= 0;
    cards.push(`<div class="mo-card mo-clickable" data-idx="broad" data-name="${bi.name}" title="点击查看详细走势">
      <div class="mo-card-name">${bi.name} <span class="mo-zoom">⤢</span></div>
      <div class="mo-card-price ${up ? 'dir-bull' : 'dir-bear'}">${bi.price} <span>${up ? '+' : ''}${bi.change_pct}%</span></div>
      <div class="mo-card-meta">${bi.direction_cn} · ${bi.ma_align}</div>
      <div class="mo-card-meta">3月 ${bi.ret_3m > 0 ? '+' : ''}${Number(bi.ret_3m).toFixed(1)}% · 1年 ${bi.ret_1y > 0 ? '+' : ''}${Number(bi.ret_1y).toFixed(1)}%</div>
      ${sparklineSvg(bi.sparkline, up)}
      <div class="mo-card-dir ${bi.direction === 'up' ? 'dir-bull' : bi.direction === 'down' ? 'dir-bear' : ''}">${bi.direction_cn}</div>
    </div>`);
  }
  // 股指期货
  const si = d.stock_indexes || [];
  if (si.length) {
    const upCnt = si.filter(x => x.direction === 'up').length;
    const downCnt = si.filter(x => x.direction === 'down').length;
    const siUp = upCnt >= downCnt;
    cards.push(`<div class="mo-card">
      <div class="mo-card-name">股指期货（A股大盘）</div>
      <div class="mo-card-sub">${si.map(x => `<span class="mo-idx-row mo-clickable" data-idx="${x.symbol}" data-name="${x.name}" title="点击查看${x.name}详细K线"><b>${x.name}</b> <span class="${x.direction === 'up' ? 'dir-bull' : x.direction === 'down' ? 'dir-bear' : ''}">${x.price}</span> <i class="${x.ret_1w >= 0 ? 'dir-bull' : 'dir-bear'}">${x.ret_1w > 0 ? '+' : ''}${x.ret_1w}%</i> <span class="mo-zoom">⤢</span></span>`).join('')}</div>
      <div class="mo-card-dir ${siUp ? 'dir-bull' : 'dir-bear'}">${upCnt}涨 ${downCnt}跌 · ${siUp ? '股市偏强' : '股市偏弱'}</div>
    </div>`);
  }
  $('moGrid').innerHTML = cards.join('');
  // 指数卡片/行点击 → 弹窗看详细K线
  $('moGrid').querySelectorAll('.mo-clickable[data-idx]').forEach(el => {
    el.addEventListener('click', () => openIndexChart(el.dataset.idx, el.dataset.name || '指数详情'));
  });
  // 全球宏观变量位置条 + 情景推演
  renderMacroSim(d.macro_variables);
}

// ==================== 指数K线弹窗 ====================
let idxModalChart = null;
let idxHistoryCtx = null;   // 当前弹窗指数 {key, name}, 供历史相似走势复用
let idxHyOpen = false;
let idxView = 'main';       // main=大盘K线 / history=历史相似走势 / simday=相似日K线
async function openIndexChart(key, name) {
  const modal = $('idxModal'); if (!modal) return;
  modal.hidden = false;
  idxHistoryCtx = { key, name: name || '' };
  idxHyOpen = false;
  idxView = 'main';
  const hyBtn = $('idxHyBtn'); if (hyBtn) { hyBtn.hidden = true; hyBtn.classList.remove('active'); }
  const hyBody = $('idxHyBody'); if (hyBody) { hyBody.hidden = true; hyBody.innerHTML = ''; }
  const chartBox = $('idxModalChart'); if (chartBox) chartBox.classList.remove('hidden-by-hy');
  $('idxModalName').textContent = name || '指数详情';
  $('idxModalIcon').textContent = key === 'broad' ? '📊' : '📈';
  $('idxModalMeta').innerHTML = '<span class="idx-loading">正在加载K线数据…</span>';
  $('idxModalFoot').innerHTML = '';
  if (idxModalChart) { try { idxModalChart.remove(); } catch (e) {} idxModalChart = null; }
  if (hyModalChart) { try { hyModalChart.remove(); } catch (e) {} hyModalChart = null; }
  try {
    const res = await fetch(`/api/index-chart?key=${encodeURIComponent(key)}`);
    const d = await res.json();
    if (!d.available) { $('idxModalMeta').innerHTML = `<span class="idx-err">${escHtml(d.reason || '暂无数据')}</span>`; return; }
    const c = d.candles || [], ln = d.line || [];
    const n = c.length || ln.length;
    const first = c.length ? c[0].close : ln[0].value;
    const last = c.length ? c[n - 1].close : ln[n - 1].value;
    const chg = first ? (last - first) / first * 100 : 0;
    const chgCls = chg >= 0 ? 'dir-bull' : 'dir-bear';
    $('idxModalMeta').innerHTML =
      `<span class="idx-meta-name">${escHtml(d.name || name)}</span>` +
      `<span class="idx-meta-price ${chgCls}">${Number(last).toLocaleString()}</span>` +
      `<span class="idx-meta-chg ${chgCls}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%（区间）</span>` +
      `<span class="idx-meta-n">${n} 条数据</span>`;
    const box = $('idxModalChart');
    idxModalChart = createChart(box, {
      width: box.clientWidth || 640, height: Math.max(300, Math.min(460, window.innerHeight * 0.55)),
      layout: { background: { type: ColorType.Solid, color: '#0d1424' }, textColor: '#93a4c4', fontSize: 11 },
      grid: { vertLines: { color: 'rgba(99,132,196,.08)' }, horzLines: { color: 'rgba(99,132,196,.08)' } },
      rightPriceScale: { borderColor: 'rgba(99,132,196,.22)' },
      timeScale: { borderColor: 'rgba(99,132,196,.22)', timeVisible: false, rightOffset: 3, barSpacing: 8, minBarSpacing: 2 },
      crosshair: { vertLine: { color: '#58a6ff', width: 1, style: 3 }, horzLine: { color: '#58a6ff', width: 1, style: 3 } },
    });
    if (d.kind === 'candle' && c.length) {
      const series = idxModalChart.addCandlestickSeries({
        upColor: '#f85149', downColor: '#3fb950', borderVisible: false,
        wickUpColor: '#f85149', wickDownColor: '#3fb950',
      });
      series.setData(c);
      idxModalChart.timeScale().fitContent();
      $('idxModalFoot').innerHTML = '<span class="idx-foot-note">红涨绿跌 · 日K线 · 拖动/滚轮查看历史</span>';
    } else if (ln.length) {
      const series = idxModalChart.addAreaSeries({
        lineColor: '#58a6ff', topColor: 'rgba(88,166,255,.28)', bottomColor: 'rgba(88,166,255,.01)',
        lineWidth: 2, priceLineVisible: true,
      });
      series.setData(ln.map(x => ({ time: x.time, value: x.value })));
      idxModalChart.timeScale().fitContent();
      $('idxModalFoot').innerHTML = '<span class="idx-foot-note">该指数仅提供收盘序列 · 走势面积图</span>';
    }
    // 所有指数都可查历史相似走势: 有OHLC走形态匹配, 仅收盘的(broad)走形态+位置匹配
    const hyBtn = $('idxHyBtn');
    if (hyBtn) {
      hyBtn.hidden = false;
      hyBtn.classList.remove('active');
      hyBtn.textContent = '📚 历史相似走势';
      hyBtn.title = '查看该指数历史上的相似走势与后续1/2/3日表现';
    }
    requestAnimationFrame(() => { if (idxModalChart) idxModalChart.timeScale().fitContent(); });
  } catch (e) {
    $('idxModalMeta').innerHTML = `<span class="idx-err">加载失败: ${escHtml(e.message || '网络错误')}</span>`;
  }
}
function closeIndexChart() {
  const modal = $('idxModal'); if (!modal) return;
  modal.hidden = true;
  const boxEl = modal.querySelector('.idx-modal-box');
  if (boxEl) boxEl.classList.remove('guide-mode');
  const chartBox = $('idxModalChart');
  if (chartBox) { chartBox.innerHTML = ''; chartBox.style.height = ''; }
  const footBox = $('idxModalFoot');
  if (footBox) footBox.innerHTML = '';
  const hyBtn = $('idxHyBtn'); if (hyBtn) { hyBtn.hidden = true; hyBtn.classList.remove('active'); hyBtn.textContent = '📚 历史相似走势'; }
  const hyBody = $('idxHyBody'); if (hyBody) { hyBody.hidden = true; hyBody.innerHTML = ''; }
  const chartBox2 = $('idxModalChart'); if (chartBox2) chartBox2.classList.remove('hidden-by-hy');
  idxHyOpen = false; idxView = 'main'; idxHistoryCtx = null;
  if (idxModalChart) { try { idxModalChart.remove(); } catch (e) {} idxModalChart = null; }
  if (typeof signalKlineChart !== 'undefined' && signalKlineChart) { try { signalKlineChart.remove(); } catch (e) {} signalKlineChart = null; }
  if (typeof tapeChart !== 'undefined' && tapeChart) { try { tapeChart.remove(); } catch (e) {} tapeChart = null; }
  if (typeof readinessChart !== 'undefined' && readinessChart) { try { readinessChart.remove(); } catch (e) {} readinessChart = null; }
  if (typeof decisionChart !== 'undefined' && decisionChart) { try { decisionChart.remove(); } catch (e) {} decisionChart = null; }
  if (typeof hyModalChart !== 'undefined' && hyModalChart) { try { hyModalChart.remove(); } catch (e) {} hyModalChart = null; }
}

// 大盘指数历史相似走势: 在弹窗内切换 K线 <-> 历史类比, 复用历史卡片的渲染 markup
async function showIndexHistory() {
  const hyBody = $('idxHyBody'), chartBox = $('idxModalChart'), btn = $('idxHyBtn');
  if (!idxHistoryCtx) { closeIndexChart(); return; }
  idxHyOpen = true;
  idxView = 'history';
  chartBox.classList.add('hidden-by-hy');
  hyBody.hidden = false;
  if (hyModalChart) { try { hyModalChart.remove(); } catch (e) {} hyModalChart = null; }
  btn.classList.add('active'); btn.textContent = '↩ 返回K线'; btn.title = '返回大盘K线走势图';
  hyBody.innerHTML = '<div class="empty-hint">正在回溯该指数历史、匹配相似走势…</div>';
  try {
    const { key, name } = idxHistoryCtx;
    const res = await fetch(`/api/index-history-analog?key=${encodeURIComponent(key)}&name=${encodeURIComponent(name || '')}`);
    if (!res.ok) throw new Error('请求失败');
    const d = await res.json();
    if (idxView !== 'history') return;
    if (!d.available) { hyBody.innerHTML = `<div class="empty-hint">${escHtml(d.reason || '暂无历史数据')}</div>`; return; }
    hyBody.innerHTML = indexHistoryMarkup(d);
  } catch (e) {
    hyBody.innerHTML = `<div class="empty-hint">历史相似走势加载失败: ${escHtml(e.message || '网络错误')}</div>`;
  }
}

async function toggleIndexHistory() {
  if (!idxHistoryCtx) return;
  if (idxHyOpen) {
    // 收回, 回到大盘K线。容器 display:none 期间 canvas 会失效, 单纯 resize 无法恢复,
    // 必须重新走 openIndexChart 完整重建图表(与走势分析页 tab 切换同理)。
    openIndexChart(idxHistoryCtx.key, idxHistoryCtx.name);
    return;
  }
  showIndexHistory();
}

// 大盘指数历史类比渲染(结构与走势分析页历史卡一致, 行可点开相似日K线)
function indexHistoryMarkup(d) {
  const q = d.query || {}, f = d.forward || {};
  const d1 = f.d1 || {}, d2 = f.d2 || {}, d3 = f.d3 || {};
  const chgCls = (q.chg || 0) >= 0 ? 'up' : 'down';
  const featRow = `<div class="hy-feats">
      <span>涨跌 <b class="${chgCls}">${q.chg > 0 ? '+' : ''}${q.chg}%</b></span>
      <span>振幅 <b>${q.range}%</b></span>
      <span>收盘位置 <b>${q.clv}</b></span>
      <span>实体 <b>${q.body}</b></span>
      <span>MA20偏离 <b>${q.ma20dev > 0 ? '+' : ''}${q.ma20dev}%</b></span>
      <span>近5日 <b class="${(q.mom5 || 0) >= 0 ? 'up' : 'down'}">${q.mom5 > 0 ? '+' : ''}${q.mom5}%</b></span>
    </div>`;
  const fwdCard = (label, s) => {
    if (!s || !s.count) return `<div class="hy-fwd"><div class="hy-fwd-t">${label}</div><div class="hy-fwd-empty">样本不足</div></div>`;
    const upCls = (s.up_prob || 0) >= 50 ? 'up' : 'down';
    const warn = s.reliable ? '' : '<span class="hy-small">样本少</span>';
    return `<div class="hy-fwd">
      <div class="hy-fwd-t">${label} ${warn}</div>
      <div class="hy-fwd-prob ${upCls}">${s.up_prob}% <small>上涨概率</small></div>
      <div class="hy-fwd-nums">
        <span>平均 <b class="${s.avg >= 0 ? 'up' : 'down'}">${s.avg > 0 ? '+' : ''}${s.avg}%</b></span>
        <span>中位 <b class="${s.median >= 0 ? 'up' : 'down'}">${s.median > 0 ? '+' : ''}${s.median}%</b></span>
        <span>区间 <b>${s.worst}% ~ ${s.best}%</b></span>
      </div>
    </div>`;
  };
  const cell = v => v == null ? '—' : `<span class="${v >= 0 ? 'up' : 'down'}">${v > 0 ? '+' : ''}${v}%</span>`;
  const simRows = (d.similar || []).map((s, i) => {
    const chgC = s.chg >= 0 ? 'up' : 'down';
    return `<div class="hy-row" data-hyi="${i}" title="点击查看该相似日前后K线">
      <span class="hy-idx">${i + 1}</span>
      <span class="hy-date">${_hesc(s.date.slice(5))}</span>
      <span class="hy-sim">相似 ${s.similarity}</span>
      <span class="hy-pat">${_hesc(s.pattern)}</span>
      <span class="hy-dayc ${chgC}">${s.chg > 0 ? '+' : ''}${s.chg}%</span>
      <span class="hy-fw">${cell(s.r1)}</span>
      <span class="hy-fw">${cell(s.r2)}</span>
      <span class="hy-fw">${cell(s.r3)}</span>
    </div>`;
  }).join('');

  const html = `
    <div class="hy-today">
      <div class="hy-today-head"><span class="hy-pat-badge">${_hesc(q.pattern)}</span><span class="hy-today-label">最新一日形态</span></div>
      ${featRow}
    </div>
    ${d.is_fallback ? `<div class="itd-fallback-note">当前非交易时段/今日暂无足够数据，自动用最近交易日 <b>${_hesc(String(d.as_of || '').slice(5))}</b> 的形态做历史相似匹配。</div>` : ''}
    <div class="hy-fwd-grid">${fwdCard('后 1 日', d1)}${fwdCard('后 2 日', d2)}${fwdCard('后 3 日', d3)}</div>
    <div class="hy-section-t">📖 相似日清单 <small>表内为相对相似日收盘的累计涨跌 · 点行看K线</small></div>
    <div class="hy-table">
      <div class="hy-th"><span>#</span><span>日期</span><span>相似度</span><span>形态</span><span>当日</span><span>+1日</span><span>+2日</span><span>+3日</span></div>
      ${simRows || '<div class="empty-hint">无相似日</div>'}
    </div>
    <div class="hy-cause"><b>历史成因</b>${_hesc(d.cause || '')}</div>
    <div class="hy-note">${_hesc(d.note || '')}</div>`;
  // 绑定相似日行点击 -> 复用大盘K线弹窗画前后日线
  setTimeout(() => {
    if (!idxHyOpen || !idxHistoryCtx) return;
    const body = $('idxHyBody');
    body.querySelectorAll('.hy-row[data-hyi]').forEach(row => {
      row.addEventListener('click', () => {
        const s = (d.similar || [])[+row.dataset.hyi];
        if (s && idxHistoryCtx) openSimilarDayKline(idxHistoryCtx.key, idxHistoryCtx.name, s);
      });
    });
  }, 0);
  return html;
}
(function initIdxModal() {
  const modal = $('idxModal'); if (!modal) return;
  modal.querySelectorAll('[data-close]').forEach(el => el.addEventListener('click', closeIndexChart));
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    if (!modal.hidden) closeIndexChart();
    const sm = $('sectorModal'); if (sm && !sm.hidden) sm.hidden = true;
  });
  const secModal = $('sectorModal');
  if (secModal) secModal.querySelectorAll('[data-close]').forEach(el => el.addEventListener('click', () => { secModal.hidden = true; }));
  const hyBtn = $('idxHyBtn'); if (hyBtn) hyBtn.addEventListener('click', onIdxHyBtnClick);
})();

// 历史相似按钮: 按当前视图状态决定动作(main→进入历史 / history→回大盘K线 / simday→回历史清单或关闭)
function onIdxHyBtnClick() {
  if (idxView === 'simday') {
    // 相似日K线 → 返回历史清单
    showIndexHistory();
  } else if (idxView === 'history') {
    // 历史清单 → 回大盘K线(重建, canvas 在 display:none 后失效)
    if (idxHistoryCtx) openIndexChart(idxHistoryCtx.key, idxHistoryCtx.name);
    else closeIndexChart();
  } else {
    // 大盘K线 → 进入历史清单
    toggleIndexHistory();
  }
}

// 品种K线详情弹窗(气泡双击): 复用 idxModal, 数据走 /api/bars 日K
async function openVarietyKline(symbol, name) {
  const modal = $('idxModal'); if (!modal) return;
  modal.hidden = false;
  $('idxModalName').textContent = name || symbol || '品种详情';
  $('idxModalIcon').textContent = '📈';
  $('idxModalMeta').innerHTML = '<span class="idx-loading">正在加载K线数据…</span>';
  $('idxModalFoot').innerHTML = '';
  if (idxModalChart) { try { idxModalChart.remove(); } catch (e) {} idxModalChart = null; }
  try {
    const res = await fetch(`/api/bars?symbol=${encodeURIComponent(symbol)}&period=daily&limit=180`);
    const d = await res.json();
    const bars = d.bars || [];
    if (!bars.length) { $('idxModalMeta').innerHTML = '<span class="idx-err">暂无该品种日K数据</span>'; return; }
    const candles = bars.map(b => ({
      time: String(b.time || '').slice(0, 10),
      open: +b.open, high: +b.high, low: +b.low, close: +b.close,
    })).filter(x => x.time && [x.open, x.high, x.low, x.close].every(v => isFinite(v)));
    if (!candles.length) { $('idxModalMeta').innerHTML = '<span class="idx-err">K线数据无效</span>'; return; }
    const last = candles[candles.length - 1].close;
    const prev = candles.length > 1 ? candles[candles.length - 2].close : last;
    const chg = prev ? (last - prev) / prev * 100 : 0;
    const cls = chg >= 0 ? 'dir-bull' : 'dir-bear';
    $('idxModalMeta').innerHTML =
      `<span class="idx-meta-name">${escHtml(name || symbol)} ${escHtml(symbol)}</span>` +
      `<span class="idx-meta-price ${cls}">${Number(last).toLocaleString()}</span>` +
      `<span class="idx-meta-chg ${cls}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%（较前一日）</span>` +
      `<span class="idx-meta-n">日K ${candles.length} 条</span>`;
    const box = $('idxModalChart');
    idxModalChart = createChart(box, {
      width: box.clientWidth || 640, height: Math.max(300, Math.min(460, window.innerHeight * 0.55)),
      layout: { background: { type: ColorType.Solid, color: '#0d1424' }, textColor: '#93a4c4', fontSize: 11 },
      grid: { vertLines: { color: 'rgba(99,132,196,.08)' }, horzLines: { color: 'rgba(99,132,196,.08)' } },
      rightPriceScale: { borderColor: 'rgba(99,132,196,.22)' },
      timeScale: { borderColor: 'rgba(99,132,196,.22)', timeVisible: false, rightOffset: 3, barSpacing: 8, minBarSpacing: 2 },
      crosshair: { vertLine: { color: '#58a6ff', width: 1, style: 3 }, horzLine: { color: '#58a6ff', width: 1, style: 3 } },
    });
    const series = idxModalChart.addCandlestickSeries({
      upColor: '#f85149', downColor: '#3fb950', borderVisible: false,
      wickUpColor: '#f85149', wickDownColor: '#3fb950',
    });
    series.setData(candles);
    idxModalChart.timeScale().fitContent();
    $('idxModalFoot').innerHTML = '<span class="idx-foot-note">红涨绿跌 · 主力连续日K · 拖动/滚轮查看历史 · 双击其他气泡切换品种</span>';
    requestAnimationFrame(() => { if (idxModalChart) idxModalChart.timeScale().fitContent(); });
  } catch (e) {
    $('idxModalMeta').innerHTML = `<span class="idx-err">加载失败: ${escHtml(e.message || '网络错误')}</span>`;
  }
}

// ==================== 前向验证: 信号K线弹窗(标注入场/目标/止损/触发点) ====================
// rec: 台账记录(含 entry_price/target_price/stop_price/triggered_date/trigger_price/direction/status/return_pct 等)
// 优先 5 分钟K线(触发点在近几日时), 否则降级日K; 三条价位线 + 触发点 marker + 文字解读。
let signalKlineChart = null;
async function openSignalKline(rec, opts = {}) {
  const modal = $('idxModal'); if (!modal || !rec) return;
  modal.hidden = false;
  $('idxModalName').textContent = opts.title || `${rec.name || rec.symbol} · 信号复盘`;
  $('idxModalIcon').textContent = opts.icon || '🎯';
  $('idxModalMeta').innerHTML = '<span class="idx-loading">正在加载K线与触发点位…</span>';
  $('idxModalFoot').innerHTML = '';
  if (signalKlineChart) { try { signalKlineChart.remove(); } catch (e) {} signalKlineChart = null; }
  if (idxModalChart) { try { idxModalChart.remove(); } catch (e) {} idxModalChart = null; }

  const entry = rec.trigger_price != null ? rec.trigger_price : rec.entry_price;
  const target = rec.target_price, stop = rec.stop_price;
  const trigDate = rec.triggered_date ? String(rec.triggered_date).slice(0, 10) : null;
  const isUp = rec.direction === 'up';
  const statusCn = rec.status_cn || rec.status;
  const ret = rec.return_pct;
  const fmtP = v => (v == null ? '—' : Number(v).toLocaleString());

  // 文字解读(方向与结果)
  const dirTxt = isUp ? '做多' : '做空';
  const resultTxt = ['success', 'failed', 'active'].includes(rec.status)
    ? `触发价 ${fmtP(entry)} · ${statusCn}${ret != null ? ` · 收益 ${ret > 0 ? '+' : ''}${ret}%` : ''}`
    : (rec.status === 'expired' ? `${statusCn} · 未达触发价 ${fmtP(rec.entry_price)}` : `等待触发 · 触发价 ${fmtP(rec.entry_price)}`);

  const draw = async (period) => {
    const limit = period === 'daily' ? 180 : 240;
    const res = await fetch(`/api/bars?symbol=${encodeURIComponent(rec.symbol)}&period=${period}&limit=${limit}`);
    const d = await res.json();
    const bars = d.bars || [];
    if (!bars.length) throw new Error('暂无K线数据');
    const minute = period !== 'daily';
    // 分钟线用 unix 秒( intraday 最稳妥 ); 日K用 YYYY-MM-DD 字符串
    const toTime = t => {
      const s = String(t || '');
      if (!minute) return s.slice(0, 10);
      const ms = Date.parse(s.slice(0, 19).replace(' ', 'T'));
      return isFinite(ms) ? Math.floor(ms / 1000) : null;
    };
    const candles = bars.map(b => ({
      time: toTime(b.time), open: +b.open, high: +b.high, low: +b.low, close: +b.close,
    })).filter(x => x.time != null && [x.open, x.high, x.low, x.close].every(v => isFinite(v)))
      .sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    if (!candles.length) throw new Error('K线数据无效');

    $('idxModalMeta').innerHTML =
      `<span class="idx-meta-name">${escHtml(rec.name || rec.symbol)} ${escHtml(rec.symbol)} · ${dirTxt}</span>` +
      `<span class="idx-sig-badge ${isUp ? 'dir-bull' : 'dir-bear'}">${statusCn}</span>` +
      `<span class="idx-meta-chg ${(ret || 0) >= 0 ? 'dir-bull' : 'dir-bear'}">${ret == null ? '' : (ret > 0 ? '+' : '') + ret + '%'}</span>` +
      `<span class="idx-meta-n">${period === 'daily' ? '日K' : period + '分钟K'} ${candles.length} 条 · ${opts.dateTag || ('推荐 ' + String(rec.created_date || '').slice(5))}</span>` +
      `<div class="idx-sig-desc">${resultTxt} · 入场 ${fmtP(entry)} / 目标 ${fmtP(target)} / 止损 ${fmtP(stop)} · ${escHtml(rec.tag || '')}${opts.extraDesc || ''}</div>`;

    const box = $('idxModalChart');
    signalKlineChart = createChart(box, {
      width: box.clientWidth || 640, height: Math.max(300, Math.min(460, window.innerHeight * 0.55)),
      layout: { background: { type: ColorType.Solid, color: '#0d1424' }, textColor: '#93a4c4', fontSize: 11 },
      grid: { vertLines: { color: 'rgba(99,132,196,.08)' }, horzLines: { color: 'rgba(99,132,196,.08)' } },
      rightPriceScale: { borderColor: 'rgba(99,132,196,.22)' },
      timeScale: { borderColor: 'rgba(99,132,196,.22)', timeVisible: minute, secondsVisible: false, rightOffset: 4, barSpacing: 8, minBarSpacing: 1 },
      crosshair: { vertLine: { color: '#58a6ff', width: 1, style: 3 }, horzLine: { color: '#58a6ff', width: 1, style: 3 } },
    });
    const series = signalKlineChart.addCandlestickSeries({
      upColor: '#f85149', downColor: '#3fb950', borderVisible: false,
      wickUpColor: '#f85149', wickDownColor: '#3fb950',
    });
    series.setData(candles);
    // 三条价位线: 入场(虚线青)/目标(红涨侧绿)/止损(警示橙)
    const mkLine = (price, color, title, style) => {
      if (price == null || !isFinite(Number(price))) return;
      try {
        series.createPriceLine({ price: Number(price), color, lineWidth: 1,
          lineStyle: style, axisLabelVisible: true, title });
      } catch (e) {}
    };
    mkLine(entry, '#58a6ff', '触发/入场', 2);
    mkLine(target, isUp ? '#f85149' : '#3fb950', '目标', 0);
    mkLine(stop, '#f59e0b', '止损', 0);
    // 触发点 marker: 匹配触发日(分钟线按日期前缀匹配, 日K精确); 用该K线的实际 time 值
    let fitIdx = -1;
    if (trigDate) {
      fitIdx = candles.findIndex(c => {
        const dpref = minute ? new Date(c.time * 1000).toISOString().slice(0, 10)
                             : String(c.time).slice(0, 10);
        return dpref === trigDate;
      });
      if (fitIdx >= 0) {
        try {
          series.setMarkers([{ time: candles[fitIdx].time, position: isUp ? 'belowBar' : 'aboveBar',
            color: '#58a6ff', shape: 'arrowUp', text: '触发' }]);
        } catch (e) {}
      }
    }
    signalKlineChart.timeScale().fitContent();
    // 把视图定位到触发点附近(若有), 否则显示最新
    if (fitIdx >= 0) {
      const tv = signalKlineChart.timeScale();
      tv.setVisibleLogicalRange({ from: Math.max(0, fitIdx - 20), to: Math.min(candles.length + 4, fitIdx + 28) });
    }
    const periodTag = period === 'daily' ? '日K' : `${period}分钟K`;
    const periodSwitch = `<button class="idx-period-btn ${period === 'daily' ? 'on' : ''}" data-p="daily">日K</button>` +
      `<button class="idx-period-btn ${period === '5' ? 'on' : ''}" data-p="5">5分钟</button>`;
    $('idxModalFoot').innerHTML =
      `<span class="idx-foot-note">${periodTag} · 蓝虚线=触发/入场 · 红/绿线=目标 · 橙线=止损 · 箭头=触发点</span>` +
      `<span class="idx-period-switch">${periodSwitch}</span>`;
    $('idxModalFoot').querySelectorAll('.idx-period-btn').forEach(b => {
      b.addEventListener('click', () => {
        if (b.classList.contains('on')) return;
        const p = b.dataset.p;
        if (signalKlineChart) { try { signalKlineChart.remove(); } catch (e) {} signalKlineChart = null; }
        draw(p);
      });
    });
    requestAnimationFrame(() => { if (signalKlineChart) signalKlineChart.timeScale().fitContent(); });
  };

  try {
    // 触发日在近4个自然日内且有分钟线则默认分钟, 否则日K
    let prefer = 'daily';
    if (trigDate) {
      const gap = (Date.now() - new Date(trigDate).getTime()) / 86400000;
      if (gap <= 4) prefer = '5';
    }
    try { await draw(prefer); }
    catch (e) { if (prefer !== 'daily') await draw('daily'); else throw e; }
  } catch (e) {
    $('idxModalMeta').innerHTML = `<span class="idx-err">加载失败: ${escHtml(e.message || '网络错误')}</span>`;
  }
}

// 明日规划详情 → K线图文弹窗: 标注入场/止损/止盈/POC 四条价位线 + 图文说明
async function openPlanKline(id) {
  const modal = $('idxModal');
  const p = (state.planList || []).find(x => x.id === id);
  if (!modal || !p) return;
  const ev = state.planEval[id];
  const isUp = p.direction !== 'short';
  const dirTxt = isUp ? '做多' : '做空';
  const pl = (ev && ev.available && ev.plan) || {};
  const entry = p.entry != null ? p.entry : pl.entry;
  const stop = p.stop != null ? p.stop : pl.stop;
  const target = p.target != null ? p.target : (pl.target != null ? pl.target : pl.target1);
  const poc = p.poc != null ? p.poc : (ev && ev.poc && ev.poc.poc);
  const pocObj = (ev && ev.poc) || {};
  const fmt = v => (v == null || v === '' ? '—' : Number(v).toLocaleString());
  const slotTxt = (p.slots || []).map(k => {
    const sl = PLAN_SLOTS.find(x => x[0] === k);
    return `${k}${sl ? ' ' + sl[1] : ''}`;
  }).join('、');
  const vf = _ptlVerdict(ev);

  modal.hidden = false;
  $('idxModalName').textContent = `${p.name || ''} ${p.symbol} · 明日规划 K线图文`;
  $('idxModalIcon').textContent = '📈';
  $('idxModalMeta').innerHTML = '<span class="idx-loading">正在加载K线与执行方案标注…</span>';
  $('idxModalFoot').innerHTML = '';
  const boxEl = modal.querySelector('.idx-modal-box');
  if (boxEl) boxEl.classList.remove('guide-mode');
  if (signalKlineChart) { try { signalKlineChart.remove(); } catch (e) {} signalKlineChart = null; }
  if (idxModalChart) { try { idxModalChart.remove(); } catch (e) {} idxModalChart = null; }

  const headDesc =
    `<span class="idx-meta-name">${escHtml(p.name || p.symbol)} ${escHtml(p.symbol)} · ${dirTxt}</span>` +
    `<span class="idx-sig-badge ${isUp ? 'dir-bull' : 'dir-bear'}">${vf.txt}</span>` +
    `<span class="idx-meta-n">计划时段 ${escHtml(slotTxt)}</span>` +
    `<div class="idx-sig-desc">入场 <b>${fmt(entry)}</b> / 止损 <b>${fmt(stop)}</b> / 止盈 <b>${fmt(target)}</b>${poc != null ? ` / POC <b>${fmt(poc)}</b>` : ''}　蓝虚线=入场 · 橙线=止损 · 红绿线=止盈 · 紫虚线=POC</div>`;

  // 图文说明: 执行依据 + POC + 入场时机 + 时段适配 + 风险
  const rows = [];
  if (pl.entry_text) rows.push(['入场依据', escHtml(pl.entry_text)]);
  if (pl.stop_text) rows.push(['止损依据', escHtml(pl.stop_text)]);
  if (pl.target_text) rows.push(['止盈依据', escHtml(pl.target_text)]);
  if (pl.trigger) rows.push(['执行触发', escHtml(pl.trigger)]);
  if (pl.invalid) rows.push(['放弃条件', escHtml(pl.invalid)]);
  if (pocObj.text) rows.push(['当前 POC', escHtml(pocObj.text) + (pocObj.role ? `（${escHtml(pocObj.role)}）` : '')]);
  else if (p.pocNote) rows.push(['当前 POC', escHtml(p.pocNote)]);
  if (p.timing || (ev && ev.timing && ev.timing.when)) rows.push(['首选时段', escHtml(p.timing || (ev.timing && ev.timing.when) || '')]);
  if (p.timingNote || (ev && ev.timing && ev.timing.text)) rows.push(['入场时机', escHtml(p.timingNote || (ev.timing && ev.timing.text) || '')]);
  if (ev && ev.summary) rows.push(['体检结论', escHtml(ev.summary)]);
  if (ev && ev.risks && ev.risks.length) rows.push(['风险提示', escHtml(ev.risks.join('；'))]);
  const explainHtml = rows.length
    ? `<div class="plan-explain"><div class="plan-explain-title">执行方案图文解读 <span style="font-weight:400;color:var(--text3)">· 非交易指令，按自身仓位风控调整</span></div>${rows.map(([k, v]) => `<div class="plan-row"><b>${k}</b><span>${v}</span></div>`).join('')}</div>`
    : '<div class="plan-explain"><div class="plan-explain-title">尚未评估</div><div class="plan-row"><span>点时间轴节点详情里的「评估」，填入入场/止损/止盈后即可在此看到图文解读与价位标注。</span></div></div>';

  const draw = async (period) => {
    const box = $('idxModalChart');
    const limit = period === 'daily' ? 180 : 240;
    const res = await fetch(`/api/bars?symbol=${encodeURIComponent(p.symbol)}&period=${period}&limit=${limit}`);
    const d = await res.json();
    const bars = d.bars || [];
    if (!bars.length) throw new Error('暂无该合约K线数据');
    const minute = period !== 'daily';
    const toTime = t => {
      const str = String(t || '');
      if (!minute) return str.slice(0, 10);
      const ms = Date.parse(str.slice(0, 19).replace(' ', 'T'));
      return isFinite(ms) ? Math.floor(ms / 1000) : null;
    };
    const candles = bars.map(b => ({
      time: toTime(b.time), open: +b.open, high: +b.high, low: +b.low, close: +b.close,
    })).filter(x => x.time != null && [x.open, x.high, x.low, x.close].every(v => isFinite(v)))
      .sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    if (!candles.length) throw new Error('K线数据无效');
    const last = candles[candles.length - 1].close;
    const prev = candles.length > 1 ? candles[candles.length - 2].close : last;
    const chg = prev ? (last - prev) / prev * 100 : 0;
    const cls = chg >= 0 ? 'dir-bull' : 'dir-bear';
    $('idxModalMeta').innerHTML = headDesc +
      `<span class="idx-meta-price ${cls}">${Number(last).toLocaleString()}</span>` +
      `<span class="idx-meta-chg ${cls}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%（较前一根）</span>` +
      `<span class="idx-meta-n">${period === 'daily' ? '日K' : period + '分钟K'} ${candles.length} 条</span>`;

    signalKlineChart = createChart(box, {
      width: box.clientWidth || 640, height: box.clientHeight || 360,
      layout: { background: { type: ColorType.Solid, color: '#0d1424' }, textColor: '#93a4c4', fontSize: 11 },
      grid: { vertLines: { color: 'rgba(99,132,196,.08)' }, horzLines: { color: 'rgba(99,132,196,.08)' } },
      rightPriceScale: { borderColor: 'rgba(99,132,196,.22)' },
      timeScale: { borderColor: 'rgba(99,132,196,.22)', timeVisible: minute, secondsVisible: false, rightOffset: 4, barSpacing: 8, minBarSpacing: 1 },
      crosshair: { vertLine: { color: '#58a6ff', width: 1, style: 3 }, horzLine: { color: '#58a6ff', width: 1, style: 3 } },
    });
    const series = signalKlineChart.addCandlestickSeries({
      upColor: '#f85149', downColor: '#3fb950', borderVisible: false,
      wickUpColor: '#f85149', wickDownColor: '#3fb950',
    });
    series.setData(candles);
    const mkLine = (price, color, title, style) => {
      if (price == null || !isFinite(Number(price))) return;
      try {
        series.createPriceLine({ price: Number(price), color, lineWidth: 1,
          lineStyle: style, axisLabelVisible: true, title });
      } catch (e) {}
    };
    mkLine(entry, '#58a6ff', '入场', 2);
    mkLine(stop, '#f59e0b', '止损', 0);
    mkLine(target, isUp ? '#f85149' : '#3fb950', '止盈', 0);
    mkLine(poc, '#a78bfa', 'POC', 2);
    signalKlineChart.timeScale().fitContent();
    const periodTag = period === 'daily' ? '日K' : `${period}分钟K`;
    const periodSwitch = `<button class="idx-period-btn ${period === 'daily' ? 'on' : ''}" data-p="daily">日K</button>` +
      `<button class="idx-period-btn ${period === '5' ? 'on' : ''}" data-p="5">5分钟</button>`;
    $('idxModalFoot').innerHTML =
      `<span class="idx-foot-note">${periodTag} · 蓝虚线=入场 · 橙线=止损 · 红/绿线=止盈 · 紫虚线=POC · 拖动/滚轮查看</span>` +
      `<span class="idx-period-switch">${periodSwitch}</span>` + explainHtml;
    $('idxModalFoot').querySelectorAll('.idx-period-btn').forEach(b => {
      b.addEventListener('click', () => {
        if (b.classList.contains('on')) return;
        const np = b.dataset.p;
        if (signalKlineChart) { try { signalKlineChart.remove(); } catch (e) {} signalKlineChart = null; }
        draw(np).catch(e => { $('idxModalMeta').innerHTML = `<span class="idx-err">加载失败: ${escHtml(e.message || '网络错误')}</span>`; });
      });
    });
    requestAnimationFrame(() => { if (signalKlineChart) signalKlineChart.timeScale().fitContent(); });
  };

  try { await draw('daily'); }
  catch (e) { $('idxModalMeta').innerHTML = `<span class="idx-err">加载失败: ${escHtml(e.message || '网络错误')}</span>`; }
}

// 明日观察卡片「明天看什么」→ 弹K线(标注入场/目标/止损) + 完整文字说明
function openRecommendKline(x) {
  if (!x) return;
  const reasonsHtml = (x.reasons || []).length
    ? `<div class="rec-kline-reasons">${(x.reasons || []).map(r => `<div>· ${escHtml(r)}</div>`).join('')}</div>` : '';
  const extraDesc =
    `<div class="rec-kline-what"><b>明天看什么</b> ${escHtml(x.state_action || '')}：${escHtml(x.trigger || '')}</div>` +
    `<div class="rec-kline-invalid"><b>失效</b> ${escHtml(x.invalid || '')}</div>` + reasonsHtml;
  // 映射为台账信号格式复用绘图: 推荐尚未触发, 用 entry/target/stop 三条线, 无触发 marker
  const pseudo = {
    symbol: x.symbol, name: x.name, direction: x.direction,
    entry_price: x.entry_price, target_price: x.target_price, stop_price: x.stop_price,
    status: 'waiting', status_cn: x.state_cn || '观察中', return_pct: null,
    triggered_date: null, trigger_price: null, tag: x.tag || '',
    created_date: new Date().toISOString().slice(0, 10),
  };
  openSignalKline(pseudo, {
    title: `${x.name || x.symbol} · 明日观察`, icon: '🎯',
    dateTag: `评分 ${x.score} · ${x.direction_cn || ''}`, extraDesc,
  });
}

// 蓄势突破计划弹窗: 日K + 触发/失效/目标/POC 价位线 + 完整文字说明
let readinessChart = null;
async function openReadinessPlan(item, dir, meta = {}) {
  const modal = $('idxModal');
  if (!modal || !item) return;
  const isUp = dir === 'up';
  const sym = meta.symbol || item.symbol || '';
  const nm = meta.name || item.name || sym;
  const planName = isUp ? '做多计划' : '做空计划';
  const fmt = v => (v == null || !isFinite(Number(v))) ? '—' : Number(v).toLocaleString();
  const trig = isUp ? item.trigger_up : item.trigger_down;
  const stop = isUp ? item.stop_up : item.stop_down;
  const tgt = isUp ? item.target_up : item.target_down;
  const price = item.price != null ? Number(item.price) : null;
  const distPct = (price && trig) ? (Number(trig) / price - 1) * 100 : null;
  const stateCn = item.state_cn || '蓄势观察';

  modal.hidden = false;
  $('idxModalName').textContent = `${nm} ${sym} · 蓄势突破计划`;
  $('idxModalIcon').textContent = isUp ? '📈' : '📉';
  $('idxModalMeta').innerHTML = '<span class="idx-loading">正在加载日K与计划价位…</span>';
  $('idxModalFoot').innerHTML = '';
  if (readinessChart) { try { readinessChart.remove(); } catch (e) {} readinessChart = null; }
  if (signalKlineChart) { try { signalKlineChart.remove(); } catch (e) {} signalKlineChart = null; }
  if (idxModalChart) { try { idxModalChart.remove(); } catch (e) {} idxModalChart = null; }

  // 文字说明(先渲染, K线加载失败也能看)
  const distTxt = distPct == null ? '—' : `${distPct >= 0 ? '+' : ''}${distPct.toFixed(2)}%`;
  const holdTxt = item.hold_chg != null ? `${Number(item.hold_chg) > 0 ? '+' : ''}${item.hold_chg}%` : '—';
  const planRows = [
    `<b>触发条件</b> 价格${isUp ? '上破' : '下破'} <em>${fmt(trig)}</em>（箱体${isUp ? '上' : '下'}沿 ${fmt(isUp ? item.range_high : item.range_low)} + 0.15×ATR 缓冲）且${isUp ? '站稳/回踩不破触发价' : '跌破后反抽不过触发价'}，才确认${isUp ? '做多' : '做空'}；未触发前只观察，不提前追。`,
    `<b>失效条件</b> 反向${isUp ? '跌破' : '突破'} <em>${fmt(stop)}</em>（箱体${isUp ? '下' : '上'}沿 ${fmt(isUp ? item.range_low : item.range_high)} 外缓冲）则本计划作废，立即离场，并转看${isUp ? '做空' : '做多'}计划。`,
    `<b>量度目标</b> <em>${fmt(tgt)}</em> = 触发价 ${isUp ? '+' : '−'} 箱体高度（约 ${item.measured_pct ?? '—'}% 空间）。这是理论测算，到达后要结合量能与结构决定是否续持，不是必达。`,
    `<b>当前状态</b> 现价 ${fmt(price)}，距${isUp ? '上破' : '下破'}触发 <em>${distTxt}</em>；箱体 ${fmt(item.range_low)}~${fmt(item.range_high)}（宽 ${item.range_width_pct ?? '—'}%），POC ${fmt(item.poc)}；量比 ${item.vol_ratio ?? '—'}，持仓变化 ${holdTxt}，试探 ${item.probe_count ?? '—'} 次，压缩 ${item.compress_days ?? '—'} 天。`,
  ];
  $('idxModalMeta').innerHTML =
    `<span class="idx-meta-name">${escHtml(nm)} ${escHtml(sym)} · ${planName}</span>` +
    `<span class="idx-sig-badge ${isUp ? 'dir-bull' : 'dir-bear'}">${escHtml(stateCn)}</span>` +
    `<span class="idx-meta-n">蓄势度 ${item.score ?? '—'} · 箱体 ${fmt(item.range_low)}~${fmt(item.range_high)}</span>` +
    `<div class="idx-sig-desc">触发 ${fmt(trig)} / 失效 ${fmt(stop)} / 目标 ${fmt(tgt)} · POC ${fmt(item.poc)}</div>`;
  $('idxModalFoot').innerHTML =
    `<span class="idx-foot-note">日K · 蓝线=触发 · 橙线=失效 · ${isUp ? '红线' : '绿线'}=量度目标 · 紫虚线=POC</span>` +
    `<div class="plan-explain">` +
      `<div class="plan-explain-title">${planName} · 文字说明</div>` +
      planRows.map(r => `<div class="plan-row">${r}</div>`).join('') +
      `<div class="plan-hint">不预判方向：突破只代表条件概率升高，仍需量能配合；若箱体内反复假突破，严格按失效价处理，避免消耗时间精力。</div>` +
    `</div>`;

  try {
    const res = await fetch(`/api/bars?symbol=${encodeURIComponent(sym)}&period=daily&limit=180`);
    const d = await res.json();
    const bars = d.bars || [];
    if (!bars.length) throw new Error('暂无日K数据');
    const candles = bars.map(b => ({
      time: String(b.time || '').slice(0, 10),
      open: +b.open, high: +b.high, low: +b.low, close: +b.close,
    })).filter(x => x.time && [x.open, x.high, x.low, x.close].every(v => isFinite(v)));
    if (!candles.length) throw new Error('K线数据无效');

    const box = $('idxModalChart');
    readinessChart = createChart(box, {
      width: box.clientWidth || 640, height: Math.max(300, Math.min(460, window.innerHeight * 0.52)),
      layout: { background: { type: ColorType.Solid, color: '#0d1424' }, textColor: '#93a4c4', fontSize: 11 },
      grid: { vertLines: { color: 'rgba(99,132,196,.08)' }, horzLines: { color: 'rgba(99,132,196,.08)' } },
      rightPriceScale: { borderColor: 'rgba(99,132,196,.22)' },
      timeScale: { borderColor: 'rgba(99,132,196,.22)', rightOffset: 4, barSpacing: 7, minBarSpacing: 1 },
      crosshair: { vertLine: { color: '#58a6ff', width: 1, style: 3 }, horzLine: { color: '#58a6ff', width: 1, style: 3 } },
    });
    const series = readinessChart.addCandlestickSeries({
      upColor: '#f85149', downColor: '#3fb950', borderVisible: false,
      wickUpColor: '#f85149', wickDownColor: '#3fb950',
    });
    series.setData(candles);
    const mkLine = (p, color, title, style) => {
      if (p == null || !isFinite(Number(p))) return;
      try {
        series.createPriceLine({ price: Number(p), color, lineWidth: 1,
          lineStyle: style, axisLabelVisible: true, title });
      } catch (e) {}
    };
    mkLine(trig, '#58a6ff', '触发', 0);
    mkLine(stop, '#f59e0b', '失效', 0);
    mkLine(tgt, isUp ? '#f85149' : '#3fb950', '目标', 0);
    mkLine(item.poc, '#a78bfa', 'POC', 2);
    // 视图聚焦到最近约半年(箱体+触发位更清楚)
    const n = candles.length;
    readinessChart.timeScale().fitContent();
    if (n > 110) {
      try { readinessChart.timeScale().setVisibleLogicalRange({ from: n - 105, to: n + 3 }); } catch (e) {}
    }
  } catch (e) {
    // K线失败时保留文字说明
    const meta = $('idxModalMeta');
    meta.innerHTML += `<div class="idx-err">K线加载失败: ${escHtml(e.message || '网络错误')}（文字说明仍可参考）</div>`;
  }
}

// ==================== 全球宏观变量情景推演 ====================
let macroVars = null;      // {vars, linkage, update_time}
let simPositions = {};     // 当前拖动后的位置 {key: 0-100}

function renderMacroSim(mv) {
  const body = $('msimBody');
  if (!mv || !mv.vars || !Object.keys(mv.vars).some(k => mv.vars[k].available)) {
    body.innerHTML = '<div class="mo-loading">宏观变量数据暂不可用</div>';
    return;
  }
  macroVars = mv;
  // 初始化位置
  Object.keys(mv.vars).forEach(k => {
    if (mv.vars[k].available) simPositions[k] = mv.vars[k].position;
  });
  const order = ['dxy', 'ust10', 'war', 'oil', 'gold', 'usstock'];
  const icons = { dxy: '💵', ust10: '🏛️', war: '⚔️', oil: '🛢️', gold: '🥇', usstock: '📈' };
  const rows = [];
  order.forEach(k => {
    const v = mv.vars[k];
    if (!v || !v.available) return;
    const pos = simPositions[k];
    const isWar = k === 'war';
    const valText = isWar ? `${v.value}` : `${v.unit === '$' ? '$' : ''}${v.value}${v.unit === '%' ? '%' : ''}`;
    const up = (v.mom_1m || 0) >= 0;
    const scaleLo = v.raw_low != null ? v.raw_low : v.low;
    const scaleHi = v.raw_high != null ? v.raw_high : v.high;
    const basis = v.range_basis || '参考区间';
    rows.push(`
      <div class="msim-row" data-key="${k}">
        <div class="msim-row-head">
          <span class="msim-name"><span class="msim-icon">${icons[k] || '📊'}</span>${v.name}</span>
          <span class="msim-val" id="msv-${k}">${valText}</span>
          <span class="msim-pos" id="msp-${k}">位置 ${pos.toFixed(0)}%</span>
        </div>
        <div class="msim-bar">
          <span class="msim-fill" id="msf-${k}" style="width:${pos}%"></span>
          <span class="msim-marker" id="msm-${k}" style="left:${pos}%"></span>
        </div>
        <div class="msim-scale"><span>低 ${scaleLo}</span><span class="msim-basis">${basis}</span><span>高 ${scaleHi}</span></div>
        <input type="range" class="msim-slider" id="mss-${k}" min="0" max="100" step="1" value="${pos}" aria-label="${v.name}位置">
        <div class="msim-meta">
          <span class="${up ? 'dir-bull' : 'dir-bear'}">1月 ${up ? '+' : ''}${v.mom_1m || 0}%</span>
          <span class="msim-bias bias-${v.bias === '偏多' ? 'up' : v.bias === '偏空' ? 'down' : 'flat'}">${v.bias}</span>
          <span class="msim-outlook">${v.outlook || ''}</span>
        </div>
      </div>
    `);
  });
  body.innerHTML = rows.join('');
  // 绑定拖动
  order.forEach(k => {
    const el = $('mss-' + k);
    if (!el) return;
    el.addEventListener('input', (e) => onSimDrag(k, parseFloat(e.target.value)));
    el.addEventListener('change', (e) => finishSimDrag(k, parseFloat(e.target.value)));
  });
}

// 重置情景推演: 恢复为加载时的真实宏观数据
function resetMacroSim() {
  if (!macroVars) { toast('请先加载宏观数据', 'error'); return; }
  let changed = false;
  Object.keys(macroVars.vars).forEach(k => {
    const v = macroVars.vars[k];
    if (!v || !v.available) return;
    const real = v.position;
    if (Math.abs((simPositions[k] ?? real) - real) > 0.01) changed = true;
    simPositions[k] = real;
    // 位置条/滑块回填真实位置
    const bar = $('msf-' + k), marker = $('msm-' + k), lbl = $('msp-' + k), slider = $('mss-' + k);
    if (bar) bar.style.width = real + '%';
    if (marker) marker.style.left = real + '%';
    if (lbl) lbl.textContent = `位置 ${real.toFixed(0)}%`;
    if (slider) slider.value = real;
    // 恢复真实数值显示, 清除推演高亮
    const valEl = $('msv-' + k);
    if (valEl) {
      const isWar = k === 'war';
      valEl.textContent = isWar ? `${v.value}` : `${v.unit === '$' ? '$' : ''}${v.value}${v.unit === '%' ? '%' : ''}`;
      valEl.classList.remove('sim-changed');
    }
  });
  // 隐藏推演结论
  const box = $('msimResult');
  if (box) box.hidden = true;
  toast(changed ? '已重置为当前真实宏观数据' : '当前已是真实数据', 'success');
}
$('resetSimBtn').addEventListener('click', resetMacroSim);

function onSimDrag(key, newPos) {
  if (!macroVars) return;
  const link = macroVars.linkage[key] || {};
  const base = macroVars.vars[key];
  const delta = newPos - (simPositions[key] || base.position);
  // 更新被拖变量
  simPositions[key] = newPos;
  updateSimRow(key);
  // 联动其他变量: 衰减传播(一轮)
  Object.keys(link).forEach(other => {
    const ov = macroVars.vars[other];
    if (!ov || !ov.available) return;
    const orig = ov.position;
    const effect = delta * link[other];
    const np = Math.max(0, Math.min(100, simPositions[other] + effect));
    simPositions[other] = np;
    updateSimRow(other);
  });
  // 显示推演结论
  showSimResult(key, delta);
}

function updateSimRow(key) {
  const v = macroVars.vars[key];
  const pos = simPositions[key];
  const bar = $('msf-' + key), marker = $('msm-' + key), lbl = $('msp-' + key), val = $('msv-' + key);
  if (bar) bar.style.width = pos + '%';
  if (marker) marker.style.left = pos + '%';
  if (lbl) lbl.textContent = `位置 ${pos.toFixed(0)}%`;
  if (val && v) {
    // 按位置反推价格
    const cur = pos / 100;
    const price = v.low + (v.high - v.low) * cur;
    val.textContent = key === 'war' ? Math.round(price) : `${v.unit === '$' ? '$' : ''}${price.toFixed(v.unit === '%' ? 2 : 0)}${v.unit === '%' ? '%' : ''}`;
    val.classList.add('sim-changed');
  }
}

function showSimResult(driverKey, delta) {
  const box = $('msimResult');
  if (Math.abs(delta) < 0.5) { box.hidden = true; return; }
  const dv = macroVars.vars[driverKey];
  const up = delta > 0;
  const link = macroVars.linkage[driverKey] || {};
  const items = Object.keys(link).map(k => {
    const v = macroVars.vars[k];
    if (!v || !v.available) return '';
    const diff = simPositions[k] - v.position;
    if (Math.abs(diff) < 0.5) return '';
    const dir = diff > 0 ? '↑' : '↓';
    const cls = diff > 0 ? 'dir-bull' : 'dir-bear';
    const priceDiff = (v.high - v.low) * diff / 100;
    const pv = v.unit === '$' ? `$${Math.abs(priceDiff).toFixed(0)}` : v.unit === '%' ? `${Math.abs(priceDiff).toFixed(2)}%` : `${Math.abs(diff).toFixed(0)}点`;
    return `<span class="msim-effect">${v.name} <b class="${cls}">${dir} ${pv}</b></span>`;
  }).filter(Boolean);
  box.innerHTML = `
    <div class="msim-res-title">📌 情景推演：${dv.name} ${up ? '上行' : '下行'} ${Math.abs(delta).toFixed(0)} 个百分点</div>
    <div class="msim-res-body">${items.length ? items.join('') : '<span class="msim-effect">关联变量变化较小</span>'}</div>
    <div class="msim-res-note">基于历史宏观传导关系的估算, 仅供情景参考, 非预测。</div>
  `;
  box.hidden = false;
}

function finishSimDrag(key, pos) {
  // 记录到日志便于后续分析(本地)
  try {
    const log = JSON.parse(localStorage.getItem('futures_macro_sim') || '[]');
    log.unshift({ key, pos, time: new Date().toISOString() });
    localStorage.setItem('futures_macro_sim', JSON.stringify(log.slice(0, 20)));
  } catch (e) { /* 忽略 */ }
}

async function loadMarketOverview() {
  try {
    const res = await fetch('/api/market-overview', { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    marketData = await res.json();
    renderMarketOverview();
  } catch (e) {
    $('moGrid').innerHTML = '<div class="mo-loading">大盘数据加载失败</div>';
  }
}

// ==================== 市场扫描 ====================
let scanData = null;
let scanFilter = 'all';
let scanSort = 'best';           // 默认按「最优综合」从高到低; best / clarity / activity / continuity / forecast
let scanSortDir = 'desc';        // desc=从高到低, 再点同一指标切换为 asc
let fundPeriod = 7;              // 资金流向周期: 1/3/7 日(排行榜列与趋势面板共用)
// 排序取值: 惯性幅度用绝对值(只看幅度不看方向)
const SCAN_SORT_VALUE = {
  clarity: r => r.clarity ?? 0,
  activity: r => r.activity ?? 0,
  continuity: r => r.continuity ?? 0,
  forecast: r => Math.abs(r.forecast_1w ?? 0),
  history: r => (r.hist_space == null ? -999 : r.hist_space),  // 震荡无空间置底
  best: r => r.best_score ?? 0,                                 // 六维综合最优(交易分/确定性/活跃/幅度/空间/蓄势)
  readiness: r => r.readiness_score ?? 0,                       // 蓄势度(与顺势体系正交)
  trade: r => r.trade?.score ?? -1,                             // 交易分(日线入场评估, 无评估置底)
  fundflow: r => (r.fundflow?.available ? (r.fundflow[`d${fundPeriod}`]?.net_yi ?? -999) : -999),
  strength: r => r.adx ?? 0,                                    // 趋势强度(ADX数值)
  ret1w: r => r.ret_1w ?? -999,                                 // 近1周涨跌幅(带方向)
  ret1m: r => r.ret_1m ?? -999,                                 // 近1月涨跌幅(带方向)
};
function setScanSort(k) {
  if (!(k in SCAN_SORT_VALUE)) return;
  if (scanSort === k) scanSortDir = scanSortDir === 'desc' ? 'asc' : 'desc';
  else { scanSort = k; scanSortDir = 'desc'; }
  updateScanSortUI();
  if (scanData) renderScan();
}
function updateScanSortUI() {
  document.querySelectorAll('#scanSort button').forEach(b => {
    const on = b.dataset.sort === scanSort;
    b.classList.toggle('active', on);
    const ar = b.querySelector('.th-arrow');
    if (ar) ar.textContent = on ? (scanSortDir === 'desc' ? '↓' : '↑') : '';
  });
  document.querySelectorAll('#scanTable th[data-sort]').forEach(th => {
    const on = th.dataset.sort === scanSort;
    th.classList.toggle('sorted', on);
    const ar = th.querySelector('.th-arrow');
    if (ar) ar.textContent = on ? (scanSortDir === 'desc' ? '↓' : '↑') : '⇅';
  });
}
// 排序按钮 + 可点击表头, 共用同一套状态
document.querySelectorAll('#scanSort button').forEach(b => {
  b.addEventListener('click', () => setScanSort(b.dataset.sort));
});
document.querySelectorAll('#scanTable th[data-sort]').forEach(th => {
  th.addEventListener('click', e => {
    if (e.target.closest('.fund-period')) return;  // 点周期下拉不触发排序
    setScanSort(th.dataset.sort);
  });
});
updateScanSortUI();  // 初始就给所有可排序列表头画出排序按钮
// 资金流向周期切换: 同步趋势面板(若已加载该品种), 重排表格与气泡
const fundSel = $('fundPeriod');
if (fundSel) fundSel.addEventListener('change', () => {
  fundPeriod = Number(fundSel.value) || 7;
  if (scanData) renderScan();
  // 同步趋势面板宏观区(若已加载某品种)
  if (state.macroData && state.macroData.available) renderMacro(state.macroData);
});

$('scanBtn').addEventListener('click', async () => {
  const btn = $('scanBtn');
  const orig = btn.textContent;
  btn.textContent = '扫描中（约15秒）...';
  btn.disabled = true;
  document.querySelector('#scanTable tbody').innerHTML = '<tr><td colspan="17" class="empty-hint">正在扫描全市场品种，请稍候...</td></tr>';
  try {
    const minAdx = $('scanMinAdx').value;
    const _fetchScan = async (refresh) => {
      const res = await fetch(`/api/scan?min_adx=${minAdx}&limit=50${refresh ? '&refresh=1' : ''}`, { cache: 'no-store' });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return res.json();
    };
    let d = await _fetchScan(false);
    // 命中空/残缺缓存时自动清缓存重扫一次
    if (!d || !(d.total_scanned > 0)) d = await _fetchScan(true);
    if (!d || !(d.total_scanned > 0)) throw new Error('扫描结果为空');
    scanData = d;
    renderScan();
    loadBestPick(true);
    // 扫描后同步大盘广度/情绪并重算综合判断(商品指数 + 广度 + 股指)
    if (marketData) {
      if (scanData.breadth && scanData.breadth.available) marketData.breadth = scanData.breadth;
      const ci = marketData.commodity_index || {};
      let score = 0;
      if (ci.available) score += {up:2,down:-2,sideways:0}[ci.direction] || 0;
      const br = marketData.breadth || {};
      if (br.available) score += {bull:2,bear:-2,neutral:0}[br.mood] || 0;
      const si = marketData.stock_indexes || [];
      const dc = si.filter(x => x.direction === 'down').length, uc = si.filter(x => x.direction === 'up').length;
      if (dc >= 3) score -= 1; else if (uc >= 3) score += 1;
      marketData.overall = score >= 2 ? 'bull' : score <= -2 ? 'bear' : 'neutral';
      marketData.overall_cn = score >= 2 ? '大盘偏多' : score <= -2 ? '大盘偏空' : '大盘震荡';
      renderMarketOverview();
    }
    toast(`扫描完成，发现 ${scanData.trending_count} 个趋势明确的品种`, 'success');
  } catch (e) {
    document.querySelector('#scanTable tbody').innerHTML = `<tr><td colspan="17" class="empty-hint">扫描失败：${escHtml(e.message || '请重试')}</td></tr>`;
    toast('扫描失败，请重试', 'error');
  } finally {
    btn.textContent = orig;
    btn.disabled = false;
  }
});

document.querySelectorAll('#scanFilter button').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#scanFilter button').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    scanFilter = btn.dataset.filter;
    if (scanData) renderScan();
  });
});

const hideLowEl = $('hideLowAct');
if (hideLowEl) hideLowEl.addEventListener('change', () => { if (scanData) renderScan(); });
const alignEl = $('alignOnly');
if (alignEl) alignEl.addEventListener('change', () => { if (scanData) renderScan(); });

// 三者共振: 趋势方向 / 交易分方向 / 7日资金方向 全部同向(多头或空头)。
// 趋势 up→多, down→空; 交易分 trade.direction long/short; 资金 d7.direction long/short。
function isAligned(r) {
  const d = r.direction;
  if (d !== 'up' && d !== 'down') return false;           // 震荡方向不明, 不算共振
  const td = r.trade?.direction;                          // 交易分方向
  const fd = r.fundflow?.d7?.direction;                   // 7日资金方向
  if (!td || !fd) return false;                           // 缺交易分或资金数据, 不参与
  const wantLong = d === 'up';
  return td === (wantLong ? 'long' : 'short') && fd === (wantLong ? 'long' : 'short');
}

// 表格与气泡视图共用的筛选口径(低活跃/方向/信号/共振), 保证两视图数据一致
function getFilteredScanRows() {
  if (!scanData) return [];
  let rows = (scanData.results || []).slice();
  const hideLow = !$('hideLowAct') || $('hideLowAct').checked;
  if (hideLow) rows = rows.filter(r => (r.activity ?? 0) >= 30);
  if (scanFilter === 'up') rows = rows.filter(r => r.direction === 'up');
  if (scanFilter === 'down') rows = rows.filter(r => r.direction === 'down');
  if (scanFilter === 'signal') rows = rows.filter(r => r.signal !== '观望');
  const alignOnly = !!$('alignOnly') && $('alignOnly').checked;
  if (alignOnly) rows = rows.filter(isAligned);
  return rows;
}
// 过滤 + 排序: 表格与气泡共用同一份有序数据, 保证气泡"前N个"就是榜单前N名
function getSortedScanRows() {
  const rows = getFilteredScanRows();
  const sortVal = SCAN_SORT_VALUE[scanSort] || SCAN_SORT_VALUE.clarity;
  const sign = scanSortDir === 'desc' ? 1 : -1;
  return rows.slice().sort((a, b) => sign * (sortVal(b) - sortVal(a)) || (b.clarity - a.clarity));
}

function renderScan() {
  if (!scanData) return;
  $('scTotal').textContent = scanData.total_scanned;
  $('scTrending').textContent = scanData.trending_count;
  $('scBull').textContent = scanData.bull_count;
  $('scBear').textContent = scanData.bear_count;
  $('scanTime').textContent = scanData.scan_time ? `扫描时间 ${scanData.scan_time}` : '';
  const lowActFloor = 30;
  const hideLow = !$('hideLowAct') || $('hideLowAct').checked;
  const lowActCount = (scanData.results || []).filter(r => (r.activity ?? 0) < lowActFloor).length;
  let rows = getSortedScanRows();
  // 副标题说明剔除情况
  const scanTimeEl = $('scanTime');
  if (scanTimeEl) {
    const base = scanData.scan_time ? `扫描时间 ${scanData.scan_time}` : '';
    const parts = [];
    if (hideLow && lowActCount) parts.push(`已剔除 ${lowActCount} 个活跃度<${lowActFloor} 的冷门合约`);
    const alignOnly = !!$('alignOnly') && $('alignOnly').checked;
    if (alignOnly) parts.push(`三者共振 ${rows.length} 个`);
    scanTimeEl.textContent = parts.length ? `${base} · ${parts.join(' · ')}` : base;
  }
  // rows 已由 getSortedScanRows() 按当前指标排序(默认降序); 气泡视图复用同一份有序数据
  const tbody = document.querySelector('#scanTable tbody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="17" class="empty-hint">当前筛选条件下无品种</td></tr>';
    return;
  }
  // 方向色: 涨=红, 跌=绿(中国习惯); 强度=颜色深度(越深越强)
  // 用 clarity(0-100) 归一化到透明度 0.32~1.0, 深浅表达强度
  const isUp = r => r.direction === 'up';
  const dirRGB = r => isUp(r) ? '255,91,110' : '46,230,168';
  const depth = (v, min = 0.32, max = 1) => min + (max - min) * Math.max(0, Math.min(100, v)) / 100;
  const dirClass = r => isUp(r) ? 'dir-bull' : r.direction === 'down' ? 'dir-bear' : '';
  const strengthDepth = r => depth(r.clarity, 0.45, 1); // 趋势强度色深随明确度变化
  // 涨跌幅颜色深度: 幅度越大颜色越深(|ret| 0~10% 映射到 0.45~1)
  const retStyle = v => {
    const col = v >= 0 ? '255,91,110' : '46,230,168';
    const d = depth(Math.abs(v) * 10, 0.45, 1);
    return `color:rgba(${col},${d.toFixed(2)});font-weight:700`;
  };
  // 下周惯性预期: 红涨绿跌, 幅度越大色越深, 带方向箭头
  const fcHtml = v => {
    if (v == null || Number.isNaN(v)) return '<span style="color:var(--text3)">—</span>';
    const col = v > 0 ? '255,91,110' : v < 0 ? '46,230,168' : '148,163,184';
    const d = depth(Math.abs(v) * 12, 0.55, 1);
    const arrow = v > 0 ? '↑' : v < 0 ? '↓' : '→';
    return `<span class="fc-badge" style="color:rgba(${col},${d.toFixed(2)});border-color:rgba(${col},${(d*0.4).toFixed(2)});background:rgba(${col},${(d*0.1).toFixed(2)})">${arrow} ${v > 0 ? '+' : ''}${v.toFixed(2)}%</span>`;
  };
  // 主力合约活跃度 / 趋势延续性: 中性色(青/紫), 不表示涨跌, 色深随数值
  const actHtml = r => {
    const a = r.activity ?? 0;
    const d = depth(a, 0.4, 1);
    return `<span class="metric-bar"><i style="width:${a}%;background:rgba(56,189,248,${d.toFixed(2)});box-shadow:0 0 6px rgba(56,189,248,${d.toFixed(2)})"></i></span><b class="metric-num" style="color:rgba(125,211,252,${d.toFixed(2)})">${a}</b><span class="metric-tag">${r.activity_label || ''}</span>`;
  };
  const contHtml = r => {
    const c = r.continuity ?? 0;
    const d = depth(c, 0.4, 1);
    return `<span class="metric-bar"><i style="width:${c}%;background:rgba(167,139,250,${d.toFixed(2)})"></i></span><b class="metric-num" style="color:rgba(196,181,253,${d.toFixed(2)})">${c}</b>`;
  };
  // 历史空间: 进度条长度=剩余空间大小(封顶100%), 上涨红/下跌绿; 突破极值显示"新高/新低"
  const histHtml = r => {
    const s = r.hist_space;
    if (s == null || Number.isNaN(s)) return '<span style="color:var(--text3)">—</span>';
    const up = r.direction === 'up';
    const col = up ? '255,91,110' : '46,230,168';
    const w = Math.min(100, Math.max(0, s));
    const d = depth(w, 0.45, 1);
    const beyond = s < 0;
    const num = beyond ? (up ? '新高' : '新低') : `${s.toFixed(1)}%`;
    const cap = r.space_ceiling != null && r.space_ceiling < 1
      ? `<span class="space-cap-tag" title="剩余空间有限，综合分已打折×${r.space_ceiling}，信号再强也可走空间不多">空间受限</span>` : '';
    return `<span class="metric-bar" title="近3年高 ${r.hist_high} / 低 ${r.hist_low} · 区间位置 ${r.hist_pos}%"><i style="width:${w}%;background:rgba(${col},${d.toFixed(2)});box-shadow:0 0 6px rgba(${col},${(d * 0.7).toFixed(2)})"></i></span><b class="metric-num" style="color:rgba(${col},${d.toFixed(2)})">${num}</b>${cap}`;
  };
  // 蓄势度: 中性青紫, 不表示涨跌; 临界状态用亮紫强调
  const rdHtml = r => {
    const s = r.readiness_score;
    if (s == null) return '<span style="color:var(--text3)">—</span>';
    const critical = r.readiness_state === 'critical';
    const col = critical ? '167,139,250' : '56,189,248';
    const d = depth(s, 0.45, 1);
    return `<span class="metric-bar" title="${r.readiness_state_cn || ''}"><i style="width:${s}%;background:rgba(${col},${d.toFixed(2)});box-shadow:0 0 6px rgba(${col},${(d * 0.6).toFixed(2)})"></i></span><b class="metric-num" style="color:rgba(${col},${d.toFixed(2)})">${Math.round(s)}</b>${critical ? '<span class="rd-dot" title="临界·重点盯"></span>' : ''}`;
  };
  // 交易分: 日线入场评估质量分, 结论色(可入/轻仓=绿, 等待=黄, 方向存疑=红), 附方向箭头
  const tradeHtml = r => {
    const t = r.trade;
    if (!t || t.score == null) return '<span style="color:var(--text3)">—</span>';
    const v = t.verdict;
    const col = v === 'go' ? '46,230,168' : v === 'caution' ? '163,230,53' : v === 'wait' ? '251,191,36' : '255,91,110';
    const d = depth(t.score, 0.55, 1);
    const arrow = t.direction === 'long' ? '多' : '空';
    const tag = {go: '可入', caution: '轻仓', wait: '等待', direction_wrong: '存疑'}[v] || '—';
    const rrTxt = (t.rr != null && !isNaN(t.rr)) ? ` · 盈亏比 ${Number(t.rr).toFixed(2)}` : '';
    return `<span class="trade-cell" title="${t.verdict_cn || ''}${rrTxt}（趋势分析做多/做空按钮同源）"><b style="color:rgba(${col},${d.toFixed(2)})">${t.score}</b><span class="trade-tag" style="color:rgba(${col},${d.toFixed(2)});border-color:rgba(${col},.35)">${arrow}·${tag}</span></span>`;
  };
  // 资金流向: 净额正值=多头资金流入(红), 负值=空头资金流入(绿); 强度条表达大小, 标签表达方向
  const fundHtml = r => {
    const ff = r.fundflow;
    if (!ff || !ff.available) return '<span style="color:var(--text3)">—</span>';
    const d = ff[`d${fundPeriod}`];
    if (!d) return '<span style="color:var(--text3)">—</span>';
    const long = d.direction === 'long';
    const col = long ? '255,91,110' : d.direction === 'short' ? '46,230,168' : '148,163,184';
    const w = Math.min(100, Math.abs(d.strength) * 3);
    const dirTag = long ? '多' : d.direction === 'short' ? '空' : '·';
    return `<span class="fund-cell" title="${d.label} · 净额 ${d.net_yi>=0?'+':''}${d.net_yi}亿 · 强度 ${d.strength>=0?'+':''}${d.strength}%"><i class="fund-bar"><b style="width:${w}%;background:rgba(${col},.85)"></b></i><span class="fund-val" style="color:rgba(${col},1)">${d.net_yi>0?'+':''}${d.net_yi}亿</span><span class="fund-dir" style="color:rgba(${col},.9)">${dirTag}</span></span>`;
  };
  tbody.innerHTML = rows.map((r, i) => {
    const rgb = dirRGB(r);
    const clarityDepth = depth(r.clarity, 0.4, 1);
    const sDepth = strengthDepth(r);
    return `
    <tr class="scan-row ${isUp(r) ? 'row-up' : r.direction === 'down' ? 'row-down' : ''}">
      <td class="rank-cell">${i + 1}</td>
      <td><span class="scan-sym" data-symbol="${r.symbol}" data-name="${r.name}">${r.name}</span><span class="scan-code">${r.symbol}</span></td>
      <td class="${dirClass(r)}">${r.price}</td>
      <td>${tradeHtml(r)}</td>
      <td><span class="clarity-bar" style="background:rgba(${rgb},.15)"><i style="width:${r.clarity}%;background:rgba(${rgb},${clarityDepth.toFixed(2)});box-shadow:0 0 8px rgba(${rgb},${clarityDepth.toFixed(2)})"></i></span><b class="clarity-num" style="color:rgba(${rgb},${clarityDepth.toFixed(2)})">${r.clarity}</b></td>
      <td title="${r.activity_note || ''}">${actHtml(r)}</td>
      <td>${histHtml(r)}</td>
      <td>${rdHtml(r)}</td>
      <td class="${dirClass(r)}">${r.direction_cn}${isUp(r) ? ' ↑' : r.direction === 'down' ? ' ↓' : ''}</td>
      <td><span class="strength-pill" style="color:rgba(${rgb},${sDepth.toFixed(2)});border-color:rgba(${rgb},${(sDepth*0.5).toFixed(2)});background:rgba(${rgb},${(sDepth*0.14).toFixed(2)})">${r.strength}</span></td>
      <td title="${r.continuity_label || ''}">${contHtml(r)}</td>
      <td>${r.ma_align}</td>
      <td style="${retStyle(r.ret_1w)}">${r.ret_1w > 0 ? '+' : ''}${r.ret_1w}%</td>
      <td style="${retStyle(r.ret_1m)}">${r.ret_1m > 0 ? '+' : ''}${r.ret_1m}%</td>
      <td>${fundHtml(r)}</td>
      <td>${fcHtml(r.forecast_1w)}</td>
      <td><span class="signal-badge ${r.signal === '趋势做多' ? 'sig-bull' : r.signal === '趋势做空' ? 'sig-bear' : 'sig-wait'}">${r.signal}</span></td>
    </tr>
  `}).join('');
  // 点击品种跳转到走势分析(以主力合约为基准并自动分析)
  tbody.querySelectorAll('.scan-sym').forEach(el => {
    el.addEventListener('click', () => jumpToVarietyMain(el.dataset.symbol, el.dataset.name));
  });
  if (scanData.watchlist && scanData.cache_info) scanData.watchlist.cache_info = scanData.cache_info;
  renderWatchlist(scanData.watchlist);
  renderInsights(scanData.insights);
  renderBubbles(rows);   // 气泡全景视图与表格共用同一批筛选结果
}

// ==================== 气泡全景视图 ====================
// 单指标驱动: 面积=该品种指标值占全部品种总和的比例; 颜色深浅同指标; 气泡上常驻名称+数值。
// Canvas 实现：确定性螺旋布局 + 指针拖拽平移 / 滚轮·双指缩放 / 双击看K线详情。
let bubbleCfg = { size: 'best', limit: 30 };
const BUBBLE_W = 1200, BUBBLE_H = 620;
// 全局 HTML 转义(气泡与温度条共用; 避免与局部 esc 重名)
const escHtml = s => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

function bubbleMetric(r, kind) {
  switch (kind) {
    case 'activity': return Math.max(0, r.activity ?? 0);
    case 'best':     return Math.max(0, r.best_score ?? 0);
    case 'trade':    return Math.max(0, r.trade?.score ?? 0);
    case 'clarity':  return Math.max(0, r.clarity ?? 0);
    case 'momentum': return Math.abs(r.forecast_1w ?? 0);
    case 'week':     return Math.abs(r.ret_1w ?? 0);   // 上周涨跌幅(取绝对值做面积, 标签保留正负号)
    default: return 0;
  }
}
// 指标的显示格式(用于气泡内小字数值)
function bubbleMetricText(v, kind, r) {
  if (kind === 'momentum') return Number(v).toFixed(1) + '%';
  if (kind === 'week') {
    const raw = r && Number.isFinite(Number(r.ret_1w)) ? Number(r.ret_1w) : Number(v);
    return (raw > 0 ? '+' : '') + raw.toFixed(1) + '%';
  }
  if (kind === 'activity') return Math.round(v) + '';
  return Math.round(v) + '';
}
// 半径上下限(面积∝占比算出的半径再 clamp, 避免极端泡碾压或看不见)
const BUBBLE_MIN_R = 15, BUBBLE_MAX_R = 88;
// 大小差异放大指数: 面积∝占比^EXP。1=线性占比; 2=半径相对差异翻倍(默认)。越大强弱差异越悬殊。
const BUBBLE_DIFF_EXP = 2;
// 同指标连续色阶: 低值=冷蓝, 中值=青, 高值=暖金; 占比越大越暖越亮, 与涨跌红绿彻底区分。
function bubbleColorByShare(t) {  // t: 0~1, 相对最大值的强度
  const stops = [
    { p: 0,    c: [56, 189, 248] },   // 冷蓝
    { p: 0.5,  c: [45, 212, 191] },   // 青
    { p: 1,    c: [250, 204, 21] },   // 暖金
  ];
  let a = stops[0], b = stops[stops.length - 1];
  for (let i = 0; i < stops.length - 1; i++) {
    if (t >= stops[i].p && t <= stops[i + 1].p) { a = stops[i]; b = stops[i + 1]; break; }
  }
  const span = b.p - a.p || 1, k = Math.max(0, Math.min(1, (t - a.p) / span));
  const rgb = a.c.map((x, i) => Math.round(x + (b.c[i] - x) * k)).join(',');
  return { rgb, a: (0.55 + 0.2 * k).toFixed(2) };
}
// 确定性的圆打包: 大泡优先, 螺旋寻找不重叠位置; 重叠时向外扩张半径上限从宽。
function packCircles(items, W, H) {
  const placed = [];
  items.sort((a, b) => b.radius - a.radius);
  for (const it of items) {
    let x, y, ok = false;
    // 第一个放中心; 其余沿黄金角螺旋由内向外找空位
    for (let i = 0; i < 6000; i++) {
      if (i === 0 && placed.length === 0) { x = W / 2; y = H / 2; }
      else {
        const t = i * 2.39996;                 // 黄金角
        const rad = 6 * Math.sqrt(i);
        x = W / 2 + rad * Math.cos(t);
        y = H / 2 + rad * Math.sin(t) * 0.86;
      }
      if (x - it.radius < 6 || x + it.radius > W - 6 || y - it.radius < 6 || y + it.radius > H - 6) continue;
      let collide = false;
      for (const p of placed) {
        const dx = x - p.x, dy = y - p.y, need = it.radius + p.radius + 3;
        if (dx * dx + dy * dy < need * need) { collide = true; break; }
      }
      if (!collide) { ok = true; break; }
    }
    if (!ok) continue;   // 放不下的极小泡跳过, 避免溢出画布
    it.x = x; it.y = y;
    placed.push(it);
  }
  return placed;
}
// ---- Canvas 全景图: 视图变换 / 命中检测 / 绘制 ----
const bubbleView = { scale: 1, ox: 0, oy: 0 };  // scale 为用户缩放(相对适配宽度); ox/oy 为屏幕像素平移
let bubbleItems = [];        // 当前布局气泡(逻辑坐标)
let bubbleCMax = 1;
let bHover = null, bDrag = null, bPinch = null;
const bPointers = new Map();

const bDpr = () => Math.min(window.devicePixelRatio || 1, 2);
function bubbleBaseScale() { const c = $('bubbleCanvas'); return c && c.clientWidth ? c.clientWidth / BUBBLE_W : 1; }
function bubbleTotalScale() { return bubbleBaseScale() * bubbleView.scale; }
function getBubbleCtx() {
  const c = $('bubbleCanvas'); if (!c) return null;
  const dpr = bDpr(), w = c.clientWidth, h = Math.round(w * BUBBLE_H / BUBBLE_W);
  if (!w) return null;
  const pw = Math.round(w * dpr), ph = Math.round(h * dpr);
  if (c.width !== pw || c.height !== ph) { c.width = pw; c.height = ph; }
  const ctx = c.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w, h, dpr };
}
function clampBubbleView(w, h, s) {
  const worldW = BUBBLE_W * s, worldH = BUBBLE_H * s, pad = 26;
  if (worldW <= w || bubbleView.centerNext) bubbleView.ox = (w - worldW) / 2;
  else bubbleView.ox = Math.min(pad, Math.max(w - worldW - pad, bubbleView.ox));
  if (worldH <= h || bubbleView.centerNext) bubbleView.oy = (h - worldH) / 2;
  else bubbleView.oy = Math.min(pad, Math.max(h - worldH - pad, bubbleView.oy));
  bubbleView.centerNext = false;
}
function screenToWorld(clientX, clientY) {
  const rect = $('bubbleCanvas').getBoundingClientRect(), s = bubbleTotalScale();
  return { x: (clientX - rect.left - bubbleView.ox) / s, y: (clientY - rect.top - bubbleView.oy) / s };
}
function hitBubble(clientX, clientY) {
  const p = screenToWorld(clientX, clientY);
  for (let i = bubbleItems.length - 1; i >= 0; i--) {
    const it = bubbleItems[i], dx = p.x - it.x, dy = p.y - it.y;
    if (dx * dx + dy * dy <= it.radius * it.radius) return it;
  }
  return null;
}
function paintBubbleCanvas() {
  const g = getBubbleCtx(); if (!g) return;
  const { ctx, w, h, dpr } = g;
  ctx.clearRect(0, 0, w, h);
  const s = bubbleTotalScale();
  clampBubbleView(w, h, s);
  ctx.setTransform(dpr * s, 0, 0, dpr * s, dpr * bubbleView.ox, dpr * bubbleView.oy);
  for (const it of bubbleItems) {
    const col = bubbleColorByShare(it.colorT);
    ctx.beginPath();
    ctx.arc(it.x, it.y, it.radius, 0, Math.PI * 2);
    ctx.fillStyle = `rgba(${col.rgb},${col.a})`; ctx.fill();
    ctx.lineWidth = it === bHover ? 3 : 1.4;
    ctx.strokeStyle = `rgba(${col.rgb},.95)`; ctx.stroke();
    // 常驻双行标签: 品种名(大字) + 指标值(小字, 下方)
    const name = it.r.name || it.r.symbol || '';
    const nameFs = Math.max(10, Math.min(20, it.radius * 0.42));
    const valFs = Math.max(9, nameFs * 0.76);
    const twoLines = it.radius >= 20;
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.shadowColor = 'rgba(0,0,0,.95)'; ctx.shadowBlur = 5;
    ctx.fillStyle = '#fff'; ctx.font = `700 ${nameFs.toFixed(1)}px ui-monospace, monospace`;
    ctx.fillText(name, it.x, it.y - (twoLines ? nameFs * 0.52 : 0));
    if (twoLines) {
      ctx.fillStyle = 'rgba(255,255,255,.88)'; ctx.font = `600 ${valFs.toFixed(1)}px ui-monospace, monospace`;
      ctx.fillText(bubbleMetricText(it.val, bubbleCfg.size, it.r), it.x, it.y + valFs * 0.7);
    }
    ctx.shadowBlur = 0;
  }
}
function showBubbleTip(it, clientX, clientY) {
  const tip = $('bubbleTip');
  if (!it) { tip.hidden = true; return; }
  const r = it.r, vd = r.trade?.verdict;
  const tag = { go: '可入', caution: '轻仓', wait: '等待', direction_wrong: '存疑' }[vd] || '';
  tip.innerHTML = `<b>${escHtml(r.name)} ${escHtml(r.symbol)}</b>` +
    `<div>最新价 ${r.price} · 1周 ${r.ret_1w}% · 1月 ${r.ret_1m}%</div>` +
    `<div>${bubbleSizeLabel()} ${bubbleMetricText(it.val, bubbleCfg.size, r)} · 交易分 ${r.trade?.score ?? '—'} ${tag} · 综合 ${r.best_score}</div>` +
    `<div class="bub-tip-hint">双击查看K线详情</div>`;
  const stage = $('bubbleStage'), rect = stage.getBoundingClientRect();
  let x = clientX - rect.left + 14, y = clientY - rect.top + 14;
  const tw = tip.offsetWidth, th = tip.offsetHeight;
  if (x + tw > rect.width - 6) x = clientX - rect.left - tw - 14;
  if (y + th > rect.height - 6) y = clientY - rect.top - th - 14;
  tip.style.left = Math.max(4, x) + 'px'; tip.style.top = Math.max(4, y) + 'px';
  tip.hidden = false;
}
// 默认略微放大, 让打开即有可拖动余量(否则世界刚好铺满画布, 拖拽会被边界钳住没有反馈)
const BUBBLE_DEFAULT_SCALE = 1.12;
function resetBubbleView() { bubbleView.scale = BUBBLE_DEFAULT_SCALE; bubbleView.ox = 0; bubbleView.oy = 0; bubbleView.centerNext = true; }

let bubbleEventsBound = false;
function bindBubbleEvents() {
  if (bubbleEventsBound) return;
  const c = $('bubbleCanvas'); if (!c) return;
  bubbleEventsBound = true;
  c.style.cursor = 'grab';
  c.addEventListener('pointerdown', e => {
    c.setPointerCapture(e.pointerId);
    bPointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    bDrag = { moved: false, sx: e.clientX, sy: e.clientY, ox: bubbleView.ox, oy: bubbleView.oy };
    if (bPointers.size === 2) {
      const pts = [...bPointers.values()];
      bPinch = { dist: Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1, scale: bubbleView.scale };
    }
    c.style.cursor = 'grabbing'; $('bubbleTip').hidden = true;
  });
  c.addEventListener('pointermove', e => {
    if (bPointers.has(e.pointerId)) bPointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (bPointers.size >= 2 && bPinch) {
      const pts = [...bPointers.values()], d = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
      bubbleView.scale = Math.max(0.6, Math.min(6, bPinch.scale * d / bPinch.dist));
      paintBubbleCanvas();
    } else if (bDrag && bPointers.has(e.pointerId)) {
      const dx = e.clientX - bDrag.sx, dy = e.clientY - bDrag.sy;
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) bDrag.moved = true;
      bubbleView.ox = bDrag.ox + dx; bubbleView.oy = bDrag.oy + dy;
      paintBubbleCanvas();
    } else {
      const it = hitBubble(e.clientX, e.clientY);
      if (it !== bHover) { bHover = it; paintBubbleCanvas(); }
      showBubbleTip(it, e.clientX, e.clientY);
    }
  });
  const end = e => {
    bPointers.delete(e.pointerId);
    if (bPointers.size < 2) bPinch = null;
    bDrag = null; c.style.cursor = 'grab';
  };
  c.addEventListener('pointerup', end);
  c.addEventListener('pointercancel', end);
  // 双击气泡 → 弹出该品种K线详情(与大盘概览共用弹窗)
  c.addEventListener('dblclick', e => {
    const it = hitBubble(e.clientX, e.clientY);
    if (it) openVarietyKline(it.r.symbol, it.r.name);
  });
  c.addEventListener('pointerleave', () => { bHover = null; $('bubbleTip').hidden = true; paintBubbleCanvas(); });
  c.addEventListener('wheel', e => {
    e.preventDefault();
    const rect = c.getBoundingClientRect(), px = e.clientX - rect.left, py = e.clientY - rect.top;
    const old = bubbleView.scale, ns = Math.max(0.6, Math.min(6, old * (e.deltaY < 0 ? 1.12 : 1 / 1.12)));
    const base = bubbleBaseScale();
    const bx = (px - bubbleView.ox) / (base * old), by = (py - bubbleView.oy) / (base * old);
    bubbleView.scale = ns;
    bubbleView.ox = px - bx * base * ns; bubbleView.oy = py - by * base * ns;
    paintBubbleCanvas();
  }, { passive: false });
  // 复位按钮统一在 initBubbleControls 绑定(完整重渲染), 此处不再绑定避免重复
  window.addEventListener('resize', () => { if ($('bubblePanel') && !$('bubblePanel').hidden) paintBubbleCanvas(); });
}

function bubbleSizeLabel() {
  const sel = $('bubbleSize');
  return sel && sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : '指标';
}
function renderBubbles(rows) {
  const c = $('bubbleCanvas'); if (!c) return;
  // 按当前排序(与表格一致)取前 N 个, N 由"数量"控件决定(5~50)
  const limit = Math.max(5, Math.min(50, Number(bubbleCfg.limit) || 30));
  const ordered = (rows || []).filter(r => r && bubbleMetric(r, bubbleCfg.size) > 0);
  const data = ordered.slice(0, limit);
  if (!data.length) { $('bubbleCount').textContent = '无品种'; const g = getBubbleCtx(); if (g) g.ctx.clearRect(0, 0, g.w, g.h); return; }
  const metric = bubbleCfg.size;
  const vals = data.map(r => bubbleMetric(r, metric));
  const total = vals.reduce((a, b) => a + b, 0) || 1;
  const maxVal = Math.max(...vals, 1e-9);
  // 面积∝占比^EXP, 再归一化保证总面积预算不变。EXP=1 时面积=占比(半径∝占比^0.5);
  // EXP=2 时半径∝占比, 半径的相对差异正好放大一倍(大泡更大、小泡更小)。预算按画布面积 46% 计。
  const areaBudget = BUBBLE_W * BUBBLE_H * 0.46;
  const powered = vals.map(v => Math.pow(v / total, BUBBLE_DIFF_EXP));
  const powerTotal = powered.reduce((a, b) => a + b, 0) || 1;
  let items = data.map((r, i) => {
    const area = areaBudget * (powered[i] / powerTotal);
    let radius = Math.sqrt(area / Math.PI);
    radius = Math.max(BUBBLE_MIN_R, Math.min(BUBBLE_MAX_R, radius));
    return { r, val: vals[i], share: vals[i] / total, colorT: vals[i] / maxVal, radius };
  });
  bubbleItems = packCircles(items, BUBBLE_W, BUBBLE_H);
  resetBubbleView();
  bindBubbleEvents();
  paintBubbleCanvas();
  $('bubbleCount').textContent = `展示 ${bubbleItems.length} / ${ordered.length} 个 · 可拖动缩放`;
  // 图例: 单一指标 + 占比/颜色说明
  const sizeName = bubbleSizeLabel();
  const absNote = bubbleCfg.size === 'week' ? '（按涨跌幅绝对值）' : '';
  const topShare = Math.max(...bubbleItems.map(i => i.share), 0);
  $('bubbleLegend').innerHTML =
    `<span class="bl-head">指标 <b>${sizeName}</b></span>` +
    `<span class="bl-note2">气泡面积∝该品种${sizeName}${absNote}占比的 ${BUBBLE_DIFF_EXP} 次方（放大强弱差异，最大占比约 ${(topShare * 100).toFixed(0)}%）</span>` +
    `<span class="bl-sw" style="background:rgba(56,189,248,.85)"></span>低 ` +
    `<span class="bl-sw" style="background:rgba(45,212,191,.85)"></span>中 ` +
    `<span class="bl-sw" style="background:rgba(250,204,21,.85)"></span>高` +
    `<span class="bl-note">拖动平移 · 滚轮/双指缩放 · 双击气泡看K线</span>`;
}
// 视图切换与控件事件
(function initBubbleControls() {
  const toggle = $('scanViewToggle');
  if (toggle) toggle.querySelectorAll('button').forEach(b => {
    b.addEventListener('click', () => {
      toggle.querySelectorAll('button').forEach(x => x.classList.remove('active'));
      b.classList.add('active');
      const bubble = b.dataset.view === 'bubble';
      $('bubblePanel').hidden = !bubble;
      $('scanTableWrap').style.display = bubble ? 'none' : '';
      if (bubble && scanData) renderBubbles(getSortedScanRows());
    });
  });
  // 统一的重绘入口: 任一选项变化都即时重算布局并重画(用有序数据, 前N=榜单前N)
  const redraw = () => { if (scanData && $('bubblePanel') && !$('bubblePanel').hidden) renderBubbles(getSortedScanRows()); };
  const bind = (id, key) => { const el = $(id); if (el) {
    if (el.value) bubbleCfg[key] = el.value;   // 以 HTML 里默认选中项为准
    el.addEventListener('change', () => {
      bubbleCfg[key] = el.value; redraw();
    });
  } };
  bind('bubbleSize', 'size');
  // 数量下拉: 存数字
  const lim = $('bubbleLimit');
  if (lim) { bubbleCfg.limit = Number(lim.value) || 30; lim.addEventListener('change', () => {
    bubbleCfg.limit = Number(lim.value) || 30; redraw();
  }); }
  // 复位按钮: 独立绑定, 完整重渲染(重排布局+重置视图), 不依赖渲染次数
  const rb = $('bubbleReset');
  if (rb) rb.addEventListener('click', () => {
    resetBubbleView();
    if (scanData && $('bubblePanel') && !$('bubblePanel').hidden) renderBubbles(getSortedScanRows());
    else paintBubbleCanvas();
    toast('视图已复位', 'success');
  });
})();

// 品种洞察: 距近3年历史极值 ≤5% 或已突破极值的品种
function renderInsights(data) {
  const body = $('insightBody');
  if (!body) return;
  const hasNear = data && data.near && data.near.length;
  const hasBeyond = data && data.beyond && data.beyond.length;
  if (!hasNear && !hasBeyond) {
    body.innerHTML = '<div class="empty-hint">当前无接近或突破近3年历史极值的品种</div>';
    return;
  }
  const itemHtml = x => {
    const up = x.direction === 'up';
    const col = up ? '255,91,110' : '46,230,168';
    const dirCls = up ? 'up' : 'down';
    const arrow = up ? '↑' : '↓';
    const label = x.is_beyond ? `超出${x.extreme_cn}` : `距${x.extreme_cn}`;
    const tags = [];
    if (x.clarity != null) tags.push(`确定性 ${x.clarity}`);
    if (x.activity != null) tags.push(`活跃度 ${x.activity}`);
    return `
      <div class="insight-item ${x.is_beyond ? 'beyond' : ''}" data-symbol="${x.symbol}" data-name="${x.name}">
        <div class="insight-top">
          <span class="insight-name">${x.name}</span>
          <span class="insight-dir ${dirCls}">${x.direction_cn} ${arrow}</span>
        </div>
        <div class="insight-dev">
          <b style="color:rgba(${col},1)">${x.dev.toFixed(2)}%</b>
          <span class="insight-dev-label">${label}${x.is_beyond ? ' · 已突破' : ''}</span>
        </div>
        <div class="insight-meta">现价 ${x.price} · ${x.extreme_cn} ${x.extreme} · 区间位置 ${x.hist_pos}%</div>
        <div class="insight-tags">${tags.map(t => `<span>${t}</span>`).join('')}</div>
      </div>`;
  };
  const group = (title, arr, count, cls) => {
    const inner = (arr && arr.length)
      ? `<div class="insight-grid">${arr.map(itemHtml).join('')}</div>`
      : `<div class="empty-hint" style="padding:10px 0">当前无${title.replace(/[^\u4e00-\u9fa5]/g, '')}品种</div>`;
    return `<div class="insight-group">
      <div class="insight-group-head ${cls}">${title} <span class="insight-count">${count}</span></div>
      ${inner}
    </div>`;
  };
  body.innerHTML =
    group('⚡ 已突破历史极值', data.beyond, data.beyond_count, 'beyond-head') +
    group(`🎯 逼近历史极值 · ≤${data.near_pct}%`, data.near, data.near_count, 'near-head');
  body.querySelectorAll('.insight-item').forEach(el => {
    el.addEventListener('click', () => jumpToVarietyMain(el.dataset.symbol, el.dataset.name));
  });
}

// ==================== 蓄势观察: 临界待发品种 ====================
// 扫描页: 按蓄势度排序的观察清单, 只给触发/失效条件, 不预判方向
const WATCH_LEGEND = floor => `<div class="watch-legend">
  <div class="wl-group">
    <span class="wl-h">状态徽章</span>
    <div class="wl-list wl-inline">
      <span class="wl-item"><i class="wl-dot rd-critical"></i><b>临界·重点盯</b><em>蓄势度≥70 且能量≥48 · 四项基本到位</em></span>
      <span class="wl-item"><i class="wl-dot rd-coiling"></i><b>压缩蓄势</b><em>蓄势度 50–70 · 还在积累，条件没配齐</em></span>
    </div>
  </div>
  <div class="wl-group">
    <span class="wl-h">四条彩条</span>
    <div class="wl-list">
      <span class="wl-item"><i class="wl-bar" style="background:#38bdf8"></i><b>压</b><em>波动压缩 · 箱体越窄、压缩越久分越高</em></span>
      <span class="wl-item"><i class="wl-bar" style="background:#a78bfa"></i><b>筹</b><em>筹码集中 · 峰区量占比高、现价贴近 POC</em></span>
      <span class="wl-item"><i class="wl-bar" style="background:#fbbf24"></i><b>探</b><em>边界试探 · 上下沿刺探次数与收回率</em></span>
      <span class="wl-item"><i class="wl-bar" style="background:#34d399"></i><b>能</b><em>能量边际 · 量比回升、增仓、波幅离底</em></span>
    </div>
  </div>
  <div class="wl-foot">每条满分 100，条越长该项越到位；四项同时偏高才容易走出幅度（只描述状态，不指方向）。活跃度低于 ${floor == null ? 20 : floor} 的冷门合约不列入。</div>
</div>`;

function renderWatchlist(w) {
  const body = $('watchBody'), sub = $('watchSub');
  if (!body) return;
  if (!w || !w.items || !w.items.length) {
    body.innerHTML = `${WATCH_LEGEND(w && w.activity_floor)}<div class="empty-hint">当前无蓄势达标品种（或活跃度过低已被过滤）</div>`;
    if (sub) sub.textContent = '';
    return;
  }
  if (sub) {
    const ci = w.cache_info || {};
    sub.textContent = `共 ${w.total} 个达标 · 临界 ${w.critical_count} 个 · 活跃度≥${w.activity_floor}`
      + (ci.as_of ? ` · 数据截至 ${ci.as_of}` : '');
  }
  const esc = s => String(s == null ? '' : s).replace(/"/g, '&quot;');
  const card = x => {
    const crit = x.state === 'critical';
    const tone = crit ? 'rd-critical' : 'rd-coiling';
    const subs = [['压', x.sub.compress, '#38bdf8'], ['筹', x.sub.concentrate, '#a78bfa'],
                  ['探', x.sub.probe, '#fbbf24'], ['能', x.sub.energy, '#34d399']];
    const bars = subs.map(([n, v, c]) => `<span class="watch-sub" title="${n} ${v}"><i style="width:${v}%;background:${c}"></i></span>`).join('');
    return `<div class="watch-item ${tone}" data-symbol="${x.symbol}" data-name="${esc(x.name)}" title="${esc(x.note)}">
      <div class="watch-top">
        <span class="watch-name">${x.name}<small>${x.symbol}</small></span>
        <span class="watch-state ${tone}">${x.state_cn}</span>
        <b class="watch-score">${x.score}</b>
      </div>
      <div class="watch-subs">${bars}</div>
      <div class="watch-range">箱体 ${x.range_low} ~ ${x.range_high} · 宽 ${x.range_width_pct}% · POC ${x.poc} · ${x.peak_shape}</div>
      <div class="watch-trig">
        <div class="watch-trig-row" data-plan="up">上破 <b>${x.trigger_up}</b> → ${x.target_up} · 失效 ${x.stop_up}<span class="watch-trig-go">看K线 ›</span></div>
        <div class="watch-trig-row" data-plan="down">下破 <b>${x.trigger_down}</b> → ${x.target_down} · 失效 ${x.stop_down}<span class="watch-trig-go">看K线 ›</span></div>
      </div>
      <div class="watch-meta">试探 ${x.probe_count} 次(${x.probe_dir}) · 压缩 ${x.compress_days} 天 · 分位 ${x.width_pctile} · 量比 ${x.vol_ratio} · 活跃 ${x.activity} · ${x.space_cn}</div>
    </div>`;
  };
  body.innerHTML = `${WATCH_LEGEND(w && w.activity_floor)}<div class="watch-grid">${w.items.map(card).join('')}</div>`;
  body.querySelectorAll('.watch-item').forEach(el => {
    el.addEventListener('click', () => jumpToVarietyMain(el.dataset.symbol, el.dataset.name));
  });
  const watchMap = {};
  w.items.forEach(x => { watchMap[x.symbol] = x; });
  body.querySelectorAll('.watch-trig-row').forEach(el => {
    el.addEventListener('click', ev => {
      ev.stopPropagation();
      const card = el.closest('.watch-item');
      const it = watchMap[card && card.dataset.symbol];
      if (it) openReadinessPlan(it, el.dataset.plan, { symbol: it.symbol, name: it.name });
    });
  });
}

// ==================== 品种基本面: 库存/基差/期限/仓单/事件 ====================
function updateEntryFundWarn() {
  const el = $('entryFundWarn');
  if (!el) return;
  const flags = (state.fundData && state.fundData.flags) || [];
  el.innerHTML = flags.length
    ? `<div class="entry-risk">${flags.map(x => `<div>⚠ ${x}</div>`).join('')}</div>` : '';
}

async function loadFundamentals(symbol, name, contract = '') {
  const body = $('fundBody'), sub = $('fundSub');
  if (!body) return;
    body.innerHTML = '<div class="empty-hint">正在加载库存、期限结构与明日事件…</div>';
  if (sub) sub.textContent = '';
  setChip('fundChip', '', 'flat');
  try {
    const res = await fetch(`/api/fundamentals?symbol=${encodeURIComponent(symbol)}&name=${encodeURIComponent(name || '')}&contract=${encodeURIComponent(contract || '')}`);
    if (!res.ok) throw new Error('基本面加载失败');
    const d = await res.json();
    renderFundamentals(d);
  } catch (e) {
    body.innerHTML = `<div class="empty-hint">${e.message || '基本面加载失败'}</div>`;
  }
}

function renderFundamentals(d) {
  const body = $('fundBody'), sub = $('fundSub');
  if (!body) return;
  state.fundData = d || null;
  updateEntryFundWarn();
  if (!d || !d.available) {
    body.innerHTML = '<div class="empty-hint">暂无该品种基本面数据</div>';
    setChip('fundChip', '', 'flat');
    return;
  }
  const esc = s => String(s == null ? '' : s).replace(/</g, '&lt;').replace(/"/g, '&quot;');
  const tone = d.score > 4 ? 'fund-bull' : d.score < -4 ? 'fund-bear' : 'fund-neutral';
  const toneCn = d.score > 4 ? '偏多' : d.score < -4 ? '偏空' : '中性';
  const toneCls = d.score > 4 ? 'up' : d.score < -4 ? 'down' : 'flat';
  if (sub) sub.textContent = `${toneCn} ${d.score > 0 ? '+' : ''}${d.score}`;
  setChip('fundChip', toneCn, toneCls);
  const inv = d.inventory || {}, basis = d.basis || {}, term = d.term || {}, rec = d.receipt || {};
  const tile = (label, main, note, cls = '') => `
    <div class="fund-tile ${cls}">
      <span class="fund-label">${label}</span>
      <b class="fund-main">${esc(main)}</b>
      <span class="fund-note" title="${esc(note)}">${esc(note)}</span>
    </div>`;
  const basisMain = basis.available ? `${basis.basis_rate > 0 ? '升水' : '贴水'} ${Math.abs(basis.basis_rate)}%` : '暂不可用';
  const invMain = inv.available ? `${inv.trend}` : '暂无';
  const termMain = term.available ? `${term.label} ${term.spread_pct > 0 ? '+' : ''}${term.spread_pct}%` : '暂无';
  const recMain = rec.available ? `${Number(rec.current).toLocaleString()} 手` : '暂无';
  const events = (d.events && d.events.events) || [];
  const evHtml = events.length ? events.slice(0, 3).map(e => `
    <div class="fund-event ${e.importance >= 3 ? 'high' : ''}">
      <span>${e.time || '--:--'}</span><b>${esc(e.event)}</b><i>${e.importance >= 3 ? '高' : '中'}</i>
    </div>`).join('') : '<div class="fund-empty">明日暂无相关高影响事件</div>';
  // 昨日事件结果 + 对本次影响
  const yd = (d.events && d.events.yesterday) || {};
  const yEvents = yd.events || [];
  const yestHtml = yd.available && yEvents.length ? `
    <div class="fund-events fund-yest">
      <div class="fund-ev-head">昨日事件结果 · 对本次影响 <span>${esc(yd.date || '')} · 上一交易日已公布</span></div>
      ${yEvents.map(e => `
        <div class="fund-yest-item">
          <div class="fund-yest-line">
            <span class="fund-yest-time">${e.time || '--:--'}</span>
            <b class="fund-yest-name" title="${esc(e.event)}">${esc(e.event)}</b>
            <span class="fund-yest-res ${e.tone || 'flat'}">${esc(e.result || '')}</span>
          </div>
          <div class="fund-yest-vals">今 <b>${esc(e.actual || '—')}</b> · 预 ${esc(e.forecast || '—')} · 前 ${esc(e.previous || '—')}</div>
          <div class="fund-yest-impact">↳ ${esc(e.impact || '')}</div>
        </div>`).join('')}
    </div>` : '';
  const flags = d.flags || [];
  body.innerHTML = `
    <div class="fund-head ${tone}">
      <div class="fund-score"><b>${d.score > 0 ? '+' : ''}${d.score}</b><span>基本面分</span></div>
      <div class="fund-reasons">${(d.reasons || []).map(x => `<div>${esc(x)}</div>`).join('') || '<div class="fund-empty">库存、基差、期限结构暂无有效数据</div>'}</div>
    </div>
    <div class="fund-grid">
      ${tile('基差', basisMain, basis.available ? `现货 ${basis.spot} / 期货 ${basis.futures}` : (basis.reason || '数据不可用'), basis.available ? '' : 'muted')}
      ${tile('库存', invMain, inv.available ? `历史 ${inv.percentile}% 分位 · 周变化 ${inv.pct_1w}%` : (inv.reason || '暂无'), inv.available ? '' : 'muted')}
      ${tile('期限结构', termMain, term.available ? `${term.near_symbol} vs ${term.far_symbol}` : (term.reason || '暂无'), term.available ? '' : 'muted')}
      ${tile('注册仓单', recMain, rec.available ? `${rec.date} · 较上日 ${rec.change > 0 ? '+' : ''}${rec.change}` : (rec.reason || '暂无'), rec.available ? '' : 'muted')}
    </div>
    ${yestHtml}
    <div class="fund-events">
      <div class="fund-ev-head">明日事件 <span>${d.events && d.events.date ? d.events.date : ''}</span></div>
      ${evHtml}
    </div>
    ${flags.length ? `<div class="fund-flags">${flags.map(x => `<div>⚠ ${esc(x)}</div>`).join('')}</div>` : ''}
    <div class="fund-source">数据仅来自可获取的真实接口；基差源过期会明确标注，不用旧值参与判断。</div>`;
}

// 分析页: 当前合约的蓄势结构详情(日线基准, 触发价与K线同价位体系)
function renderReadiness(d) {
  const body = $('readinessBody'), sub = $('readinessSub');
  if (!body) return;
  state.efficiency = (d && d.efficiency) || null;
  renderEffStrip(state.efficiency);
  scheduleGateRender();
  if (!d || !d.available) {
    body.innerHTML = `<div class="empty-hint">${(d && d.reason) || '暂无蓄势数据'}</div>${efficiencyHtml(state.efficiency)}`;
    if (sub) sub.textContent = '';
    setChip('readinessChip', '', 'flat');
    return;
  }
  const critical = d.state === 'critical';
  const released = d.state === 'released';
  const tone = critical ? 'rd-critical' : released ? 'rd-released' : d.state === 'coiling' ? 'rd-coiling' : 'rd-none';
  const asOf = d.as_of ? ` · 截至 ${String(d.as_of).slice(5)}` : '';
  if (sub) sub.textContent = `日线基准${asOf} · 箱体 ${d.range_low} ~ ${d.range_high}`;
  const rdMap = { critical: ['临界待发','warn'], released: ['已突破','up'], coiling: ['蓄势中','info'], none: ['无信号','flat'] };
  const rd = rdMap[d.state] || rdMap.none;
  setChip('readinessChip', `蓄势度 ${d.score} · ${rd[0]}`, rd[1]);
  const subs = [
    ['压缩分', d.sub.compress, 30, '#38bdf8', '箱体宽度在近250日的分位 + 压缩持续天数'],
    ['集中分', d.sub.concentrate, 25, '#a78bfa', '筹码峰区量占比 + 现价贴近POC × 峰型系数'],
    ['试探分', d.sub.probe, 25, '#fbbf24', '边界刺探次数(倒U型) + 收回确认'],
    ['能量分', d.sub.energy, 20, '#34d399', '量比回升 + 增仓 + 波动率离底微抬'],
  ];
  const subHtml = subs.map(([n, v, w, c, t]) => `
    <div class="rd-sub" title="${t}">
      <span class="rd-sub-name">${n}</span>
      <span class="rd-sub-bar"><i style="width:${v}%;background:${c}"></i></span>
      <b style="color:${c}">${v}</b><span class="rd-sub-w">×${w}%</span>
    </div>`).join('');
  const kv = (k, v) => `<div class="kv"><span>${k}</span><span>${v}</span></div>`;
  const desc = critical ? '压缩到位且能量回升，建议紧跟观察，等突破确认后再动手。'
    : released ? '已放量走出箱体，不再属于待发状态，避免追高。'
    : d.state === 'coiling' ? '处于波动压缩阶段，关注边界试探与量能变化。' : '尚未形成有效蓄势结构。';
  const oc = d.option_confirm;
  let optLine = '';
  if (oc) {
    const sign = Number(oc.score) > 0 ? '+' : '';
    const cls = Number(oc.score) > 0 ? 'opt-up' : Number(oc.score) < 0 ? 'opt-down' : 'opt-mid';
    optLine = `<div class="rd-opt ${cls}">
      <span class="rd-opt-tag">期权确认 ${sign}${oc.score}</span>
      <b>${oc.label}</b><span class="rd-opt-text">${oc.text}</span></div>`;
  } else if (d.options && d.options.available === false) {
    optLine = `<div class="rd-opt opt-na"><span class="rd-opt-tag">期权</span>${d.options.reason || '无期权数据，不做修正'}</div>`;
  }
  body.innerHTML = `
    <div class="rd-top ${tone}">
      <div class="rd-side">
        <span class="rd-state ${tone}">${d.state_cn}</span>
        <div class="rd-desc">${desc}</div>
      </div>
    </div>
    <div class="rd-subs">${subHtml}</div>
    ${optLine}
    <div class="rd-grid">
      <div class="rd-col rd-col-click" data-plan="up"><div class="rd-col-head">做多触发<span class="rd-col-hint">看K线 ›</span></div>
        ${kv('上破触发', d.trigger_up)}${kv('失效(下沿)', d.stop_up)}${kv('量度目标', d.target_up)}
      </div>
      <div class="rd-col rd-col-click" data-plan="down"><div class="rd-col-head">做空触发<span class="rd-col-hint">看K线 ›</span></div>
        ${kv('下破触发', d.trigger_down)}${kv('失效(上沿)', d.stop_down)}${kv('量度目标', d.target_down)}
      </div>
    </div>
    <div class="rd-meta">箱体 ${d.range_low} ~ ${d.range_high}（宽 ${d.range_width_pct}%）· POC ${d.poc} · ${d.peak_shape} · 试探 ${d.probe_count} 次(${d.probe_dir}) · 压缩 ${d.compress_days} 天 · 分位 ${d.width_pctile} · 量比 ${d.vol_ratio} · 持仓 ${d.hold_chg > 0 ? '+' : ''}${d.hold_chg}%</div>
    <div class="rd-note">${d.note}</div>
    <div class="rd-hint">不预判方向：只标记条件概率升高的状态与触发/失效价。突破后用量度目标评估空间，反向破位立即放弃。点击「做多触发 / 做空触发」可看对应K线计划与文字说明；图层开关「蓄势区间/触发价」可在 K 线上显示。</div>
    ${accumulationHtml(d.accumulation)}
    ${probeTrichotomyHtml(d.probe_trichotomy)}
    ${efficiencyHtml(d.efficiency)}`;

  state.currentReadiness = d;
  body.querySelectorAll('.rd-col-click').forEach(el => {
    el.addEventListener('click', () => {
      const c = state.selectedContract || {};
      const v = state.selectedVariety || {};
      openReadinessPlan(d, el.dataset.plan, {
        symbol: c.symbol || (d.symbol || ''),
        name: v.name || c.name || c.symbol || '',
      });
    });
  });
}

// ==================== 期权定价: IV 期限结构 / 溢价 / 持仓墙 ====================
function renderOptionsCard(o) {
  const body = $('optBody'), sub = $('optSub');
  if (!body) return;
  const E = s => String(s == null ? '' : s).replace(/[<>&"]/g,
    c => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;' }[c]));
  if (!o) {
    body.innerHTML = '<div class="empty-hint">暂无期权数据</div>';
    if (sub) sub.textContent = '';
    setChip('optChip', '', 'flat');
    return;
  }
  if (!o.available) {
    body.innerHTML = `<div class="empty-hint">${E(o.reason || '该品种期权数据不可用')}</div>${optGuideHtml()}`;
    if (sub) sub.textContent = '';
    setChip('optChip', '', 'flat');
    return;
  }
  if (sub) sub.textContent = `${o.exchange === 'SHFE' || o.exchange === 'INE' ? '上期所' : o.exchange === 'CZCE' ? '郑商所' : '广期所'} · ${o.method || ''}`;
  const vrpCls = o.vrp == null ? '' : o.vrp >= 3 ? 'warn' : o.vrp <= -1.5 ? 'cheap' : '';
  const optChip = o.vrp == null ? ['IV数据不足','flat'] : o.vrp >= 3 ? ['IV偏贵','warn'] : o.vrp <= -1.5 ? ['IV便宜','info'] : ['IV合理','flat'];
  setChip('optChip', optChip[0], optChip[1]);

  const tile = (label, val, note, cls) => `<div class="opt-tile ${cls || ''}"><span>${label}</span><b>${val}</b><em>${note || ''}</em></div>`;
  const tileHtml = [
    tile('近月 IV', o.iv_near == null ? '—' : o.iv_near.toFixed(1) + '%', o.near_series || ''),
    tile('次近月 IV', o.iv_far == null || o.far_series === o.near_series ? '—' : o.iv_far.toFixed(1) + '%',
      o.slope == null ? '单一期限' : `近端斜率 ${o.slope > 0 ? '+' : ''}${o.slope}`),
    tile('IV − 实波', o.vrp == null ? '—' : (o.vrp > 0 ? '+' : '') + o.vrp.toFixed(1),
      o.hv20 ? `实波 ${o.hv20}%` : '实波缺失', vrpCls),
    tile('距到期', o.days_to_expiry == null ? '—' : o.days_to_expiry + ' 天', o.expiry || '不提供'),
  ].join('');

  const term = (o.term || []).filter(t => t && t.iv).slice(0, 6);
  const ivs = term.map(t => t.iv);
  const maxIv = ivs.length ? Math.max(...ivs) : 1;
  const minIv = ivs.length ? Math.min(...ivs) : 1;
  // 用相对区间放大差异: 直接按绝对值画柱, 各月份几乎一样高看不出结构
  const barH = v => maxIv === minIv ? 55 : 26 + (v - minIv) / (maxIv - minIv) * 74;
  const termHtml = term.length > 1 ? `
    <div class="opt-term">
      ${term.map(t => `<div class="opt-bar" title="${E(t.series)} IV ${t.iv}%">
        <b>${t.iv.toFixed(1)}</b>
        <i style="height:${barH(t.iv)}%"></i>
        <span>${E(String(t.series).replace(/^[a-z]+/i, ''))}</span>
      </div>`).join('')}
    </div>` : '';

  const c = o.confirm || {};
  const cCls = Number(c.score) > 0 ? 'opt-up' : Number(c.score) < 0 ? 'opt-down' : 'opt-mid';
  const confirmHtml = c.label ? `<div class="rd-opt ${cCls}">
      <span class="rd-opt-tag">期权确认 ${Number(c.score) > 0 ? '+' : ''}${c.score}</span>
      <b>${E(c.label)}</b><span class="rd-opt-text">${E(c.text)}</span></div>` : '';

  // 期权多空持仓结构: PCR / Delta 净暴露 / 今日增减仓
  const st = o.structure, sr = o.structure_read;
  const sgn = v => (v > 0 ? '+' : '') + v;
  let flowHtml = '';
  if (st) {
    const putShare = st.put_share == null ? 50 : Math.max(0, Math.min(100, st.put_share));
    const drCls = (st.delta_ratio || 0) > 0.02 ? 'up' : ((st.delta_ratio || 0) < -0.02 ? 'down' : '');
    flowHtml = `<div class="opt-flow">
      <div class="opt-flow-head">期权多空结构 <span>主月 ${E(st.month || '')} · 持仓由买卖双方共同形成</span></div>
      <div class="opt-flow-bar" title="看跌持仓占比 ${putShare}%">
        <i class="call" style="width:${(100 - putShare).toFixed(1)}%"></i><i class="put" style="width:${putShare.toFixed(1)}%"></i>
      </div>
      <div class="opt-flow-legend">
        <span class="call">看涨持仓 ${st.call_oi} 手 · 成交 ${st.call_vol} 手</span>
        <span class="put">看跌持仓 ${st.put_oi} 手 · 成交 ${st.put_vol} 手</span>
      </div>
      <div class="opt-flow-grid">
        <span><i>PCR(持仓)</i><b>${st.pcr_oi == null ? '—' : st.pcr_oi.toFixed(2)}</b><small>看跌/看涨持仓</small></span>
        <span><i>PCR(成交)</i><b>${st.pcr_vol == null ? '—' : st.pcr_vol.toFixed(2)}</b><small>看跌/看涨成交</small></span>
        <span><i>净 Delta 暴露</i><b class="${drCls}">${st.delta_ratio == null ? '—' : sgn(st.delta_ratio.toFixed(2))}</b><small>Σ(Delta×持仓)/总持仓</small></span>
        <span><i>今日增减仓</i><b class="chg"><em class="call">涨 ${sgn(st.call_chg)}</em> / <em class="put">跌 ${sgn(st.put_chg)}</em></b><small>手</small></span>
      </div>
      ${sr ? `<div class="opt-flow-read ${sr.tone}"><b>${E(sr.label)}</b>${E(sr.text)}</div>` : ''}
    </div>`;
  }
  // 逐行权价增仓柱: 主月现价上下各档的看跌/看涨增仓 + 差值
  const sf = o.strike_flow;
  let sfHtml = '';
  if (sf && sf.strikes && sf.strikes.length) {
    const mx = Math.max(1, sf.max_abs || 1);
    const sfCell = (v, cls) => {
      const w = Math.min(100, Math.abs(v) / mx * 100);
      return `<span class="opt-sf-cell ${cls} ${v < 0 ? 'minus' : ''}"><i style="width:${w.toFixed(1)}%"></i><b>${v > 0 ? '+' : ''}${v}</b></span>`;
    };
    sfHtml = `<div class="opt-sf">
      <div class="opt-sf-head">逐行权价增仓柱 <span>主月 ${E(sf.month || '')} · 现价 ${sf.price} · 现价上下 ${sf.strikes.length} 档</span></div>
      <div class="opt-sf-row head"><span>行权价</span><span>看跌增仓</span><span>看涨增仓</span><span>差值</span></div>
      ${sf.strikes.map(x => `<div class="opt-sf-row ${x.is_atm ? 'atm' : ''}">
        <span class="opt-sf-k">${x.strike}${x.is_atm ? '<em>ATM</em>' : ''}<small>${x.dist_pct > 0 ? '+' : ''}${x.dist_pct}%</small></span>
        ${sfCell(x.put_chg, 'put')}${sfCell(x.call_chg, 'call')}
        <span class="opt-sf-diff ${x.flow_diff > 0 ? 'put' : x.flow_diff < 0 ? 'call' : ''}">${x.flow_diff > 0 ? '+' : ''}${x.flow_diff}</span>
      </div>`).join('')}
      <div class="opt-sf-foot">柱长按本窗口最大单档增减仓缩放；差值 = 看跌增仓 − 看涨增仓（正=偏防护/避险，负=偏看多/备兑）。绿色看跌、红色看涨；负值柱变暗。</div>
    </div>`;
  }
  // 对冲需求猜测: 价格涨跌 × 增仓方向 × IV 变化 → 仅写“更像”
  const hd = o.hedge_read;
  let hedgeHtml = '';
  if (hd && (hd.tags || []).length) {
    const pTxt = o.price_chg == null ? '—' : (o.price_chg > 0 ? '+' : '') + o.price_chg + '%';
    const iTxt = o.iv_chg == null ? '—' : (o.iv_chg > 0 ? '+' : '') + o.iv_chg;
    hedgeHtml = `<div class="opt-hedge">
      <div class="opt-hedge-head">对冲需求猜测 <span>期货 ${pTxt} · IV ${iTxt}</span></div>
      ${hd.tags.map(t => `<div class="opt-hedge-item ${t.tone || 'flat'}"><span class="opt-hedge-tag">${E(t.label)}</span><p>${E(t.text)}</p></div>`).join('')}
      <div class="opt-hedge-note">${E(hd.note || '')}</div>
    </div>`;
  }
  const sk = o.skew;
  let skewHtml = '';
  if (sk) {
    skewHtml = sk.available
      ? `<div class="opt-skew proxy"><b>偏度（代理，非真实偏度）</b>左翼 IV ${sk.left_iv}% / 右翼 IV ${sk.right_iv}%（左−右 ${sk.diff > 0 ? '+' : ''}${sk.diff}）：${E(sk.note || '')}</div>`
      : `<div class="opt-skew na"><b>偏度不可用</b>${E(sk.reason || '')}</div>`;
  }
  // 策略建议: 方向(期货日线客观) × 速度(趋势效率 ER) → 期权单腿(五步法第2/3步)
  const sa = o.strategy_advice;
  let strategyHtml = '';
  if (sa && sa.available) {
    const sg = sa.strategy || {};
    const isBuyer = sg.side === 'buyer', isSeller = sg.side === 'seller';
    const legCls = isBuyer ? 'sa-buyer' : isSeller ? 'sa-seller' : 'sa-wait';
    const dirCls = sa.direction === 'bull' ? 'up' : sa.direction === 'bear' ? 'down' : '';
    const quadHtml = (sa.quadrants || []).map(q =>
      `<div class="sa-quad ${q.active ? 'active' : ''}">${E(q.label)}</div>`).join('');
    const toneCls = sa.vrp_tone === 'warn' ? 'warn' : sa.vrp_tone === 'good' ? 'good' : '';
    strategyHtml = `<div class="sa-box">
      <div class="sa-head">策略建议 <span>方向 × 速度 → 用哪条腿表达</span></div>
      <div class="sa-metrics">
        <span><i>期货方向</i><b class="${dirCls}">${E(sa.direction_cn)}</b><small>5日 ${E(sa.ret5)}% / 10日 ${E(sa.ret10)}%</small></span>
        <span><i>发动速度</i><b>${E(sa.speed_cn)}</b><small>趋势效率 ER ${sa.er == null ? '—' : sa.er.toFixed(2)}</small></span>
      </div>
      <div class="sa-quads">${quadHtml}</div>
      <div class="sa-pick ${legCls}">
        <span class="sa-pick-tag">${isBuyer ? '买方' : isSeller ? '卖方' : '观望'}</span>
        <b>${E(sg.leg_cn || '—')}</b>
        <em>${E(sg.view || '')}</em>
      </div>
      <div class="sa-detail">
        <div><span>观点</span>${E(sg.view || '—')}</div>
        <div><span>最大盈利</span>${E(sg.max_profit || '—')}</div>
        <div><span>最大亏损</span>${E(sg.max_loss || '—')}</div>
      </div>
      <div class="sa-advice ${toneCls}"><b>贵贱提示</b>${E(sa.vrp_advice || '')}</div>
      <div class="sa-risk">${E(sa.risk_note || '')}</div>
      <div class="sa-rationale">${E(sa.rationale || '')}</div>
      <div class="sa-note">${E(sa.note || '')}</div>
    </div>`;
  }

  const histBox = st ? '<div id="optFlowHist" class="opt-hist"><div class="empty-hint">正在统计近30日「期权持仓结构 → 期货走势」历史联动…</div></div>' : '';
  const guideHtml = optGuideHtml();

  const walls = (o.walls || []).slice(0, 4);
  const wallHtml = walls.length ? `
    <div class="opt-walls">
      <div class="opt-walls-head">持仓墙（离现价 0.5%~8% 内持仓最密集的行权价）</div>
      ${walls.map(w => `<div class="opt-wall">
        <span class="opt-wall-side ${w.side}">${w.side === 'call' ? '看涨' : '看跌'}</span>
        <b>${w.strike}</b>
        <span class="opt-wall-oi">${w.oi} 手</span>
        <span class="opt-wall-dist">${w.distance_pct > 0 ? '+' : ''}${w.distance_pct}%</span>
      </div>`).join('')}
    </div>` : '';

  body.innerHTML = `
    <div class="opt-tiles">${tileHtml}</div>
    ${termHtml}
    ${confirmHtml}
    ${strategyHtml}
    ${flowHtml}
    ${sfHtml}
    ${hedgeHtml}
    ${skewHtml}
    ${histBox}
    ${wallHtml}
    <div class="opt-summary">${E(o.summary || '')}</div>
    <div class="rd-hint">${E(o.note || '')}数据源：交易所日频（该品种当日收盘后更新）。</div>
    ${guideHtml}`;
  if (st) {
    const sc = state.selectedContract || {};
    loadOptionsHistory(sc.symbol || o.symbol || '');
  }
}

// 期权知识说明(始终展示, 即使该品种期权数据不可用)
function optGuideHtml() {
  return `<details class="opt-guide">
    <summary>怎么看：「略偏贵」是什么意思 · 机构怎么用期权对冲 · 增仓柱/偏度怎么读</summary>
    <div class="opt-guide-body">
      <p><b>①「略偏贵」是什么意思？是投多的多吗？</b><br>不是。它来自 <b>IV − 实波</b>（隐含波动率 − 20日历史实际波动率）：略偏贵 = 隐含波动率比实波高 3~6 个点。它衡量的是<b>期权权利金（保险费）贵不贵</b>——市场对未来波动要价更高，不代表看多或看空；看涨、看跌期权都会一起变贵。对做突破的人意味着：买期权博方向成本更高，需要更大的行情才划算。</p>
      <p><b>② 机构在期货里亏钱了，是不是从期权对冲一下？</b><br>通常是<b>用期权做风险管理</b>，不是靠期权「把亏的钱赚回来」。例如持有期货多单时买入看跌期权（保护性看跌，给多单买保险）或卖出看涨期权（备兑，收权利金抵补）；持有空单时反向操作。套保盘集中入场会在期权盘面留下痕迹：<b>看跌持仓与成交上升（PCR 走高）、看跌增仓大于看涨、看跌持仓墙贴近现价、看跌 IV 抬升</b>。但这些是「保险买得多」，不等于价格一定跌。</p>
      <p><b>③ 期权买多/卖多对应历史怎样影响期货？</b><br>期权持仓是买卖双方同时成交形成的，单看持仓量拆不出谁在买多/卖多，所以用四个可观测指标代替：<b>PCR（看跌/看涨持仓比）</b>、成交 PCR、今日增减仓、<b>净 Delta 暴露</b>（Σ Delta×持仓，正=整体偏多、负=整体偏空）。下方「历史验证」用本品种近30个交易日实际数据统计：高/低 PCR 日、净Delta 偏高/偏低日之后，期货 1/3/5 日的平均涨跌与上涨概率，直接看哪种期权结构在后市对应什么表现。样本有限，仅作理解联动，不构成信号。</p>
      <p><b>④「逐行权价增仓柱 / 对冲需求猜测」怎么来的？</b><br>看视频里「聪明钱用期权做空/买保护」的说法，可落地的是三件事：<b>逐档增仓</b>（本页列出主月现价上下各档看跌/看涨今日增减仓与差值）、<b>单日 IV 变化</b>（同一系列近月 IV 较前一日升降）、<b>关键行权价异常增仓</b>。把「期货涨跌 × 增仓方向 × IV 变化」组合，只是反推<b>可能的交易动机</b>：跌 + 看跌增仓 + IV 升 → 更像买保护/避险；跌 + 看跌增仓 + IV 降 → 更像卖看跌收权利金；涨 + 看涨增仓 + IV 升 → 更像追多买看涨；涨 + 看涨增仓 + IV 降 → 更像卖看涨/备兑。期权持仓由买卖双方共同形成，无法确认谁是买方，<b>不能直接当成“聪明钱在做空”</b>。</p>
      <p><b>⑤ 偏度（skew）为什么不可用？</b><br>视频里的「认沽偏度、单日回补」需要<b>同一行权价同时有看涨和看跌的 IV</b>。上期所免费日频只有系列级 IV，郑商所逐合约 IV 在同一行权价上看涨/看跌相同，所以算不出真实偏度，本页不编造数值；郑商所只能给「左翼(低行权价)IV − 右翼(高行权价)IV」的波动率微笑代理，仅供参考。</p>
      <p class="opt-guide-note">数据口径：上期所/郑商所逐合约日频（取持仓最大的主月）；大商所期权接口反爬，相关品种暂不可用。</p>
    </div>
  </details>`;
}

// 期权持仓结构 → 期货后续走势的历史统计(异步加载, 不阻塞主分析)
let __optHistReq = 0;
async function loadOptionsHistory(symbol) {
  const box = $('optFlowHist');
  if (!box || !symbol) return;
  const reqId = ++__optHistReq;
  const E = s => String(s == null ? '' : s).replace(/[<>&"]/g,
    c => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;' }[c]));
  try {
    const res = await fetch('/api/options-history?symbol=' + encodeURIComponent(symbol));
    const h = await res.json();
    if (reqId !== __optHistReq) return;
    if (!h.available) {
      box.innerHTML = `<div class="empty-hint">${E(h.reason || '历史联动统计不可用')}</div>`;
      return;
    }
    const retHtml = v => v == null ? '<span class="na">—</span>'
      : `<span class="${v >= 0 ? 'pos' : 'neg'}">${v > 0 ? '+' : ''}${v}%</span>`;
    const row = (b, cls) => `<div class="opt-hist-row ${cls || ''}" title="${b.n3 != null ? '1日样本 ' + b.n1 + ' 天 / 3日 ' + b.n3 + ' 天 / 5日 ' + b.n5 + ' 天' : ''}">
      <span class="opt-hist-label">${E(b.label)}<small>${b.n}天</small></span>
      <span>${retHtml(b.ret1)}</span>
      <span>${retHtml(b.ret3)}</span>
      <span>${retHtml(b.ret5)}</span>
      <span class="opt-hist-up">${b.up5 == null ? '—' : b.up5 + '%'}</span>
    </div>`;
    const pb = h.pcr_buckets || {}, db = h.delta_buckets || {}, fb = h.flow_buckets || {}, base = h.baseline || {};
    box.innerHTML = `<div class="opt-hist-head">历史验证：期权持仓结构 → 期货后续走势
        <span>本品种近${h.days}个交易日（${(h.range || []).join(' ~ ').replace(/-/g, '/')}）实际统计 · 样本有限仅供参考</span></div>
      <div class="opt-hist-table">
        <div class="opt-hist-row head">
          <span class="opt-hist-label">分组</span><span>次日</span><span>3日</span><span>5日</span><span class="opt-hist-up">5日上涨率</span>
        </div>
        ${pb.low ? row(pb.low, 'call') : ''}
        ${pb.high ? row(pb.high, 'put') : ''}
        ${db.pos ? row(db.pos, '') : ''}
        ${db.neg ? row(db.neg, '') : ''}
        ${fb.put_add ? row(fb.put_add, 'put') : ''}
        ${fb.call_add ? row(fb.call_add, 'call') : ''}
        ${base.label ? row(base, 'base') : ''}
      </div>
      <div class="opt-hist-note">${E(h.note || '')}</div>`;
  } catch (e) {
    if (reqId !== __optHistReq) return;
    box.innerHTML = '<div class="empty-hint">历史联动统计加载失败</div>';
  }
}

// ==================== 入场体检: 做多/做空综合评估 ====================
if ($('entryLongBtn')) $('entryLongBtn').addEventListener('click', () => checkEntry('long'));
if ($('entryShortBtn')) $('entryShortBtn').addEventListener('click', () => checkEntry('short'));

async function checkEntry(direction) {
  const a = state.currentAnalysis;
  if (!a) {
    toast('请先选择品种并完成一次分析', 'error');
    return;
  }
  const btn = $(direction === 'long' ? 'entryLongBtn' : 'entryShortBtn');
  const orig = btn.textContent;
  btn.textContent = '评估中...';
  btn.disabled = true;
  try {
    const kl = a.smc && a.smc.key_levels;
    const price = (kl && kl.last_price) || (a.bars && a.bars.length ? a.bars[a.bars.length - 1].close : 0);
    const res = await fetch('/api/entry-check', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        direction,
        symbol: state.selectedContract ? state.selectedContract.symbol : '',
        price,
        smc: a.smc || null,
        chan: a.chan || null,
        combined: a.combined || null,
        macro: state.macroData || null,
        readiness: a.readiness || null,
        options: (a.readiness && a.readiness.options) || null,
        gap: state.gapData || null,
        bars: (a.bars || []).slice(-30),
      }),
    });
    if (!res.ok) throw new Error('评估失败');
    const d = await res.json();
    d._symbol = state.selectedContract ? state.selectedContract.symbol : '';
    renderEntry(d);
    const card = $('entryCard');
    if (card) card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    toast('入场体检完成', 'success');
  } catch (e) {
    toast(e.message || '评估失败', 'error');
  } finally {
    btn.textContent = orig;
    btn.disabled = false;
  }
}

function renderEntry(d) {
  const body = $('entryBody'), sub = $('entrySub');
  if (!body) return;
  if (!d || !d.available) {
    body.innerHTML = `<div class="empty-hint">${(d && d.reason) || '暂无评估结果'}</div>`;
    if (sub) sub.textContent = '';
    setChip('entryChip', '', 'flat');
    return;
  }
  const esc = s => String(s == null ? '' : s).replace(/"/g, '&quot;');
  state.entryDirection = d.direction === 'short' ? 'short' : 'long';
  state.entryData = d;
  if (typeof updateSessPlanBar === 'function') updateSessPlanBar();
  const cls = { go: 'ec-go', caution: 'ec-caution', wait: 'ec-wait', direction_wrong: 'ec-wrong' }[d.verdict] || 'ec-wait';
  if (sub) sub.textContent = `${d.direction_cn} · 置信度 ${d.confidence} · 风险 ${d.risk}`;
  const entryMap = { go: ['适合入场','up'], caution: ['谨慎','warn'], wait: ['等待','flat'], direction_wrong: ['方向不符','down'] };
  const ec = entryMap[d.verdict] || entryMap.wait;
  setChip('entryChip', ec[0], ec[1]);
  const dimHtml = d.dims.map(x => {
    const col = x.score >= 60 ? '#34d399' : x.score <= 45 ? '#fb7185' : '#38bdf8';
    return `<div class="ec-dim" title="${esc(x.note)}">
      <span class="ec-dim-name">${x.label}<small>${x.weight}%</small></span>
      <span class="ec-dim-bar"><i style="width:${x.score}%;background:${col}"></i></span>
      <b style="color:${col}">${x.score}</b>
    </div>`;
  }).join('');
  const list = (title, arr, cls2) => (arr && arr.length)
    ? `<div class="ec-list ${cls2}"><div class="ec-list-title">${title}</div>${arr.map(x => `<div class="ec-li">${esc(x)}</div>`).join('')}</div>` : '';
  const p = d.plan || {};
  const opt = d.option || {};
  let optWarn = '';
  if (opt.available) {
    const bits = [];
    if (opt.days_to_expiry != null) bits.push(`距到期约 ${opt.days_to_expiry} 天`);
    if (opt.wall) bits.push(`持仓墙 ${opt.wall.strike}（${opt.wall.side === 'call' ? '看涨' : '看跌'} ${opt.wall.oi} 手）`);
    if (opt.warning) bits.push(opt.warning);
    if (bits.length) optWarn = `<div class="ec-opt"><span class="ec-opt-tag">期权</span>${esc(bits.join(' · '))}</div>`;
  }
  const ezParts = String(p.entry_zone || '').split(' ~ ');
  const ez = ezParts.length === 2 && ezParts[0] === ezParts[1] ? ezParts[0] : (p.entry_zone || '—');
  body.innerHTML = `
    <div class="ec-verdict ${cls}">
      <div class="ec-score"><b>${d.score}</b><span>入场质量</span></div>
      <div class="ec-verdict-side"><div class="ec-badge">${d.verdict_cn}</div><div class="ec-summary">${esc(d.summary)}</div></div>
    </div>
    <div class="ec-dims">${dimHtml}</div>
    <div class="ec-cols">
      ${list('+ 支持因素', d.reasons_for, 'ec-for')}
      ${list('− 需要警惕', d.reasons_against, 'ec-against')}
      ${list('… 等待条件', d.wait_for, 'ec-waitlist')}
    </div>
    <div class="ec-plan">
      <div class="ec-plan-head">执行方案 · 按当前结构测算</div>
      <div class="ec-plan-grid">
        <div><span>入场区</span><b>${ez}</b></div>
        <div><span>止损</span><b class="ec-stop">${p.stop == null ? '—' : p.stop}</b></div>
        <div><span>目标1</span><b class="ec-target">${p.target1 == null ? '—' : p.target1}</b></div>
        <div><span>目标2</span><b class="ec-target">${p.target2 == null ? '—' : p.target2}</b></div>
        <div><span>盈亏比</span><b>${p.rr == null ? '—' : p.rr}</b></div>
      </div>
      ${p.target_basis ? `<div class="ec-plan-basis">目标位依据：${p.target_basis}${p.target_basis === '期权持仓墙' ? '（期权持仓密集行权价，最易被钉住）' : ''}</div>` : ''}
      ${optWarn}
    </div>
    <div id="entryFundWarn"></div>
    <div class="ec-note">${esc(d.disclaimer)}</div>`;
  updateEntryFundWarn();
}

// ==================== 图层开关 ====================
// 信号类图层(点标记): 任一开启即显示"看多/看空信号/强度"图例
const SIGNAL_LAYERS = ['bos', 'choch', 'smctp', 'ob', 'fvg', 'liquidity', 'fractal', 'divergence', 'center'];
// 指标说明与图例说明跟随对应图层勾选框: 同显同隐
function syncLayerNotes() {
  // 说明文字(止损聚集区/关键价格)
  document.querySelectorAll('#layerControls [data-layer-note]').forEach(note => {
    note.hidden = !layerState[note.dataset.layerNote];
  });
  // 图表图例: 按 data-legend-layer 对应图层显隐; signals=任一信号图层开启
  document.querySelectorAll('#chartLegend [data-legend-layer]').forEach(el => {
    const key = el.dataset.legendLayer;
    const on = key === 'signals'
      ? SIGNAL_LAYERS.some(k => layerState[k])
      : !!layerState[key];
    el.hidden = !on;
  });
}
document.querySelectorAll('#layerControls input[type="checkbox"]').forEach(cb => {
  cb.addEventListener('change', () => {
    layerState[cb.dataset.layer] = cb.checked;
    syncLayerNotes();
    persistAnalysisPrefs();
    if (state.currentAnalysis) renderChart(state.currentAnalysis);
  });
});
syncLayerNotes();

// 图层面板折叠/展开
$('layerToggle').addEventListener('click', () => {
  const open = $('layerPanels').classList.toggle('open');
  $('layerToggle').classList.toggle('open', open);
  $('layerToggle').setAttribute('aria-expanded', open);
});

// 图表视图: 全览 / 回到最新
$('viewAllBtn').addEventListener('click', () => {
  if (state.chart) state.chart.timeScale().fitContent();
});
$('viewLatestBtn').addEventListener('click', () => {
  if (state.chart) state.chart.timeScale().scrollToRealTime();
});

// ==================== 缝隙动能: 休市变盘 / 开盘诱骗 ====================
async function loadGapAnalysis(symbol, name) {
  const body = $('gapBody');
  if (!body) return;
  body.innerHTML = '<div class="empty-hint">正在计算缝隙动能（首次加载约数秒）…</div>';
  try {
    const res = await fetch(`/api/gap?symbol=${encodeURIComponent(symbol)}&name=${encodeURIComponent(name || '')}`);
    const d = await res.json();
    state.gapData = d;
    renderGap(d);
  } catch (e) {
    body.innerHTML = '<div class="empty-hint">缝隙动能计算失败，请重试</div>';
  }
}

// 三段时间序列折线(早/中/晚 + 综合), 用 SVG 手绘, 不依赖图表库
function gapChartSvg(series) {
  const W = 640, H = 158, pl = 30, pr = 10, pt = 12, pb = 20;
  const keys = [
    { k: 'early_smooth', c: '#38bdf8', n: '早 · 隔夜' },
    { k: 'mid_smooth', c: '#fbbf24', n: '中 · 小节/午休' },
    { k: 'late_smooth', c: '#a78bfa', n: '晚 · 夜盘' },
    { k: 'net_smooth', c: '#e2e8f0', n: '综合' },
  ];
  let maxAbs = 8;
  // 纵轴按最近 10 天自适应, 避免早期极值把当前走势压扁
  series.slice(-10).forEach(r => keys.forEach(o => { const v = r[o.k]; if (v != null) maxAbs = Math.max(maxAbs, Math.abs(v)); }));
  maxAbs = Math.ceil(maxAbs / 5) * 5;
  const y0 = pt + (H - pt - pb) / 2;
  const half = (H - pt - pb) / 2;
  const yOf = v => y0 - (v / maxAbs) * half;
  const xOf = i => pl + (series.length <= 1 ? 0 : (i / (series.length - 1)) * (W - pl - pr));
  const lines = keys.map(o => {
    const segs = []; let cur = [];
    series.forEach((r, i) => {
      const v = r[o.k];
      if (v == null) { if (cur.length) { segs.push(cur); cur = []; } return; }
      cur.push(`${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`);
    });
    if (cur.length) segs.push(cur);
    return segs.map(s => `<polyline points="${s.join(' ')}" fill="none" stroke="${o.c}" stroke-width="${o.k === 'net_smooth' ? 2.4 : 1.5}" stroke-linejoin="round" stroke-linecap="round" ${o.k === 'net_smooth' ? '' : 'stroke-opacity=".85"'}/>`).join('');
  }).join('');
  const zero = `<line x1="${pl}" y1="${y0}" x2="${W - pr}" y2="${y0}" stroke="rgba(148,163,184,.35)" stroke-dasharray="3 3"/>`;
  const yLabel = v => `<text x="${pl - 5}" y="${yOf(v) + 3.5}" text-anchor="end" font-size="9.5" fill="#64748b">${v > 0 ? '+' : ''}${v}</text>`;
  const first = series[0], last = series[series.length - 1];
  const dates = `<text x="${pl}" y="${H - 5}" font-size="9.5" fill="#64748b">${first.date.slice(5)}</text>` +
    `<text x="${W - pr}" y="${H - 5}" text-anchor="end" font-size="9.5" fill="#64748b">${last.date.slice(5)}</text>`;
  const legend = keys.map(o => `<span class="gap-lg"><i style="background:${o.c}"></i>${o.n}</span>`).join('');
  const svg = `<svg class="gap-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${zero}${yLabel(maxAbs)}${yLabel(-maxAbs)}${lines}${dates}</svg>`;
  return { svg, legend };
}

function renderGap(d) {
  const body = $('gapBody'), sub = $('gapSub');
  if (!body) return;
  if (!d || !d.available) {
    body.innerHTML = `<div class="empty-hint">${(d && d.reason) || '暂无数据'}</div>`;
    if (sub) sub.textContent = '';
    setChip('gapChip', '', 'flat');
    return;
  }
  const l = d.latest, st = d.stats || {};
  if (sub) sub.textContent = `休市变盘 / 开盘诱骗 · ${st.days || 0} 日 · 截至 ${st.last_date || ''}`;
  const gapMap = { bull:['盘后跟进','up'], 'bull-weak':['偏多','up'], bear:['变盘向下','down'], 'bear-weak':['偏空','down'], warn:['开盘诱骗','warn'], neutral:['反复拉锯','flat'] };
  const gc = gapMap[d.tone] || gapMap.neutral;
  setChip('gapChip', gc[0], gc[1]);

  const net = l.net == null ? 0 : l.net;
  const power = l.power == null ? 0 : l.power;
  const toneCls = { bull: 'gap-bull', 'bull-weak': 'gap-bull', bear: 'gap-bear', 'bear-weak': 'gap-bear', warn: 'gap-warn', neutral: 'gap-neutral' }[d.tone] || 'gap-neutral';
  const numCls = net > 0.5 ? 'dir-bull' : net < -0.5 ? 'dir-bear' : '';
  const segHtml = (label, v) => {
    const cls = v == null ? '' : v > 0.5 ? 'dir-bull' : v < -0.5 ? 'dir-bear' : '';
    return `<div class="gap-seg"><div class="gap-seg-label">${label}</div><div class="gap-seg-val ${cls}">${v == null ? '—' : (v > 0 ? '+' : '') + v.toFixed(1)}</div></div>`;
  };
  const powerW = Math.min(100, power / 40 * 100);
  const { svg, legend } = gapChartSvg(d.series);
  const rows = d.series.slice(-7).reverse().map(r => {
    const c = v => v == null ? '<span class="gap-na">—</span>'
      : `<b style="color:${v > 0.5 ? 'var(--up)' : v < -0.5 ? 'var(--down)' : 'var(--text2)'}">${v > 0 ? '+' : ''}${Number(v).toFixed(1)}</b>`;
    return `<tr><td>${r.date.slice(5)}</td><td>${c(r.early_smooth)}</td><td>${c(r.mid_smooth)}</td><td>${c(r.late_smooth)}</td><td>${c(r.net_smooth)}</td><td>${r.reverse_ratio == null ? '—' : r.reverse_ratio + '%'}</td><td>${r.fill_rate == null ? '—' : r.fill_rate + '%'}</td></tr>`;
  }).join('');

  body.innerHTML = `
    <div class="gap-top">
      <div class="gap-score-wrap">
        <div class="gap-score ${numCls}">${net > 0 ? '+' : ''}${net.toFixed(1)}</div>
        <div class="gap-score-label">综合动能</div>
      </div>
      <div class="gap-side">
        <span class="gap-chip ${toneCls}">${d.label}</span>
        <div class="gap-power"><span class="gap-power-label">力度</span><span class="gap-power-bar"><i style="width:${powerW}%"></i></span><b>${power.toFixed(1)}</b></div>
        <div class="gap-meta">诱骗指数 <b>${st.trap == null ? '—' : st.trap}</b> · 反向占比 ${st.reverse_ratio == null ? '—' : st.reverse_ratio + '%'} · 缺口回补率 ${st.fill_rate == null ? '—' : st.fill_rate + '%'}</div>
      </div>
    </div>
    <div class="gap-segs">${segHtml('早 · 隔夜', l.early)}${segHtml('中 · 小节/午休', l.mid)}${segHtml('晚 · 夜盘', l.late)}</div>
    <div class="gap-chart">${svg}<div class="gap-legend">${legend}</div></div>
    <div class="gap-table-wrap">
      <table class="gap-table">
        <thead><tr><th>日期</th><th>早</th><th>中</th><th>晚</th><th>综合·7日</th><th>反向</th><th>回补</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
    <div class="gap-reading ${toneCls}">${d.reading}</div>
    <div class="gap-note">${d.note}</div>`;
}

// ==================== 交易突变时段: 量/价/仓异常放大 ====================
let __burstReq = 0, __burstMultiReq = 0;
async function loadBurstAnalysis(symbol, name, period, limit) {
  const body = $('burstBody');
  if (!body) return;
  const myReq = ++__burstReq;
  state.burstCtx = { symbol, name: name || '', limit: limit || 240 };
  body.innerHTML = '<div class="empty-hint">正在识别交易突变时段…</div>';
  try {
    const q = `symbol=${encodeURIComponent(symbol)}&name=${encodeURIComponent(name || '')}&period=${encodeURIComponent(period || 'daily')}&limit=${limit || 240}`;
    const res = await fetch('/api/burst?' + q);
    if (!res.ok) throw new Error('突变分析失败');
    const d = await res.json();
    if (myReq !== __burstReq) return;
    state.burstData = d;
    renderBurst(d);
    loadBurstMulti(symbol, name, limit || 240);
  } catch (e) {
    if (myReq !== __burstReq) return;
    body.innerHTML = '<div class="empty-hint">交易突变分析失败，请重试</div>';
  }
}

// 多周期共振: 5/15/30/60分钟+日线 统一时间轴, 看哪些周期在同一时间段同时出现突变
async function loadBurstMulti(symbol, name, limit) {
  const box = $('resonanceBody');
  if (!box) return;
  const myReq = ++__burstMultiReq;
  const sub = $('resonanceSub'); if (sub) sub.textContent = '对齐中…';
  setChip('resonanceChip', '', 'flat');
  box.innerHTML = '<div class="burst-sub-loading">正在对齐 5/15/30/60分钟 + 日线…</div>';
  try {
    const q = `symbol=${encodeURIComponent(symbol)}&name=${encodeURIComponent(name || '')}&limit=${limit || 240}`;
    const res = await fetch('/api/burst-multi?' + q);
    if (!res.ok) throw new Error('multi failed');
    const d = await res.json();
    if (myReq !== __burstMultiReq) return;
    renderBurstMulti(d);
  } catch (e) {
    if (myReq !== __burstMultiReq) return;
    const sub = $('resonanceSub'); if (sub) sub.textContent = '';
    box.innerHTML = '<div class="burst-sub-loading">多周期共振加载失败</div>';
  }
}

function renderBurstMulti(d) {
  const box = $('resonanceBody');
  if (!box) return;
  const sub = $('resonanceSub');
  if (!d || !d.available) {
    if (sub) sub.textContent = ''; setChip('resonanceChip', '', 'flat');
    box.innerHTML = `<div class="burst-sub-loading">${(d && d.reason) || '暂无多周期数据'}</div>`;
    return;
  }
  if (sub) sub.textContent = `当前形态 · 历史共振≥2周期`;
  const cov = (d.periods || []).map(p => {
    if (!p.available) return `<span class="bm-cov off"><b>${p.label}</b> 数据不足</span>`;
    const r0 = String(p.range[0] || ''), r1 = String(p.range[1] || '');
    const t0 = r0.slice(0, 4) === r1.slice(0, 4) ? r0.slice(5) : r0.slice(2, 10);
    const rt = `起始 ${t0} · 结束 ${r1.slice(5)}`;
    return `<span class="bm-cov" title="${p.label}K线覆盖区间：起始 ${r0} → 结束 ${r1}，共 ${p.count} 处突变"><b>${p.label}</b> ${rt} · ${p.count}处</span>`;
  }).join('');
  const cls = { '5': 'p5', '15': 'p15', '30': 'p30', '60': 'p60', 'daily': 'pdaily' };
  const st = d.state || null;
  let stateHtml = '';
  if (st && st.label) {
    const forms = (st.forms || []).map(f => {
      const dirCls = f.tone || (f.direction === '上涨' ? 'up' : (f.direction === '下跌' ? 'down' : 'flat'));
      const short = f.label.replace('分钟', 'm');
      const l = f.latest || {};
      const latestTxt = (l.active && l.direction)
        ? ` · 近3日突变${l.direction} ${Math.round(l.score)}（${String(l.time || '').slice(5, 16)}）` : '';
      const tip = `${f.label} 当前形态：${f.form} · ADX ${f.adx}（${f.adx_label}）· 近20根 ${f.ret >= 0 ? '+' : ''}${f.ret}%`
        + ` · 20根区间位置 ${f.pos}%（${f.pos_cn}）${latestTxt}`;
      return `<span class="bm-light bm-form ${dirCls}" title="${_hesc(tip)}"><b>${short}</b><em>${f.form}</em><i>ADX ${Math.round(f.adx)}·${f.pos_cn}</i></span>`;
    }).join('');
    stateHtml = `<div class="bm-state ${st.tone || ''}">
      <div class="bm-state-main"><span class="bm-state-cap">当前形态</span><span class="bm-state-label">${_hesc(st.label)}</span></div>
      <div class="bm-lights">${forms}</div>
    </div>`;
    setChip('resonanceChip', st.label || '', st.tone || 'flat');
  }
  const hasTodayOnly = (d.clusters || []).some(c => c.today_only);
  const rows = (d.clusters || []).slice(0, 6).map(c => {
    const r = c.resonance;
    const rCls = c.today_only ? 'today' : (r >= 3 ? 'hi' : (r >= 2 ? 'mid' : 'lo'));
    const badges = (c.items || []).map(i =>
      `<em class="bm-badge ${cls[i.period] || ''} ${i.direction === '上涨' ? 'up' : 'down'}" title="${i.label} · 强度 ${i.score}(${i.level}) · ${i.quad_cn}">${i.label.replace('分钟', 'm').replace('日线', '日')} ${Math.round(i.score)}</em>`).join('');
    const mix = c.mixed ? `<span class="bm-mix" title="该簇内各周期涨跌方向不一致，只是同一时段各有突变，不算同向共振">分歧</span>`
      : (c.today_only ? '<span class="bm-mix" title="今日仅单个周期出现突变，未形成跨周期共振">未共振</span>' : '');
    return `<div class="bm-row${c.today_only ? ' today-only' : ''}">
      <span class="bm-res ${rCls}">${c.today_only ? '今日' : `${r}周期`}</span>
      <span class="bm-time">${String(c.start_time || '').slice(5, 16)}</span>
      <span class="burst-dir ${c.direction === '上涨' ? 'up' : 'down'}">${c.direction}</span>
      <span class="bm-badges">${mix}${badges}</span>
    </div>`;
  }).join('');
  box.innerHTML = `
    ${stateHtml}
    <div class="bm-covs">${cov}</div>
    ${rows ? `<div class="bm-hist-title">历史跨周期共振<span>共 ${d.total_clusters} 处${hasTodayOnly ? '（含今日概览）' : ''} · 按日期倒序 · 徽标=周期+峰值强度(0~100)</span></div><div class="bm-list">${rows}</div>`
      : '<div class="burst-sub-loading">当前窗口未发现≥2个周期的跨周期共振</div>'}
    <div class="burst-sec-note">${d.note || ''}</div>`;
}

// 突变强度柱状图(逐根K线) + 收盘价叠底(右轴): 让突变长在价格上, 能看出低位启动/高位派发
function burstChartSvg(series, segments, divEvents) {
  // 按屏宽选 viewBox 宽度, 避免窄屏把 900 宽压扁导致文字看不清
  const W = (typeof window !== 'undefined' && window.innerWidth <= 640) ? 400 : 860;
  const H = 228, PAD_L = 26, PAD_R = 46, PAD_T = 24, PAD_B = 36;
  const plotW = W - PAD_L - PAD_R, plotH = H - PAD_T - PAD_B;
  const n = series.length;
  if (!n) return { svg: '', legend: '', geom: null };
  const bw = Math.max(1, plotW / n);
  const geom = { W, H, PAD_L, PAD_R, PAD_T, plotH, bw, n };  // 供触控命中定位
  const th = (window.__burstThreshold || 58);
  const yOf = v => PAD_T + plotH - (Math.min(100, Math.max(0, v)) / 100) * plotH;
  // 价格轴(右): 收盘价范围取实际高低点 + 8% 留白
  const closes = series.map(s => Number(s.close) || 0);
  const cHi = Math.max(...closes), cLo = Math.min(...closes);
  let pMax = cHi, pMin = cLo;
  if (!(pMax > pMin)) { pMax = cLo * 1.01 + 1e-6; pMin = cLo * 0.99; }
  const pPad = (pMax - pMin) * 0.08;
  pMax += pPad; pMin -= pPad;
  const pyOf = p => PAD_T + plotH - ((p - pMin) / (pMax - pMin)) * plotH;
  let bars = '';
  for (let i = 0; i < n; i++) {
    const s = series[i];
    const x = PAD_L + i * bw;
    const y = yOf(s.score);
    const h = PAD_T + plotH - y;
    const isUp = (s.change || 0) >= 0;
    const bright = s.score >= th;
    const color = isUp ? (bright ? '#ff5b6e' : 'rgba(255,91,110,.42)') : (bright ? '#2ee6a8' : 'rgba(46,230,168,.42)');
    bars += `<rect class="burst-bar" data-i="${i}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${Math.max(1, bw - 0.5).toFixed(1)}" height="${Math.max(0.6, h).toFixed(1)}" fill="${color}"><title>${s.time} · 强度 ${s.score} · 收盘 ${s.close} · 量${s.vol_ratio ?? '—'}x 振${s.range_ratio ?? '—'}x 仓${s.oi_ratio ?? '—'}x</title></rect>`;
  }
  // 网格线 + 左轴(强度) + 右轴(价格)
  let grid = '';
  [0, 25, 50, 75, 100].forEach(v => {
    const y = yOf(v);
    grid += `<line x1="${PAD_L}" y1="${y}" x2="${W - PAD_R}" y2="${y}" stroke="rgba(148,163,184,.1)" stroke-width="1"/>`;
    grid += `<text x="${PAD_L - 4}" y="${y + 3}" text-anchor="end" font-size="8.5" fill="#5d7099">${v}</text>`;
  });
  const fmtP = v => Math.abs(v) >= 1000 ? v.toFixed(0) : (Math.abs(v) >= 100 ? v.toFixed(1) : v.toFixed(2));
  [cHi, (cHi + cLo) / 2, cLo].forEach((v, k) => {
    const y = pyOf(v);
    grid += `<text x="${W - PAD_R + 4}" y="${y + 3}" text-anchor="start" font-size="8" fill="#93a4c4">${fmtP(v)}</text>`;
    if (k === 0) grid += `<text x="${W - PAD_R + 4}" y="${PAD_T - 6}" text-anchor="start" font-size="7.5" fill="#7c8db0">收盘价</text>`;
  });
  const thY = yOf(th);
  grid += `<line x1="${PAD_L}" y1="${thY}" x2="${W - PAD_R}" y2="${thY}" stroke="#a78bfa" stroke-width="1" stroke-dasharray="4 3"/>`;
  grid += `<text x="${PAD_L + 3}" y="${thY - 4}" text-anchor="start" font-size="8.5" fill="#a78bfa">阈值 ${th}</text>`;

  // ---- 时间轴: 按日分隔线 + 日期标注 + 均匀时间刻度 ----
  const dayKey = t => (t || '').slice(0, 10);
  const dayStarts = [];
  for (let i = 0; i < n; i++) {
    if (i === 0 || dayKey(series[i].time) !== dayKey(series[i - 1].time)) {
      dayStarts.push({ i, d: dayKey(series[i].time) });
    }
  }
  let dayLines = '';
  dayStarts.forEach((o, k) => {
    if (k === 0) return;
    const x = PAD_L + o.i * bw;
    dayLines += `<line x1="${x.toFixed(1)}" y1="${PAD_T}" x2="${x.toFixed(1)}" y2="${PAD_T + plotH}" stroke="rgba(148,163,184,.22)" stroke-width="0.8" stroke-dasharray="2 3"/>`;
  });
  // 日期标签: 每天段起点标 MM-DD(太密则跳过), 放在最底行
  let dateLabels = '';
  let lastX = -999;
  dayStarts.forEach(o => {
    const x = PAD_L + o.i * bw;
    if (x - lastX < 42 && o.i !== 0) return;
    const dTxt = o.d.slice(5);
    const anchor = x > W - 60 ? 'end' : 'start';
    dateLabels += `<text x="${anchor === 'end' ? W - PAD_R : (x + 1).toFixed(1)}" y="${H - 5}" text-anchor="${anchor}" font-size="9" fill="#93a4c4">${dTxt}</text>`;
    lastX = x;
  });
  // 均匀时间刻度(上行: HH:MM), 6 个左右, 带短刻度线
  let timeTicks = '';
  const ticks = Math.min(6, n);
  if (ticks >= 2) {
    for (let t = 0; t < ticks; t++) {
      const idx = Math.round(t * (n - 1) / (ticks - 1));
      const x = PAD_L + idx * bw + bw / 2;
      const label = (series[idx].time || '').slice(11, 16);
      let anchor = 'middle';
      if (t === 0) anchor = 'start';
      else if (t === ticks - 1) anchor = 'end';
      timeTicks += `<line x1="${x.toFixed(1)}" y1="${PAD_T + plotH}" x2="${x.toFixed(1)}" y2="${PAD_T + plotH + 3}" stroke="rgba(148,163,184,.4)" stroke-width="0.8"/>`;
      timeTicks += `<text x="${x.toFixed(1)}" y="${H - 19}" text-anchor="${anchor}" font-size="8.5" fill="#5d7099">${label}</text>`;
    }
  }
  // 收盘价线(右轴): 先画柱再叠线, 让事件贴着价格看
  let pricePath = '';
  for (let i = 0; i < n; i++) {
    const x = PAD_L + i * bw + bw / 2;
    const y = pyOf(closes[i]);
    pricePath += (i ? ' L' : 'M') + x.toFixed(1) + ',' + y.toFixed(1);
  }
  const lastY = pyOf(closes[n - 1]);
  const priceLine = `<path d="${pricePath}" fill="none" stroke="#c7d2fe" stroke-width="1.3" stroke-opacity=".9" stroke-linejoin="round"/>`
    + `<circle cx="${(PAD_L + (n - 1) * bw + bw / 2).toFixed(1)}" cy="${lastY.toFixed(1)}" r="2.2" fill="#c7d2fe"/>`;
  // 时段顶部标记: 三角标全部突变点, 编号按时间序(与下方表一致), 位置太挤时跳过数字避免重叠
  let segMarks = '';
  let __lastLabelX = -999;
  (segments || []).forEach((seg, k) => {
    let peakIdx = series.findIndex(s => s.time === (seg.peak_time || seg.start_time));
    if (peakIdx < 0) peakIdx = series.findIndex(s => s.time >= seg.start_time && s.time <= seg.end_time && s.score === seg.score);
    if (peakIdx < 0) return;
    const x = PAD_L + peakIdx * bw + bw / 2;
    const c = seg.direction === '上涨' ? '#ff5b6e' : '#2ee6a8';
    const posInfo = seg.price_pos_cn != null ? ` · 位置 ${seg.price_pos_cn}${Math.round(seg.price_pos)}%` : '';
    const bandTip = `#${k + 1} ${String(seg.start_time || '').slice(5, 16)} ${seg.direction || ''} · 强度 ${seg.score}${posInfo}`;
    segMarks += `<path class="burst-band" data-i="${k}" data-out="${seg.outcome || 'pending'}" data-dir="${seg.direction || ''}" data-quad="${seg.quad || ''}" d="M${x.toFixed(1)},${PAD_T - 2} l-3,-5 l6,0 z" fill="${c}"><title>${_hesc(bandTip)}</title></path>`;
    if (x - __lastLabelX >= 11) {
      segMarks += `<text class="burst-band" data-i="${k}" data-out="${seg.outcome || 'pending'}" data-dir="${seg.direction || ''}" data-quad="${seg.quad || ''}" x="${x.toFixed(1)}" y="9" text-anchor="middle" font-size="8" fill="${c}">${k + 1}<title>${_hesc(bandTip)}</title></text>`;
      __lastLabelX = x;
    }
  });
  // ---- 顶/底背离标记(贴着收盘价线, 与下方衰竭检测卡片一一对应) ----
  const divIdx = t => series.findIndex(s => s.time === String(t || '').slice(0, 19));
  const clampY = y => Math.max(PAD_T + 2, Math.min(PAD_T + plotH - 2, y));
  let divMarks = '';
  (divEvents || []).forEach((e, j) => {
    const i1 = e.p1_i != null ? e.p1_i : divIdx(e.p1_time);
    const i2 = e.p2_i != null ? e.p2_i : divIdx(e.p2_time);
    if (i1 < 0 || i2 < 0) return;
    const x1 = PAD_L + i1 * bw + bw / 2, x2 = PAD_L + i2 * bw + bw / 2;
    const y1 = clampY(pyOf(e.p1_price)), y2 = clampY(pyOf(e.p2_price));
    const col = e.kind === 'top' ? '#ffb37a' : '#7dd3fc';
    const tip = `${e.kind_cn}${e.strong ? '·强衰竭' : ''} #${j + 1} ${String(e.p1_time || '').slice(5, 16)} → ${String(e.p2_time || '').slice(5, 16)} · ${e.p1_price} → ${e.p2_price} · ${e.reason || ''}`;
    const tri = e.kind === 'top'
      ? `M${x2.toFixed(1)},${(y2 - 3).toFixed(1)} l-4.5,-7 l9,0 z`
      : `M${x2.toFixed(1)},${(y2 + 3).toFixed(1)} l-4.5,7 l9,0 z`;
    const lblY = e.kind === 'top' ? (y2 - 12) : (y2 + 15);
    divMarks += `<path class="div-link" data-div="${e.kind}" data-di="${j}" d="M${x1.toFixed(1)},${y1.toFixed(1)} L${x2.toFixed(1)},${y2.toFixed(1)}" fill="none" stroke="${col}" stroke-width="1.1" stroke-dasharray="3 2" opacity=".7"><title>${_hesc(tip)}</title></path>`
      + `<circle class="div-link" data-div="${e.kind}" data-di="${j}" cx="${x1.toFixed(1)}" cy="${y1.toFixed(1)}" r="1.8" fill="${col}" opacity=".8"><title>${_hesc(tip)}</title></circle>`
      + `<path class="div-mark" data-div="${e.kind}" data-di="${j}" d="${tri}" fill="${col}" stroke="#070b14" stroke-width=".7"><title>${_hesc(tip)}</title></path>`
      + `<text class="div-mark-lbl" data-div="${e.kind}" data-di="${j}" x="${x2.toFixed(1)}" y="${lblY.toFixed(1)}" text-anchor="middle" font-size="7.5" fill="${col}" pointer-events="none">${e.kind === 'top' ? '顶' : '底'}${j + 1}</text>`;
  });
  const svg = `<svg class="burst-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${dayLines}${grid}${bars}${priceLine}${divMarks}${timeTicks}${dateLabels}${segMarks}</svg>`;
  const divN = { top: 0, bottom: 0 };
  (divEvents || []).forEach(e => { if (divN[e.kind] != null) divN[e.kind]++; });
  const legend = `<span class="burst-lg" data-filter-dir="上涨"><i style="background:#ff5b6e"></i>上涨突变</span><span class="burst-lg" data-filter-dir="下跌"><i style="background:#2ee6a8"></i>下跌突变</span><span class="burst-lg"><i class="dash"></i>突变阈值</span><span class="burst-lg"><i style="background:#c7d2fe;height:2px;width:14px;border-radius:0"></i>收盘价(右轴)</span>`
    + (divN.top ? `<span class="burst-lg" data-filter-div="top"><i style="background:#ffb37a"></i>顶背离</span>` : '')
    + (divN.bottom ? `<span class="burst-lg" data-filter-div="bottom"><i style="background:#7dd3fc"></i>底背离</span>` : '');
  return { svg, legend, geom };
}

function _fmtHands(v) {
  if (v == null || isNaN(v)) return '—';
  const n = Number(v), a = Math.abs(n);
  if (a >= 10000) return (n / 10000).toFixed(2) + '万';
  if (a >= 1000) return (n / 1000).toFixed(1) + '千';
  return n.toFixed(0);
}

// 四象限归因: 横轴=时段涨跌%, 纵轴=持仓净变动(手), 点大小=强度
// 右上=增仓上涨(多头推进) / 右下=减仓上涨(空头回补, 衰竭) / 左上=增仓下跌(空头推进) / 左下=减仓下跌(多头离场)
function burstQuadSvg(segments) {
  const narrow = (typeof window !== 'undefined' && window.innerWidth <= 640);
  const W = narrow ? 400 : 860;
  const H = 232, PAD_L = narrow ? 46 : 58, PAD_R = 14, PAD_T = 20, PAD_B = 40;
  const plotW = W - PAD_L - PAD_R, plotH = H - PAD_T - PAD_B;
  const segs = segments || [];
  if (!segs.length) return '';
  const xMax = Math.max(1, ...segs.map(s => Math.abs(Number(s.pct) || 0))) * 1.18;
  const yMax = Math.max(1, ...segs.map(s => Math.abs(Number(s.hold_chg) || 0))) * 1.18;
  const xOf = v => PAD_L + (v + xMax) / (2 * xMax) * plotW;
  const yOf = v => PAD_T + (yMax - v) / (2 * yMax) * plotH;
  const cx0 = xOf(0), cy0 = yOf(0);
  const fs = narrow ? 7.4 : 9;
  const areaTR = `<rect class="quad-area" data-quad="long_push" x="${cx0.toFixed(1)}" y="${PAD_T}" width="${(PAD_L + plotW - cx0).toFixed(1)}" height="${(cy0 - PAD_T).toFixed(1)}" fill="rgba(255,91,110,.05)"/>`;
  const areaBR = `<rect class="quad-area" data-quad="short_cover" x="${cx0.toFixed(1)}" y="${cy0.toFixed(1)}" width="${(PAD_L + plotW - cx0).toFixed(1)}" height="${(PAD_T + plotH - cy0).toFixed(1)}" fill="rgba(251,191,36,.045)"/>`;
  const areaTL = `<rect class="quad-area" data-quad="short_push" x="${PAD_L}" y="${PAD_T}" width="${(cx0 - PAD_L).toFixed(1)}" height="${(cy0 - PAD_T).toFixed(1)}" fill="rgba(46,230,168,.05)"/>`;
  const areaBL = `<rect class="quad-area" data-quad="long_exit" x="${PAD_L}" y="${cy0.toFixed(1)}" width="${(cx0 - PAD_L).toFixed(1)}" height="${(PAD_T + plotH - cy0).toFixed(1)}" fill="rgba(167,139,250,.05)"/>`;
  // 坐标轴: 十字零轴 + 刻度值。横轴=时段涨跌%, 纵轴=持仓净变动(手)
  const axes = `<line x1="${cx0.toFixed(1)}" y1="${PAD_T}" x2="${cx0.toFixed(1)}" y2="${PAD_T + plotH}" stroke="rgba(148,163,184,.42)" stroke-width="1"/>`
    + `<line x1="${PAD_L}" y1="${cy0.toFixed(1)}" x2="${PAD_L + plotW}" y2="${cy0.toFixed(1)}" stroke="rgba(148,163,184,.42)" stroke-width="1"/>`;
  let ticks = '';
  // 横轴刻度: 左(-xMax) / 中(0) / 右(+xMax), 底部标注
  [
    { v: -xMax, x: PAD_L, a: 'start' },
    { v: 0, x: cx0, a: 'middle' },
    { v: xMax, x: PAD_L + plotW, a: 'end' },
  ].forEach(t => {
    ticks += `<line x1="${t.x.toFixed(1)}" y1="${(PAD_T + plotH).toFixed(1)}" x2="${t.x.toFixed(1)}" y2="${(PAD_T + plotH + 3).toFixed(1)}" stroke="rgba(148,163,184,.5)" stroke-width=".8"/>`;
    ticks += `<text x="${t.x.toFixed(1)}" y="${(PAD_T + plotH + 13).toFixed(1)}" text-anchor="${t.a}" font-size="${fs - 0.5}" fill="#93a4c4">${t.v > 0 ? '+' : ''}${t.v.toFixed(1)}%</text>`;
  });
  // 纵轴刻度: 上(+yMax) / 中(0) / 下(-yMax), 左侧标注(换算成万手)
  const fmtAxisHands = v => (Math.abs(v) >= 10000 ? (v / 10000).toFixed(1) + '万' : Math.round(v).toFixed(0));
  [
    { v: yMax, y: PAD_T, a: 'middle' },
    { v: 0, y: cy0, a: 'middle' },
    { v: -yMax, y: PAD_T + plotH, a: 'middle' },
  ].forEach(t => {
    ticks += `<line x1="${(PAD_L - 3).toFixed(1)}" y1="${t.y.toFixed(1)}" x2="${PAD_L}" y2="${t.y.toFixed(1)}" stroke="rgba(148,163,184,.5)" stroke-width=".8"/>`;
    ticks += `<text x="${(PAD_L - 5).toFixed(1)}" y="${(t.y + 3).toFixed(1)}" text-anchor="end" font-size="${fs - 0.5}" fill="#93a4c4">${t.v > 0 ? '+' : ''}${fmtAxisHands(t.v)}</text>`;
  });
  // 轴标题: 明确每轴含义
  const axisTitles = `<text x="${(PAD_L + plotW / 2).toFixed(1)}" y="${(H - 4).toFixed(1)}" text-anchor="middle" font-size="${fs}" fill="#7c8db0">→ 时段涨跌 %</text>`
    + `<text x="10" y="${(PAD_T + plotH / 2).toFixed(1)}" text-anchor="middle" font-size="${fs}" fill="#7c8db0" transform="rotate(-90 10 ${(PAD_T + plotH / 2).toFixed(1)})">持仓净变动(手) →</text>`;
  const qTxt = (x, y, anchor, col, txt, quad) => `<text class="quad-qtxt" data-quad="${quad}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" text-anchor="${anchor}" font-size="${fs}" fill="${col}" opacity=".92" paint-order="stroke" stroke="#070b14" stroke-width="3" stroke-opacity=".85">${txt}</text>`;
  const qLabels = qTxt(PAD_L + plotW - 3, PAD_T + 11, 'end', '#ff9ba7', '增仓上涨·多头推进', 'long_push')
    + qTxt(PAD_L + plotW - 3, PAD_T + plotH - 5, 'end', '#fbbf24', '减仓上涨·空头回补(衰竭)', 'short_cover')
    + qTxt(PAD_L + 3, PAD_T + 11, 'start', '#7ee6c0', '增仓下跌·空头推进', 'short_push')
    + qTxt(PAD_L + 3, PAD_T + plotH - 5, 'start', '#c4b5fd', '减仓下跌·多头离场', 'long_exit');
  let pts = '';
  segs.forEach((s, i) => {
    const vx = Number(s.pct) || 0, vy = Number(s.hold_chg) || 0;
    const cx = xOf(vx), cy = yOf(vy);
    const r = Math.min(7.5, 3 + Math.max(0, (Number(s.score) - 58)) / 40 * 4);
    const col = s.direction === '上涨' ? '#ff5b6e' : '#2ee6a8';
    const tip = `#${i + 1} ${String(s.start_time || '').slice(5, 16)} ${s.direction} · ${s.main_type} · ${s.quad_cn}(${s.quad_note}) · 强度 ${s.score}(${s.level}) · 涨跌 ${s.pct >= 0 ? '+' : ''}${s.pct}% · Δ持仓 ${_fmtHands(vy)}手 · 位置 ${s.price_pos_cn}${Math.round(s.price_pos)}%`;
    // 时段标签: 点旁标 MM-DD HH:MM, 让每个点可直接读出属于哪个时段(点编号=下表序号)
    const tm = String(s.start_time || '').slice(5, 16);
    const labelRight = cx < PAD_L + plotW - 46;
    const lx = labelRight ? (cx + r + 2) : (cx - r - 2);
    const la = labelRight ? 'start' : 'end';
    pts += `<circle class="quad-pt" data-i="${i}" data-r="${r.toFixed(1)}" data-quad="${s.quad || ''}" cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${r.toFixed(1)}" fill="${col}" fill-opacity=".82" stroke="#0b1220" stroke-width=".9"><title>${_hesc(tip)}</title></circle>`;
    if (segs.length <= 9 || s.level === '强') {
      pts += `<text x="${lx.toFixed(1)}" y="${(cy - r - 1).toFixed(1)}" text-anchor="${la}" font-size="${fs - 1}" fill="#93a4c4" pointer-events="none">${i + 1}·${tm}</text>`;
    }
  });
  return `<svg class="burst-quad-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${areaTL}${areaTR}${areaBL}${areaBR}${axes}${ticks}${axisTitles}${pts}${qLabels}</svg>`;
}

function renderBurst(d) {
  const body = $('burstBody'), sub = $('burstSub');
  if (!d || !d.available) {
    body.innerHTML = `<div class="empty-hint">${(d && d.reason) || '暂无足够数据识别突变'}</div>`;
    if (sub) sub.textContent = '';
    setChip('burstChip', '', 'flat');
    return;
  }
  const s = d.summary || {};
  const th = (d.params && d.params.threshold) || 58;
  window.__burstThreshold = th;
  if (sub) sub.textContent = `${d.period === 'daily' ? '日线' : d.period + '分钟'} · ${d.bars_used} 根 · ${s.count || 0} 个突变时段`;
  const segs = d.segments || [];
  if ((s.count || 0) === 0) setChip('burstChip', '无突变', 'flat');
  else if (s.recent_dir === '上涨') setChip('burstChip', `${s.count}处 · 近3段偏多`, 'up');
  else if (s.recent_dir === '下跌') setChip('burstChip', `${s.count}处 · 近3段偏空`, 'down');
  else if (s.recent_dir === '分歧') setChip('burstChip', `${s.count}处 · 近3段多空交替`, 'warn');
  else setChip('burstChip', `${s.count}处`, 'flat');

  const divEvents = (d.divergence && d.divergence.events) || [];
  const divN = { top: 0, bottom: 0 };
  divEvents.forEach(e => { if (divN[e.kind] != null) divN[e.kind]++; });
  const { svg, legend, geom } = burstChartSvg(d.series || [], segs, divEvents);
  state.burstGeom = geom;  // 触控命中用
  state.burstOutcomeCounts = segs.reduce((a, x) => { const k = x.outcome || 'pending'; a[k] = (a[k] || 0) + 1; return a; }, {});
  const outCounts = state.burstOutcomeCounts;

  // 时段明细表(按时间顺序, 编号与图上三角对应)
  const typeCls = { '放量': 'bt-vol', '急波动': 'bt-range', '增仓': 'bt-oi', '减仓': 'bt-oi', '增/减仓': 'bt-oi' };
  const typeClsOf = (t) => typeCls[t] || typeCls[String(t || '').split('·')[0]] || '';
  const OC_TXT = { continue: '延续', fade: '衰竭', reverse: '反向', sweep: '扫流动性', pending: '未确认' };
  const OC_CLS = { continue: 'oc-cont', fade: 'oc-fade', reverse: 'oc-rev', sweep: 'oc-sweep', pending: 'oc-pend' };
  const rows = segs.map((seg, i) => {
    const flags = seg.flags || [];
    const flagsHtml = flags.map(f => `<em class="burst-flag" title="${_hesc(f.tip)}（可信度×${f.decay}）">⚠${_hesc(f.label)}</em>`).join('');
    const posCls = seg.price_pos < 25 ? 'low' : (seg.price_pos >= 75 ? 'high' : '');
    const oiCls = seg.oi_dir === '增仓' ? 'add' : (seg.oi_dir === '减仓' ? 'cut' : '');
    const typeFull = seg.main_type_full || seg.main_type;
    const oiTxt = `Δ ${_fmtHands(seg.hold_chg)}`;  // 增减已在类型/颜色表达, 这里只给净变动数值
    const stateTip = `主导类型=${seg.main_type}（峰值K线量/振幅/仓偏离常态最大的维度）· 本段持仓净变动 ${seg.oi_dir} ${_fmtHands(seg.hold_chg)} 手（${seg.hold_chg_pct > 0 ? '+' : ''}${seg.hold_chg_pct}%）· ${seg.quad_cn}：${seg.quad_note}`;
    const ocName = OC_TXT[seg.outcome] || '未确认';
    const ocCls = OC_CLS[seg.outcome] || 'oc-pend';
    const outTitle = (seg.outcome_note || '') + (seg.exhaustion != null ? ` · 衰竭分 ${seg.exhaustion}（${seg.exhaustion_level}）` : '');
    const outHtml = `<em class="burst-out ${ocCls}" title="${_hesc(outTitle)}">后续·${ocName}</em>`;
    const rowTitle = `${seg.reading} · 本周期分位 P${seg.score_pctile ?? '—'} · 后续：${seg.outcome_note || '未确认'}`
      + (seg.exhaustion != null ? ` · 衰竭分 ${seg.exhaustion}（${seg.exhaustion_level}）` : '')
      + (flags.length ? ` · 原始强度 ${seg.score} × 遮罩 ${seg.decay} = 可信 ${seg.trust_score}` : '');
    return `<div class="burst-row${seg.weekend_gap ? ' is-weekend' : ''}" data-i="${i}" data-out="${seg.outcome || 'pending'}" data-dir="${seg.direction || ''}" data-quad="${seg.quad || ''}" data-time="${seg.start_time}" data-score="${seg.score}" data-pos="${seg.price_pos}" data-mask="${flags.length ? 'yes' : 'no'}" title="${_hesc(rowTitle)}">
      <span class="burst-idx">${i + 1}</span>
      <span class="burst-time">${seg.start_time.slice(5, 16)}${seg.bars > 1 ? '<small>→ ' + (seg.end_time.length > 10 ? seg.end_time.slice(11, 16) : seg.end_time.slice(5, 10)) + ' · ' + seg.bars + '根</small>' : ''}</span>
      <span class="burst-dir ${seg.direction === '上涨' ? 'up' : 'down'}">${seg.direction}</span>
      <span class="burst-state" title="${_hesc(stateTip)}"><span class="burst-state-main"><em class="burst-type ${typeClsOf(typeFull)}">${typeFull}</em><small class="burst-oi ${oiCls}">${oiTxt}</small></span><span class="burst-tagline">${outHtml}${flagsHtml}</span></span>
      <span class="burst-score ${seg.level === '强' ? 'lv3' : seg.level === '中' ? 'lv2' : 'lv1'}">${seg.score}<small>${seg.level}</small>${flags.length ? `<em class="burst-trust">可信 ${seg.trust_score}</em>` : ''}</span>
      <span class="burst-pos-cell ${posCls}" title="收盘价在近120根区间的分位；距MA20 ${seg.ma20_dist == null ? '—' : (seg.ma20_dist > 0 ? '+' : '') + seg.ma20_dist + '%'}">${seg.price_pos_cn}<small>${Math.round(seg.price_pos)}%</small></span>
      <span class="burst-pct ${seg.pct >= 0 ? 'pos' : 'neg'}">${seg.pct > 0 ? '+' : ''}${seg.pct}%</span>
    </div>`;
  }).join('');

  // 四象限散点
  const quadSvg = segs.length ? burstQuadSvg(segs) : '';
  const qd = s.quads || {};
  const QUADS = [
    ['long_push', '增仓上涨', 'bq-lp'],
    ['short_cover', '减仓上涨', 'bq-sc'],
    ['short_push', '增仓下跌', 'bq-sp'],
    ['long_exit', '减仓下跌', 'bq-le'],
  ];
  const quadChips = QUADS.map(([qk, qn, qc]) =>
    `<button type="button" class="bq-chip ${qc}" data-quad="${qk}">${qn} <b>${qd[qk] || 0}</b></button>`).join('');
  const quadBlock = segs.length ? `<div class="burst-sec">
      <div class="burst-sec-title">四象限归因 <span>横轴=时段涨跌% · 纵轴=持仓净变动(手) · 点大小=强度 · 点旁标「序号·时段」 · 悬停看明细</span></div>
      <div class="burst-quad-wrap">${quadSvg}</div>
      <div class="burst-quad-count">${quadChips}<button type="button" class="bf-clear bq-clear" id="quadFilterClear">清除</button><span class="bq-hint">点象限/数字筛象限 · 点气泡/表格行定位单条</span></div>
    </div>` : '';

  // 衰竭检测(量价仓背离): 卡片与柱状图顶/底背离标记一一对应, 点击可 toggle
  const div = d.divergence || {};
  let divHtml = '';
  if (div.available) {
    const items = divEvents.length ? divEvents.map((e, j) => `<div class="div-item ${e.kind}${e.strong ? ' strong' : ''}" data-div="${e.kind}" data-di="${j}" title="点击在柱状图上定位该背离">
        <div class="div-head">
          <em class="div-tag ${e.kind}">${e.kind_cn}${e.strong ? ' · 强衰竭' : ''}</em>
          <span class="div-time">${String(e.p1_time || '').slice(5, 16)} → ${String(e.p2_time || '').slice(5, 16)}</span>
          <span class="div-px">${e.p1_price} → <b>${e.p2_price}</b></span>
        </div>
        <div class="div-reason">${_hesc(e.reason)}</div>
        <div class="div-note">${_hesc(e.note)}</div>
      </div>`).join('') : '<div class="burst-sub-loading">当前周期未识别到明显的量价仓背离</div>';
    divHtml = `<div class="burst-sec">
        <div class="burst-sec-title">衰竭检测 · 量价仓背离 <span>价格新高/新低，但窗口量能或持仓变动跟不上 · 对应柱状图「顶/底」标记，可点筛选</span></div>
        ${items}
        <div class="burst-sec-note">⚠ ${_hesc(div.note || '')}</div>
      </div>`;
  }

  // 后续验证: 历史上这些突变之后有没有走出来(分布 + 强/弱对照)
  const v = d.validation || {};
  let validHtml = '';
  if (v.horizon != null) {
    const a = v.all || {}, st = v.strong || {}, wk = v.weak || {};
    const rate = x => (x == null ? '—' : x + '%');
    const tri = o => {
      const c = o.counts || {};
      return `延续 ${c.continue || 0} · 衰竭 ${c.fade || 0} · 反向 ${c.reverse || 0} · 扫回流 ${c.sweep || 0}`;
    };
    validHtml = `<div class="burst-sec burst-valid">
      <div class="burst-sec-title">后续验证 <span>每次突变后观察 ${v.horizon} 根K线，看这次异常有没有走出来</span></div>
      <div class="valid-rates">
        <span>已确认 <b>${a.confirmed ?? 0}</b> 条</span>
        <span>延续率 <b>${rate(a.continue_rate)}</b></span>
        <span>反向率 <b>${rate(a.reverse_rate)}</b></span>
        <span>平均顺向 +${a.avg_fav ?? '—'}% / 逆向 -${a.avg_adv ?? '—'}%</span>
      </div>
      <div class="valid-cmp">
        <span><b>强突变 ≥78</b>（${st.n || 0}条）：${tri(st)}</span>
        <span><b>中弱 58~77</b>（${wk.n || 0}条）：${tri(wk)}</span>
      </div>
      <div class="burst-sec-note">这只是对已发生K线的客观描述，用来校准“强≠一定延续、强≠一定反向”，不是对下一次的预测。</div>
    </div>`;
  }

  // 端倪提示
  const sigs = d.signals || [];
  const sigHtml = sigs.length ? `<div class="burst-sec burst-sigs">
      <div class="burst-sec-title">端倪提示 <span>从突变序列里提炼的形态 · 只提示复核，不是买卖信号</span></div>
      ${sigs.map(g => `<div class="sig-item ${g.tone || ''}">
        <div class="sig-head"><em>${_hesc(g.title)}</em><span>${String(g.time || '').slice(5, 16)}${g.direction ? ' · ' + g.direction : ''}</span></div>
        <div class="sig-desc">${_hesc(g.desc || '')}</div>
      </div>`).join('')}
      <div class="burst-sec-note">“三鼓而竭/高潮后反向/强后无继”都只是值得复核的端倪，需结合位置、遮罩与价格确认，不能单独当进出场依据。</div>
    </div>` : '';

  const wgCount = s.weekend_gap_count || 0;
  const wkTip = (s.max_score_raw != null && s.max_score_raw > s.max_score)
    ? `实体峰值 ${s.max_score}（含周末缺口的原始峰值为 ${s.max_score_raw}）` : `剔除周末缺口段后的实体突变峰值`;
  const calCtx = d.calendar_ctx || {};
  const maskedN = segs.filter(sg => (sg.flags || []).length).length;
  const unmaskedN = segs.length - maskedN;
  const maskLine = (s.flagged ? `<div class="burst-mask-line">⚠ 特殊日遮罩：${s.flagged} 条信号已打折（周末缺口/跳空/夜盘首根/疑似停板/长假前1~2日/长假后首日/交割月制度日/移仓换月）——真突变、假信号，可信度 = 原始强度 × 遮罩系数；其中移仓换月=主力连续合约持仓单根跳变≥12%而价格不联动，属合约切换口径断层、非真实资金异动</div>` : '');
  // 交易日历状态: 节前/制度日命中数 + 主力连续留空说明
  const calBits = [];
  if (calCtx.pre_holiday) calBits.push(`节前1~2日 ${calCtx.pre_holiday} 天`);
  if (calCtx.delivery_rule) calBits.push(`制度日 ${calCtx.delivery_rule} 天`);
  const calLine = (calBits.length || calCtx.continuous_note)
    ? `<div class="burst-cal-line">🗓 交易日历：${calBits.length ? calBits.join(' · ') : '本窗口未命中节前/制度日'}${calCtx.continuous_note ? ' · ' + _hesc(calCtx.continuous_note) : ''}${calCtx.delivery_txt ? ' · ' + _hesc(calCtx.delivery_txt) : ''}</div>`
    : '';

  body.innerHTML = `
    <div class="burst-top">
      <div class="burst-stat"><b>${s.count || 0}</b><span>突变时段</span></div>
      <div class="burst-stat"><b class="b-strong">${s.strong || 0}</b><span>强突变</span></div>
      <div class="burst-stat" title="${_hesc(wkTip)}"><b>${s.max_score ?? '—'}</b><span>实体峰值</span></div>
      <div class="burst-stat"><b>${s.top_type || '—'}</b><span>主导类型</span></div>
      <div class="burst-stat"><b>${s.latest ? s.latest.slice(5, 16) : '—'}</b><span>最近突变</span></div>
    </div>
    ${wgCount ? `<div class="burst-weekend-line">🗓 周末缺口 <b>${wgCount}</b> 处已单列（周五夜盘/周一开盘的量能虚高不并入实体峰值，避免霸榜）</div>` : ''}
    <div class="burst-chart" id="burstChartWrap">${svg}<div class="burst-tip" id="burstTip" hidden></div><div class="burst-legend">${legend}</div>
      <div class="burst-pos-note">位置(低位/中低/中位/中高/偏高)=收盘价在近120根K线高低区间的分位，0=区间底、100=区间顶(相对位置，非绝对价格)：&lt;25低位 · 25~40中低 · 40~60中位 · 60~75中高 · ≥75偏高</div>
      <div class="burst-filter-bar" id="burstFilterBar"><span class="bf-label">点状态/背离/遮罩筛选</span>${['continue','fade','reverse','sweep','pending'].map(k => `<button type="button" class="bf-chip ${OC_CLS[k]}" data-out="${k}">${OC_TXT[k]} <b>${outCounts[k] || 0}</b></button>`).join('')}${(divN.top || divN.bottom) ? '<span class="bf-sep"></span>' : ''}${divN.top ? `<button type="button" class="bf-chip bf-div-top" data-div="top">顶背离 <b>${divN.top}</b></button>` : ''}${divN.bottom ? `<button type="button" class="bf-chip bf-div-bottom" data-div="bottom">底背离 <b>${divN.bottom}</b></button>` : ''}<span class="bf-sep"></span><button type="button" class="bf-chip bf-mask-yes" data-mask="yes">已遮罩 <b>${maskedN}</b></button><button type="button" class="bf-chip bf-mask-no" data-mask="no">未遮罩 <b>${unmaskedN}</b></button><button type="button" class="bf-clear" id="burstFilterClear">清除</button></div>
    </div>
    ${validHtml}
    ${sigHtml}
    ${quadBlock}
    ${maskLine}
    ${calLine}
    ${rows ? `<div class="burst-table" id="burstTable">
      <div class="burst-th"><span>#</span><button type="button" class="burst-sort" data-sort="time">时间<i class="sort-ar"></i></button><span>方向</span><span>量仓</span><button type="button" class="burst-sort" data-sort="score">强度<i class="sort-ar"></i></button><button type="button" class="burst-sort" data-sort="pos">位置<i class="sort-ar"></i></button><span>涨跌</span></div>
      ${rows}
    </div>` : '<div class="burst-none">当前周期未检测到突变时段（量价仓均处常态）</div>'}
    ${divHtml}`;

  // ---- 表头排序: 时间/强度/位置 三选一, 升/降序 toggle; 只重排明细表 DOM, 原始编号(data-i)与图上三角/气泡始终对应 ----
  state.burstSort = state.burstSort || { key: null, dir: 'desc' };
  const _applyBurstSort = () => {
    const tbl = $('burstTable');
    if (!tbl) return;
    const rowsEls = Array.from(tbl.querySelectorAll('.burst-row'));
    const st = state.burstSort;
    if (st.key) {
      const keyMap = { time: 'time', score: 'score', pos: 'pos' };
      const attr = keyMap[st.key] || 'time';
      const sign = st.dir === 'asc' ? 1 : -1;
      rowsEls.sort((a, b) => {
        const va = attr === 'time' ? a.dataset.time : Number(a.dataset[attr]);
        const vb = attr === 'time' ? b.dataset.time : Number(b.dataset[attr]);
        const c = attr === 'time' ? String(va).localeCompare(String(vb)) : (va - vb);
        return c * sign || Number(a.dataset.i) - Number(b.dataset.i);
      });
      rowsEls.forEach(r => tbl.appendChild(r));
    }
    body.querySelectorAll('.burst-sort').forEach(b => {
      const on = b.dataset.sort === st.key;
      b.classList.toggle('on', on);
      b.querySelector('.sort-ar').textContent = on ? (st.dir === 'asc' ? '▲' : '▼') : '⇅';
    });
  };
  body.querySelectorAll('.burst-sort').forEach(b => b.addEventListener('click', () => {
    const k = b.dataset.sort;
    const st = state.burstSort;
    if (st.key === k) st.dir = st.dir === 'asc' ? 'desc' : 'asc';
    else { st.key = k; st.dir = (k === 'time') ? 'asc' : 'desc'; }
    _applyBurstSort();
  }));
  _applyBurstSort();

  // ---- 统一筛选(toggle): 状态/方向/四象限/单条序号/顶底背离/是否遮罩 六选一且互斥, 整块共用同一套高亮逻辑 ----
  // 作用范围: 柱状图(柱体+三角标记+方向图例)、四象限(区域/标签/散点/统计chip)、明细表行
  // 点表格行/气泡 = 定位单个时段(只突出对应气泡, 不突出象限); 点象限/数字 = 按象限筛选
  state.burstFilter = { out: null, dir: null, quad: null, idx: null, div: null, mask: null };
  const _seriesIdx = t => (d.series || []).findIndex(s => s.time === String(t || '').slice(0, 19));
  const _divRanges = divEvents.map((e, j) => ({
    j, kind: e.kind,
    a: e.p1_i != null ? e.p1_i : _seriesIdx(e.p1_time),
    b: e.p2_i != null ? e.p2_i : _seriesIdx(e.p2_time),
  })).filter(r => r.a >= 0 && r.b >= 0);
  const _segDivKinds = seg => {
    if (!seg) return new Set();
    const a = _seriesIdx(seg.start_time), b = _seriesIdx(seg.end_time);
    const sa = a >= 0 ? a : 0, sb = b >= 0 ? b : (d.series || []).length - 1;
    const kinds = new Set();
    _divRanges.forEach(r => { if (Math.min(r.a, r.b) <= sb && Math.max(r.a, r.b) >= sa) kinds.add(r.kind); });
    return kinds;
  };
  const _seriesDivKinds = i => {
    const kinds = new Set();
    _divRanges.forEach(r => { if (i >= Math.min(r.a, r.b) && i <= Math.max(r.a, r.b)) kinds.add(r.kind); });
    return kinds;
  };
  const _segMask = seg => ((seg && seg.flags && seg.flags.length) ? 'yes' : 'no');
  const applyBurstFilter = () => {
    const f = state.burstFilter;
    const idxMode = f.idx != null, divMode = f.div != null, quadMode = !!f.quad, maskMode = !!f.mask;
    const active = !!(f.out || f.dir || quadMode || idxMode || divMode || maskMode);
    const match = (out, dir, quad, idx, divKinds, mask) => {
      if (idxMode) return idx === f.idx;
      if (divMode) return !!(divKinds && divKinds.has(f.div));
      if (maskMode) return mask === f.mask;
      return (!f.out || out === f.out) && (!f.dir || dir === f.dir) && (!quadMode || quad === f.quad);
    };
    const matchSeg = (seg, i) => match(seg.outcome || 'pending', seg.direction || '', seg.quad || '', i, _segDivKinds(seg), _segMask(seg));

    // 控件自身选中态
    body.querySelectorAll('.bf-chip').forEach(b => b.classList.toggle('on',
      !!(b.dataset.out && b.dataset.out === f.out) || !!(b.dataset.div && b.dataset.div === f.div)
      || !!(b.dataset.mask && b.dataset.mask === f.mask)));
    body.querySelectorAll('.burst-lg[data-filter-dir]').forEach(l => l.classList.toggle('on', l.dataset.filterDir === f.dir));
    body.querySelectorAll('.burst-lg[data-filter-div]').forEach(l => l.classList.toggle('on', l.dataset.filterDiv === f.div));
    body.querySelectorAll('.bq-chip[data-quad]').forEach(b => b.classList.toggle('on', b.dataset.quad === f.quad));
    // 象限区域/标签仅在按象限筛选时突出; 单条定位或背离筛选时保持中性, 不突出某一象限
    body.querySelectorAll('.quad-area[data-quad], .quad-qtxt[data-quad]').forEach(el => {
      const on = quadMode && f.quad === el.dataset.quad;
      el.classList.toggle('on', on);
      el.classList.toggle('dim', quadMode && !on);
    });

    // 明细表行
    body.querySelectorAll('.burst-row').forEach(r => {
      const i = Number(r.dataset.i);
      const ok = matchSeg(segs[i], i);
      r.classList.toggle('dim', active && !ok);
      r.classList.toggle('hl', active && ok);
    });
    // 四象限散点: 单条定位时放大对应气泡并加光晕, 其余弱化
    body.querySelectorAll('.quad-pt').forEach(pt => {
      const i = Number(pt.dataset.i);
      const seg = segs[i];
      const ok = !seg || matchSeg(seg, i);
      pt.classList.toggle('dim', active && !ok);
      pt.classList.toggle('hl', active && ok);
      const baseR = pt.dataset.r || pt.getAttribute('r');
      pt.setAttribute('r', idxMode && ok ? (Number(baseR) + 3).toFixed(1) : baseR);
    });
    // 柱图顶部三角标记与编号
    body.querySelectorAll('.burst-band').forEach(b => {
      const i = Number(b.dataset.i);
      const ok = matchSeg(segs[i], i);
      b.classList.toggle('dim', active && !ok);
      b.classList.toggle('hl', active && ok && (idxMode || divMode || maskMode));
      b.style.opacity = (active && !ok) ? '.12' : '';
      if (b.tagName.toLowerCase() === 'text') b.style.fontSize = (active && ok && idxMode) ? '12' : '';
    });
    // 柱图柱体(背离筛选按背离区间命中, 其余由所在时段反查突变段)
    body.querySelectorAll('.burst-bar').forEach((b, i) => {
      const seg = segs.find(sg => seriesTimeInSeg(d.series, i, sg));
      const ok = divMode ? _seriesDivKinds(i).has(f.div) : (!seg || matchSeg(seg, segs.indexOf(seg)));
      b.style.opacity = (active && !ok) ? '.15' : '';
    });
    // 柱图背离标记与下方背离卡片: 按顶/底背离 toggle, 其它筛选按背离区间内是否有命中段联动
    const divRangeOk = r => {
      if (!active) return true;
      if (divMode) return r && r.kind === f.div;
      return !!(r && segs.some((sg, i) => i >= Math.min(r.a, r.b) && i <= Math.max(r.a, r.b) && matchSeg(sg, i)));
    };
    body.querySelectorAll('.div-mark, .div-link, .div-mark-lbl, .div-item').forEach(el => {
      const r = _divRanges[Number(el.dataset.di)];
      const ok = divRangeOk(r);
      el.classList.toggle('dim', active && !ok);
      el.classList.toggle('hl', active && ok && (divMode || idxMode));
    });
  };
  const setBurstFilter = (kind, val) => {
    const f = state.burstFilter;
    const pick = (f[kind] === val) ? null : val;
    f.out = f.dir = f.quad = f.idx = f.div = f.mask = null;   // 六维度互斥, 避免叠加命中错乱
    f[kind] = pick;
    applyBurstFilter();
  };
  const clearBurstFilter = () => { state.burstFilter = { out: null, dir: null, quad: null, idx: null, div: null, mask: null }; applyBurstFilter(); };
  body.querySelectorAll('.bf-chip[data-out]').forEach(b => b.addEventListener('click', () => setBurstFilter('out', b.dataset.out)));
  body.querySelectorAll('.bf-chip[data-mask]').forEach(b => b.addEventListener('click', () => setBurstFilter('mask', b.dataset.mask)));
  body.querySelectorAll('.bf-chip[data-div], .burst-lg[data-filter-div], .div-mark[data-div], .div-item[data-div]').forEach(el =>
    el.addEventListener('click', () => setBurstFilter('div', el.dataset.div)));
  body.querySelectorAll('.burst-lg[data-filter-dir]').forEach(l => l.addEventListener('click', () => setBurstFilter('dir', l.dataset.filterDir)));
  body.querySelectorAll('.bq-chip[data-quad], .quad-area[data-quad], .quad-qtxt[data-quad]').forEach(el =>
    el.addEventListener('click', () => setBurstFilter('quad', el.dataset.quad)));
  body.querySelectorAll('.quad-pt[data-i]').forEach(pt =>
    pt.addEventListener('click', () => setBurstFilter('idx', Number(pt.dataset.i))));
  // 明细表行点击: 整行定位到对应气泡(不突出象限), 行内状态徽标按后续状态、方向按方向
  body.querySelectorAll('.burst-row').forEach(r => {
    r.addEventListener('click', e => {
      const oc = e.target.closest('.burst-out');
      if (oc) { setBurstFilter('out', r.dataset.out); return; }
      const dr = e.target.closest('.burst-dir');
      if (dr) { setBurstFilter('dir', r.dataset.dir); return; }
      setBurstFilter('idx', Number(r.dataset.i));
    });
  });
  ['burstFilterClear', 'quadFilterClear'].forEach(id => {
    const c = $(id); if (c) c.addEventListener('click', clearBurstFilter);
  });

  // ---- 触控/鼠标滑动: 按触点显示时段、量值、后续趋势(反转/延续) ----
  const wrap = $('burstChartWrap'), tip = $('burstTip'), svgEl = wrap && wrap.querySelector('svg.burst-svg');
  if (wrap && tip && svgEl && geom) {
    const hideTip = () => { tip.hidden = true; wrap.querySelectorAll('.burst-bar.touch-active').forEach(x => x.classList.remove('touch-active')); };
    const showAt = (clientX, clientY) => {
      const rect = svgEl.getBoundingClientRect();
      const vx = (clientX - rect.left) / rect.width * geom.W;
      let i = Math.floor((vx - geom.PAD_L) / geom.bw);
      i = Math.max(0, Math.min(geom.n - 1, i));
      const bar = wrap.querySelector(`.burst-bar[data-i="${i}"]`);
      wrap.querySelectorAll('.burst-bar.touch-active').forEach(x => x.classList.remove('touch-active'));
      if (bar) bar.classList.add('touch-active');
      const s = (d.series || [])[i];
      if (!s) return;
      const seg = segs.find(sg => seriesTimeInSeg(d.series, i, sg));
      const OC = { continue: '延续', fade: '衰竭', reverse: '反转', sweep: '扫流动性', pending: '未确认' };
      let trendTxt = '非突变时段';
      let trendCls = '';
      if (seg) {
        const oc = OC[seg.outcome || 'pending'] || '未确认';
        trendCls = seg.outcome === 'continue' ? 'up' : (seg.outcome === 'reverse' ? 'down' : '');
        trendTxt = `后续·${oc}` + (seg.fwd_fav != null ? `（顺向 +${seg.fwd_fav}% / 逆向 -${seg.fwd_adv}%）` : '');
      }
      const t = String(s.time || '').slice(5, 16);
      const dirTxt = (s.change || 0) >= 0 ? '上涨' : '下跌';
      const posTxt = seg ? `<i>位置</i><b>${seg.price_pos_cn}${Math.round(seg.price_pos)}%</b>` : '';
      tip.innerHTML = `<div class="bt-time">${t} <em class="${dirTxt === '上涨' ? 'up' : 'down'}">${dirTxt}</em></div>`
        + `<div class="bt-row"><i>强度</i><b>${s.score}</b><i>量</i><b>${s.vol_ratio ?? '—'}x</b><i>振</i><b>${s.range_ratio ?? '—'}x</b><i>仓</i><b>${s.oi_ratio ?? '—'}x</b>${posTxt}</div>`
        + `<div class="bt-trend ${trendCls}">${trendTxt}</div>`;
      tip.hidden = false;
      // 定位: 限制在图内, 手指上方显示
      const wrapRect = wrap.getBoundingClientRect();
      let left = clientX - wrapRect.left + 8;
      if (left + 190 > wrapRect.width) left = clientX - wrapRect.left - 198;
      const top = Math.max(2, clientY - wrapRect.top - 78);
      tip.style.left = Math.max(2, left) + 'px';
      tip.style.top = top + 'px';
    };
    svgEl.addEventListener('pointermove', e => { e.preventDefault(); showAt(e.clientX, e.clientY); });
    svgEl.addEventListener('pointerdown', e => { showAt(e.clientX, e.clientY); });
    svgEl.addEventListener('pointerleave', hideTip);
    svgEl.addEventListener('pointerup', e => { if (e.pointerType !== 'mouse') setTimeout(hideTip, 1600); });
    // 长按柱图时抑制系统"复制/选择"浮层与右键菜单
    const blockMenu = e => e.preventDefault();
    wrap.addEventListener('contextmenu', blockMenu);
    wrap.addEventListener('selectstart', blockMenu);
    svgEl.addEventListener('contextmenu', blockMenu);
    svgEl.addEventListener('selectstart', blockMenu);
  }
}

// 判断突变图的第 i 根K线是否落在段 sg 内
function seriesTimeInSeg(series, i, sg) {
  const t = series && series[i] && series[i].time;
  if (!t) return false;
  return t >= sg.start_time && t <= sg.end_time;
}

// ==================== 历史相似走势(形态类比) ====================
async function loadHistoryAnalog(symbol, name, refresh) {
  const body = $('historyBody');
  if (!body) return;
  body.innerHTML = '<div class="empty-hint">正在回溯近8年历史、匹配相似走势…</div>';
  try {
    const q = `symbol=${encodeURIComponent(symbol)}&name=${encodeURIComponent(name || '')}${refresh ? '&refresh=1' : ''}`;
    const res = await fetch('/api/history-analog?' + q);
    if (!res.ok) throw new Error('历史匹配失败');
    const d = await res.json();
    renderHistory(d);
  } catch (e) {
    body.innerHTML = '<div class="empty-hint">历史相似走势匹配失败，请点刷新重试</div>';
    const sub = $('historySub'); if (sub) sub.textContent = '';
    setChip('historyChip', '', 'flat');
  }
}

function renderHistory(d) {
  const body = $('historyBody'), sub = $('historySub');
  if (!d || !d.available) {
    body.innerHTML = `<div class="empty-hint">${(d && d.reason) || '暂无历史数据'}</div>`;
    if (sub) sub.textContent = '';
    setChip('historyChip', '', 'flat');
    return;
  }
  if (sub) sub.textContent = `${d.is_fallback ? '上一交易日 ' : ''}${String(d.as_of || '').slice(5)} · ${d.hist_bars} 个交易日样本 · ${d.similar.length} 个相似日`;
  const todayLabel = d.is_fallback ? `${String(d.as_of || '').slice(5)} 形态` : '今日形态';

  const q = d.query || {};
  const f = d.forward || {};
  const up3 = (f.d3 && f.d3.up_prob);
  if (up3 == null || !(d.similar || []).length) setChip('historyChip', '样本不足', 'flat');
  else if (up3 >= 60) setChip('historyChip', `后3日 ${up3}%涨`, 'up');
  else if (up3 <= 40) setChip('historyChip', `后3日 ${up3}%涨`, 'down');
  else setChip('historyChip', `后3日 ${up3}%涨`, 'warn');
  const d1 = f.d1 || {}, d2 = f.d2 || {}, d3 = f.d3 || {};

  // 今日形态标签
  const chgCls = (q.chg || 0) >= 0 ? 'up' : 'down';
  const featRow = `
    <div class="hy-feats">
      <span>涨跌 <b class="${chgCls}">${q.chg > 0 ? '+' : ''}${q.chg}%</b></span>
      <span>振幅 <b>${q.range}%</b></span>
      <span>量比 <b>${q.volr}</b></span>
      <span>实体 <b>${q.body}</b></span>
      <span>MA20偏离 <b>${q.ma20dev > 0 ? '+' : ''}${q.ma20dev}%</b></span>
      <span>近5日 <b class="${(q.mom5 || 0) >= 0 ? 'up' : 'down'}">${q.mom5 > 0 ? '+' : ''}${q.mom5}%</b></span>
      <span>20日 <b class="${(q.trend20 || 0) >= 0 ? 'up' : 'down'}">${q.trend20 > 0 ? '+' : ''}${q.trend20}%</b></span>
    </div>`;

  // 后续统计三列(1/2/3日)
  const fwdCard = (label, s) => {
    if (!s || !s.count) return `<div class="hy-fwd"><div class="hy-fwd-t">${label}</div><div class="hy-fwd-empty">样本不足</div></div>`;
    const upCls = (s.up_prob || 0) >= 50 ? 'up' : 'down';
    const warn = s.reliable ? '' : '<span class="hy-small">样本少</span>';
    return `<div class="hy-fwd">
      <div class="hy-fwd-t">${label} ${warn}</div>
      <div class="hy-fwd-prob ${upCls}">${s.up_prob}% <small>上涨概率</small></div>
      <div class="hy-fwd-nums">
        <span>平均 <b class="${s.avg >= 0 ? 'up' : 'down'}">${s.avg > 0 ? '+' : ''}${s.avg}%</b></span>
        <span>中位 <b class="${s.median >= 0 ? 'up' : 'down'}">${s.median > 0 ? '+' : ''}${s.median}%</b></span>
        <span>区间 <b>${s.worst}% ~ ${s.best}%</b></span>
      </div>
    </div>`;
  };

  // 相似日清单(点击行弹窗看该日前后K线)
  hyCtx = { symbol: d.symbol, name: d.name, similar: d.similar || [] };
  const simRows = hyCtx.similar.map((s, i) => {
    const chgC = s.chg >= 0 ? 'up' : 'down';
    const cell = v => v == null ? '—' : `<span class="${v >= 0 ? 'up' : 'down'}">${v > 0 ? '+' : ''}${v}%</span>`;
    const tShort = { up: '升', down: '降', flat: '震' }[s.trend] || '震';
    return `<div class="hy-row" data-hy-i="${i}" title="点击查看该相似日前后K线">
      <span class="hy-idx">${i + 1}</span>
      <span class="hy-date">${_hesc(s.date.slice(5))}</span>
      <span class="hy-sim">相似 ${s.similarity}</span>
      <span class="hy-pat">${_hesc(s.pattern)}</span>
      <span class="hy-trend ${s.trend || 'flat'}" title="${_hesc(s.trend_cn || '')}">${tShort}</span>
      <span class="hy-dayc ${chgC}">${s.chg > 0 ? '+' : ''}${s.chg}%</span>
      <span class="hy-fw">${cell(s.r1)}</span>
      <span class="hy-fw">${cell(s.r2)}</span>
      <span class="hy-fw">${cell(s.r3)}</span>
    </div>`;
  }).join('');

  body.innerHTML = `
    <div class="hy-today">
      <div class="hy-today-head"><span class="hy-pat-badge">${_hesc(q.pattern)}</span><span class="hy-trend-badge ${q.trend || 'flat'}">${_hesc(q.trend_cn || '')}</span><span class="hy-today-label">${_hesc(todayLabel)}</span></div>
      ${featRow}
    </div>
    <div class="hy-fwd-grid">${fwdCard('后 1 日', d1)}${fwdCard('后 2 日', d2)}${fwdCard('后 3 日', d3)}</div>
    <div class="hy-section-t">📖 相似日清单 <small>形态+趋势均相近 · 趋势一致 ${d.trend_same ?? '—'}/${hyCtx.similar.length}</small></div>
    <div class="hy-table">
      <div class="hy-th"><span>#</span><span>日期</span><span>相似度</span><span>形态</span><span>趋势</span><span>当日</span><span>+1日</span><span>+2日</span><span>+3日</span></div>
      ${simRows}
    </div>
    <div class="hy-cause"><b>历史成因</b>${_hesc(d.cause || '')}</div>
    <div class="hy-note">${_hesc(d.note || '')}</div>`;

  body.querySelectorAll('.hy-row[data-hy-i]').forEach(row => {
    row.addEventListener('click', () => {
      const i = +row.dataset.hyI;
      const s = hyCtx.similar[i];
      if (s) openSimilarDayKline(hyCtx.symbol, hyCtx.name, s);
    });
  });
}

// 相似日K线弹窗: 复用 idxModal, 数据走 /api/history-bars(该日前后日线 + 后续收益打点)
let hyCtx = null;
let hyModalChart = null;
async function openSimilarDayKline(symbol, name, s) {
  const modal = $('idxModal'); if (!modal) return;
  modal.hidden = false;
  // 从"历史相似走势"视图点进来: 显示相似日K线, 但保留"返回历史"入口
  idxHyOpen = false;
  idxView = 'simday';
  const hyBody = $('idxHyBody'); if (hyBody) { hyBody.hidden = true; hyBody.innerHTML = ''; }
  const chartBox = $('idxModalChart'); if (chartBox) chartBox.classList.remove('hidden-by-hy');
  const hyBtn2 = $('idxHyBtn'); if (hyBtn2) { hyBtn2.hidden = false; hyBtn2.classList.remove('active'); hyBtn2.textContent = '↩ 返回历史'; hyBtn2.title = '返回历史相似走势清单'; }
  $('idxModalName').textContent = `${name || symbol} · 相似日 ${s.date} K线`;
  $('idxModalIcon').textContent = '📚';
  $('idxModalMeta').innerHTML = '<span class="idx-loading">正在加载该相似日前后K线…</span>';
  $('idxModalFoot').innerHTML = '';
  if (hyModalChart) { try { hyModalChart.remove(); } catch (e) {} hyModalChart = null; }
  if (idxModalChart) { try { idxModalChart.remove(); } catch (e) {} idxModalChart = null; }
  if (signalKlineChart) { try { signalKlineChart.remove(); } catch (e) {} signalKlineChart = null; }
  try {
    const res = await fetch(`/api/history-bars?symbol=${encodeURIComponent(symbol)}&date=${encodeURIComponent(s.date)}`);
    if (!res.ok) throw new Error('请求失败');
    const d = await res.json();
    if (!d.available) { $('idxModalMeta').innerHTML = `<span class="idx-err">${escHtml(d.reason || '暂无数据')}</span>`; return; }
    const candles = (d.candles || []).map(b => ({
      time: b.time, open: +b.open, high: +b.high, low: +b.low, close: +b.close,
    })).filter(x => x.time && [x.open, x.high, x.low, x.close].every(v => isFinite(v)));
    if (!candles.length) { $('idxModalMeta').innerHTML = '<span class="idx-err">K线数据无效</span>'; return; }

    const cls = (s.chg >= 0) ? 'dir-bull' : 'dir-bear';
    const fw = d.forward || {};
    const fmt = v => v == null ? '—' : `${v > 0 ? '+' : ''}${v}%`;
    $('idxModalMeta').innerHTML =
      `<span class="idx-meta-name">📚 相似日 ${escHtml(s.date)} · ${escHtml(s.pattern || '')}</span>` +
      `<span class="idx-meta-price ${cls}">相似 ${escHtml(String(s.similarity))}</span>` +
      `<span class="idx-meta-chg ${cls}">当日 ${s.chg > 0 ? '+' : ''}${escHtml(String(s.chg))}%</span>` +
      `<span class="idx-meta-n">后1/2/3日 ${fmt(fw.r1)} / ${fmt(fw.r2)} / ${fmt(fw.r3)}</span>`;

    const box = $('idxModalChart');
    hyModalChart = createChart(box, {
      width: box.clientWidth || 640, height: Math.max(300, Math.min(460, window.innerHeight * 0.55)),
      layout: { background: { type: ColorType.Solid, color: '#0d1424' }, textColor: '#93a4c4', fontSize: 11 },
      grid: { vertLines: { color: 'rgba(99,132,196,.08)' }, horzLines: { color: 'rgba(99,132,196,.08)' } },
      rightPriceScale: { borderColor: 'rgba(99,132,196,.22)' },
      timeScale: { borderColor: 'rgba(99,132,196,.22)', timeVisible: false, rightOffset: 3, barSpacing: 9, minBarSpacing: 2 },
      crosshair: { vertLine: { color: '#58a6ff', width: 1, style: 3 }, horzLine: { color: '#58a6ff', width: 1, style: 3 } },
    });
    const isLine = d.kind === 'line';
    let series;
    if (isLine) {
      series = hyModalChart.addAreaSeries({
        lineColor: '#58a6ff', topColor: 'rgba(88,166,255,.28)', bottomColor: 'rgba(88,166,255,.01)',
        lineWidth: 2, priceLineVisible: true,
      });
      series.setData(candles.map(c => ({ time: c.time, value: c.close })));
    } else {
      series = hyModalChart.addCandlestickSeries({
        upColor: '#f85149', downColor: '#3fb950', borderVisible: false,
        wickUpColor: '#f85149', wickDownColor: '#3fb950',
      });
      series.setData(candles);
    }
    // 目标相似日打点
    const markers = [];
    if (d.target_time) {
      markers.push({ time: d.target_time, position: 'belowBar', color: '#a78bfa', shape: 'arrowUp', text: `相似日 ${escHtml(String(s.similarity))}` });
    }
    // 后续1/2/3日打点(取对应日期收盘)
    [1, 2, 3].forEach(n => {
      const dt = fw['date' + n], v = fw['r' + n];
      if (dt && v != null && candles.some(c => c.time === dt)) {
        markers.push({ time: dt, position: v >= 0 ? 'belowBar' : 'aboveBar', color: v >= 0 ? '#f85149' : '#3fb950',
          shape: v >= 0 ? 'arrowUp' : 'arrowDown', text: `+${n}日 ${fmt(v)}` });
      }
    });
    if (markers.length) series.setMarkers(markers);
    hyModalChart.timeScale().fitContent();
    $('idxModalFoot').innerHTML = isLine
      ? '<span class="idx-foot-note">仅收盘序列 · 走势面积图 · 紫箭头=相似日 · 带标签箭头=其后1/2/3日累计涨跌 · 拖动/滚轮查看</span>'
      : '<span class="idx-foot-note">红涨绿跌 · 日K线 · 紫箭头=相似日 · 带标签箭头=其后1/2/3日累计涨跌（相对相似日收盘） · 拖动/滚轮查看</span>';
    requestAnimationFrame(() => { if (hyModalChart) hyModalChart.timeScale().fitContent(); });
  } catch (e) {
    $('idxModalMeta').innerHTML = `<span class="idx-err">加载失败: ${escHtml(e.message || '网络错误')}</span>`;
  }
}

// ==================== 今日走势复盘(逐段归因) ====================
async function loadIntradayReview(symbol, name, refresh) {
  const body = $('intradayBody');
  if (!body) return;
  body.innerHTML = '<div class="empty-hint">正在汇总今日走势并匹配消息/外盘/资金…</div>';
  try {
    const q = `symbol=${encodeURIComponent(symbol)}&name=${encodeURIComponent(name || '')}${refresh ? '&refresh=1' : ''}`;
    const res = await fetch('/api/intraday-review?' + q);
    if (!res.ok) throw new Error('复盘失败');
    const d = await res.json();
    renderIntraday(d);
  } catch (e) {
    body.innerHTML = '<div class="empty-hint">今日走势复盘失败，请点刷新重试</div>';
    const sub = $('intradaySub'); if (sub) sub.textContent = '';
    setChip('intradayChip', '', 'flat');
  }
}

const ITD_CAUSE_CLS = {
  news: 'itd-news', macro: 'itd-macro', external: 'itd-ext',
  tech: 'itd-tech', flow: 'itd-flow', none: 'itd-none',
};
const ITD_EVT_CLS = { news: 'ev-news', macro: 'ev-macro', external: 'ev-ext', tech: 'ev-tech', flow: 'ev-flow' };

function itdSparkline(segments) {
  // 用各段起止价串成一条时间走势线, 标注方向色
  if (!segments || !segments.length) return '';
  const W = 640, H = 120, PAD = 12;
  const prices = [];
  segments.forEach((s, i) => {
    if (i === 0) prices.push(s.start_price);
    prices.push(s.end_price);
  });
  let lo = Math.min(...prices), hi = Math.max(...prices);
  if (hi === lo) { hi = lo * 1.001 + 1; lo = lo * 0.999 - 1; }
  const rng = hi - lo;
  const yOf = p => PAD + (1 - (p - lo) / rng) * (H - 2 * PAD);
  const n = prices.length;
  const xOf = i => PAD + (i / Math.max(1, n - 1)) * (W - 2 * PAD);
  let paths = '';
  // 逐段画(上涨红/下跌绿), 中国习惯
  for (let i = 0; i < segments.length; i++) {
    const s = segments[i];
    const x1 = xOf(i), x2 = xOf(i + 1), y1 = yOf(i === 0 ? s.start_price : segments[i - 1].end_price), y2 = yOf(s.end_price);
    const col = s.direction === 'up' ? '#ff5b6e' : '#2ee6a8';
    paths += `<line class="itd-sp-el" data-i="${i}" x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${col}" stroke-width="2.4" stroke-linecap="round"/>`;
    // 段编号圆点
    paths += `<circle class="itd-sp-el" data-i="${i}" cx="${x2.toFixed(1)}" cy="${y2.toFixed(1)}" r="7" fill="${col}" opacity="0.9"/>`;
    paths += `<text class="itd-sp-el" data-i="${i}" x="${x2.toFixed(1)}" y="${(y2 + 3).toFixed(1)}" text-anchor="middle" font-size="9" fill="#0b1220" font-weight="700">${i + 1}</text>`;
  }
  return `<svg class="itd-spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${paths}</svg>`;
}

// 分时均价（白线=价格 / 黄线=当日成交量加权均价）+ 尾盘缩量拉抬提示
function vwapHtml(v) {
  if (!v || !v.available) return '';
  const cls = v.level === 'suspicious' ? 'vwap-suspicious' : v.level === 'thin' ? 'vwap-thin' : 'vwap-normal';
  const W = 340, H = 82, padX = 10;
  const lo = Number(v.low), hi = Number(v.high), vw = Number(v.vwap), last = Number(v.last), ts = Number(v.tail_start);
  const span = Math.max(1e-9, hi - lo);
  const yOf = p => 19 + Math.max(0, Math.min(1, (hi - p) / span)) * 38;
  const yw = yOf(vw), yl = yOf(last), yt = yOf(ts);
  const up = Number(v.vs_vwap_pct) >= 0;
  const col = up ? '#ff7b72' : '#34d399';
  const close = Math.abs(yl - yw) < 13;
  const ywLab = yw > 50 ? yw - 5 : yw + 11;
  const ylLab = yl < 26 ? yl + 12 : (close ? yl + 12 : yl - 5);
  const svg = `<svg class="vwap-map" viewBox="0 0 ${W} ${H}" role="img" aria-label="分时白线黄线示意">
    <rect x="${padX}" y="10" width="${W - padX * 2}" height="50" rx="4" fill="rgba(11,18,32,.55)" stroke="rgba(148,163,184,.16)"/>
    <text x="${padX + 4}" y="9" fill="#8b9bb4" font-size="7" font-family="sans-serif">高 ${hi}</text>
    <text x="${W - padX - 4}" y="9" text-anchor="end" fill="#8b9bb4" font-size="7" font-family="sans-serif">低 ${lo}</text>
    <line x1="${padX}" y1="${yw.toFixed(1)}" x2="${W - padX}" y2="${yw.toFixed(1)}" stroke="#fbbf24" stroke-width="1.2" stroke-dasharray="4 3"/>
    <text x="${padX + 4}" y="${ywLab.toFixed(1)}" fill="#fbbf24" font-size="9" font-weight="600" font-family="sans-serif">黄线·均价 ${vw}</text>
    <circle cx="${(W / 2).toFixed(1)}" cy="${yt.toFixed(1)}" r="2.8" fill="#94a3b8"/>
    <line x1="${(W / 2).toFixed(1)}" y1="${yt.toFixed(1)}" x2="${(W / 2).toFixed(1)}" y2="${yl.toFixed(1)}" stroke="${col}" stroke-width="1.4" stroke-dasharray="2 2"/>
    <line x1="${padX}" y1="${yl.toFixed(1)}" x2="${W - padX}" y2="${yl.toFixed(1)}" stroke="#7cc4ff" stroke-width="1.4"/>
    <text x="${W - padX - 4}" y="${ylLab.toFixed(1)}" text-anchor="end" fill="${col}" font-size="9" font-weight="700" font-family="sans-serif">白线·现价 ${last} (${up ? '+' : ''}${v.vs_vwap_pct}%)</text>
    <text x="${padX + 4}" y="75" fill="#8b9bb4" font-size="7.5" font-family="sans-serif">灰点=尾盘起点 · 虚线=尾盘拉升</text>
  </svg>`;
  return `<div class="eff-box vwap-box ${cls}" title="${_hesc(v.note || '')}">
    <div class="eff-head">分时均价 · 白线 / 黄线 <span>当日成交量加权均价 · 估算代理 · 不参与打分</span></div>
    ${svg}
    <div class="vwap-kpi">
      <span>均价上方时间 <b>${v.above_ratio}%</b></span>
      <span>开盘30分量占 <b>${v.open30_vol_pct}%</b> · 此后黄线仅动 <b>${v.open30_vwap_gap > 0 ? '+' : ''}${v.open30_vwap_gap}%</b></span>
    </div>
    <div class="vwap-tail">尾盘30分：价格 <b class="${v.tail_move_pct >= 0 ? 'up' : 'down'}">${v.tail_move_pct > 0 ? '+' : ''}${v.tail_move_pct}%</b> · 量占全天 <b>${v.tail_vol_pct}%</b>（平时同时段 <b>${v.tail_vol_ratio}×</b>）· 黄线动 <b>${v.vwap_shift_pct > 0 ? '+' : ''}${v.vwap_shift_pct}%</b></div>
    <div class="vwap-verdict">${_hesc(v.verdict)}</div>
    <div class="eff-note">${_hesc(v.note || '')}</div>
  </div>`;
}
function renderIntraday(d) {
  const body = $('intradayBody'), sub = $('intradaySub');
  if (!d || !d.available) {
    body.innerHTML = `<div class="empty-hint">${(d && d.reason) || '今日暂无走势数据'}</div>`;
    if (sub) sub.textContent = '';
    setChip('intradayChip', '', 'flat');
    return;
  }
  const dateTag = d.is_fallback ? '上一交易日 ' : '';
  if (sub) sub.textContent = `${dateTag}${d.trade_date.slice(5)} · 截至 ${d.as_of} · ${d.bars_used} 根`;

  const o = d.overview || {};
  const chg = o.change_pct == null ? null : o.change_pct;
  const chipDay = d.is_fallback ? d.trade_date.slice(5) : '今日';
  if (chg == null) setChip('intradayChip', '涨跌持平', 'flat');
  else setChip('intradayChip', `${chipDay} ${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%`, chg >= 0 ? 'up' : 'down');
  const newsTitle = d.is_fallback ? `📰 ${d.trade_date.slice(5)} 相关快讯` : '📰 今日相关快讯';
  const chgCls = (o.change_pct || 0) >= 0 ? 'up' : 'down';
  const spark = itdSparkline(d.segments || []);

  const segRows = (d.segments || []).map((s, i) => {
    const dirCls = s.direction === 'up' ? 'up' : 'down';
    const pctCls = s.pct >= 0 ? 'up' : 'down';
    const causeCls = ITD_CAUSE_CLS[s.cause_type] || 'itd-none';
    const confCls = s.confidence === '较高' ? 'cf-high' : s.confidence === '中' ? 'cf-mid' : 'cf-low';
    const evHtml = (s.evidence || []).slice(0, 4).map(e => {
      const ec = ITD_EVT_CLS[e.type] || 'ev-flow';
      const tm = e.time ? `<em>${_hesc(e.time)}</em>` : '';
      return `<div class="itd-ev ${ec}">${tm}<span>${_hesc(e.text)}</span></div>`;
    }).join('');
    return `<div class="itd-seg" data-cause="${_hesc(s.cause)}">
      <div class="itd-seg-head">
        <span class="itd-num">${i + 1}</span>
        <span class="itd-time">${_hesc(s.start)}<i>→</i>${_hesc(s.end)}</span>
        <span class="itd-sess">${_hesc(s.session)}</span>
        <span class="itd-dir ${dirCls}">${s.direction === 'up' ? '涨' : '跌'}</span>
        <span class="itd-pct ${pctCls}">${s.pct > 0 ? '+' : ''}${s.pct}%</span>
      </div>
      <div class="itd-price">${s.start_price} → <b>${s.end_price}</b></div>
      <div class="itd-attr"><span class="itd-cause ${causeCls}">${_hesc(s.cause)}</span><span class="itd-conf ${confCls}">置信${_hesc(s.confidence)}</span></div>
      <div class="itd-reason">${_hesc(s.reason)}</div>
      ${evHtml ? `<div class="itd-evlist">${evHtml}</div>` : ''}
    </div>`;
  }).join('');

  // 主导因素统计条
  const cs = d.cause_summary || {};
  const csTotal = Object.values(cs).reduce((a, b) => a + b, 0) || 1;
  const csHtml = Object.entries(cs).sort((a, b) => b[1] - a[1]).map(([k, v]) => {
    const pct = Math.round(v / csTotal * 100);
    const cls = ITD_CAUSE_CLS[(d.segments || []).find(s => s.cause === k)?.cause_type] || 'itd-none';
    return `<button type="button" class="itd-cs ${cls}" data-cause="${_hesc(k)}">${_hesc(k)} ${v}段</button>`;
  }).join('');

  // 相关快讯(全天)
  const newsHtml = (d.news || []).length
    ? `<div class="itd-newsbox"><div class="itd-box-title">${newsTitle}</div>${(d.news || []).map(n => `<div class="itd-newsline"><em>${_hesc(n.time)}</em><span>${_hesc(n.title)}</span><small>${_hesc(n.source)}</small></div>`).join('')}</div>`
    : '';

  body.innerHTML = `
    <div class="itd-overview">
      <div class="itd-ov-main">
        <span class="itd-ov-price ${chgCls}">${o.last}</span>
        <span class="itd-ov-chg ${chgCls}">${(o.change_pct || 0) > 0 ? '+' : ''}${o.change_pct}%</span>
      </div>
      <div class="itd-ov-meta">
        <span>昨收 <b>${o.prev_close ?? '—'}</b></span>
        <span>最高 <b>${o.high}</b></span>
        <span>最低 <b>${o.low}</b></span>
        <span>夜盘 <b class="${(o.night_pct || 0) >= 0 ? 'up' : 'down'}">${o.night_pct == null ? '—' : (o.night_pct > 0 ? '+' : '') + o.night_pct + '%'}</b></span>
        <span>日盘 <b class="${(o.day_pct || 0) >= 0 ? 'up' : 'down'}">${o.day_pct == null ? '—' : (o.day_pct > 0 ? '+' : '') + o.day_pct + '%'}</b></span>
        <span>明显变化 <b>${(d.segments || []).length} 段</b></span>
        <span>主导因素 <b>${_hesc(d.dominant || '—')}</b></span>
      </div>
    </div>
    ${vwapHtml(d.vwap)}
    ${d.is_fallback ? `<div class="itd-fallback-note">当前非交易时段/今日暂无足够数据，自动显示最近交易日 <b>${_hesc(d.trade_date.slice(5))}</b> 的走势复盘。</div>` : ''}
    ${spark ? `<div class="itd-chart">${spark}<div class="itd-chart-cap">数字=时段编号，红涨绿跌 · 起始 ${d.segments[0].start} → ${d.segments[d.segments.length - 1].end} · 点归因可筛选</div></div>` : ''}
    <div class="itd-cs-bar"><span class="itd-cs-label">归因分布</span>${csHtml}</div>
    <div class="itd-segs">${segRows}</div>
    ${newsHtml}
    <div class="itd-note">${_hesc(d.note || '')}</div>`;

  // 归因分布 toggle 筛选: 点某个归因 chip 高亮对应时段卡片与图上编号, 再点取消
  let itdCause = null;
  const itdSegs = d.segments || [];
  const applyItdCause = () => {
    const on = !!itdCause;
    body.querySelectorAll('.itd-cs[data-cause]').forEach(b => b.classList.toggle('on', b.dataset.cause === itdCause));
    body.querySelectorAll('.itd-seg[data-cause]').forEach(el => {
      const ok = !on || el.dataset.cause === itdCause;
      el.classList.toggle('dim', on && !ok);
      el.classList.toggle('hl', on && ok);
    });
    body.querySelectorAll('.itd-sp-el[data-i]').forEach(el => {
      const s = itdSegs[Number(el.dataset.i)];
      const ok = !on || (s && s.cause === itdCause);
      el.style.opacity = (on && !ok) ? '.14' : '';
    });
  };
  body.querySelectorAll('.itd-cs[data-cause]').forEach(b =>
    b.addEventListener('click', () => {
      itdCause = (itdCause === b.dataset.cause) ? null : b.dataset.cause;
      applyItdCause();
    }));
}

// ==================== 时段规律 + 异变后概率 ====================
const SESSION_DAYS_KEY = 'futures_session_days_v1';
const SESSION_MULTI_KEY = 'futures_session_multi_v1';   // 多选时段开关
const SESSION_SEL_KEY = 'futures_session_sel_v1';       // 所选时段(空=全选)
let __sessSumReq = 0;
function _sessionDays() {
  const v = parseInt(localStorage.getItem(SESSION_DAYS_KEY) || '7', 10);
  return (v >= 5 && v <= 10) ? v : 7;
}
function _sessMultiOn() {
  try { return localStorage.getItem(SESSION_MULTI_KEY) === '1'; } catch (e) { return false; }
}
// 返回当前生效的所选时段集合: 存的是子集就按子集, 空/无交集则视为全部
function _sessSelSet(allKeys) {
  let arr = [];
  try { arr = (localStorage.getItem(SESSION_SEL_KEY) || '').split(',').map(s => s.trim()).filter(Boolean); } catch (e) {}
  const set = new Set(arr.filter(k => allKeys.includes(k)));
  if (!set.size) allKeys.forEach(k => set.add(k));
  return set;
}
function _saveSessSel(keys, allKeys) {
  try {
    const arr = allKeys.filter(k => keys.includes(k));
    localStorage.setItem(SESSION_SEL_KEY, arr.length >= allKeys.length ? '' : arr.join(','));
  } catch (e) {}
}
function _sessBaseTxt(d) {
  const selDays = (d.params && d.params.days) ? d.params.days : d.days;
  const denom = d.denom != null ? d.denom : ((d.trend_sync && d.trend_sync.denom) || '—');
  return `顺势率分母统一为近${selDays}日中的 ${denom} 个趋势日（各时段同口径可比） · 表中「顺势率」列越高越顺着趋势走；悬停行看顺势贡献与涨/跌日拆分`;
}
// 按当前多选时段重算下方「趋势趋同」总结(全选时直接用后端原文, 子集时调后端只汇总所选时段)
async function applySessSummary() {
  const d = state.sessionData;
  const sumEl = $('syncSummary'), boxEl = $('syncBox');
  if (!d || !d.available || !sumEl) return;
  const ts = d.trend_sync || {};
  const allKeys = (d.slots || []).map(s => s.key);
  const sel = _sessSelSet(allKeys);
  // 选中集为真子集时才按所选重算; 全选时用后端完整总结(无需多选开关, 点时段即增删)
  const subset = allKeys.length > 0 && sel.size < allKeys.length;
  if (!subset) {
    sumEl.textContent = ts.summary || '';
    if (boxEl) boxEl.classList.remove('subset');
    return;
  }
  const reqId = ++__sessSumReq;
  sumEl.style.opacity = '.5';
  try {
    const dd = (d.params && d.params.days) ? d.params.days : d.days;
    const sym = state.sessionSymbol || d.symbol || '';
    const q = `symbol=${encodeURIComponent(sym)}&name=${encodeURIComponent(state.sessionName || d.name || '')}`
      + `&period=5&days=${dd}&slots=${encodeURIComponent(allKeys.filter(k => sel.has(k)).join(','))}`;
    const res = await fetch('/api/session-trend-summary?' + q);
    if (!res.ok) throw new Error('summary failed');
    const j = await res.json();
    if (reqId !== __sessSumReq) return;
    if (j && j.available && j.summary) {
      sumEl.textContent = j.summary;
      if (boxEl) boxEl.classList.add('subset');
    }
  } catch (e) {
    // 拉取失败: 退回完整总结, 避免展示旧/空内容
    if (reqId === __sessSumReq) {
      sumEl.textContent = ts.summary || '';
      if (boxEl) boxEl.classList.remove('subset');
    }
  } finally {
    if (reqId === __sessSumReq) sumEl.style.opacity = '';
  }
}
async function loadSessionRhythm(symbol, name, days) {
  const body = $('sessionBody');
  if (!body) return;
  const dd = days || _sessionDays();
  state.sessionSymbol = symbol; state.sessionName = name || '';
  body.innerHTML = `<div class="empty-hint">正在汇总近${dd}个交易日时段规律…</div>`;
  try {
    const q = `symbol=${encodeURIComponent(symbol)}&name=${encodeURIComponent(name || '')}&period=5&days=${dd}`;
    const res = await fetch('/api/session-rhythm?' + q);
    if (!res.ok) throw new Error('时段分析失败');
    const d = await res.json();
    state.sessionData = d;
    renderSession(d);
  } catch (e) {
    body.innerHTML = '<div class="empty-hint">时段规律分析失败，请重试</div>';
    const sub = $('sessionSub'); if (sub) sub.textContent = '';
    setChip('sessionChip', '', 'flat');
  }
}
// 切换统计天数(5-10): 记忆选择并按当前品种重新加载
function setSessionDays(dd) {
  const v = parseInt(dd, 10);
  if (!(v >= 5 && v <= 10)) return;
  try { localStorage.setItem(SESSION_DAYS_KEY, String(v)); } catch (e) {}
  if (state.sessionSymbol) loadSessionRhythm(state.sessionSymbol, state.sessionName, v);
}

// ---------- 时段规律 · 波浪图 + 点击看指标 ----------
let __sessCtx = null;

function _wavePath(pts, yMin, yMax) {
  if (!pts.length) return '';
  const cl = y => Math.max(yMin, Math.min(yMax, y));
  if (pts.length === 1) return `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
  let d = `M${pts[0][0].toFixed(1)},${cl(pts[0][1]).toFixed(1)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i], p1 = pts[i], p2 = pts[i + 1], p3 = pts[i + 2] || p2;
    const c1x = p1[0] + (p2[0] - p0[0]) / 6;
    const c1y = cl(p1[1] + (p2[1] - p0[1]) / 6);
    const c2x = p2[0] - (p3[0] - p1[0]) / 6;
    const c2y = cl(p2[1] - (p3[1] - p1[1]) / 6);
    d += ` C${c1x.toFixed(1)},${c1y.toFixed(1)} ${c2x.toFixed(1)},${c2y.toFixed(1)} ${p2[0].toFixed(1)},${cl(p2[1]).toFixed(1)}`;
  }
  return d;
}

// 找出"平静蓄势、启动在即"的埋伏点: 盘整小/异变前/趋势前
// 每个时段最多标一类, 优先级 异变前 > 趋势前 > 盘整蓄势; 每类最多取2个
function _setupMarks(slots, syncMap) {
  const n = slots.length;
  if (n < 3) return [];
  const cand = [];
  for (let i = 0; i < n; i++) {
    const s = slots[i], nxt = slots[i + 1];
    if (!nxt) continue;
    const sy = syncMap[s.key] || {}, nsy = syncMap[nxt.key] || {};
    const calm = s.calm_freq || 0, burst = s.burst_freq || 0;
    const nburst = nxt.burst_freq || 0;
    const ar = sy.align_rate, nar = nsy.align_rate;
    const quietNow = calm >= 40 && burst <= 22;  // 当前安静盘整、未发动
    // 异变前夜: 当前安静, 下一时段异变率明显抬高
    if (quietNow && nburst >= 25 && nburst - burst >= 12) {
      cand.push({ i, key: s.key, label: s.label, time: s.key, type: 'burst_pre',
        reason: `盘整率 ${calm}% · 异变仅 ${burst}%，下一时段 ${nxt.key} 异变率升至 ${nburst}%：安静后常接异变，可提前布防` });
      continue;
    }
    // 趋势前夜: 当前顺势率低/中性, 下一时段顺势率高(趋势启动)
    if (quietNow && ar != null && ar < 55 && nar != null && nar >= 62 && nar - ar >= 15) {
      cand.push({ i, key: s.key, label: s.label, time: s.key, type: 'trend_pre',
        reason: `当前顺势率 ${Math.round(ar)}%，下一时段 ${nxt.key} 升至 ${Math.round(nar)}%：趋势将启动，埋伏顺势段` });
      continue;
    }
    // 盘整蓄势: 盘整充分且异变很低(压缩待发)，但下一时段还没明显发动
    if (calm >= 55 && burst <= 12) {
      cand.push({ i, key: s.key, label: s.label, time: s.key, type: 'calm_setup',
        reason: `盘整率 ${calm}%、异变仅 ${burst}%：窄幅压缩充分，是等突破的埋伏窗口` });
    }
  }
  const order = { burst_pre: 0, trend_pre: 1, calm_setup: 2 };
  cand.sort((a, b) => (order[a.type] - order[b.type]) || a.i - b.i);
  const used = { burst_pre: 0, trend_pre: 0, calm_setup: 0 };
  const picked = [];
  for (const c of cand) {
    if (used[c.type] >= 2) continue;
    used[c.type]++;
    picked.push(c);
  }
  const meta = {
    burst_pre:  { color: '#ff5b6e', name: '异变前夜', icon: '⚡' },
    trend_pre:  { color: '#fbbf24', name: '趋势前夜', icon: '▲' },
    calm_setup: { color: '#38bdf8', name: '盘整蓄势', icon: '◆' },
  };
  picked.forEach((p, k) => { p.no = k + 1; p.meta = meta[p.type]; });
  return picked;
}

function sessWaveSvg(slots, syncMap, hotSet, quietSet, selKey, marks, selSet) {
  const W = (typeof window !== 'undefined' && window.innerWidth <= 640) ? 400 : 860;
  const H = 186, PAD_L = 26, PAD_R = 14, PAD_T = 16, PAD_B = 38;
  const plotW = W - PAD_L - PAD_R, plotH = H - PAD_T - PAD_B;
  const n = slots.length;
  if (!n) return '';
  const stepX = n > 1 ? plotW / (n - 1) : plotW;
  const xOf = i => PAD_L + i * stepX;
  const yOf = v => PAD_T + plotH - (Math.min(100, Math.max(0, v)) / 100) * plotH;
  const baseY = PAD_T + plotH;

  let grid = '';
  [0, 25, 50, 75, 100].forEach(v => {
    const y = yOf(v);
    grid += `<line x1="${PAD_L}" y1="${y.toFixed(1)}" x2="${W - PAD_R}" y2="${y.toFixed(1)}" stroke="rgba(148,163,184,.1)" stroke-width="1"/>`;
    grid += `<text x="${PAD_L - 4}" y="${(y + 3).toFixed(1)}" text-anchor="end" font-size="8.5" fill="#5d7099">${v}</text>`;
  });

  // 重点盯/多盘整的时段底色
  let bands = '';
  slots.forEach((s, i) => {
    const half = n > 1 ? stepX / 2 : plotW / 2;
    const x = Math.max(PAD_L, xOf(i) - half);
    const w = Math.min(W - PAD_R, xOf(i) + half) - x;
    if (hotSet.has(s.key)) bands += `<rect x="${x.toFixed(1)}" y="${PAD_T}" width="${w.toFixed(1)}" height="${plotH}" fill="rgba(255,91,110,.07)"/>`;
    else if (quietSet.has(s.key)) bands += `<rect x="${x.toFixed(1)}" y="${PAD_T}" width="${w.toFixed(1)}" height="${plotH}" fill="rgba(56,189,248,.05)"/>`;
  });

  const burstPts = slots.map((s, i) => [xOf(i), yOf(s.burst_freq)]);
  const calmPts = slots.map((s, i) => [xOf(i), yOf(s.calm_freq)]);
  const syncPts = slots.map((s, i) => {
    const sy = syncMap[s.key];
    const v = sy && sy.align_rate != null ? sy.align_rate : null;
    return v == null ? null : [xOf(i), yOf(v)];
  });
  const areaBurst = burstPts.length > 1
    ? `${_wavePath(burstPts, PAD_T, baseY)} L${burstPts[burstPts.length - 1][0].toFixed(1)},${baseY} L${burstPts[0][0].toFixed(1)},${baseY} Z` : '';
  const areaCalm = calmPts.length > 1
    ? `${_wavePath(calmPts, PAD_T, baseY)} L${calmPts[calmPts.length - 1][0].toFixed(1)},${baseY} L${calmPts[0][0].toFixed(1)},${baseY} Z` : '';
  let syncPath = '', run = [];
  syncPts.forEach(p => {
    if (p) run.push(p);
    else { if (run.length) { syncPath += _wavePath(run, PAD_T, baseY); run = []; } }
  });
  if (run.length) syncPath += _wavePath(run, PAD_T, baseY);

  let dots = '';
  slots.forEach((s, i) => {
    const sy = syncMap[s.key];
    dots += `<circle cx="${xOf(i).toFixed(1)}" cy="${yOf(s.burst_freq).toFixed(1)}" r="2.6" fill="#ff5b6e" stroke="#0b1220" stroke-width=".8"><title>${s.key} ${_hesc(s.label)} · 异变率 ${s.burst_freq}%</title></circle>`;
    dots += `<circle cx="${xOf(i).toFixed(1)}" cy="${yOf(s.calm_freq).toFixed(1)}" r="2.4" fill="#38bdf8" stroke="#0b1220" stroke-width=".8"><title>${s.key} ${_hesc(s.label)} · 盘整率 ${s.calm_freq}%</title></circle>`;
    if (sy && sy.align_rate != null) {
      dots += `<circle cx="${xOf(i).toFixed(1)}" cy="${yOf(sy.align_rate).toFixed(1)}" r="2.2" fill="#fbbf24" stroke="#0b1220" stroke-width=".7"><title>${s.key} ${_hesc(s.label)} · 顺势率 ${Math.round(sy.align_rate)}%</title></circle>`;
    }
  });

  // 埋伏点标记: 高亮列 + 顶部编号徽章 + 竖向虚线定位
  let markLayer = '';
  if (marks && marks.length) {
    const half = n > 1 ? stepX / 2 : plotW / 2;
    marks.forEach(m => {
      const x = xOf(m.i);
      const colX = Math.max(PAD_L, x - half);
      const colW = Math.min(W - PAD_R, x + half) - colX;
      const col = m.meta.color;
      // 高亮整个时段列(淡)
      markLayer += `<rect x="${colX.toFixed(1)}" y="${PAD_T}" width="${colW.toFixed(1)}" height="${plotH}" fill="${col}" fill-opacity=".07" pointer-events="none"/>`;
      // 竖向虚线从徽章到该时段 calm 曲线点
      markLayer += `<line x1="${x.toFixed(1)}" y1="${(PAD_T + 2).toFixed(1)}" x2="${x.toFixed(1)}" y2="${yOf(slots[m.i].calm_freq).toFixed(1)}" stroke="${col}" stroke-width="1" stroke-dasharray="2 3" stroke-opacity=".5" pointer-events="none"/>`;
      // 顶部编号徽章(圆底 + 数字), title 嵌入圆内供悬停
      markLayer += `<circle cx="${x.toFixed(1)}" cy="${(PAD_T + 2).toFixed(1)}" r="7.5" fill="${col}" stroke="#0b1220" stroke-width="1" pointer-events="none"><title>${m.no} ${m.meta.name} · ${m.key} ${_hesc(m.label)} · ${_hesc(m.reason)}</title></circle>`;
      markLayer += `<text x="${x.toFixed(1)}" y="${(PAD_T + 5).toFixed(1)}" text-anchor="middle" font-size="9" font-weight="700" fill="#0b1220" pointer-events="none">${m.no}</text>`;
    });
  }

  let xlabels = '';
  const narrow = W <= 640;
  slots.forEach((s, i) => {
    const x = xOf(i);
    const anchor = narrow ? 'middle' : (i === 0 ? 'start' : (i === n - 1 ? 'end' : 'middle'));
    // 窄屏时间标签错行排布, 避免相邻标签重叠
    const ly = baseY + (narrow ? (i % 2 === 0 ? 13 : 24) : 14);
    xlabels += `<line x1="${x.toFixed(1)}" y1="${baseY}" x2="${x.toFixed(1)}" y2="${baseY + 3}" stroke="rgba(148,163,184,.35)" stroke-width=".8"/>`;
    xlabels += `<text x="${x.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="${anchor}" font-size="8" fill="#93a4c4">${s.key}</text>`;
  });

  let hits = '';
  const subset = selSet && selSet.size < slots.length;
  slots.forEach((s, i) => {
    const half = n > 1 ? stepX / 2 : plotW / 2;
    const x = Math.max(PAD_L, xOf(i) - half);
    const w = Math.min(W - PAD_R, xOf(i) + half) - x;
    const off = selSet && !selSet.has(s.key) ? ' picked-off' : '';
    const on = subset && selSet.has(s.key) ? ' in-sel' : '';
    hits += `<rect class="sess-hit${on}${off}" data-key="${s.key}" x="${x.toFixed(1)}" y="${PAD_T}" width="${w.toFixed(1)}" height="${plotH}"/>`;
  });

  return `<svg class="sess-wave" viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <linearGradient id="sessGradBurst" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="#ff5b6e" stop-opacity=".30"/><stop offset="1" stop-color="#ff5b6e" stop-opacity="0"/>
      </linearGradient>
      <linearGradient id="sessGradCalm" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="#38bdf8" stop-opacity=".22"/><stop offset="1" stop-color="#38bdf8" stop-opacity="0"/>
      </linearGradient>
    </defs>
    ${bands}${grid}
    ${areaBurst ? `<path d="${areaBurst}" fill="url(#sessGradBurst)"/>` : ''}
    ${areaCalm ? `<path d="${areaCalm}" fill="url(#sessGradCalm)"/>` : ''}
    <path d="${_wavePath(burstPts, PAD_T, baseY)}" fill="none" stroke="#ff5b6e" stroke-width="2" stroke-linecap="round"/>
    <path d="${_wavePath(calmPts, PAD_T, baseY)}" fill="none" stroke="#38bdf8" stroke-width="1.7" stroke-linecap="round"/>
    ${syncPath ? `<path d="${syncPath}" fill="none" stroke="#fbbf24" stroke-width="1.7" stroke-dasharray="5 3" stroke-linecap="round"/>` : ''}
    ${dots}${markLayer}${xlabels}${hits}
  </svg>`;
}

// 时段明细面板: 完全跟随多选时段 —— 选 1 个看该时段明细, 选多个按所选汇总
function renderSessDetail() {
  const el = $('sessDetail');
  if (!el || !__sessCtx) return;
  const { slots, syncMap, hotSet, quietSet, params } = __sessCtx;
  const allKeys = slots.map(s => s.key);
  const sel = _sessSelSet(allKeys);
  const list = slots.filter(s => sel.has(s.key));
  if (!list.length) { el.innerHTML = ''; return; }

  if (list.length === 1) {
    const s = list[0];
    const sy = syncMap[s.key] || {};
    const role = sy.role || 'na';
    const roleTxt = role === 'follow' ? '顺势推进' : (role === 'counter' ? '逆势回抽' : (role === 'na' ? '样本不足' : '中性'));
    const roleCls = role === 'follow' ? 'follow' : (role === 'counter' ? 'counter' : 'neutral');
    const baseN = sy.sample, baseOk = sy.agree;
    const isHot = hotSet.has(s.key), isQuiet = quietSet.has(s.key);
    const heat = isHot ? ['hot', '异变高发'] : (isQuiet ? ['quiet', '多为盘整'] : ['mid', '常态波动']);
    const contribTxt = sy.contrib == null ? '—' : (sy.contrib > 0 ? '+' : '') + sy.contrib + '%';
    let hint = '';
    if (isHot || s.burst_freq >= 25) hint += `该时段 ${s.active_days}/${s.obs_days} 个交易日出过异变（异变率 ${s.burst_freq}%），是重点盯盘窗口；`;
    else if (isQuiet || s.calm_freq >= 50) hint += `该时段盘整率 ${s.calm_freq}%，多为窄幅整理，可设好价位提醒后离开；`;
    else hint += `该时段波动居中（异变 ${s.burst_freq}% / 盘整 ${s.calm_freq}%），按常规节奏关注即可；`;
    if (role === 'follow') hint += `历史上 ${sy.align_rate == null ? '—' : Math.round(sy.align_rate)}% 顺着当日趋势，趋势日里可优先在此找顺势机会。`;
    else if (role === 'counter') hint += `但历史上仅 ${sy.align_rate == null ? '—' : Math.round(sy.align_rate)}% 顺势，常逆势回抽，趋势日里别在此追单。`;
    else if (role === 'na') hint += `趋同样本不足 3 天，暂不判定顺势/逆势。`;
    else hint += `历史顺势率 ${sy.align_rate == null ? '—' : Math.round(sy.align_rate)}%，相对中性，需结合当日方向判断。`;
    el.innerHTML = `
      <div class="sess-detail-head">
        <b class="sess-t">${s.key}</b><span class="sess-dname">${_hesc(s.label)}</span>
        <em class="sess-dtag ${heat[0]}">${heat[1]}</em>
        <span class="sess-dsel">已选中的单个时段</span>
      </div>
      <div class="sess-detail-grid">
        <span><i>异变率</i><b class="${isHot ? 'up' : ''}">${s.burst_freq}%</b><small>${s.active_days}/${s.obs_days}天出现</small></span>
        <span><i>盘整率</i><b class="${isQuiet ? 'calm' : ''}">${s.calm_freq}%</b><small>强度&lt;${params.calm_th}的K线</small></span>
        <span><i>平均强度</i><b>${s.avg_score}</b><small>0~100</small></span>
        <span><i>顺势率</i><b class="${roleCls}">${sy.align_rate == null ? '—' : Math.round(sy.align_rate) + '%'}</b><small>${baseN ? baseOk + '/' + baseN + '天' : '样本少'}</small></span>
        <span><i>顺势贡献</i><b class="${sy.contrib >= 0 ? 'follow' : 'counter'}">${contribTxt}</b><small>沿趋势波幅占比</small></span>
        <span><i>判定</i><b class="${roleCls}">${roleTxt}</b><small>${role === 'follow' ? '≥65%' : (role === 'counter' ? '≤35%' : '参考')}</small></span>
      </div>
      <div class="sess-detail-hint">${hint}</div>`;
    return;
  }

  // 多选: 按所选时段汇总(率取均值, 顺势率按 顺势次数/总样本, 贡献取均值)
  const n = list.length;
  const mean = arr => arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : 0;
  const burstAvg = Math.round(mean(list.map(s => +s.burst_freq || 0)) * 10) / 10;
  const calmAvg = Math.round(mean(list.map(s => +s.calm_freq || 0)) * 10) / 10;
  const scoreAvg = Math.round(mean(list.map(s => +s.avg_score || 0)) * 10) / 10;
  let sample = 0, agree = 0, cSum = 0, cN = 0;
  let hotN = 0, quietN = 0, followN = 0, counterN = 0, neutralN = 0, naN = 0;
  list.forEach(s => {
    if (hotSet.has(s.key)) hotN++;
    else if (quietSet.has(s.key)) quietN++;
    const sy = syncMap[s.key] || {};
    if (sy.sample) { sample += sy.sample; agree += sy.agree || 0; }
    if (sy.contrib != null) { cSum += sy.contrib; cN++; }
    const r = sy.role || 'na';
    if (r === 'follow') followN++; else if (r === 'counter') counterN++;
    else if (r === 'neutral') neutralN++; else naN++;
  });
  const rate = sample ? Math.round(agree / sample * 1000) / 10 : null;
  const role = !sample || rate == null || sample < 3 ? 'na'
    : (rate >= 65 ? 'follow' : (rate <= 35 ? 'counter' : 'neutral'));
  const roleTxt = role === 'follow' ? '顺势推进' : (role === 'counter' ? '逆势回抽' : (role === 'na' ? '样本不足' : '中性'));
  const roleCls = role === 'follow' ? 'follow' : (role === 'counter' ? 'counter' : 'neutral');
  const contrib = cN ? Math.round(cSum / cN * 10) / 10 : null;
  const contribTxt = contrib == null ? '—' : (contrib > 0 ? '+' : '') + contrib + '%';
  const heat = burstAvg >= 25 ? ['hot', '异变偏多'] : (calmAvg >= 50 ? ['quiet', '盘整偏多'] : ['mid', '常态波动']);
  const chips = list.map(s => {
    const sy = syncMap[s.key] || {};
    const r = sy.role || 'na';
    const rCls = r === 'follow' ? 'follow' : (r === 'counter' ? 'counter' : 'neutral');
    const rTxt = sy.role_cn || (r === 'follow' ? '顺势推进' : (r === 'counter' ? '逆势回抽' : '中性'));
    const tip = `${s.key} ${s.label} · 异变率 ${s.burst_freq}% · 盘整率 ${s.calm_freq}% · 顺势率 ${sy.align_rate == null ? '—' : Math.round(sy.align_rate) + '%'} · ${rTxt}`;
    return `<span class="sess-dchip ${rCls}" title="${_hesc(tip)}">${s.key}<em>${_hesc(s.label)}</em></span>`;
  }).join('');
  let hint = `所选 ${n} 个时段平均异变率 ${burstAvg}%（${hotN} 个异变高发）、盘整率 ${calmAvg}%（${quietN} 个多盘整）；`;
  hint += sample
    ? `合计顺势率 ${rate}%（${agree}/${sample} 时段·天），其中顺势 ${followN} 个 · 逆势 ${counterN} 个 · 中性 ${neutralN} 个${naN ? ' · 样本少 ' + naN + ' 个' : ''}。`
    : '趋势日样本不足，暂无法合计顺势率。';
  hint += role === 'follow' ? '整体顺着趋势走，趋势日可在所选时段优先找顺势机会。'
    : (role === 'counter' ? '整体偏逆势回抽，趋势日别在这些时段追单。'
      : (role === 'neutral' ? '整体接近中性，强弱分化，需逐个时段看判定。' : ''));
  el.innerHTML = `
    <div class="sess-detail-head">
      <b>时段汇总</b><span class="sess-dname">已选 ${n}/${allKeys.length} 个时段</span>
      <em class="sess-dtag ${heat[0]}">${heat[1]}</em>
      <span class="sess-dsel">按所选时段汇总</span>
    </div>
    <div class="sess-dchips">${chips}</div>
    <div class="sess-detail-grid">
      <span><i>异变率</i><b class="${burstAvg >= 25 ? 'up' : ''}">${burstAvg}%</b><small>所选时段均值</small></span>
      <span><i>盘整率</i><b class="${calmAvg >= 50 ? 'calm' : ''}">${calmAvg}%</b><small>所选时段均值</small></span>
      <span><i>平均强度</i><b>${scoreAvg}</b><small>0~100 均值</small></span>
      <span><i>顺势率</i><b class="${roleCls}">${rate == null ? '—' : rate + '%'}</b><small>${sample ? agree + '/' + sample + ' 时段·天' : '样本少'}</small></span>
      <span><i>顺势贡献</i><b class="${(contrib || 0) >= 0 ? 'follow' : 'counter'}">${contribTxt}</b><small>所选时段均值</small></span>
      <span><i>判定</i><b class="${roleCls}">${roleTxt}</b><small>${role === 'follow' ? '≥65%' : (role === 'counter' ? '≤35%' : '参考')}</small></span>
    </div>
    <div class="sess-detail-hint">${hint}</div>`;
}

// 刷新列表/波浪图/提示行的"选中"视觉: 未选中的淡化, 子集时选中的列轻微着色
function _syncSessPickUI(set, allKeys) {
  const subset = set.size < allKeys.length;
  document.querySelectorAll('.sess-hit').forEach(r => {
    const on = set.has(r.dataset.key);
    r.classList.toggle('picked-off', !on);
    r.classList.toggle('in-sel', subset && on);
    r.classList.remove('sel');
  });
  document.querySelectorAll('.sess-row').forEach(r => {
    const on = set.has(r.dataset.key);
    r.classList.remove('sel');
    r.classList.toggle('picked-off', !on);
    const box = r.querySelector('.sess-pick-box');
    if (box) box.textContent = on ? '✓' : '';
  });
  const cnt = $('sessSelCount'); if (cnt) cnt.textContent = `${set.size}/${allKeys.length}`;
  const hint = document.querySelector('.sess-pick-hint small');
  if (hint) hint.innerHTML = `点波浪图或表格里的时段可增/删选中；已选 <em id="sessSelCount">${set.size}/${allKeys.length}</em>${subset ? ' · 下方明细与「趋势趋同」总结已按所选时段重算' : ' · 全部时段（点时段可排除）'}`;
  const tg = $('sessSelToggle');
  if (tg) {
    const ic = tg.querySelector('.sess-pick-ico');
    if (ic) ic.textContent = subset ? '☐' : '☑';
    tg.classList.toggle('all', !subset);
    tg.title = subset ? '点此选中全部时段' : '点此只保留默认重点时段（切回单选）';
  }
  const bar = document.querySelector('.sess-pick-hint');
  if (bar) {
    let rb = $('sessSelAll');
    if (subset && !rb) {
      rb = document.createElement('button');
      rb.type = 'button'; rb.className = 'sess-pick-reset'; rb.id = 'sessSelAll'; rb.textContent = '恢复全选';
      rb.addEventListener('click', resetSessSel);
      bar.appendChild(rb);
    } else if (!subset && rb) {
      rb.remove();
    }
  }
}

function selectSessSlot(key) {
  if (!__sessCtx || !state.sessionData) return;
  const allKeys = (__sessCtx.slots || []).map(s => s.key);
  if (!allKeys.includes(key)) return;
  const set = _sessSelSet(allKeys);
  // toggle: 已选中的再点取消, 未选中的点击加入; 至少保留一个时段
  if (set.has(key)) {
    if (set.size <= 1) { toast('至少保留一个时段'); return; }
    set.delete(key);
  } else {
    set.add(key);
  }
  _saveSessSel(allKeys.filter(k => set.has(k)), allKeys);
  // 明细面板跟随刚点中的时段; 取消时退到仍选中的第一个("加到明日规划"按整个选中集合)
  __sessCtx.sel = set.has(key) ? key : (allKeys.find(k => set.has(k)) || '');
  _syncSessPickUI(set, allKeys);
  renderSessDetail();
  updateSessPlanBar();
  applySessSummary();
}

function resetSessSel() {
  const allKeys = (__sessCtx && __sessCtx.slots || []).map(s => s.key);
  try { localStorage.setItem(SESSION_SEL_KEY, ''); } catch (e) {}
  const set = new Set(allKeys);
  if (__sessCtx && (!__sessCtx.sel || !set.has(__sessCtx.sel))) __sessCtx.sel = allKeys[0] || '';
  _syncSessPickUI(set, allKeys);
  renderSessDetail();
  updateSessPlanBar();
  applySessSummary();
}

// 「时段多选」按钮: 全部时段 ⇄ 仅默认重点时段（可点，状态实时反映）
function toggleSessMulti() {
  if (!__sessCtx || !state.sessionData) return;
  const allKeys = (__sessCtx.slots || []).map(s => s.key);
  if (!allKeys.length) return;
  const set = _sessSelSet(allKeys);
  if (set.size >= allKeys.length) {
    const keep = (__sessCtx.defaultKey && allKeys.includes(__sessCtx.defaultKey)) ? __sessCtx.defaultKey : allKeys[0];
    _saveSessSel([keep], allKeys);
    __sessCtx.sel = keep;
    _syncSessPickUI(new Set([keep]), allKeys);
  } else {
    resetSessSel();
    return;
  }
  renderSessDetail();
  updateSessPlanBar();
  applySessSummary();
}

function renderSession(d) {
  const body = $('sessionBody'), sub = $('sessionSub');
  if (!body) return;
  const tBadge = $('sessionTrend');
  if (!d || !d.available) {
    body.innerHTML = `<div class="empty-hint">${(d && d.reason) || '暂无足够分钟数据'}</div>`;
    if (sub) sub.textContent = '';
    if (tBadge) tBadge.innerHTML = '';
    setChip('sessionChip', '', 'flat');
    return;
  }
  const selDays = d.params && d.params.days ? d.params.days : d.days;
  if (sub) sub.textContent = `近${selDays}个交易日 · 5分钟线 · ${d.day_range[0].slice(5)}~${d.day_range[1].slice(5)} · 盯盘时间表`;
  // 统计天数选择器(5-10): 用户自选窗口, 记忆到 localStorage
  const daysPicker = `<div class="sess-days-picker"><span>统计窗口</span>${[5,6,7,8,9,10].map(n =>
    `<button type="button" class="sess-day-btn${n === selDays ? ' active' : ''}" data-days="${n}">${n}日</button>`).join('')}
    <small>分母统一为窗口内 ${d.denom != null ? d.denom : (d.trend_sync && d.trend_sync.denom) || '—'} 个趋势日</small></div>`;
  // 标题上只保留一个趋势状态徽章(去掉重复的 sess-trend 文本)
  {
    const tc = (d.trend_sync && d.trend_sync.current) || null;
    if (tc) {
      const tcls = tc.dir === 'up' ? 'up' : (tc.dir === 'down' ? 'down' : 'flat');
      setChip('sessionChip', tc.label || '趋势不明', tcls);
    } else {
      setChip('sessionChip', '', 'flat');
    }
    if (tBadge) tBadge.innerHTML = '';
  }
  const hotSet = new Set(d.hot_slots || []);
  const quietSet = new Set(d.quiet_slots || []);

  // 合并表: 异变率 / 盘整率 / 顺势率 同表; 判定列给 顺势/逆势/中性(样本少)
  const slots = d.slots || [];
  const ts = d.trend_sync;
  const syncMap = {};
  if (ts && ts.slots) ts.slots.forEach(x => { syncMap[x.key] = x; });
  // 默认选中：异变最活跃的"重点盯"时段（没有则取异变率最高的）
  const defaultSlot = (() => {
    const hs = slots.filter(s => hotSet.has(s.key));
    const pool = hs.length ? hs : slots;
    const best = [...pool].sort((a, b) => (b.active_rate - a.active_rate) || (b.burst_freq - a.burst_freq))[0];
    return best ? best.key : (slots[0] ? slots[0].key : '');
  })();
  const marks = _setupMarks(slots, syncMap);
  // 时段多选: 点波浪图/表格里的时段切换选中(toggle); 默认全选=完整口径。
  // 选中集驱动: 明细面板(单时段明细/多时段汇总)、「趋势趋同」总结、表格与波浪图选中态。
  const allSlotKeys = slots.map(s => s.key);
  const selSet = _sessSelSet(allSlotKeys);
  const isSubset = selSet.size < allSlotKeys.length;
  const initSel = selSet.has(defaultSlot) ? defaultSlot : (allSlotKeys.find(k => selSet.has(k)) || defaultSlot);
  __sessCtx = { slots, syncMap, hotSet, quietSet, params: d.params || {}, sel: initSel, marks, defaultKey: defaultSlot };
  const multiBar = `<div class="sess-multi-bar sess-pick-hint">
      <button type="button" class="sess-pick-toggle${isSubset ? '' : ' all'}" id="sessSelToggle" title="${isSubset ? '点此选中全部时段' : '点此只保留默认重点时段（切回单选）'}"><span class="sess-pick-ico">${isSubset ? '☐' : '☑'}</span>时段多选</button>
      <small>点波浪图或表格里的时段可增/删选中；已选 <em id="sessSelCount">${selSet.size}/${allSlotKeys.length}</em>${isSubset ? ' · 下方明细与「趋势趋同」总结已按所选时段重算' : ' · 全部时段（点时段可排除）'}</small>
      ${isSubset ? '<button type="button" class="sess-pick-reset" id="sessSelAll">恢复全选</button>' : ''}
    </div>`;
  const waveSvg = sessWaveSvg(slots, syncMap, hotSet, quietSet, null, marks, selSet);
  const markLegend = marks.length
    ? `<span class="sess-mark-legend">编号 = 埋伏点：<b style="color:#ff5b6e">⚡异变前</b> · <b style="color:#fbbf24">▲趋势前</b> · <b style="color:#38bdf8">◆盘整蓄势</b></span>` : '';
  const markListHtml = marks.length
    ? `<div class="sess-mark-list"><div class="sess-mark-title">📍 推荐埋伏点 <span>盘整小、趋势/异变启动前的时段 · 点选看详情并加入规划</span></div>
        ${marks.map(m => `<button type="button" class="sess-mark-item ${m.type}" data-key="${m.key}">
          <i style="background:${m.meta.color}">${m.no}</i>
          <span><b>${m.key} ${_hesc(m.label)} <em>${m.meta.icon} ${m.meta.name}</em></b><small>${_hesc(m.reason)}</small></span>
        </button>`).join('')}
      </div>` : '';
  const waveHtml = `<div class="sess-wave-block">
      <div class="prob-title">时段波浪图 · 异变 / 盘整 / 顺势 <span>点击图中任一时段，下方看该时段指标</span></div>
      <div class="sess-wave-legend">
        <span><i style="background:#ff5b6e"></i>异变率</span>
        <span><i style="background:#38bdf8"></i>盘整率</span>
        <span><i style="background:#fbbf24"></i>顺势率(虚线)</span>
        ${markLegend}
      </div>
      ${waveSvg}
      ${markListHtml}
    </div>`;
  const maxFreq = Math.max(10, ...slots.map(s => Math.max(s.burst_freq, s.calm_freq)));
  const slotRows = slots.map(s => {
    const isHot = hotSet.has(s.key), isQuiet = quietSet.has(s.key);
    const cls = isHot ? 'hot' : (isQuiet ? 'quiet' : '');
    const tag = isHot ? '<em class="sess-tag hot">重点盯</em>' : (isQuiet ? '<em class="sess-tag quiet">多盘整</em>' : '');
    const bw = Math.min(100, s.burst_freq / maxFreq * 100);
    const cw = Math.min(100, s.calm_freq / maxFreq * 100);
    const sy = syncMap[s.key];
    let syncCell = '<span class="sess-metric"><b>—</b><span class="sess-bar sync"><i style="width:0%"></i></span></span>';
    let roleTag = '<em class="sync-tag neutral">—</em>';
    let rowTitle = `异变 ${s.burst_freq}%(${s.active_days}/${s.obs_days}天) · 盘整 ${s.calm_freq}%`;
    if (sy) {
      const roleCls = sy.role === 'follow' ? 'follow' : (sy.role === 'counter' ? 'counter' : 'neutral');
      const tagTxt = sy.role === 'follow' ? '顺势' : (sy.role === 'counter' ? '逆势' : (sy.role === 'na' ? '样本少' : '中性'));
      const baseN = sy.sample, baseOk = sy.agree;  // 分母统一为趋势日数
      const rate = sy.align_rate == null ? 0 : Math.max(0, Math.min(100, sy.align_rate));
      const contribTxt = (sy.contrib > 0 ? '+' : '') + sy.contrib + '%';
      syncCell = `<span class="sess-metric"><b class="${roleCls}">${sy.align_rate == null ? '—' : Math.round(sy.align_rate) + '%'}</b>
        <span class="sess-bar sync ${roleCls}"><i style="width:${rate}%"></i></span><small>${baseOk}/${baseN}天</small></span>`;
      roleTag = `<em class="sync-tag ${roleCls}">${tagTxt}</em>`;
      rowTitle += ` · 顺势率 ${sy.align_rate == null ? '—' : sy.align_rate + '%'}(${baseOk}/${baseN}天)`
        + ` · 顺势贡献 ${contribTxt} · 涨日 ${sy.up_agree}/${sy.up_days} 跌日 ${sy.down_agree}/${sy.down_days}`;
    }
    return `<div class="sess-row ${cls}${!selSet.has(s.key) ? ' picked-off' : ''}" data-key="${s.key}" title="${rowTitle}">
      <span class="sess-name"><i class="sess-pick-box">${selSet.has(s.key) ? '✓' : ''}</i><b class="sess-t">${s.key}</b><span class="sess-lbl">${s.label}</span>${tag}</span>
      <span class="sess-metric"><b class="${isHot ? 'up' : ''}">${s.burst_freq}%</b><span class="sess-bar burst"><i style="width:${bw.toFixed(0)}%"></i></span><small>${s.active_days}/${s.obs_days}天</small></span>
      <span class="sess-metric"><b class="${isQuiet ? 'calm' : ''}">${s.calm_freq}%</b><span class="sess-bar calm"><i style="width:${cw.toFixed(0)}%"></i></span></span>
      ${syncCell}
      ${roleTag}
    </div>`;
  }).join('');

  // 趋同摘要(不另起表格, 只给当前趋势与结论)
  const cur = ts && ts.current ? ts.current : null;
  const curCls = cur ? (cur.dir === 'up' ? 'up' : (cur.dir === 'down' ? 'down' : 'flat')) : 'flat';
  const syncHtml = (ts && cur) ? `<div class="sync-box" id="syncBox">
      <div class="sync-box-head">趋势趋同 <span>当前日线趋势 <b class="sync-cur ${curCls}">${cur.label}</b>（${cur.basis}）</span></div>
    </div>` : '';

  // 异变后再异变间隔 + 7日平均动能
  const rec = d.recurrence, mom = d.momentum7;
  let extraHtml = '';
  if (rec && rec.available) {
    const chips = [1, 3, 5, 7, 10].map(h => {
      const p = (rec.probs || {})[String(h)];
      if (!p || p.rate == null) return '';
      return `<span title="${p.hit}/${p.total} 轮样本"><b>${h}日内</b> ${p.rate}%</span>`;
    }).join('');
    const le = rec.last_episode;
    const lastHtml = le ? `<div class="rec-last">
      <span class="rec-last-tag ${le.dir === 'up' ? 'up' : 'down'}">${le.active ? '异变进行中' : '最近一次异变'}</span>
      <b>${le.start.slice(5)}${le.end !== le.start ? ' ~ ' + le.end.slice(5) : ''}</b>
      <span>${le.dir === 'up' ? '上涨异变' : '下跌异变'} · 持续 ${le.days} 个交易日</span>
      <em>${le.active ? '当前仍在异变窗口内' : '距今 ' + le.ago_days + ' 个交易日'}</em>
    </div>` : '';
    const eps = (rec.recent_episodes || []).slice().reverse();
    const epList = eps.length > 1 ? `<div class="rec-ep-list">近${eps.length}轮异变日期：
      ${eps.map(e => `<span class="rec-ep ${e.dir}">${e.start.slice(5)}${e.end !== e.start ? '~' + e.end.slice(5) : ''}${e.active ? '(进行中)' : ''}</span>`).join('')}
    </div>` : '';
    const p7 = (rec.probs || {})['7'] || {};
    const fmt1 = v => (v == null ? '—' : Number(v).toFixed(1));
    extraHtml += `<div class="prob-block">
      <div class="prob-title">异变后多久再异变 <span>日线口径 · 近${rec.lookback_days}个交易日 · ${rec.episodes}轮异变</span></div>
      ${lastHtml}${epList}
      <div class="rec-kpis">
        <div class="prob-card"><span>中位间隔</span><b>${fmt1(rec.cool_median)}<small>交易日</small></b></div>
        <div class="prob-card"><span>平均间隔</span><b>${fmt1(rec.cool_mean)}<small>交易日</small></b></div>
        <div class="prob-card"><span>同向再异变</span><b>${rec.same_dir_rate == null ? '—' : rec.same_dir_rate + '%'}</b></div>
        <div class="prob-card"><span>7日内再异变</span><b>${p7.rate == null ? '—' : p7.rate + '%'}</b></div>
      </div>
      <div class="rec-chips">${chips}</div>
    </div>`;
  }
  if (mom && mom.available) {
    const momCls = mom.dir === 'up' ? 'up' : (mom.dir === 'down' ? 'down' : 'flat');
    const sign = v => (v > 0 ? '+' : '') + v;
    extraHtml += `<div class="prob-block">
      <div class="prob-title">7日平均 · 趋势动能 <span>带方向的7日平均才是动能，不带方向的平均只是能量</span></div>
      <div class="mom-hero ${momCls}">
        <span class="mom-verdict">${mom.label}</span>
        <span class="mom-main">7日累计 <b>${sign(mom.cum_pct)}%</b> · 波动调整 <b>${mom.norm_atr == null ? '—' : mom.norm_atr + '×ATR'}</b> · 上涨 <b>${mom.up_days}/${mom.days}</b>天</span>
      </div>
      <div class="mom-grid">
        <span><i>7日平均异变强度(能量)</i><b>${mom.avg_burst_score ?? '—'}</b><small>能量${mom.energy}</small></span>
        <span><i>7日平均日涨跌(方向)</i><b>${sign(mom.avg_daily_pct)}%</b></span>
        <span><i>7日量比</i><b>${mom.vol_ratio7 ?? '—'}</b></span>
        <span><i>7日持仓变化</i><b>${mom.hold_chg7 == null ? '—' : sign(mom.hold_chg7) + '%'}</b></span>
      </div>
    </div>`;
  }

  // 异变后概率
  const p = d.prob || {};
  const rateTxt = (o) => o && o.total ? `${o.rate}% <small>${o.hit}/${o.total}</small>` : '<small>样本不足</small>';
  const pc = d.prob_current || {};
  const pcDist = pc.dist_pct;
  const pocNow = (pc.poc != null && pc.price != null) ? `<div class="poc-now">
      <div><span>当前价格</span><b>${pc.price}</b><small>${(pc.asof || '').slice(5)} 最新收盘</small></div>
      <div><span>当前 POC</span><b>${pc.poc}</b><small>近${pc.lookback || 48}根5分钟量价密集区</small></div>
      <div><span>距当前 POC</span><b class="${(pcDist || 0) >= 0 ? 'up' : 'down'}">${pcDist == null ? '—' : (pcDist > 0 ? '+' : '') + pcDist + '%'}</b><small>${(pcDist || 0) >= 0 ? '价格在 POC 上方' : '价格在 POC 下方'}</small></div>
    </div>` : '';
  const probCards = `
    <div class="prob-block prob-clickable" data-guide="poc" title="点击查看图解与文字说明">
      <div class="prob-title">异变后回归 POC 概率 <span>后续${d.params.lookahead}根内触及突变前成交密集区(POC±${d.params.poc_tol_pct}%)</span><em class="prob-guide-hint">图解说明 ›</em></div>
      ${pocNow}
      <div class="prob-grid">
        <div class="prob-card up"><span>上涨异变后回落POC</span><b>${rateTxt(p.poc && p.poc.up)}</b></div>
        <div class="prob-card down"><span>下跌异变后回升POC</span><b>${rateTxt(p.poc && p.poc.down)}</b></div>
      </div>
    </div>
    <div class="prob-block prob-clickable" data-guide="engulf" title="点击查看图解与文字说明">
      <div class="prob-title">异变后反向吞没概率 <span>后续${d.params.lookahead}根内出现反向实体吞没突变K线</span><em class="prob-guide-hint">图解说明 ›</em></div>
      <div class="prob-grid">
        <div class="prob-card up"><span>上涨异变后↘看跌吞没</span><b>${rateTxt(p.engulf && p.engulf.up)}</b></div>
        <div class="prob-card down"><span>下跌异变后↗看涨吞没</span><b>${rateTxt(p.engulf && p.engulf.down)}</b></div>
      </div>
    </div>
    <div class="prob-reliability ${d.prob_reliable ? 'ok' : 'warn'}">${d.prob_reliable ? '样本量已足(≥20笔)，概率仅供参考并结合结构判断' : '样本量偏少(<20笔)，概率仅作提示，不宜单独作为依据'}</div>`;

  body.innerHTML = `
    ${daysPicker}
    ${multiBar}
    <div class="sess-legend">
      <span><i class="sl-burst"></i>异变率(该时段强度≥${d.params.burst_th}的K线占比)</span>
      <span><i class="sl-calm"></i>盘整率(强度&lt;${d.params.calm_th}的K线占比)</span>
      <span><i class="sl-sync"></i>顺势率(该时段方向与当日趋势一致的天数占比)</span>
      <span>小字=出现/样本天数</span>
    </div>
    <div class="sess-plan-bar" id="sessPlanBar"></div>
    ${waveHtml}
    <div class="sess-scroll">
      <div class="sess-head"><span>时段</span><span>异变率</span><span>盘整率</span><span>顺势率</span><span>判定</span></div>
      <div class="sess-table">${slotRows}</div>
    </div>
    <div class="sess-detail" id="sessDetail"></div>
    ${syncHtml}
    ${extraHtml}
    ${probCards}
    <div class="burst-note">${d.note || ''}</div>`;
  // 波浪图点击 / 表格行点击 -> 更新下方时段明细
  const waveEl = body.querySelector('.sess-wave');
  if (waveEl) waveEl.addEventListener('click', (e) => {
    const hit = e.target.closest('.sess-hit');
    if (hit && hit.dataset.key) selectSessSlot(hit.dataset.key);
  });
  body.querySelectorAll('.sess-row').forEach(row => {
    row.addEventListener('click', () => selectSessSlot(row.dataset.key));
  });
  body.querySelectorAll('.sess-mark-item').forEach(btn => {
    btn.addEventListener('click', () => selectSessSlot(btn.dataset.key));
  });
  renderSessDetail();
  updateSessPlanBar();
  // 概率区块 -> 弹窗图解 + 文字说明
  body.querySelectorAll('.prob-clickable').forEach(el => {
    el.addEventListener('click', () => openProbGuide(el.dataset.guide || 'poc'));
  });
  // 统计天数切换
  body.querySelectorAll('.sess-day-btn').forEach(btn => {
    btn.addEventListener('click', () => setSessionDays(btn.dataset.days));
  });
  // 「时段多选」切换按钮 + 恢复全选按钮
  const selTg = $('sessSelToggle');
  if (selTg) selTg.addEventListener('click', toggleSessMulti);
  const selAllBtn = $('sessSelAll');
  if (selAllBtn) selAllBtn.addEventListener('click', resetSessSel);
  applySessSummary();
}

// 时段规律顶部: 把当前「品种/合约 + 体检方向 + 多选时段集合」一键加入明日规划/闹钟
function updateSessPlanBar() {
  const bar = $('sessPlanBar');
  if (!bar) return;
  if (!__sessCtx || !state.sessionData || !state.sessionData.available) { bar.innerHTML = ''; return; }
  const allKeys = (__sessCtx.slots || []).map(s => s.key);
  const selSet = _sessSelSet(allKeys);
  const selSlots = allKeys.filter(k => selSet.has(k));   // 当前生效的全部选中时段(按时间序)
  if (!selSlots.length) { bar.innerHTML = ''; return; }
  const slotOf = k => (__sessCtx.slots || []).find(x => x.key === k);
  const slotLabels = selSlots.map(k => { const s = slotOf(k); return s ? `${k} ${s.label}` : k; });
  const slotLabel = slotLabels.join('、');
  const shortLabel = slotLabels.length > 3
    ? `${slotLabels.slice(0, 3).join('、')} 等 ${slotLabels.length} 个时段` : slotLabel;
  const tc = (state.sessionData.trend_sync && state.sessionData.trend_sync.current) || {};
  let dir = state.entryDirection;
  let dirNote = '';
  if (dir) {
    dirNote = `方向来自刚才的${dir === 'long' ? '做多' : '做空'}体检`;
  } else if (tc.dir === 'up' || tc.dir === 'down') {
    dir = tc.dir === 'up' ? 'long' : 'short';
    dirNote = `未做体检，按当前${tc.dir === 'up' ? '上涨' : '下跌'}趋势推定，可先点左侧做多/做空体检`;
  } else {
    dir = 'long';
    dirNote = '未做体检且日线震荡，暂按做多推定，可先点左侧做多/做空体检';
  }
  const cc = state.selectedContract || {};
  const vname = (state.selectedVariety && state.selectedVariety.name) || (cc.name || '').replace(/[0-9]+$|连续/g, '');
  const csym = cc.symbol || (state.selectedVariety && state.selectedVariety.symbol) || '';
  const cname = cc.name || vname;
  // 体检执行方案(方向一致且属于当前合约时才带入)
  const ed = state.entryData;
  const edOk = !!(ed && ed.plan && state.entryDirection === dir && (!ed._symbol || ed._symbol === csym));
  const edPlan = edOk ? ed.plan : null;
  // 当前 POC 与所选时段集合简报(按所选时段汇总)
  const pc = state.sessionData.prob_current || {};
  const chosen = selSlots.map(slotOf).filter(Boolean);
  const syList = selSlots.map(k => (__sessCtx.syncMap || {})[k]).filter(x => x && x.align_rate != null);
  const avgOf = (arr, key) => arr.length ? Math.round(arr.reduce((a, x) => a + (Number(x[key]) || 0), 0) / arr.length) : 0;
  const timingNote = `${selSlots.length} 个时段平均：异变率 ${avgOf(chosen, 'burst_freq')}% / 盘整率 ${avgOf(chosen, 'calm_freq')}%`
    + (syList.length ? `；平均顺势率 ${avgOf(syList, 'align_rate')}%（${syList.length} 个时段有样本）` : '');

  const planBits = [];
  if (edPlan) {
    if (edPlan.entry_zone || edPlan.entry != null) {
      planBits.push(`入场区 <b>${_hesc(edPlan.entry_zone || _pgNum(edPlan.entry))}</b>`);
    }
    if (edPlan.stop != null) planBits.push(`止损 <b>${_pgNum(edPlan.stop)}</b>`);
    if (edPlan.target1 != null) planBits.push(`目标1 <b>${_pgNum(edPlan.target1)}</b>`);
    if (edPlan.target2 != null) planBits.push(`目标2 <b>${_pgNum(edPlan.target2)}</b>`);
    if (edPlan.rr != null) planBits.push(`盈亏比 <b>${_pgNum(edPlan.rr)}</b>`);
  }
  const carryHtml = edPlan
    ? `<div class="sess-plan-carry"><span class="spc-tag">带入执行方案</span>${planBits.join(' · ') || '仅带方向与时段'}</div>`
    : `<div class="sess-plan-carry warn"><span class="spc-tag warn">未做${dir === 'long' ? '做多' : '做空'}体检</span><span>只带方向、时段与 POC；<button type="button" class="sess-go-entry" id="sessGoEntryBtn" data-dir="${dir}">去${dir === 'long' ? '做多' : '做空'}体检</button></span></div>`;
  const pocHtml = pc.poc != null
    ? `<div class="sess-plan-poc">当前 POC <b>${_pgNum(pc.poc)}</b>${pc.price != null ? ` · 现价 <b>${_pgNum(pc.price)}</b>` : ''}${pc.dist_pct != null ? ` · 距 POC <b class="${pc.dist_pct >= 0 ? 'up' : 'down'}">${pc.dist_pct > 0 ? '+' : ''}${pc.dist_pct}%</b>` : ''}<small>近${pc.lookback || 48}根5分钟成交量密集区</small></div>`
    : '';

  bar.innerHTML = `
    <div class="sess-plan-info">
      <span class="sess-plan-tag">明日规划</span>
      将 <b>${_hesc(vname)} ${_hesc(csym)}</b> · <b class="${dir === 'long' ? 'up' : 'down'}">${dir === 'long' ? '▲ 做多' : '▼ 做空'}</b> · <b title="${_hesc(slotLabel)}">${_hesc(shortLabel)}</b> 加入
      <small>${_hesc(dirNote)}；点时段可增/删选中，加入后每个时段单独一条提醒、过点自动消除</small>
      ${carryHtml}
      ${pocHtml}
    </div>
    <button type="button" id="sessAddPlanBtn" class="btn-mini sess-add-plan">＋ 加到明日规划</button>`;
  const goBtn = $('sessGoEntryBtn');
  if (goBtn) goBtn.addEventListener('click', () => {
    if (typeof checkEntry === 'function') checkEntry(goBtn.dataset.dir || dir);
  });
  const btn = $('sessAddPlanBtn');
  if (btn) btn.addEventListener('click', () => {
    // 每个时段单独一条规划/闹钟: 某个时段过点后只自动清除那一条, 其余保留
    const now = new Date();
    const tomorrow = new Date(); tomorrow.setDate(tomorrow.getDate() + 1);
    const tomorrowStr = _localDateStr(tomorrow);
    let added = 0, postponed = 0, dup = 0, blocked = 0;
    selSlots.forEach(k => {
      const [hh, mm] = _slotMinus10(k).split(':').map(Number);
      const future = new Date(now.getFullYear(), now.getMonth(), now.getDate(), hh, mm, 0).getTime() > Date.now();
      if (!future) postponed++;
      const s = slotOf(k);
      const sy = (__sessCtx.syncMap || {})[k] || {};
      const oneTimingNote = [
        sy.align_rate != null ? `该时段顺势率 ${Math.round(sy.align_rate)}%${sy.sample ? `（${sy.agree}/${sy.sample}天）` : ''}` : '',
        s ? `异变率 ${s.burst_freq}% / 盘整率 ${s.calm_freq}%` : '',
      ].filter(Boolean).join('；');
      const ok = addPlanEntry({
        date: future ? _todayStr() : tomorrowStr, symbol: csym, name: vname, contract: cname,
        direction: dir, slots: [k],
        source: edPlan ? `走势分析·${dir === 'long' ? '做多' : '做空'}体检` : '时段规律',
        entry: edPlan ? edPlan.entry : null,
        entryZone: edPlan ? (edPlan.entry_zone || (edPlan.entry != null ? String(edPlan.entry) : '')) : '',
        stop: edPlan ? edPlan.stop : null,
        target: edPlan ? edPlan.target1 : null,
        target2: edPlan ? edPlan.target2 : null,
        rr: edPlan ? edPlan.rr : null,
        poc: pc.poc, pocPrice: pc.price, pocDist: pc.dist_pct,
        pocNote: pc.poc != null ? `当前 POC ${_pgNum(pc.poc)}（近${pc.lookback || 48}根5分钟成交量密集区）` : '',
        timing: s ? `${k} ${s.label}` : k,
        timingNote: oneTimingNote,
      });
      if (ok) added++;
      else if (state.planList.length >= 30) blocked++;
      else dup++;
    });
    if (added) {
      const bits = [`已加入 ${added} 条闹钟提醒（每时段独立，过点自动消除）`];
      if (postponed) bits.push(`${postponed} 个今日已过时段顺延到明天`);
      if (dup) bits.push(`${dup} 条已存在`);
      if (blocked) bits.push(`${blocked} 条超出 30 条上限未加入`);
      toast(bits.join('；'), 'success');
    }
  });
}

// ---------- 异变后概率: 弹窗图解 + 文字说明 ----------
function _pgNum(v, dec = 2) {
  if (v == null || v === '' || !isFinite(Number(v))) return '—';
  const n = Number(v);
  const p = Math.pow(10, dec);
  return String(Math.round(n * p) / p);
}

function _pgRate(o) {
  if (!o || !o.total || o.rate == null) {
    return { has: false, txt: '样本不足', missTxt: '—', rate: null, hit: 0, total: 0, missHit: 0, miss: null };
  }
  const miss = Math.round((100 - o.rate) * 10) / 10;
  const missHit = o.total - o.hit;
  return {
    has: true, rate: o.rate, hit: o.hit, total: o.total, miss, missHit,
    txt: `${o.rate}%（${o.hit}/${o.total}）`,
    missTxt: `${miss}%（${missHit}/${o.total}）`,
  };
}

function _pgCandle(cx, top, bottom, hi, lo, color, w = 12) {
  return `<line x1="${cx}" y1="${hi}" x2="${cx}" y2="${lo}" stroke="${color}" stroke-width="1.4"/>` +
    `<rect x="${(cx - w / 2).toFixed(1)}" y="${Math.min(top, bottom)}" width="${w}" height="${Math.abs(bottom - top).toFixed(1)}" rx="1.2" fill="${color}"/>`;
}

function _probGuideSvgPoc(d) {
  const up = '#f85149', dn = '#3fb950', poc = '#a78bfa';
  const pc = (d && d.prob_current) || {}, pr = (d && d.prob) || {}, params = (d && d.params) || {};
  const priceTxt = _pgNum(pc.price), pocTxt = _pgNum(pc.poc);
  const dist = pc.dist_pct;
  const distTxt = dist == null ? '—' : `${dist > 0 ? '+' : ''}${dist}%`;
  const above = (dist || 0) >= 0;
  const relTxt = dist == null ? '暂无读数' : (above ? '价格在 POC 上方' : '价格在 POC 下方');
  const distColor = dist == null ? '#cbd5e1' : (above ? '#ff9ba7' : '#7ee6c0');
  const tol = params.poc_tol_pct == null ? 0.15 : params.poc_tol_pct;
  const tolAbs = (pc.poc != null && tol != null) ? Number(pc.poc) * Number(tol) / 100 : null;
  const tolTxt = tolAbs != null ? `±${tol}%≈±${_pgNum(tolAbs, 1)}` : `±${tol}%`;
  const look = params.lookahead == null ? 12 : params.lookahead;
  const lookback = pc.lookback == null ? (params.poc_lookback || 48) : pc.lookback;
  const A = _pgRate(pr.poc && pr.poc.up), B = _pgRate(pr.poc && pr.poc.down);
  return `<svg class="pg-svg" viewBox="0 0 640 310" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <marker id="pgArrowG" markerWidth="7" markerHeight="7" refX="5" refY="3.5" orient="auto"><path d="M0,0 L7,3.5 L0,7 Z" fill="#7ee6c0"/></marker>
      <marker id="pgArrowR" markerWidth="7" markerHeight="7" refX="5" refY="3.5" orient="auto"><path d="M0,0 L7,3.5 L0,7 Z" fill="#fda4af"/></marker>
    </defs>
    <rect x="0" y="0" width="640" height="310" rx="10" fill="rgba(7,11,20,.55)" stroke="rgba(148,163,184,.14)"/>
    <!-- 当前实际读数条 -->
    <rect x="12" y="8" width="616" height="42" rx="7" fill="rgba(167,139,250,.08)" stroke="rgba(167,139,250,.26)"/>
    <text x="24" y="25" font-size="10.5" fill="#93a4c4">当前价 <tspan fill="#e0f2fe" font-weight="700">${priceTxt}</tspan></text>
    <text x="152" y="25" font-size="10.5" fill="#93a4c4">当前 POC <tspan fill="#c4b5fd" font-weight="700">${pocTxt}</tspan></text>
    <text x="316" y="25" font-size="10.5" fill="#93a4c4">距 POC <tspan fill="${distColor}" font-weight="700">${distTxt}</tspan><tspan fill="#93a4c4">（${relTxt}）</tspan></text>
    <text x="24" y="41" font-size="9" fill="#8fa3c0">POC 价区 ${tolTxt}　回看 ${lookback} 根 5 分钟成交量密集区　观察窗口 后续 ${look} 根（约 1 小时）</text>
    <line x1="320" y1="78" x2="320" y2="236" stroke="rgba(148,163,184,.2)" stroke-dasharray="3 4"/>
    <text x="16" y="68" font-size="11" font-weight="600" fill="#7dd3fc">① 命中：异变后回落/回升触及 POC${A.has ? ' · 上涨后 ' + A.txt : ''}</text>
    <text x="336" y="68" font-size="11" font-weight="600" fill="#93a4c4">② 未命中：继续远离 POC${A.has ? ' · 上涨后 ' + A.missTxt : ''}</text>
    <!-- POC 带(两侧同一水平价) -->
    <rect x="16" y="184" width="286" height="15" fill="rgba(167,139,250,.16)" stroke="rgba(167,139,250,.45)" stroke-dasharray="4 3"/>
    <line x1="16" y1="191.5" x2="302" y2="191.5" stroke="#a78bfa" stroke-width="1" stroke-dasharray="5 3"/>
    <text x="22" y="195.5" font-size="8.5" fill="#ddd6fe">POC ${pocTxt}（${tolTxt}）</text>
    <rect x="336" y="184" width="286" height="15" fill="rgba(167,139,250,.16)" stroke="rgba(167,139,250,.45)" stroke-dasharray="4 3"/>
    <line x1="336" y1="191.5" x2="622" y2="191.5" stroke="#a78bfa" stroke-width="1" stroke-dasharray="5 3"/>
    <text x="342" y="195.5" font-size="8.5" fill="#ddd6fe">POC ${pocTxt}（${tolTxt}）</text>
    <!-- 左: 异变前横盘 -->
    ${_pgCandle(42, 181, 191, 177, 195, up, 8)}
    ${_pgCandle(58, 184, 194, 180, 198, dn, 8)}
    ${_pgCandle(74, 179, 189, 175, 193, up, 8)}
    ${_pgCandle(90, 183, 192, 179, 196, dn, 8)}
    ${_pgCandle(106, 178, 188, 174, 192, up, 8)}
    <text x="24" y="214" font-size="8.5" fill="#93a4c4">异变前 ${lookback} 根横盘</text>
    <!-- 左: 上涨异变 -->
    <line x1="130" y1="86" x2="130" y2="232" stroke="rgba(125,211,252,.35)" stroke-dasharray="3 3"/>
    ${_pgCandle(152, 128, 184, 120, 196, up, 16)}
    <text x="132" y="112" font-size="9.5" fill="#ff9ba7">上涨异变 K 线</text>
    <text x="136" y="248" font-size="8.5" fill="#7dd3fc">后续${look}根观察窗口 →</text>
    <!-- 左: 回落 -->
    ${_pgCandle(196, 136, 152, 130, 158, dn, 12)}
    ${_pgCandle(220, 148, 166, 142, 172, dn, 12)}
    ${_pgCandle(244, 162, 180, 156, 186, dn, 12)}
    ${_pgCandle(268, 176, 192, 170, 198, dn, 12)}
    <path d="M182 140 C200 148 210 164 224 172" fill="none" stroke="#7ee6c0" stroke-width="1.6" stroke-dasharray="4 3" marker-end="url(#pgArrowG)"/>
    <text x="176" y="126" font-size="8.5" fill="#7ee6c0">回落触及 → 命中 ${A.txt}</text>
    <!-- 右: 异变前横盘 -->
    ${_pgCandle(358, 182, 192, 178, 196, dn, 8)}
    ${_pgCandle(374, 180, 190, 176, 194, up, 8)}
    ${_pgCandle(390, 184, 194, 180, 198, dn, 8)}
    ${_pgCandle(406, 179, 189, 175, 193, up, 8)}
    ${_pgCandle(422, 183, 192, 179, 196, dn, 8)}
    <!-- 右: 异变 -->
    <line x1="444" y1="86" x2="444" y2="232" stroke="rgba(125,211,252,.35)" stroke-dasharray="3 3"/>
    ${_pgCandle(466, 132, 186, 124, 198, up, 16)}
    <text x="384" y="108" font-size="9.5" fill="#ff9ba7">上涨异变 K 线</text>
    <!-- 右: 远离 -->
    ${_pgCandle(510, 112, 128, 104, 134, up, 12)}
    ${_pgCandle(534, 98, 114, 90, 120, up, 12)}
    ${_pgCandle(558, 84, 98, 76, 104, up, 12)}
    ${_pgCandle(582, 72, 84, 64, 90, up, 12)}
    <path d="M500 110 C518 96 538 84 556 78" fill="none" stroke="#fda4af" stroke-width="1.6" stroke-dasharray="4 3" marker-end="url(#pgArrowR)"/>
    <text x="336" y="248" font-size="8.5" fill="#fda4af">继续走高 → 未命中 ${A.missTxt}<tspan fill="#93a4c4">（窗口内未触及紫色价区）</tspan></text>
    <!-- 底部双向实际概率 -->
    <rect x="12" y="258" width="616" height="44" rx="7" fill="rgba(7,11,20,.45)" stroke="rgba(148,163,184,.16)"/>
    <text x="24" y="276" font-size="9.5" fill="#93a4c4">上涨异变后回落 POC：<tspan fill="#7ee6c0" font-weight="700">命中 ${A.txt}</tspan><tspan fill="#93a4c4">　</tspan><tspan fill="#fda4af">未命中 ${A.missTxt}</tspan></text>
    <text x="24" y="293" font-size="9.5" fill="#93a4c4">下跌异变后回升 POC：<tspan fill="#7ee6c0" font-weight="700">命中 ${B.txt}</tspan><tspan fill="#93a4c4">　</tspan><tspan fill="#fda4af">未命中 ${B.missTxt}</tspan></text>
    <text x="470" y="276" font-size="9" fill="#8fa3c0">观察窗口 ${look} 根</text>
    <text x="470" y="293" font-size="9" fill="#8fa3c0">容差 ${tolTxt}</text>
  </svg>`;
}

function _probGuideSvgEngulf(d) {
  const up = '#f85149', dn = '#3fb950';
  const pr = (d && d.prob) || {}, params = (d && d.params) || {};
  const A = _pgRate(pr.engulf && pr.engulf.up), B = _pgRate(pr.engulf && pr.engulf.down);
  const look = params.lookahead == null ? 12 : params.lookahead;
  const burstTh = params.burst_th == null ? 58 : params.burst_th;
  const le = d && d.recurrence && d.recurrence.last_episode;
  const lastTxt = le ? `最近异变 ${le.start.slice(5)}${le.end !== le.start ? '~' + le.end.slice(5) : ''}（${le.dir === 'up' ? '上涨' : '下跌'}${le.active ? '·进行中' : ''}）` : '';
  return `<svg class="pg-svg" viewBox="0 0 640 310" xmlns="http://www.w3.org/2000/svg">
    <rect x="0" y="0" width="640" height="310" rx="10" fill="rgba(7,11,20,.55)" stroke="rgba(148,163,184,.14)"/>
    <!-- 顶部实际参数条 -->
    <rect x="12" y="8" width="616" height="42" rx="7" fill="rgba(56,189,248,.06)" stroke="rgba(56,189,248,.2)"/>
    <text x="24" y="25" font-size="10.5" fill="#93a4c4">异变阈值 强度≥<tspan fill="#e0f2fe" font-weight="700">${burstTh}</tspan>　观察窗口 后续 <tspan fill="#e0f2fe" font-weight="700">${look}</tspan> 根 5 分钟 K 线${lastTxt ? '　' + lastTxt : ''}</text>
    <text x="24" y="41" font-size="9" fill="#8fa3c0">当前读数：上涨异变后看跌吞没 ${A.txt}　下跌异变后看涨吞没 ${B.txt}</text>
    <line x1="320" y1="78" x2="320" y2="236" stroke="rgba(148,163,184,.2)" stroke-dasharray="3 4"/>
    <text x="16" y="68" font-size="11" font-weight="600" fill="#ff9ba7">① 上涨异变 → 看跌吞没 · 命中 ${A.txt}</text>
    <text x="336" y="68" font-size="11" font-weight="600" fill="#7ee6c0">② 下跌异变 → 看涨吞没 · 命中 ${B.txt}</text>
    <!-- 左: 阳线突变 + 阴线吞没 -->
    <line x1="52" y1="86" x2="52" y2="226" stroke="rgba(125,211,252,.35)" stroke-dasharray="3 3"/>
    <text x="24" y="242" font-size="8.5" fill="#93a4c4">观察窗口：异变后 ${look} 根内任一根</text>
    ${_pgCandle(122, 130, 190, 116, 202, up, 26)}
    <text x="86" y="104" font-size="9.5" fill="#ff9ba7">异变阳线（突破）</text>
    <!-- 实体包住示意: 阴线实体 114..210 包住 130..190 -->
    <rect x="152" y="114" width="46" height="96" rx="2" fill="none" stroke="#7ee6c0" stroke-dasharray="4 3"/>
    ${_pgCandle(176, 114, 210, 102, 222, dn, 26)}
    <text x="208" y="140" font-size="9.5" fill="#7ee6c0">后一根阴线</text>
    <text x="208" y="156" font-size="9" fill="#93a4c4">实体完全包住</text>
    <text x="208" y="172" font-size="9" fill="#93a4c4">突变阳线实体</text>
    <line x1="204" y1="148" x2="186" y2="154" stroke="#7ee6c0" stroke-width="1" stroke-dasharray="3 2"/>
    <text x="24" y="260" font-size="9" fill="#fda4af">未命中 ${A.missTxt}（窗口内未出现看跌吞没）</text>
    <!-- 右: 阴线突变 + 阳线吞没 -->
    <line x1="372" y1="86" x2="372" y2="226" stroke="rgba(125,211,252,.35)" stroke-dasharray="3 3"/>
    ${_pgCandle(442, 130, 190, 116, 202, dn, 26)}
    <text x="406" y="104" font-size="9.5" fill="#7ee6c0">异变阴线（破位）</text>
    <rect x="472" y="114" width="46" height="96" rx="2" fill="none" stroke="#fda4af" stroke-dasharray="4 3"/>
    ${_pgCandle(496, 114, 210, 102, 222, up, 26)}
    <text x="528" y="140" font-size="9.5" fill="#fda4af">后一根阳线</text>
    <text x="528" y="156" font-size="9" fill="#93a4c4">实体完全包住</text>
    <text x="528" y="172" font-size="9" fill="#93a4c4">突变阴线实体</text>
    <line x1="524" y1="148" x2="506" y2="154" stroke="#fda4af" stroke-width="1" stroke-dasharray="3 2"/>
    <text x="336" y="260" font-size="9" fill="#fda4af">未命中 ${B.missTxt}（窗口内未出现看涨吞没）</text>
    <!-- 底部实际概率 -->
    <rect x="12" y="268" width="616" height="34" rx="7" fill="rgba(7,11,20,.45)" stroke="rgba(148,163,184,.16)"/>
    <text x="24" y="289" font-size="9.5" fill="#93a4c4">看跌吞没（上涨后）：<tspan fill="#7ee6c0" font-weight="700">命中 ${A.txt}</tspan><tspan fill="#93a4c4">　</tspan><tspan fill="#fda4af">未命中 ${A.missTxt}</tspan><tspan fill="#93a4c4">　　看涨吞没（下跌后）：</tspan><tspan fill="#7ee6c0" font-weight="700">命中 ${B.txt}</tspan><tspan fill="#93a4c4">　</tspan><tspan fill="#fda4af">未命中 ${B.missTxt}</tspan></text>
  </svg>`;
}

function openProbGuide(focus = 'poc') {
  const modal = $('idxModal');
  if (!modal) return;
  const d = state.sessionData;
  if (!d || !d.available) return;
  if (idxModalChart) { try { idxModalChart.remove(); } catch (e) {} idxModalChart = null; }
  if (typeof signalKlineChart !== 'undefined' && signalKlineChart) { try { signalKlineChart.remove(); } catch (e) {} signalKlineChart = null; }
  const box = $('idxModalChart');
  const boxEl = modal.querySelector('.idx-modal-box');
  const sub = $('idxModalMeta'), foot = $('idxModalFoot');
  const p = d.prob || {}, pc = d.prob_current || {};
  const nm = (state.selectedVariety && state.selectedVariety.name) || d.name || d.symbol || '';
  const sym = (state.selectedContract && state.selectedContract.symbol) || d.symbol || '';
  const rateTxt = o => (!o || !o.total) ? '<b>样本不足</b>' : `<b>${o.rate}%</b><small> ${o.hit}/${o.total}</small>`;
  const dist = pc.dist_pct;
  const distTxt = dist == null ? '—' : `${dist > 0 ? '+' : ''}${dist}%`;
  const aboveTxt = (dist || 0) >= 0 ? '价格在 POC 上方' : '价格在 POC 下方';
  const pocUp = rateTxt(p.poc && p.poc.up), pocDn = rateTxt(p.poc && p.poc.down);
  const engUp = rateTxt(p.engulf && p.engulf.up), engDn = rateTxt(p.engulf && p.engulf.down);

  modal.hidden = false;
  if (boxEl) boxEl.classList.add('guide-mode');
  if (foot) foot.innerHTML = '';
  $('idxModalName').textContent = `${nm} ${sym} · 异变后走势概率图解`;
  $('idxModalIcon').textContent = '📈';
  sub.innerHTML = `<span class="idx-meta-name">${_hesc(nm)} ${_hesc(sym)} · 图解与口径说明</span>` +
    `<span class="idx-sig-badge dir-bull">上涨后回落POC ${pocUp}</span>` +
    `<span class="idx-sig-badge dir-bear">下跌后回升POC ${pocDn}</span>` +
    `<span class="idx-meta-n">现价 ${pc.price ?? '—'} · 当前POC ${pc.poc ?? '—'}（${distTxt}，${aboveTxt}）</span>`;

  const pocSec = `<div class="pg-sec ${focus === 'poc' ? 'focus' : ''}" id="pgSecPoc">
    <div class="pg-sec-head"><b>一、异变后回归 POC 概率</b><span>后面 12 根 5 分钟线（约 1 小时）内，价格是否回到突变前的成交密集区</span></div>
    <div class="pg-svg-scroll">${_probGuideSvgPoc(d)}</div>
    <div class="pg-swipe-hint">← 左右滑动查看完整示意图 →</div>
    <div class="pg-caption"><i style="background:#a78bfa"></i>紫色带 = 突变前 48 根 5 分钟线的成交量密集价 POC（容差 ±${d.params.poc_tol_pct}%） · 红/绿蜡烛 = 异变 K 线与后续走势</div>
    <div class="pg-rows">
      <div class="pg-row"><b>怎么算</b>异变 K 线出现前 48 根 5 分钟线，把价格分 24 个桶统计成交量，成交量最大的桶中价就是 POC（紫色带）；异变后 12 根内，任一根 K 线的最高价或最低价碰到 POC±${d.params.poc_tol_pct}% 就记一次「回归命中」。</div>
      <div class="pg-row"><b>当前读数</b>上涨异变后回落 POC <em>${p.poc && p.poc.up ? p.poc.up.rate + '%（' + p.poc.up.hit + '/' + p.poc.up.total + '）' : '样本不足'}</em>；下跌异变后回升 POC <em>${p.poc && p.poc.down ? p.poc.down.rate + '%（' + p.poc.down.hit + '/' + p.poc.down.total + '）' : '样本不足'}</em>。当前价 <em>${pc.price ?? '—'}</em>，当前 POC <em>${pc.poc ?? '—'}</em>，距 POC <em>${distTxt}</em>（${aboveTxt}）。</div>
      <div class="pg-row"><b>怎么用</b>概率高 → 异变冲出去后容易回补密集区，追涨/追跌前先等回踩 POC，或把 POC 当短线目标参考；概率低 → 异变更像有效脱离密集区，回踩概率小，可更多顺势看延续。上涨异变看「回落 POC」，下跌异变看「回升 POC」。</div>
      <div class="pg-row"><b>注意</b>POC 是历史成交量密集价，不是铁支撑/阻力；12 根窗口只覆盖约 1 小时，不预测更远走势；样本不足 20 笔时只作过程提示。</div>
    </div>
  </div>`;

  const engSec = `<div class="pg-sec ${focus === 'engulf' ? 'focus' : ''}" id="pgSecEngulf">
    <div class="pg-sec-head"><b>二、异变后反向吞没概率</b><span>后面 12 根内是否出现反向实体吞没突变 K 线（动量衰竭信号）</span></div>
    <div class="pg-svg-scroll">${_probGuideSvgEngulf(d)}</div>
    <div class="pg-swipe-hint">← 左右滑动查看完整示意图 →</div>
    <div class="pg-caption"><i style="background:#7ee6c0"></i>只看实体：后一根 K 线的实体完全包住前一根突变 K 线实体，不要求影线也包住</div>
    <div class="pg-rows">
      <div class="pg-row"><b>怎么算</b>上涨异变后出现看跌吞没：后面某根阴线的实体完全包住突变阳线实体（阴线开盘 ≥ 突变阳线收盘，阴线收盘 ≤ 突变阳线开盘）；下跌异变后看涨吞没相反。后续 12 根内任一根满足即命中。</div>
      <div class="pg-row"><b>当前读数</b>上涨异变后↘看跌吞没 <em>${p.engulf && p.engulf.up ? p.engulf.up.rate + '%（' + p.engulf.up.hit + '/' + p.engulf.up.total + '）' : '样本不足'}</em>；下跌异变后↗看涨吞没 <em>${p.engulf && p.engulf.down ? p.engulf.down.rate + '%（' + p.engulf.down.hit + '/' + p.engulf.down.total + '）' : '样本不足'}</em>。</div>
      <div class="pg-row"><b>怎么用</b>吞没是动量衰竭 / 反转的 K 线证据。命中率低 → 该品种异变后很少立刻被反向吞没，别因为一根反向 K 线就急着抄底摸顶；命中率高 → 追单容易被反打，需等回抽确认。它和 POC 回归独立统计，可叠加看：既回落 POC 又出现反向吞没时，反转提示更强。</div>
      <div class="pg-row"><b>注意</b>吞没只是形态，不保证反转；需结合量能、趋势方向与当前位置综合判断。</div>
    </div>
  </div>`;

  box.innerHTML = `<div class="pg-wrap">${pocSec}${engSec}
    <div class="pg-foot">口径：基于该品种最近 ${d.days} 个交易日 5 分钟线历史异变点统计（异变强度≥${d.params.burst_th}、前瞻 ${d.params.lookahead} 根）；概率是历史频率，样本 &lt;20 笔仅供参考，不构成交易信号。</div>
  </div>`;
  requestAnimationFrame(() => {
    if (box) box.scrollTop = 0;
    const el = box.querySelector('.pg-sec.focus');
    if (el) el.scrollIntoView({ block: 'nearest' });
  });
}

// ==================== 初始化 ====================
loadVarieties();
// 注: 「添加桌面卡片」浮条已移到 index.html 内联脚本, 保证 App 内一定注入

// ==================== 交易者作战台: 拍板/逆向/风控 + 盘口拆解 + 板块全景 + 逐笔对账 ====================
let __decisionTimer = 0, __decisionBusy = false;
function scheduleDecisionRefresh() {
  if (__decisionTimer) clearTimeout(__decisionTimer);
  __decisionTimer = setTimeout(() => { __decisionTimer = 0; loadDecision(true); }, 900);
}
async function loadDecision(silent = false) {
  const body = $('decisionBody');
  if (!body || !state.selectedContract) return;
  if (__decisionBusy) return;
  __decisionBusy = true;
  const period = document.querySelector('#periodGroup button.active')?.dataset.period || 'daily';
  const limit = parseInt($('barLimit').value) || 240;
  const sym = state.selectedContract.symbol, nm = state.selectedContract.name;
  try {
    const res = await fetch('/api/decision', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol: sym, name: nm, period, limit, votes: state.gateVotes || {} }),
      cache: 'no-store',
    });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const d = await res.json();
    renderDecision(d);
  } catch (e) {
    if (!silent) body.innerHTML = `<div class="temp-empty">拍板暂不可用（${escHtml(e.message)}）</div>`;
  } finally { __decisionBusy = false; }
}
function renderDecision(d) {
  const body = $('decisionBody'), chip = $('decisionChip');
  const chartBtn = $('decisionChartBtn'), alertBtn = $('priceAlertBtn');
  if (!body) return;
  state.currentDecision = d;
  if (!d.available) { body.innerHTML = `<div class="empty-hint">${escHtml(d.reason || '暂不可用')}</div>`; if (chip) chip.textContent=''; if (chartBtn) chartBtn.hidden = true; if (alertBtn) alertBtn.hidden = true; return; }
  if (chartBtn) chartBtn.hidden = false;
  if (alertBtn) alertBtn.hidden = false;
  const a = d.decision, ev = d.evidence, ct = d.contrarian, rk = d.risk;
  const actCls = a.action === 'long' ? 'up' : (a.action === 'short' ? 'down' : 'flat');
  if (chip) { chip.textContent = a.action_cn; chip.className = 'hd-chip ' + actCls; }
  const kpi = (k, v, cls='') => `<div class="desk-kpi"><span>${k}</span><b class="${cls}">${v}</b></div>`;
  const flags = ct.flags.map(f => `<div class="desk-flag">⚠ ${escHtml(f)}</div>`).join('');
  const nodos = a.no_do.map(x => `<li>${escHtml(x)}</li>`).join('');
  const rules = rk.rules.map(x => `<li>${escHtml(x)}</li>`).join('');
  const wrong = ct.wrong_signals.map(x => `<li>${escHtml(x)}</li>`).join('');
  body.innerHTML = `
    <div class="desk-verdict ${actCls}">
      <div class="desk-verdict-main">${escHtml(a.action_cn)}</div>
      <div class="desk-verdict-sub">${escHtml(a.reason)}</div>
    </div>
    ${a.alt ? `<div class="desk-flag">备选方案（与总闸不一致，暂不执行）：${escHtml(a.alt.action_cn)} · 体检 ${a.alt.score} 分 · 盈亏比 ${a.alt.rr}；下方价位仅供总闸转向后参考</div>` : ''}
    <div class="desk-kpis">
      ${kpi(a.alt ? '备选入场' : '入场触发', a.entry)}${kpi(a.alt ? '备选证伪' : '证伪价', a.stop, 'down')}${kpi(a.alt ? '备选目标' : '第一目标', a.target, 'up')}${kpi('盈亏比', a.rr)}
    </div>
    <div class="desk-note decision-kline-link" id="decisionKlineLink" title="点击在K线图上用价位线直观查看">📈 点击在K线图上标注入场触发 / 证伪价 / 第一目标 / 反手量度目标 · <span style="color:#7dd3fc">可一键设到价提醒</span></div>
    <div class="desk-sec">证据强度 · 量化建模 <span class="desk-ev ${ev.score >= 75 ? 'up' : ev.score >= 50 ? '' : 'warn'}">${ev.score} / 100 · ${escHtml(ev.label)}</span></div>
    <div class="desk-note">已加载 ${ev.loaded}/12 模块 · 总闸 ${escHtml(ev.gate_bias || '—')} · 同向 ${ev.agree} · 方向不清 ${ev.unclear}；${escHtml(ev.note)}</div>
    ${ev.conflict ? `<div class="desk-flag">⚠ ${escHtml(ev.conflict)}</div>` : ''}
    <div class="desk-sec">逆向推演 · 拥挤度 <span class="desk-crowd ${ct.crowd_level === '高' ? 'warn' : ct.crowd_level === '中' ? '' : 'ok'}">拥挤度 ${escHtml(ct.crowd_level)}</span></div>
    ${flags || '<div class="desk-note">未触发明显拥挤条件</div>'}
    <div class="desk-note">${escHtml(ct.tip)}</div>
    <div class="desk-script">
      <div><b>证伪即认错：</b>${escHtml(ct.invalidation)}</div>
      <div><b>反手剧本：</b>${escHtml(ct.reverse_dir)}${ct.reverse_target != null ? ` · 量度目标 ${ct.reverse_target}` : ''}</div>
      <div><b>常见认错信号：</b><ul>${wrong}</ul></div>
    </div>
    <div class="desk-sec">严控仓位 · 风控纪律 <span class="desk-tier ${rk.tier}">${escHtml(rk.tier_cn)}</span></div>
    <div class="desk-note">${escHtml(rk.apply)}</div>
    <div class="desk-two">
      <div><b>不做清单</b><ul>${nodos}</ul></div>
      <div><b>风险预算与纪律</b><ul>${rules}</ul></div>
    </div>
    <div class="desk-foot">${escHtml(d.note)}</div>`;
  const link = $('decisionKlineLink');
  if (link) link.addEventListener('click', () => openDecisionKline(d));
}

// 拍板 → 弹窗 K 线: 用水平价位线标注入场触发/证伪价/第一目标/现价/反手目标/摆动高低
let decisionChart = null;
async function openDecisionKline(d) {
  const modal = $('idxModal');
  if (!modal || !d || !d.available || !state.selectedContract) return;
  const sym = state.selectedContract.symbol, nm = state.selectedContract.name || sym;
  const a = d.decision || {}, lv = d.levels || {};
  const fmt = v => (v == null || !isFinite(Number(v))) ? '—' : Number(v).toLocaleString();
  const period = document.querySelector('#periodGroup button.active')?.dataset.period || 'daily';
  const limit = parseInt($('barLimit').value) || 240;
  modal.hidden = false;
  $('idxModalName').textContent = `${nm} ${sym} · 拍板价位线`;
  $('idxModalIcon').textContent = '🎯';
  $('idxModalMeta').innerHTML = '<span class="idx-loading">正在加载K线与拍板价位标注…</span>';
  $('idxModalFoot').innerHTML = '';
  if (decisionChart) { try { decisionChart.remove(); } catch (e) {} decisionChart = null; }
  if (tapeChart) { try { tapeChart.remove(); } catch (e) {} tapeChart = null; }
  if (signalKlineChart) { try { signalKlineChart.remove(); } catch (e) {} signalKlineChart = null; }
  if (idxModalChart) { try { idxModalChart.remove(); } catch (e) {} idxModalChart = null; }
  if (readinessChart) { try { readinessChart.remove(); } catch (e) {} readinessChart = null; }
  if (hyModalChart) { try { hyModalChart.remove(); } catch (e) {} hyModalChart = null; }
  const headDesc =
    `<span class="idx-meta-name">${escHtml(nm)} ${escHtml(sym)} · ${escHtml(a.action_cn || '')}</span>` +
    `<span class="idx-sig-badge">入场 ${fmt(a.entry)} · 证伪 ${fmt(a.stop)} · 目标 ${fmt(a.target)}</span>` +
    `<div class="idx-sig-desc">蓝线=现价 · 青线=入场触发 · 红线=证伪价/止损 · 绿线=第一目标 · 橙虚线=反手量度目标 · 紫虚线=摆动高低/POC</div>`;
  $('idxModalMeta').innerHTML = headDesc;
  const draw = async (p, lim) => {
    const box = $('idxModalChart');
    const res = await fetch(`/api/bars?symbol=${encodeURIComponent(sym)}&period=${encodeURIComponent(p)}&limit=${lim}`, { cache: 'no-store' });
    const r = await res.json();
    const bars = r.bars || [];
    if (!bars.length) throw new Error('暂无该合约K线数据');
    const minute = p !== 'daily';
    const toTime = t => {
      const str = String(t || '');
      if (!minute) return str.slice(0, 10);
      const ms = Date.parse(str.slice(0, 19).replace(' ', 'T'));
      return isFinite(ms) ? Math.floor(ms / 1000) : null;
    };
    const candles = bars.map(b => ({
      time: toTime(b.time), open: +b.open, high: +b.high, low: +b.low, close: +b.close,
    })).filter(x => x.time != null && [x.open, x.high, x.low, x.close].every(v => isFinite(v)))
      .sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    if (!candles.length) throw new Error('K线数据无效');
    const last = candles[candles.length - 1].close;
    const prev = candles.length > 1 ? candles[candles.length - 2].close : last;
    const chg = prev ? (last - prev) / prev * 100 : 0;
    const cls = chg >= 0 ? 'dir-bull' : 'dir-bear';
    $('idxModalMeta').innerHTML = headDesc +
      `<span class="idx-meta-price ${cls}">${Number(last).toLocaleString()}</span>` +
      `<span class="idx-meta-chg ${cls}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%（较前一根）</span>`;
    decisionChart = createChart(box, {
      width: box.clientWidth || 640, height: Math.max(300, Math.min(460, window.innerHeight * 0.52)),
      layout: { background: { type: ColorType.Solid, color: '#0d1424' }, textColor: '#93a4c4', fontSize: 11 },
      grid: { vertLines: { color: 'rgba(99,132,196,.08)' }, horzLines: { color: 'rgba(99,132,196,.08)' } },
      rightPriceScale: { borderColor: 'rgba(99,132,196,.22)' },
      timeScale: { borderColor: 'rgba(99,132,196,.22)', timeVisible: minute, secondsVisible: false, rightOffset: 4, barSpacing: 8, minBarSpacing: 1 },
      crosshair: { vertLine: { color: '#58a6ff', width: 1, style: 3 }, horzLine: { color: '#58a6ff', width: 1, style: 3 } },
    });
    const series = decisionChart.addCandlestickSeries({
      upColor: '#f85149', downColor: '#3fb950', borderVisible: false,
      wickUpColor: '#f85149', wickDownColor: '#3fb950',
    });
    series.setData(candles);
    const mkLine = (price, color, title, style) => {
      if (price == null || !isFinite(Number(price))) return;
      try { series.createPriceLine({ price: Number(price), color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title }); }
      catch (e) {}
    };
    mkLine(lv.current, '#58a6ff', '现价', 0);
    mkLine(a.entry, '#22d3ee', '入场触发', 0);
    mkLine(a.stop, '#f85149', '证伪价/止损', 0);
    mkLine(a.target, '#3fb950', '第一目标', 0);
    mkLine(lv.reverse_target, '#f59e0b', '反手量度目标', 3);
    mkLine(lv.swing_high, '#a78bfa', '摆动高点', 2);
    mkLine(lv.swing_low, '#a78bfa', '摆动低点', 2);
    mkLine(lv.poc, '#c4b5fd', 'POC', 1);
    decisionChart.timeScale().fitContent();
    const pTagNow = p === 'daily' ? '日K' : `${p}分钟K`;
    const periods = [...new Set([period, 'daily', '60', '5'])].slice(0, 4);
    const pName = x => x === 'daily' ? '日K' : `${x}分钟`;
    const periodSwitch = periods.map(x => `<button class="idx-period-btn ${x === p ? 'on' : ''}" data-p="${x}">${pName(x)}</button>`).join('');
    const explain = `<div class="plan-explain"><div class="plan-explain-title">拍板价位解读 <span style="font-weight:400;color:var(--text3)">· 基于入场体检与 K 线结构的历史统计，非预测</span></div>` +
      `<div class="plan-row">动作：${escHtml(a.action_cn || '')} · ${escHtml(a.reason || '')}</div>` +
      `<div class="plan-row">入场触发 ${fmt(a.entry)} · 证伪价 ${fmt(a.stop)} · 第一目标 ${fmt(a.target)} · 盈亏比 ${a.rr} · 现价 ${fmt(lv.current)}</div>` +
      (lv.reverse_target != null ? `<div class="plan-row">反手量度目标 ${fmt(lv.reverse_target)}（主判断被证伪后的纪律预案）</div>` : '') +
      `<div class="plan-row">近 3 年区间 ${fmt(lv.hist_low)} ~ ${fmt(lv.hist_high)} · 当前分位 ${lv.hist_pos}%</div>` +
      `<div class="plan-row" style="color:#7dd3fc">🔔 点「到价提醒」可盯第一目标 / 证伪价，触及即通知</div>` +
      `<div class="plan-hint">${escHtml(d.note || '')}</div></div>`;
    $('idxModalFoot').innerHTML =
      `<span class="idx-foot-note">${pTagNow} · 蓝=现价 · 青=入场 · 红=证伪 · 绿=目标 · 橙=反手量度 · 紫=摆动/POC · 拖动/滚轮查看</span>` +
      `<span class="idx-period-switch">${periodSwitch}</span>` + explain;
    $('idxModalFoot').querySelectorAll('.idx-period-btn').forEach(b => {
      b.addEventListener('click', () => {
        if (b.classList.contains('on')) return;
        const np = b.dataset.p;
        if (decisionChart) { try { decisionChart.remove(); } catch (e) {} decisionChart = null; }
        draw(np, np === 'daily' ? 180 : 240).catch(e => {
          $('idxModalMeta').innerHTML = `<span class="idx-err">加载失败: ${escHtml(e.message || '网络错误')}</span>`;
        });
      });
    });
    requestAnimationFrame(() => { if (decisionChart) decisionChart.timeScale().fitContent(); });
  };
  try { await draw(period, period === 'daily' ? 180 : limit); }
  catch (e) { $('idxModalMeta').innerHTML = `<span class="idx-err">加载失败: ${escHtml(e.message || '网络错误')}</span>`; }
}

async function loadTape() {
  const body = $('tapeBody');
  if (!body || !state.selectedContract) return;
  const period = document.querySelector('#periodGroup button.active')?.dataset.period || 'daily';
  const limit = parseInt($('barLimit').value) || 240;
  try {
    const res = await fetch(`/api/tape?symbol=${encodeURIComponent(state.selectedContract.symbol)}&name=${encodeURIComponent(state.selectedContract.name)}&period=${period}&limit=${limit}`, { cache: 'no-store' });
    const d = await res.json();
    state.currentTape = d;
    state.tapePeriod = period;
    state.tapeLimit = limit;
    renderTape(d);
  } catch (e) { body.innerHTML = `<div class="temp-empty">盘口拆解暂不可用</div>`; }
}
// 路况小图标(内联 SVG, 不依赖系统 emoji 字体)
function roadIcon(kind) {
  const p = {
    road: '<path d="M3 13 L6 3 M13 13 L10 3" stroke="#7dd3fc" stroke-width="1.3"/><path d="M8 4v2M8 8v2M8 12v2" stroke="#bae6fd" stroke-width="1.2" stroke-dasharray="1.5 1.5"/>',
    pin: '<path d="M8 14s4.5-4.2 4.5-7.7A4.5 4.5 0 0 0 3.5 6.3C3.5 9.8 8 14 8 14z" fill="rgba(56,189,248,.22)" stroke="#7dd3fc" stroke-width="1.3"/><circle cx="8" cy="6.3" r="1.6" fill="#7dd3fc"/>',
    fuel: '<rect x="3" y="4" width="7" height="10" rx="1.5" fill="rgba(46,230,168,.18)" stroke="#7ee6c0" stroke-width="1.2"/><path d="M10 7h2l1.5 2v4a1.3 1.3 0 0 1-2.6 0V9H10" fill="none" stroke="#7ee6c0" stroke-width="1.2"/><path d="M5 7h3" stroke="#7ee6c0" stroke-width="1.2"/>',
    car: '<path d="M3 10.5l1.2-3.2A1.5 1.5 0 0 1 5.6 6.2h4.8a1.5 1.5 0 0 1 1.4 1.1L13 10.5" fill="rgba(255,91,110,.22)" stroke="#ff9ba7" stroke-width="1.2"/><rect x="2.5" y="10" width="11" height="3" rx="1" fill="rgba(255,91,110,.2)" stroke="#ff9ba7" stroke-width="1.2"/><circle cx="5" cy="13.2" r="1.1" fill="#ff9ba7"/><circle cx="11" cy="13.2" r="1.1" fill="#ff9ba7"/>',
    barrier: '<rect x="2" y="6.5" width="12" height="5" rx="1" fill="rgba(251,191,36,.16)" stroke="#fbbf24" stroke-width="1.2"/><path d="M4 6.5l2 5M8 6.5l2 5M12 6.5l1.5 3.8" stroke="#fbbf24" stroke-width="1.1"/><path d="M5 11.5v2M11 11.5v2" stroke="#fbbf24" stroke-width="1.2"/>',
    box: '<path d="M2.6 6.8L8 3.4l5.4 3.4v5.9H2.6z" fill="rgba(251,191,36,.14)" stroke="#fbbf24" stroke-width="1.2" stroke-linejoin="round"/><path d="M6.2 12.7V9.3h3.6v3.4" fill="none" stroke="#fbbf24" stroke-width="1.1"/>',
    carmini: '<path d="M1 4l1-1.5h2L5 4" fill="none" stroke="#7ee6c0" stroke-width="1"/><rect x="1" y="4" width="5" height="2.5" rx=".6" fill="rgba(46,230,168,.35)" stroke="#7ee6c0" stroke-width=".9"/><circle cx="2.2" cy="6.8" r=".7" fill="#7ee6c0"/><circle cx="4.8" cy="6.8" r=".7" fill="#7ee6c0"/>'
  }[kind] || '';
  return `<svg class="road-ic" viewBox="0 0 16 16" aria-hidden="true">${p}</svg>`;
}
// 盘口「路况比喻」白话解读: 把价值区/筹码/止损带翻译成高速路况, 返回逐条 HTML
function tapeRoadRows(d) {
  const va = d.value_area || {}, ch = d.chips || {}, pr = d.pressure || {}, st = d.stops || {};
  const price = Number(d.price) || 0;
  const tr = d.trend || {}, pt = d.positioning || {};
  const n2 = v => { const x = Number(v); return isFinite(x) ? String(Math.round(x * 100) / 100) : '—'; };
  const pos = price > va.vah ? '已开出拥堵段，上方车少、偏顺'
    : price < va.val ? '掉出拥堵段下方，偏弱'
    : (price >= va.poc ? '在主干道内偏上，多空成本交织，别急着选边'
      : '在主干道内偏下，多空成本交织，别急着选边');
  const pressure = pr.buy_pct >= 58 ? '买车明显更急，往前冲的力道足'
    : pr.sell_pct >= 58 ? '卖车明显更急，往回倒的压力大'
    : '两边都不急，属于拉锯状态';
  const rows = [
    { ic: 'road', t: '主干道', h: `<em>${va.val}</em> ~ <em>${va.vah}</em> 是近 60 根里 70% 车（成交）跑过的路段；最堵点 <em>POC ${va.poc}</em>` },
    { ic: 'pin', t: '当前车在哪', h: `现价 <em>${d.price}</em>（${tr.text || '近5根 —'}${tr.arrow ? ' ' + tr.arrow : ''}）：${pos}` },
    { ic: 'fuel', t: '前后车况', h: `下方获利车 <em>${Math.round(ch.profit_pct || 0)}%</em>（随时可能兑现下车），上方套牢车 <em>${Math.round(ch.trap_pct || 0)}%</em>（回本就想走，形成压力）` },
    { ic: 'car', t: '谁在踩油门', h: `主动买 <em>${Math.round(pr.buy_pct || 0)}%</em> / 主动卖 <em>${Math.round(pr.sell_pct || 0)}%</em>：${pressure}` },
  ];
  if (pt.available && pt.poc && pt.va) {
    const pc = pt.poc, vv = pt.va;
    rows.push({ ic: 'box', t: '这堆换手是建仓还是出清', h:
      `最堵点 <em>${n2(pc.price)}</em> 附近：每百手换手净${pc.oi >= 0 ? '增' : '减'}仓 <em>${Math.abs(pc.ratio).toFixed(1)}</em> 手 → ` +
      `<span class="pos-${pc.kind}">${pc.tag}·${pc.side}</span>；价值区整体 <span class="pos-${vv.kind}">${vv.tag}</span>` +
      `（每百手 <em>${vv.ratio >= 0 ? '+' : ''}${vv.ratio.toFixed(1)}</em> 手）；近 ${pt.window} 根总持仓 <em>${pt.net_oi_pct >= 0 ? '+' : ''}${pt.net_oi_pct}%</em> <small>按K线Δ持仓估算</small>` });
  }
  rows.push({ ic: 'barrier', t: '两端堵点', h: `上方空头止损 <em>${st.up}</em>（关口 ${st.round_up}）、下方多头止损 <em>${st.down}</em>（关口 ${st.round_dn}）→ 冲破任一端容易触发扎堆通行（挤压）` });
  return rows;
}
function tapeRoadHtml(d) {
  return `<div class="road-box"><div class="road-title">${roadIcon('carmini')} 路况白话 <small>把盘口想成一条高速：堵在哪、谁在赶路、哪儿容易追尾</small></div>` +
    `<div class="road-rows">${tapeRoadRows(d).map(r =>
      `<div class="road-row">${roadIcon(r.ic)}<div><b>${r.t}</b>${r.h}</div></div>`).join('')}</div></div>`;
}
// 路况示意图内的小车/路障徽标: 以 (cx,cy) 为中心绘制, 返回 SVG 组
function roadGlyph(kind, cx, cy, size, color) {
  const s = size / 16;
  const body = kind === 'barrier'
    ? `<rect x="2" y="5.4" width="12" height="5" rx="1" fill="${color}33" stroke="${color}" stroke-width="1.2"/>` +
      `<path d="M4.4 5.4l2.1 5M8.1 5.4l2.1 5M11.8 5.4l1.6 3.8" stroke="${color}" stroke-width="1.05"/>` +
      `<path d="M5.2 10.4v2.6M10.8 10.4v2.6" stroke="${color}" stroke-width="1.2" stroke-linecap="round"/>`
    : `<path d="M2.4 10.4l.9-2.9A1.5 1.5 0 0 1 4.8 6.5h6.2a1.5 1.5 0 0 1 1.4 1l1 2.9" fill="${color}33" stroke="${color}" stroke-width="1.2"/>` +
      `<rect x="2.2" y="10" width="11.6" height="3" rx="1" fill="${color}33" stroke="${color}" stroke-width="1.2"/>` +
      `<path d="M5.2 7.2h5.2l.9 2.3H4.3z" fill="${color}" opacity=".55"/>` +
      `<circle cx="5" cy="13.1" r="1.15" fill="${color}"/><circle cx="11" cy="13.1" r="1.15" fill="${color}"/>`;
  return `<g transform="translate(${(cx - size / 2).toFixed(1)} ${(cy - size / 2).toFixed(1)}) scale(${s.toFixed(3)})">` +
    `<rect x=".2" y=".2" width="15.6" height="15.6" rx="4.2" fill="#0b1322" stroke="${color}" stroke-width=".9"/>` + body + `</g>`;
}
// 盘口「路况示意」小图: 按成交量分布画路面/小车/路障, 并把价位数字直接标在图上
function tapeRoadMapSvg(d) {
  const prof = (d.profile || []).filter((_, i) => i % 2 === 0);
  if (!prof.length) return '';
  const va = d.value_area || {}, st = d.stops || {};
  const price = Number(d.price) || 0;
  const tr = d.trend || {}, pos = d.positioning || {};
  const dir = tr.dir || 'flat';
  const pocTag = (pos.available && pos.poc && pos.poc.tag) ? pos.poc.tag : '';
  const maxv = Math.max(1, ...prof.map(x => x.vol));
  const W = 360, H = 206, padX = 16, plotW = W - padX * 2;
  const pLo = prof[0].price, pHi = prof[prof.length - 1].price;
  const cand = [pLo, pHi, price, Number(st.down), Number(st.up)].filter(v => isFinite(v) && v > 0);
  let dMin = Math.min(...cand), dMax = Math.max(...cand);
  const ext = (dMax - dMin) * 0.04 || 1;
  dMin -= ext; dMax += ext;
  const xOf = p => {
    const v = Number(p), r = (dMax - dMin) || 1;
    return padX + Math.max(0, Math.min(1, (v - dMin) / r)) * plotW;
  };
  const px = v => {
    const n = Number(v);
    if (!isFinite(n)) return '—';
    return Math.abs(n) >= 100 ? String(Math.round(n)) : String(Math.round(n * 100) / 100);
  };
  const step = prof.length > 1 ? (pHi - pLo) / (prof.length - 1) : 1;
  const barW = Math.max(2.2, plotW * (step / (dMax - dMin)) * 0.84);
  const baseY = 112, maxH = 62;
  const bars = prof.map((x, i) => {
    const h = Math.max(2, x.vol / maxv * maxH);
    const cx = xOf(x.price);
    const above = x.price >= price;
    return `<rect class="road-bar" data-i="${i}" data-price="${x.price}" data-vol="${x.vol}" data-side="${above ? 'up' : 'down'}" x="${(cx - barW / 2).toFixed(1)}" y="${(baseY - h).toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="1" fill="${above ? 'rgba(248,81,73,.58)' : 'rgba(46,230,168,.52)'}"/>`;
  }).join('');
  // 每根量柱配一块透明命中带(相邻柱中点切分, 无空隙): 柱体窄, 手指/鼠标更容易挪上去看价格
  const hits = prof.map((x, i) => {
    const cx = xOf(x.price);
    const hx0 = i > 0 ? (cx + xOf(prof[i - 1].price)) / 2 : padX;
    const hx1 = i < prof.length - 1 ? (cx + xOf(prof[i + 1].price)) / 2 : W - padX;
    const hw = Math.max(6, hx1 - hx0);
    const h = Math.max(2, x.vol / maxv * maxH);
    return `<rect class="road-bar-hit" data-i="${i}" data-price="${x.price}" data-vol="${x.vol}" data-side="${x.price >= price ? 'up' : 'down'}" data-cx="${cx.toFixed(1)}" data-top="${(baseY - h).toFixed(1)}" x="${hx0.toFixed(1)}" y="26" width="${hw.toFixed(1)}" height="88" fill="rgba(255,255,255,.001)" pointer-events="all"/>`;
  }).join('');
  // 各价位竖直参考线(柱状区) + 路面上图标
  const guide = (p, color) => `<line x1="${xOf(p).toFixed(1)}" y1="26" x2="${xOf(p).toFixed(1)}" y2="112" stroke="${color}" stroke-width=".9" stroke-dasharray="3 3" opacity=".5"/>`;
  const laneY = 138;
  const stopsUpX = xOf(st.up), stopsDnX = xOf(st.down), priceX = xOf(price);
  // 价位标签(药丸): 自动分两行避让, 带虚线引线指向图标
  const textW = (s, fs) => { let w = 0; for (const ch of String(s)) w += /[\u4e00-\u9fff]/.test(ch) ? fs : fs * 0.6; return w; };
  const labelRow = (list, rows, fs, conn) => {
    const used = rows.map(() => []);
    let out = '';
    list.slice().sort((a, b) => a.x - b.x).forEach(it => {
      const hasArrow = !!it.arrow;
      const w = textW(it.text, fs) + 14 + (hasArrow ? 10 : 0), h = 17;
      const cx = Math.max(padX + w / 2, Math.min(W - padX - w / 2, it.x));
      let row = 0;
      for (; row < rows.length; row++) {
        if (!used[row].some(([a, b]) => cx - w / 2 < b && cx + w / 2 > a)) break;
      }
      if (row >= rows.length) row = rows.length - 1;
      used[row].push([cx - w / 2, cx + w / 2]);
      const top = rows[row];
      if (conn) out += `<line x1="${cx.toFixed(1)}" y1="${top + h}" x2="${it.x.toFixed(1)}" y2="${it.iconY}" stroke="${it.color}" stroke-width=".8" stroke-dasharray="1.5 2" opacity=".6"/>`;
      out += `<rect x="${(cx - w / 2).toFixed(1)}" y="${top}" width="${w.toFixed(1)}" height="${h}" rx="8.5" fill="rgba(7,12,22,.94)" stroke="${it.color}" stroke-width=".8"/>` +
        `<text x="${(cx - (hasArrow ? 5 : 0)).toFixed(1)}" y="${top + 11.8}" text-anchor="middle" font-size="${fs}" font-family="sans-serif" font-weight="600" fill="${it.color}">${it.text}</text>`;
      if (hasArrow) out += `<text x="${(cx + w / 2 - 9).toFixed(1)}" y="${top + 11.8}" text-anchor="middle" font-size="${fs}" font-family="sans-serif" font-weight="700" fill="${it.arrowColor || it.color}">${it.arrow}</text>`;
    });
    return out;
  };
  const arrowColor = dir === 'up' ? '#ff9b8f' : (dir === 'down' ? '#6ee7a0' : '#8b9bb4');
  const topLabels = labelRow([
    { x: stopsUpX, text: `上堵点 ${px(st.up)}`, color: '#ff7b72', iconY: 127 },
    { x: priceX, text: `现价 ${px(price)}`, color: '#7cc4ff', iconY: 127, arrow: tr.arrow || '→', arrowColor },
    { x: stopsDnX, text: `下堵点 ${px(st.down)}`, color: '#56d364', iconY: 127 },
  ], [88, 68], 9, true);
  const botList = [
    { x: xOf(va.val), text: `VAL ${px(va.val)}`, color: '#a78bfa', iconY: 160 },
    { x: xOf(va.poc), text: `POC ${px(va.poc)}${pocTag ? ' ' + pocTag : ''}`, color: '#c4b5fd', iconY: 160 },
    { x: xOf(va.vah), text: `VAH ${px(va.vah)}`, color: '#a78bfa', iconY: 160 },
  ];
  const botLabels = labelRow(botList, [168, 184], 9, true);
  // 方向箭头(按车道横向摆放): 上行朝右、下行朝左, 贴边时放到另一侧避免出界
  let chevrons = '';
  if (dir !== 'flat') {
    const dx = dir === 'up' ? 1 : -1;
    const clash = x => [stopsUpX, stopsDnX].some(sx => Math.abs(x - sx) < 20);
    const fits = x => x >= padX && x + 13 <= W - padX && !clash(x + 2) && !clash(x + 9);
    let x0 = priceX + 20;
    if (!fits(x0)) { const alt = priceX - 33; if (fits(alt)) x0 = alt; }
    const y = laneY;
    const ch = (ox, op) => `<path d="M${ox.toFixed(1)} ${y - 6} l${(5.5 * dx).toFixed(1)} 6 l${(-5.5 * dx).toFixed(1)} 6" fill="none" stroke="${arrowColor}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" opacity="${op}"/>`;
    chevrons = ch(x0, .95) + ch(x0 + 6.5, .55);
  }
  return `<div class="road-map-wrap"><svg class="road-map" viewBox="0 22 ${W} 184" role="img" aria-label="盘口路况示意图">` +
    `<rect x="${padX}" y="116" width="${plotW}" height="44" rx="6" fill="rgba(148,163,184,.10)" stroke="rgba(148,163,184,.28)"/>` +
    `<line x1="${padX}" y1="${laneY}" x2="${W - padX}" y2="${laneY}" stroke="rgba(226,232,240,.28)" stroke-width="1" stroke-dasharray="7 7"/>` +
    `<text x="${padX + 4}" y="125" fill="#7ee6c0" font-size="6.8" opacity=".75" font-family="sans-serif">获利区</text>` +
    `<text x="${W - padX - 4}" y="125" fill="#ffb3be" font-size="6.8" opacity=".75" text-anchor="end" font-family="sans-serif">套牢区</text>` +
    bars +
    guide(va.val, '#a78bfa') + guide(va.poc, '#c4b5fd') + guide(va.vah, '#a78bfa') +
    guide(st.down, '#3fb950') + guide(st.up, '#f85149') + guide(price, '#58a6ff') +
    // 车头方向: 小车前方画 >= / <= 箭头, 表示近 5 根在往上/往下开
    chevrons +
    // 路面上的三枚图标: 下堵点路障 / 现价小车 / 上堵点路障
    roadGlyph('barrier', stopsDnX, laneY, 23, '#3fb950') +
    roadGlyph('barrier', stopsUpX, laneY, 23, '#f85149') +
    roadGlyph('car', priceX, laneY, 24, '#58a6ff') +
    topLabels + botLabels + hits +
    `</svg><div class="road-tip" hidden aria-hidden="true"></div></div>`;
}
// 量柱悬停/触摸: 显示该柱对应价格与换手占比, 并高亮柱子
function bindTapeRoadTips(root) {
  root.querySelectorAll('.road-map-wrap').forEach(wrap => {
    const tip = wrap.querySelector('.road-tip'), svg = wrap.querySelector('svg.road-map');
    if (!tip || !svg) return;
    const bars = [...svg.querySelectorAll('.road-bar')];
    let cur = null;
    const hide = () => { tip.hidden = true; if (cur) { cur.classList.remove('on'); cur = null; } };
    const show = hit => {
      const bar = bars.find(b => b.dataset.i === hit.dataset.i);
      if (cur && cur !== bar) cur.classList.remove('on');
      cur = bar || null;
      if (cur) cur.classList.add('on');
      tip.innerHTML = `<b>价格 ${_hesc(hit.dataset.price)}</b><span>该价位换手 ${_hesc(hit.dataset.vol)}% · ${hit.dataset.side === 'up' ? '现价上方 · 套牢区' : '现价下方 · 获利区'}</span>`;
      const cx = Number(hit.dataset.cx) || 180;
      const topY = Number(hit.dataset.top) || 60;
      tip.style.left = Math.max(15, Math.min(85, cx / 360 * 100)).toFixed(1) + '%';
      tip.style.top = Math.max(24, ((topY - 22) / 184) * 100).toFixed(1) + '%';
      tip.hidden = false;
    };
    const pick = e => (e.target && e.target.closest) ? e.target.closest('.road-bar-hit') : null;
    svg.addEventListener('pointermove', e => { const h = pick(e); if (h) show(h); else hide(); });
    svg.addEventListener('pointerdown', e => { const h = pick(e); if (h) show(h); else hide(); });
    svg.addEventListener('pointerleave', hide);
    svg.addEventListener('pointercancel', hide);
    svg.addEventListener('touchmove', e => {
      const t = e.touches && e.touches[0]; if (!t) return;
      const el = document.elementFromPoint(t.clientX, t.clientY);
      const h = el && el.closest ? el.closest('.road-bar-hit') : null;
      if (h) show(h); else hide();
    }, { passive: true });
    svg.addEventListener('touchend', () => setTimeout(hide, 1800));
  });
}

function renderTape(d) {
  const body = $('tapeBody'), chip = $('tapeChip'), btn = $('tapeChartBtn');
  if (!body) return;
  if (!d.available) { body.innerHTML = `<div class="empty-hint">${escHtml(d.reason || '暂不可用')}</div>`; if (chip) chip.textContent=''; if (btn) btn.hidden=true; return; }
  if (btn) btn.hidden = false;
  const va = d.value_area, ch = d.chips, pr = d.pressure, st = d.stops;
  if (chip) { chip.innerHTML = roadIcon('road') + ' 价值区'; chip.className = 'hd-chip info'; }
  const bar = (label, pct, cls) => `<div class="tape-row"><span>${label}</span><div class="tape-bar"><i class="${cls}" style="width:${Math.min(100, pct)}%"></i></div><b>${pct.toFixed(1)}%</b></div>`;
  let wallsHtml = '';
  if (d.walls && d.walls.available) {
    const ws = d.walls.raw || [];
    wallsHtml = `<div class="desk-sec">期权持仓墙</div><div class="tape-walls">${ws.map(w => `<span>${escHtml(w.strike || w.price || '')} ${escHtml(w.type || '')} · ${w.oi || w.volume || ''}</span>`).join('') || '暂无密集档'}</div>`;
  }
  const roadMap = tapeRoadMapSvg(d);
  body.innerHTML = `
    <div class="desk-kpis">
      <div class="desk-kpi"><span>现价</span><b>${d.price}</b></div>
      <div class="desk-kpi"><span>POC 密集价</span><b>${va.poc}</b></div>
      <div class="desk-kpi wide"><span>价值区（70% 成交）</span><b>${va.val}<br>~ ${va.vah}</b></div>
      <div class="desk-kpi"><span>上方空头止损带</span><b class="up">${st.up}</b></div>
      <div class="desk-kpi"><span>下方多头止损带</span><b class="down">${st.down}</b></div>
    </div>
    ${roadMap ? `<div class="desk-sec">${roadIcon('road')} 路况示意 <small>小车=现价(箭头/车头=近5根方向) · 路障=止损堵点 · 柱子越高=该价位换手越多 · 绿=现价下方 · 红=现价上方 · 悬停/滑动量柱看对应价格</small></div>${roadMap}` : ''}
    ${tapeRoadHtml(d)}
    <div class="desk-sec">数字明细</div>
    ${bar('获利盘（现价下方）', ch.profit_pct, 'down')}
    ${bar('套牢盘（现价上方）', ch.trap_pct, 'up')}
    ${bar('主动买压', pr.buy_pct, 'up')}
    ${bar('主动卖压', pr.sell_pct, 'down')}
    ${wallsHtml}
    ${absorptionHtml(d.absorption)}
    <button class="road-kline-btn" id="tapeNoteClick">在 K 线图上直观看价位线 →</button>
    <div class="desk-foot">${escHtml(d.disclaimer)}</div>`;
  if (roadMap) bindTapeRoadTips(body);
  const noteEl = $('tapeNoteClick');
  if (noteEl) noteEl.addEventListener('click', () => openTapeKline(d));
}

// 盘口结构 → 弹窗 K 线: 用水平价位线标注价值区 VAL/VAH/POC、现价、上下止损带与整数关口
let tapeChart = null;
async function openTapeKline(d) {
  const modal = $('idxModal');
  if (!modal || !d || !d.available || !state.selectedContract) return;
  const sym = state.selectedContract.symbol;
  const nm = state.selectedContract.name || sym;
  const va = d.value_area || {}, st = d.stops || {};
  const fmt = v => (v == null || !isFinite(Number(v))) ? '—' : Number(v).toLocaleString();
  const period = state.tapePeriod || 'daily';
  const limit = state.tapeLimit || 240;

  modal.hidden = false;
  $('idxModalName').textContent = `${nm} ${sym} · 盘口价位线`;
  $('idxModalIcon').textContent = '🔍';
  $('idxModalMeta').innerHTML = '<span class="idx-loading">正在加载K线与盘口价位标注…</span>';
  $('idxModalFoot').innerHTML = '';
  if (tapeChart) { try { tapeChart.remove(); } catch (e) {} tapeChart = null; }
  if (signalKlineChart) { try { signalKlineChart.remove(); } catch (e) {} signalKlineChart = null; }
  if (idxModalChart) { try { idxModalChart.remove(); } catch (e) {} idxModalChart = null; }

  const pTag = period === 'daily' ? '日K' : `${period}分钟K`;
  const headDesc =
    `<span class="idx-meta-name">${escHtml(nm)} ${escHtml(sym)} · 盘口结构代理</span>` +
    `<span class="idx-sig-badge">${pTag} · 盘口结构</span>` +
    `<span class="idx-meta-n">POC ${fmt(va.poc)} · 价值区 ${fmt(va.val)}~${fmt(va.vah)}</span>` +
    `<span class="idx-meta-n">止损带 ${fmt(st.down)} / ${fmt(st.up)}</span>` +
    `<div class="idx-sig-desc">紫虚线=价值区上下沿 · 紫点线=POC · 蓝线=现价 · 红/绿线=上下止损带 · 橙虚线=整数关口</div>`;
  $('idxModalMeta').innerHTML = headDesc;

  const draw = async (p, lim) => {
    const box = $('idxModalChart');
    const res = await fetch(`/api/bars?symbol=${encodeURIComponent(sym)}&period=${encodeURIComponent(p)}&limit=${lim}`, { cache: 'no-store' });
    const r = await res.json();
    const bars = r.bars || [];
    if (!bars.length) throw new Error('暂无该合约K线数据');
    const minute = p !== 'daily';
    const toTime = t => {
      const str = String(t || '');
      if (!minute) return str.slice(0, 10);
      const ms = Date.parse(str.slice(0, 19).replace(' ', 'T'));
      return isFinite(ms) ? Math.floor(ms / 1000) : null;
    };
    const candles = bars.map(b => ({
      time: toTime(b.time), open: +b.open, high: +b.high, low: +b.low, close: +b.close,
    })).filter(x => x.time != null && [x.open, x.high, x.low, x.close].every(v => isFinite(v)))
      .sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    if (!candles.length) throw new Error('K线数据无效');
    const last = candles[candles.length - 1].close;
    const prev = candles.length > 1 ? candles[candles.length - 2].close : last;
    const chg = prev ? (last - prev) / prev * 100 : 0;
    const cls = chg >= 0 ? 'dir-bull' : 'dir-bear';
    $('idxModalMeta').innerHTML = headDesc +
      `<span class="idx-meta-price ${cls}">${Number(last).toLocaleString()}</span>` +
      `<span class="idx-meta-chg ${cls}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%（较前一根）</span>`;

    tapeChart = createChart(box, {
      width: box.clientWidth || 640, height: Math.max(220, Math.min(360, window.innerHeight * 0.40)),
      layout: { background: { type: ColorType.Solid, color: '#0d1424' }, textColor: '#93a4c4', fontSize: 11 },
      grid: { vertLines: { color: 'rgba(99,132,196,.08)' }, horzLines: { color: 'rgba(99,132,196,.08)' } },
      rightPriceScale: { borderColor: 'rgba(99,132,196,.22)' },
      timeScale: { borderColor: 'rgba(99,132,196,.22)', timeVisible: minute, secondsVisible: false, rightOffset: 4, barSpacing: 8, minBarSpacing: 1 },
      crosshair: { vertLine: { color: '#58a6ff', width: 1, style: 3 }, horzLine: { color: '#58a6ff', width: 1, style: 3 } },
    });
    const series = tapeChart.addCandlestickSeries({
      upColor: '#f85149', downColor: '#3fb950', borderVisible: false,
      wickUpColor: '#f85149', wickDownColor: '#3fb950',
    });
    series.setData(candles);
    const mkLine = (price, color, title, style) => {
      if (price == null || !isFinite(Number(price))) return;
      try {
        series.createPriceLine({ price: Number(price), color, lineWidth: 1,
          lineStyle: style, axisLabelVisible: true, title });
      } catch (e) {}
    };
    // 价值区(70% 成交量区间)上下沿 + POC 密集价
    mkLine(va.vah, '#a78bfa', '价值区上沿', 2);
    mkLine(va.val, '#a78bfa', '价值区下沿', 2);
    mkLine(va.poc, '#c4b5fd', 'POC', 1);
    // 现价
    mkLine(d.price, '#58a6ff', '现价', 0);
    // 上下止损估算带 + 整数关口
    mkLine(st.up, '#f85149', '空头止损带', 0);
    mkLine(st.down, '#3fb950', '多头止损带', 0);
    mkLine(st.round_up, '#f59e0b', '整数关口', 3);
    mkLine(st.round_dn, '#f59e0b', '整数关口', 3);
    tapeChart.timeScale().fitContent();
    const pTagNow = p === 'daily' ? '日K' : `${p}分钟K`;
    const periods = [...new Set([period, 'daily', '60', '5'])].slice(0, 4);
    const pName = x => x === 'daily' ? '日K' : `${x}分钟`;
    const periodSwitch = periods.map(x => `<button class="idx-period-btn ${x === p ? 'on' : ''}" data-p="${x}">${pName(x)}</button>`).join('');
    const explain = `<div class="plan-explain"><div class="plan-explain-title">${roadIcon('carmini')} 路况白话 <span style="font-weight:400;color:var(--text3)">· 基于 K 线与期权持仓估算，非真实五档/逐笔挂单</span></div>` +
      tapeRoadRows(d).map(r => `<div class="plan-row"><b>${roadIcon(r.ic)} ${r.t}</b>${r.h}</div>`).join('') +
      `<div class="plan-hint">${escHtml(d.disclaimer || '')}</div></div>`;
    $('idxModalFoot').innerHTML =
      `<span class="idx-foot-note">${pTagNow} · 紫虚线=价值区 · 紫点线=POC · 蓝线=现价 · 红/绿线=止损带 · 橙虚线=整数关口</span>` +
      `<span class="idx-period-switch">${periodSwitch}</span>` + explain;
    $('idxModalFoot').querySelectorAll('.idx-period-btn').forEach(b => {
      b.addEventListener('click', () => {
        if (b.classList.contains('on')) return;
        const np = b.dataset.p;
        if (tapeChart) { try { tapeChart.remove(); } catch (e) {} tapeChart = null; }
        draw(np, np === 'daily' ? 180 : 240).catch(e => {
          $('idxModalMeta').innerHTML = `<span class="idx-err">加载失败: ${escHtml(e.message || '网络错误')}</span>`;
        });
      });
    });
    requestAnimationFrame(() => { if (tapeChart) tapeChart.timeScale().fitContent(); });
  };
  try { await draw(period, period === 'daily' ? 180 : limit); }
  catch (e) { $('idxModalMeta').innerHTML = `<span class="idx-err">加载失败: ${escHtml(e.message || '网络错误')}</span>`; }
}
async function loadSectorPanorama(force = false) {
  const body = $('sectorBody');
  if (!body) return;
  if (sectorLoaded && !force) return;
  const btn = $('sectorRefreshBtn');
  setBtnLoading(btn, true);
  body.innerHTML = '<div class="rec-loading"><span class="rec-spin"></span>正在聚合全市场板块全景（首次需扫描，约数秒）...</div>';
  try {
    const res = await fetch(`/api/sector-panorama${force ? '?refresh=1' : ''}`, { cache: 'no-store' });
    const d = await res.json();
    renderSectorPanorama(d);
    sectorLoaded = true;
  } catch (e) { body.innerHTML = `<div class="temp-empty">板块全景暂不可用</div>`; }
  finally { setBtnLoading(btn, false); }
}
let sectorLoaded = false;
let sectorRankData = null;
let sectorRankFilter = 'all', sectorRankSort = 'strength';
function renderSectorPanorama(d) {
  const body = $('sectorBody');
  if (!body) return;
  if (!d.available) { body.innerHTML = `<div class="empty-hint">${escHtml(d.reason || '暂不可用')}</div>`; return; }
  sectorRankData = d;
  const cards = (d.sectors || []).map(s => {
    const cls = s.bias === '偏多' ? 'up' : (s.bias === '偏空' ? 'down' : 'flat');
    const dirIcon = cls === 'up' ? '▲' : cls === 'down' ? '▼' : '⇄';
    const leaders = (s.leaders || []).map(x => `${escHtml(x.name)} ${x.ret_1w > 0 ? '+' : ''}${x.ret_1w}%`).join('、');
    const tot = Math.max(1, (s.up || 0) + (s.down || 0));
    const upPct = Math.round((s.up || 0) / tot * 100), dnPct = 100 - upPct;
    const ret = Number(s.avg_ret_1w) || 0, money = Number(s.money_7d) || 0;
    const crowd = Math.max(0, Math.min(100, Number(s.crowd) || 0));
    const crowdWarn = crowd >= 75 ? ' warn' : '';
    return `<div class="sector-tile ${cls}" data-sector="${escHtml(s.sector)}">
      <div class="sector-top"><b>${escHtml(s.sector)}</b><span class="sector-bias ${cls}"><span class="sector-dir-icon">${dirIcon}</span>${escHtml(s.bias)}</span></div>
      <div class="sector-bar-row"><span>涨跌</span><div class="sector-bar"><i class="up" style="width:${upPct}%"></i><i class="down" style="width:${dnPct}%"></i></div><b class="sector-b up">↑${s.up}</b><b class="sector-b down">↓${s.down}</b></div>
      <div class="sector-bar-row"><span>同向</span><div class="sector-bar"><i class="crowd${crowdWarn}" style="width:${crowd}%"></i></div><b class="sector-b${crowdWarn ? ' warn' : ''}">${crowd}%</b></div>
      <div class="sector-pills"><span class="sector-pill">📊 ${s.count} 品种</span><span class="sector-pill">📈 趋势明确 ${s.trending}</span></div>
      <div class="sector-nums">
        <span class="${ret >= 0 ? 'up' : 'down'}">${ret >= 0 ? '▲' : '▼'} 1周均涨跌 ${ret > 0 ? '+' : ''}${ret}%</span>
        <span class="${money >= 0 ? 'up' : 'down'}">${money >= 0 ? '▲' : '▼'} 7日资金 ${money > 0 ? '+' : ''}${money}亿</span>
      </div>
      <div class="sector-lead">领涨：${leaders}</div>
    </div>`;
  }).join('');
  const clusters = (d.clusters || []).length
    ? `<div class="desk-flag">⚠ 风险簇（同板块同向高度集中）：${d.clusters.map(escHtml).join('、')}</div>` : '';
  body.innerHTML = `
    <div class="desk-note"><b>${escHtml(d.macro_line)}</b> · 共 ${d.total} 品种 / ${(d.sectors || []).length} 板块 · ${escHtml(d.scan_time || '')}</div>
    ${clusters}
    <div class="sector-rank">
      <div class="sector-rank-head"><b>📊 板块趋势强度排名</b><span class="sector-rank-base">基准：全市场均趋势度 ${d.market_clarity ?? '—'}</span></div>
      <div class="sector-rank-tools">
        <div class="sector-rank-tabs" id="sectorRankFilter">
          <button data-f="all" class="${sectorRankFilter === 'all' ? 'active' : ''}">全部</button>
          <button data-f="up" class="${sectorRankFilter === 'up' ? 'active' : ''}">▲ 偏多</button>
          <button data-f="down" class="${sectorRankFilter === 'down' ? 'active' : ''}">▼ 偏空</button>
        </div>
        <div class="sector-rank-sorts" id="sectorRankSort">
          <button data-s="strength" class="${sectorRankSort === 'strength' ? 'active' : ''}">按趋势强度</button>
          <button data-s="gap" class="${sectorRankSort === 'gap' ? 'active' : ''}">与大盘差</button>
        </div>
      </div>
      <div class="sector-rank-list" id="sectorRankList"></div>
      <div class="sector-rank-tip">默认按趋势强度排序，方向见徽章与 ± 分值 · 点击行定位卡片 · 强度 = 趋势度40% + 同向35% + 周涨跌动能25%</div>
    </div>
    <div class="sector-rail-hint">← 左右滑动查看全部 ${(d.sectors || []).length} 个板块 · 点击板块看标的排名 →</div>
    <div class="sector-rail">${cards}</div>
    <div class="desk-foot">${escHtml(d.note)}</div>`;
  renderSectorRankList();
  $('sectorRankFilter')?.addEventListener('click', e => {
    const b = e.target.closest('button[data-f]'); if (!b) return;
    sectorRankFilter = b.dataset.f; renderSectorPanorama(sectorRankData);
  });
  $('sectorRankSort')?.addEventListener('click', e => {
    const b = e.target.closest('button[data-s]'); if (!b) return;
    sectorRankSort = b.dataset.s; renderSectorPanorama(sectorRankData);
  });
  $('sectorRankList')?.addEventListener('click', e => {
    const row = e.target.closest('.rank-row[data-sector]'); if (!row) return;
    focusSectorTile(row.dataset.sector);
  });
  document.querySelectorAll('#sectorBody .sector-tile[data-sector]').forEach(tile => {
    tile.addEventListener('click', () => openSectorMembers(tile.dataset.sector));
  });
}
// 板块卡片点击 → 弹窗按方向与强度列出板块内标的, 点击标的跳转趋势分析
let secModalSort = 'strength';
function openSectorMembers(name) {
  const d = sectorRankData, modal = $('sectorModal');
  if (!d || !modal) return;
  const s = (d.sectors || []).find(x => x.sector === name);
  if (!s) return;
  const cls = s.bias === '偏多' ? 'up' : (s.bias === '偏空' ? 'down' : 'flat');
  const icon = cls === 'up' ? '▲' : cls === 'down' ? '▼' : '⇄';
  modal.hidden = false;
  $('secModalIcon').textContent = icon;
  $('secModalName').textContent = `${s.sector} · 板块标的排名`;
  $('secModalMeta').innerHTML =
    `<span class="idx-sig-badge ${cls}">${icon} ${escHtml(s.bias)}</span>` +
    `<span class="idx-meta-n">${s.count} 品种 · 趋势明确 ${s.trending} · 同向 ${s.crowd}%</span>` +
    `<span class="idx-meta-n">1周均涨跌 ${s.avg_ret_1w > 0 ? '+' : ''}${s.avg_ret_1w}% · 7日资金 ${s.money_7d > 0 ? '+' : ''}${s.money_7d}亿</span>`;
  $('secModalFoot').innerHTML =
    `<span class="idx-foot-note">按方向与趋势强度排名 · 点击任一标的跳转到趋势分析（与扫描页点击一致）</span>` +
    `<span class="idx-period-switch" id="secSortBtns">` +
    `<button class="idx-period-btn ${secModalSort === 'strength' ? 'on' : ''}" data-s="strength">按强度</button>` +
    `<button class="idx-period-btn ${secModalSort === 'up' ? 'on' : ''}" data-s="up">▲ 偏多</button>` +
    `<button class="idx-period-btn ${secModalSort === 'down' ? 'on' : ''}" data-s="down">▼ 偏空</button>` +
    `<button class="idx-period-btn ${secModalSort === 'ret' ? 'on' : ''}" data-s="ret">按1周涨跌</button></span>`;
  $('secSortBtns').querySelectorAll('.idx-period-btn').forEach(b => {
    b.addEventListener('click', () => { secModalSort = b.dataset.s; openSectorMembers(name); });
  });
  renderSecModalList(s);
}
function renderSecModalList(s) {
  const box = $('secModalBody'); if (!box) return;
  let list = (s.members || []).slice();
  if (secModalSort === 'up') list = list.filter(x => x.direction === 'up');
  else if (secModalSort === 'down') list = list.filter(x => x.direction === 'down');
  else if (secModalSort === 'ret') list.sort((a, b) => (Number(b.ret_1w) || 0) - (Number(a.ret_1w) || 0));
  else list.sort((a, b) => (Number(b.clarity) || 0) - (Number(a.clarity) || 0));
  if (!list.length) { box.innerHTML = '<div class="pa-none">当前方向下暂无标的</div>'; return; }
  const dirCn = d => d === 'up' ? '▲偏多' : (d === 'down' ? '▼偏空' : '⇄震荡');
  const dirCls = d => d === 'up' ? 'up' : (d === 'down' ? 'down' : 'flat');
  box.innerHTML = `<div class="sec-mem-head"><span>排名</span><span>标的 / 方向</span><span>趋势强度</span><span>1周涨跌</span><span>7日资金</span></div>` +
    list.map((x, i) => {
      const cl = Number(x.clarity) || 0, ret = Number(x.ret_1w) || 0, money = Number(x.money) || 0;
      const dc = dirCls(x.direction);
      return `<div class="sec-mem-row" data-symbol="${escHtml(x.symbol)}" data-name="${escHtml(x.name)}">
        <span class="sec-mem-rank">${i + 1}</span>
        <span class="sec-mem-name"><b>${escHtml(x.name)}</b><i>${escHtml(x.symbol)}</i><span class="sec-mem-dir ${dc}">${dirCn(x.direction)}</span></span>
        <span class="sec-mem-bar"><span class="sec-mem-track"><i class="${dc}" style="width:${Math.max(2, Math.min(100, cl))}%"></i></span><b>${cl.toFixed(0)}</b></span>
        <span class="${ret >= 0 ? 'up' : 'down'}">${ret > 0 ? '+' : ''}${ret}%</span>
        <span class="${money >= 0 ? 'up' : 'down'}">${money > 0 ? '+' : ''}${money}亿</span>
      </div>`;
    }).join('');
  box.querySelectorAll('.sec-mem-row').forEach(row => {
    row.addEventListener('click', () => {
      $('sectorModal').hidden = true;
      jumpToVarietyMain(row.dataset.symbol, row.dataset.name);
    });
  });
}
function renderSectorRankList() {
  const list = $('sectorRankList'), d = sectorRankData;
  if (!list || !d) return;
  let arr = (d.ranking || d.sectors || []).slice();
  if (sectorRankFilter === 'up') arr = arr.filter(x => x.bias === '偏多');
  else if (sectorRankFilter === 'down') arr = arr.filter(x => x.bias === '偏空');
  if (sectorRankSort === 'gap') arr.sort((a, b) => (Number(b.gap_market) || 0) - (Number(a.gap_market) || 0));
  else arr.sort((a, b) => (Number(b.strength) || 0) - (Number(a.strength) || 0)
      || (Number(b.crowd) || 0) - (Number(a.crowd) || 0));
  if (!arr.length) { list.innerHTML = '<div class="rank-empty">当前筛选下暂无板块</div>'; return; }
  list.innerHTML = arr.map((s, i) => {
    const cls = s.bias === '偏多' ? 'up' : (s.bias === '偏空' ? 'down' : 'flat');
    const icon = cls === 'up' ? '▲' : cls === 'down' ? '▼' : '⇄';
    const st = Math.max(0, Math.min(100, Number(s.strength) || 0));
    const ds = Number(s.dir_score) || 0, gap = Number(s.gap_market) || 0;
    return `<div class="rank-row" data-sector="${escHtml(s.sector)}">
      <span class="rank-no">${i + 1}</span>
      <span class="rank-name">${escHtml(s.sector)}</span>
      <span class="rank-bias ${cls}">${icon}${escHtml(s.bias)}</span>
      <div class="rank-bar"><i class="${cls}" style="width:${st}%"></i></div>
      <b class="rank-val ${cls}">${ds > 0 ? '+' : ''}${ds}</b>
      <span class="rank-gap ${gap >= 0 ? 'up' : 'down'}" title="板块平均趋势度与全市场均值之差">Δ${gap > 0 ? '+' : ''}${gap}</span>
    </div>`;
  }).join('');
}
function focusSectorTile(name) {
  const rail = document.querySelector('#sectorBody .sector-rail');
  const tile = rail && [...rail.querySelectorAll('.sector-tile')].find(t => t.dataset.sector === name);
  if (!tile) return;
  tile.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'center' });
  tile.classList.remove('sector-flash');
  void tile.offsetWidth;
  tile.classList.add('sector-flash');
  setTimeout(() => tile.classList.remove('sector-flash'), 1600);
}
async function loadTradeAudit(force = false) {
  const body = $('auditBody');
  if (!body) return;
  if (auditLoaded && !force) return;
  const btn = $('auditRefreshBtn');
  setBtnLoading(btn, true);
  try {
    const res = await fetch('/api/trade-audit', { cache: 'no-store' });
    const d = await res.json();
    renderTradeAudit(d);
    auditLoaded = true;
  } catch (e) { body.innerHTML = `<div class="temp-empty">逐笔对账暂不可用</div>`; }
  finally { setBtnLoading(btn, false); }
}
let auditLoaded = false;
function renderTradeAudit(d) {
  const body = $('auditBody');
  if (!body) return;
  if (!d.available) { body.innerHTML = `<div class="empty-hint">${escHtml(d.reason || '暂无交易记录')}</div>`; return; }
  const s = d.summary;
  const box = (k, title) => `<div class="desk-kpi audit-kpi"><span>${title}</span><b>${s[k].count} 笔 · 胜率 ${s[k].win_rate}%<br><em class="${s[k].pnl >= 0 ? 'up' : 'down'}">${s[k].pnl > 0 ? '+' : ''}${s[k].pnl}</em></b></div>`;
  const rows = (d.detail || []).map(x => `<tr>
    <td>${escHtml(x.open_time || '')}</td><td>${escHtml(x.symbol || '')}</td><td>${x.direction === 'long' ? '多' : '空'}</td>
    <td class="${x.pnl >= 0 ? 'up' : 'down'}">${x.pnl > 0 ? '+' : ''}${x.pnl}</td>
    <td><span class="audit-tag ${x.tag}">${escHtml(x.tag_cn)}</span></td>
    <td>${escHtml(x.signal || '—')}</td></tr>`).join('');
  body.innerHTML = `
    <div class="desk-kpis">${box('align', '顺系统')}${box('against', '逆系统')}${box('none', '无系统信号')}</div>
    <div class="desk-note"><b>${escHtml(d.takeaway)}</b></div>
    <div class="audit-wrap"><table class="audit-table"><thead><tr><th>日期</th><th>品种</th><th>方向</th><th>盈亏</th><th>对照</th><th>系统信号</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="desk-foot">${escHtml(d.note)}</div>`;
}
if ($('sectorRefreshBtn')) $('sectorRefreshBtn').addEventListener('click', () => loadSectorPanorama(true));
if ($('auditRefreshBtn')) $('auditRefreshBtn').addEventListener('click', () => loadTradeAudit(true));
if ($('tapeChartBtn')) $('tapeChartBtn').addEventListener('click', () => openTapeKline(state.currentTape));

// ==================== 拍板 → 到价提醒（目标价 / 证伪价 / 自定义） ====================
const PA_KEY = 'futures_price_alerts_v1';
let priceAlerts = [];
try { priceAlerts = JSON.parse(localStorage.getItem(PA_KEY) || '[]') || []; } catch (e) { priceAlerts = []; }
let __paBusy = false;
function _paSave() { try { localStorage.setItem(PA_KEY, JSON.stringify(priceAlerts)); } catch (e) {} }
function _paOp(target, cur) { return Number(target) >= Number(cur) ? 'gte' : 'lte'; }
function _paAdd(symbol, name, price, op, label) {
  const p = Number(price);
  if (!symbol || !isFinite(p) || p <= 0) return false;
  const dup = priceAlerts.find(x => x.symbol === symbol && Number(x.price) === p && x.op === op && !x.triggered);
  if (dup) return false;
  priceAlerts.push({ id: `${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
    symbol, name: name || symbol, price: p, op: op || 'gte', label: label || '到价',
    triggered: false, created: new Date().toISOString() });
  _paSave();
  return true;
}
async function _paRequestNotif() {
  if (!('Notification' in window)) return 'unsupported';
  if (Notification.permission === 'granted') return 'granted';
  try { return await Notification.requestPermission(); } catch (e) { return 'denied'; }
}
function _paFire(a, quote) {
  const opTxt = a.op === 'gte' ? '≥' : '≤';
  const title = `🔔 到价提醒 · ${a.name} ${a.symbol}`;
  const body = `${a.label} ${opTxt} ${a.price} 已触及（现价 ${quote.price}，${quote.time || ''}）`;
  try { if ('Notification' in window && Notification.permission === 'granted') new Notification(title, { body }); } catch (e) {}
  try { toast(`${title} ${body}`, 'success'); } catch (e) {}
  try { if (window.AndroidPlan && typeof window.AndroidPlan.notifyPrice === 'function') window.AndroidPlan.notifyPrice(JSON.stringify({ title, body })); } catch (e) {}
}
async function _paCheck(silent = true) {
  if (__paBusy) return;
  const pending = priceAlerts.filter(x => !x.triggered);
  if (!pending.length) return;
  __paBusy = true;
  try {
    const bySym = {};
    pending.forEach(x => { bySym[x.symbol] = true; });
    const quotes = {};
    for (const sym of Object.keys(bySym)) {
      try {
        const res = await fetch(`/api/quote?symbol=${encodeURIComponent(sym)}`, { cache: 'no-store' });
        const q = await res.json();
        if (q && isFinite(Number(q.price))) quotes[sym] = q;
      } catch (e) {}
    }
    let hit = 0;
    pending.forEach(x => {
      const q = quotes[x.symbol]; if (!q) return;
      const price = Number(q.price);
      const ok = x.op === 'gte' ? price >= Number(x.price) : price <= Number(x.price);
      if (ok) { x.triggered = true; x.hit_price = price; x.hit_time = new Date().toISOString(); _paFire(x, q); hit++; }
    });
    if (hit) { _paSave(); if (!silent) toast(`已触发 ${hit} 条到价提醒`); renderPriceAlertPanel(); }
  } finally { __paBusy = false; }
}
function openPriceAlert() {
  const panel = $('priceAlertPanel'); if (!panel) return;
  panel.hidden = !panel.hidden;
  if (!panel.hidden) renderPriceAlertPanel();
}
function renderPriceAlertPanel() {
  const panel = $('priceAlertPanel');
  if (!panel || panel.hidden) return;
  const d = state.currentDecision, a = d && d.available ? d.decision : null;
  const cur = d && d.levels ? Number(d.levels.current) : null;
  const sym = state.selectedContract ? state.selectedContract.symbol : '';
  const nm = state.selectedContract ? state.selectedContract.name : '';
  const quick = (a && sym) ? `<div class="pa-quick">
    <div class="pa-quick-title">一键盯当前拍板（${escHtml(nm)} ${escHtml(sym)} · 现价 ${cur ?? '—'}）</div>
    <div class="pa-quick-btns">
      <button class="pa-add-btn target" data-k="target" data-price="${a.target}" data-label="第一目标">🎯 第一目标 ${a.target}</button>
      <button class="pa-add-btn stop" data-k="stop" data-price="${a.stop}" data-label="证伪价">🛑 证伪价 ${a.stop}</button>
      <button class="pa-add-btn entry" data-k="entry" data-price="${a.entry}" data-label="入场触发">📍 入场触发 ${a.entry}</button>
    </div></div>` : '';
  const rows = priceAlerts.slice().reverse().map(x => `<div class="pa-row ${x.triggered ? 'done' : ''}">
    <div class="pa-row-main"><b>${escHtml(x.name)} ${escHtml(x.symbol)}</b>
      <span class="pa-tag">${escHtml(x.label)} ${x.op === 'gte' ? '≥' : '≤'} ${x.price}</span></div>
    <div class="pa-row-sub">${x.triggered ? `✅ 已触发（${x.hit_price ?? '—'} · ${(x.hit_time || '').slice(5, 16).replace('T', ' ')}）` : '⏳ 盯价中 · 页面打开时每 20 秒检查'}
      <button class="pa-del" data-id="${escHtml(x.id)}" title="删除该提醒">✕</button></div></div>`).join('');
  const notif = ('Notification' in window)
    ? (Notification.permission === 'granted' ? '<span class="pa-notif ok">✓ 系统通知已开启</span>'
      : `<button class="pa-notif-btn" id="paNotifBtn">开启系统通知</button>`)
    : '<span class="pa-notif warn">当前环境不支持系统通知</span>';
  panel.innerHTML = `
    <div class="pa-head"><b>🔔 到价提醒</b><button class="prm-close" title="关闭">✕</button></div>
    <div class="pa-status">${notif} <span class="pa-tip">页面保持打开时实时盯价；关闭页面后无法后台通知，App 内需原生到价推送支持</span></div>
    ${quick}
    <div class="pa-custom"><input type="number" step="any" id="paPriceInput" placeholder="自定义价位" aria-label="自定义价位">
      <select id="paOpInput" aria-label="触发条件"><option value="gte">涨到 ≥</option><option value="lte">跌到 ≤</option></select>
      <button class="btn-mini" id="paCustomAdd">添加</button></div>
    <div class="pa-list">${rows || '<div class="pa-none">还没有到价提醒，点上方一键盯目标价/证伪价，或自定义价位</div>'}</div>
    <div class="pa-foot"><span>共 ${priceAlerts.length} 条 · 已触发 ${priceAlerts.filter(x => x.triggered).length} 条</span>
      <button class="pa-clear" id="paClearDone">清除已触发</button></div>`;
  panel.querySelector('.prm-close').addEventListener('click', () => { panel.hidden = true; });
  const nb = $('paNotifBtn');
  if (nb) nb.addEventListener('click', async () => {
    const r = await _paRequestNotif();
    if (r === 'granted') toast('系统通知已开启，到价时会弹出通知');
    else if (r === 'unsupported') toast('当前环境不支持系统通知，仍会在页面内弹提醒', '');
    else toast('未获通知权限，仍会在页面内弹提醒', '');
    renderPriceAlertPanel();
  });
  panel.querySelectorAll('.pa-add-btn').forEach(b => b.addEventListener('click', () => {
    const price = Number(b.dataset.price);
    if (!sym || !isFinite(price)) return;
    const op = cur != null ? _paOp(price, cur) : 'gte';
    const ok = _paAdd(sym, nm, price, op, b.dataset.label);
    toast(ok ? `已设置：${nm} ${b.dataset.label} ${op === 'gte' ? '≥' : '≤'} ${price}` : '该提醒已存在', ok ? 'success' : '');
    renderPriceAlertPanel(); _paCheck();
  }));
  $('paCustomAdd')?.addEventListener('click', () => {
    const inp = $('paPriceInput'), op = $('paOpInput')?.value || 'gte';
    const price = Number(inp && inp.value);
    if (!sym || !isFinite(price) || price <= 0) { toast('请先选品种并输入有效价位', 'error'); return; }
    const ok = _paAdd(sym, nm, price, op, '自定义价位');
    toast(ok ? `已设置：${nm} ${op === 'gte' ? '涨到 ≥' : '跌到 ≤'} ${price}` : '该提醒已存在', ok ? 'success' : '');
    if (ok && inp) inp.value = '';
    renderPriceAlertPanel(); _paCheck();
  });
  panel.querySelectorAll('.pa-del').forEach(b => b.addEventListener('click', () => {
    priceAlerts = priceAlerts.filter(x => String(x.id) !== String(b.dataset.id));
    _paSave(); renderPriceAlertPanel();
  }));
  $('paClearDone')?.addEventListener('click', () => {
    priceAlerts = priceAlerts.filter(x => !x.triggered);
    _paSave(); renderPriceAlertPanel(); toast('已清除已触发的提醒');
  });
}
if ($('decisionChartBtn')) $('decisionChartBtn').addEventListener('click', () => openDecisionKline(state.currentDecision));
if ($('priceAlertBtn')) $('priceAlertBtn').addEventListener('click', openPriceAlert);
// 页面打开期间每 20 秒检查一次到价; 切回前台立即检查
setInterval(() => { if (document.visibilityState === 'visible') _paCheck(); }, 20000);
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') _paCheck(); });

// ==================== 市场扫描 · 最佳推荐（最确定性 × 利润最高） ====================
let bestPickLoaded = false;
async function loadBestPick(force = false) {
  const body = $('bestPickBody');
  if (!body) return;
  if (bestPickLoaded && !force) return;
  const btn = $('bestPickRefreshBtn');
  setBtnLoading(btn, true);
  if (force) body.innerHTML = '<div class="rec-loading"><span class="rec-spin"></span>正在重算最佳推荐...</div>';
  try {
    const res = await fetch(`/api/best-pick${force ? '?refresh=1' : ''}`, { cache: 'no-store' });
    const d = await res.json();
    renderBestPick(d);
    bestPickLoaded = true;
  } catch (e) { body.innerHTML = `<div class="temp-empty">最佳推荐暂不可用</div>`; }
  finally { setBtnLoading(btn, false); }
}
function renderBestPick(d) {
  const body = $('bestPickBody');
  if (!body) return;
  if (!d.available || !d.top) { body.innerHTML = `<div class="empty-hint">${escHtml(d.reason || '当前无满足确定性/利润门槛的标的')}</div>`; return; }
  const noteEl = $('bestPickNote');
  if (noteEl) noteEl.textContent = `共 ${d.total} 个达标 · 点击直达趋势详情`;
  const dirCls = p => p.direction === 'up' ? 'up' : 'down';
  const dirIcon = p => p.direction === 'up' ? '▲ 做多' : '▼ 做空';
  const bar = (v, cls) => `<span class="bp-bar"><i class="${cls || ''}" style="width:${Math.max(0, Math.min(100, Number(v) || 0))}%"></i></span>`;
  const t = d.top;
  const hero = `<div class="bp-hero ${dirCls(t)}" data-symbol="${escHtml(t.symbol)}" data-name="${escHtml(t.name)}">
    <div class="bp-hero-top">
      <div class="bp-hero-name"><span class="bp-crown">🏆</span><b>${escHtml(t.name)}</b><i>${escHtml(t.symbol)}</i>
        <span class="bp-dir ${dirCls(t)}">${dirIcon(t)}</span></div>
      <div class="bp-hero-score"><b>${t.score}</b><span>综合分</span></div>
    </div>
    <div class="bp-hero-metrics">
      <div class="bp-metric"><span>确定性</span>${bar(t.certainty)}$<b>${t.certainty}</b></div>
      <div class="bp-metric"><span>利润空间</span>${bar(t.profit, 'profit')}<b>${t.profit}</b></div>
    </div>
    <div class="bp-hero-nums">
      <span>现价 <b>${t.price ?? '—'}</b></span>
      <span>盈亏比 <b>${t.rr}</b></span>
      <span>历史剩余 <b>${t.hist_space}%</b></span>
      <span>入场体检 <b>${t.entry_score}</b></span>
      <span>趋势明确 <b>${t.clarity}</b></span>
    </div>
    <div class="bp-tags">${(t.tags || []).map(x => `<span class="bp-tag">${escHtml(x)}</span>`).join('')}</div>
    <div class="bp-cta">点击进入趋势分析看结构 / 拍板详情 →</div>
  </div>`;
  const rows = (d.picks || []).map(p => `<div class="bp-row" data-symbol="${escHtml(p.symbol)}" data-name="${escHtml(p.name)}">
    <span class="bp-rank">${p.rank}</span>
    <span class="bp-row-name"><b>${escHtml(p.name)}</b><i>${escHtml(p.symbol)}</i></span>
    <span class="bp-dir ${dirCls(p)}">${dirIcon(p)}</span>
    <span class="bp-row-score"><b>${p.score}</b><small>确定性 ${p.certainty} / 利润 ${p.profit}</small></span>
    <span class="bp-row-rr">RR ${p.rr} · 空间 ${p.hist_space}%</span>
    <span class="bp-row-go">›</span>
  </div>`).join('');
  body.innerHTML = `
    ${hero}
    <div class="bp-list-title">综合榜 Top ${(d.picks || []).length} <span>点击任一行直达趋势分析</span></div>
    <div class="bp-list">${rows}</div>
    <div class="desk-foot">${escHtml(d.note)} <span class="bp-criteria">${escHtml(d.criteria)}</span></div>`;
  body.querySelectorAll('[data-symbol][data-name]').forEach(el => {
    el.addEventListener('click', () => jumpToVarietyMain(el.dataset.symbol, el.dataset.name));
  });
}
if ($('bestPickRefreshBtn')) $('bestPickRefreshBtn').addEventListener('click', () => loadBestPick(true));

// ==================== 自选清单 + 同花顺悬浮辅助 ====================
const WATCH_KEY = 'futures_watchlist_v1';
let watchlist = [];
try { watchlist = JSON.parse(localStorage.getItem(WATCH_KEY) || '[]') || []; } catch (e) { watchlist = []; }
let __varietiesSynced = false;

function _watchSave() {
  try { localStorage.setItem(WATCH_KEY, JSON.stringify(watchlist)); } catch (e) {}
  renderWatchlistPanel();
  _watchSyncNative();
}
function _watchSyncNative() {
  try {
    if (!window.AndroidPlan) return;
    if (typeof window.AndroidPlan.syncWatchlist === 'function') {
      window.AndroidPlan.syncWatchlist(JSON.stringify(watchlist));
    }
    if (!__varietiesSynced && Array.isArray(state.varieties) && state.varieties.length
        && typeof window.AndroidPlan.syncVarieties === 'function') {
      const slim = state.varieties.map(v => ({
        symbol: v.symbol, name: v.name, search: v.search || ''
      }));
      window.AndroidPlan.syncVarieties(JSON.stringify(slim));
      __varietiesSynced = true;
    }
  } catch (e) {}
}
function _watchAdd(symbol, name) {
  if (!symbol || String(symbol).toUpperCase() === 'MARKET') return false;
  if (watchlist.some(x => x.symbol === symbol)) return false;
  watchlist.push({ symbol, name: name || symbol });
  _watchSave();
  return true;
}
function _watchRemove(symbol) {
  watchlist = watchlist.filter(x => x.symbol !== symbol);
  _watchSave();
}
function renderWatchlistPanel() {
  const box = $('watchChips'), cnt = $('watchCount');
  if (!box) return;
  if (cnt) cnt.textContent = watchlist.length;
  if (!watchlist.length) {
    box.innerHTML = '<span class="watch-empty">点「+ 当前品种」添加，悬浮辅助同步可见</span>';
    return;
  }
  box.innerHTML = watchlist.map(x => `<span class="watch-chip" data-symbol="${escHtml(x.symbol)}" data-name="${escHtml(x.name)}">${escHtml(x.name)}<i>✕</i></span>`).join('');
  box.querySelectorAll('.watch-chip').forEach(ch => {
    ch.addEventListener('click', e => {
      if (e.target.tagName === 'I') {
        _watchRemove(ch.dataset.symbol);
        toast('已从自选移除 ' + ch.dataset.name);
      } else {
        jumpToVarietyMain(ch.dataset.symbol, ch.dataset.name);
      }
    });
  });
}
if ($('watchAddCur')) $('watchAddCur').addEventListener('click', () => {
  const sym = state.selectedContract && state.selectedContract.symbol;
  const nm = state.selectedContract && state.selectedContract.name;
  if (!sym || String(sym).toUpperCase() === 'MARKET') { toast('请先选一个具体品种', 'error'); return; }
  toast(_watchAdd(sym, nm) ? `已加入自选：${nm}（已同步到悬浮辅助）` : '该品种已在自选中');
});
// 每次品种列表加载后同步品种表给原生（识别用）
function _syncVarietiesOnce() {
  if (__varietiesSynced) return;
  _watchSyncNative();
}

// 悬浮辅助极简入口(状态 + 一键跳无障碍设置)
function refreshAssistStatus() {
  const st = $('assistStatus');
  if (!st) return;
  if (!window.AndroidPlan || typeof window.AndroidPlan.getAssistEnabled !== 'function') {
    st.textContent = '网页版需安装 App 使用';
    st.className = 'assist-state';
    return;
  }
  let on = false;
  try { on = !!window.AndroidPlan.getAssistEnabled(); } catch (e) {}
  st.textContent = on ? '✓ 已开启' : '未开启';
  st.className = 'assist-state ' + (on ? 'assist-on' : 'assist-off');
}
if ($('assistOpenBtn')) $('assistOpenBtn').addEventListener('click', () => {
  if (window.AndroidPlan && typeof window.AndroidPlan.openAssistSettings === 'function') {
    window.AndroidPlan.openAssistSettings();
    toast('请在系统无障碍里开启「期货复盘 · 同花顺悬浮辅助」');
    setTimeout(refreshAssistStatus, 800);
  } else {
    toast('请在手机上安装/打开期货复盘 App 后使用悬浮辅助', 'error');
  }
});

// 拉取悬浮辅助内新增的自选条目，合并回网页 localStorage（避免网页下次同步时覆盖掉）
function _watchPullPending() {
  if (!window.AndroidPlan || typeof window.AndroidPlan.takePendingWatch !== 'function') return;
  try {
    const arr = JSON.parse(window.AndroidPlan.takePendingWatch() || '[]');
    if (!Array.isArray(arr) || !arr.length) return;
    let added = 0;
    arr.forEach(x => { if (x && x.symbol && _watchAdd(x.symbol, x.name)) added++; });
    if (added) toast(`已同步悬浮辅助加入的自选 ${added} 个`);
  } catch (e) {}
}
// 初始化
renderWatchlistPanel();
_watchSyncNative();
_watchPullPending();
document.addEventListener('visibilitychange', () => { if (!document.hidden) _watchPullPending(); });
window.addEventListener('pageshow', _watchPullPending);
refreshAssistStatus();
