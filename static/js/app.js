/**
 * BeTrendy — Fashion Trend Analyzer Client (Phase 2: Real Data Only).
 * - Reads strictly from Flask JSON APIs backed by Supabase Postgres.
 * - No sample toggle, no static JSON fallback, and no client-side storage fakes.
 * - Shows "Last updated" on every chart, stale-data warnings, insufficient-data
 *   states, and backtest typical error (hiding unreliable forecasts).
 * - Uses HTML escaping and event delegation (no inline onclick string interpolation).
 */

const AppState = {
  category: 'both',
  geo: 'IN',
  timeframe: 'today 12-m',
  searchQuery: '',
  sortCol: 'growth',
  sortDir: 'desc',
  items: [],
  dates: [],
  lastUpdated: null,
  isStale: false,
  selectedForecastItems: [],
  charts: {
    movers: null,
    forecast: null
  }
};

const CHART_COLORS = [
  { solid: '#ff2e93', fill: 'rgba(255, 46, 147, 0.1)' },
  { solid: '#ff8a00', fill: 'rgba(255, 138, 0, 0.1)' },
  { solid: '#8b5cf6', fill: 'rgba(139, 92, 246, 0.1)' },
  { solid: '#0070f3', fill: 'rgba(0, 112, 243, 0.1)' },
  { solid: '#10b981', fill: 'rgba(16, 185, 129, 0.1)' }
];

function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function getCsrfToken() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? meta.getAttribute('content') : '';
}

function toSlug(name) {
  return String(name || '').toLowerCase().trim().replace(/[^a-z0-9]+/g, '-').replace(/(^-|-$)/g, '');
}

function formatTimestamp(isoString) {
  if (!isoString) return 'Not fetched yet';
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return 'Unknown';
  return dt.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit'
  });
}

function initApp() {
  if (!document.getElementById('hangTagsContainer')) return;
  loadInitialStateFromUrl();
  initEventListeners();
  fetchTrendData();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initApp);
} else {
  initApp();
}

function loadInitialStateFromUrl() {
  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.has('category')) AppState.category = urlParams.get('category');
  if (urlParams.has('geo')) AppState.geo = urlParams.get('geo');
  if (urlParams.has('timeframe')) AppState.timeframe = urlParams.get('timeframe');

  const geoSelect = document.getElementById('geoSelect');
  if (geoSelect) geoSelect.value = AppState.geo;

  const timeframeSelect = document.getElementById('timeframeSelect');
  if (timeframeSelect) timeframeSelect.value = AppState.timeframe;

  document.querySelectorAll('#categoryFilter .pill-opt').forEach(btn => {
    btn.classList.toggle('active', btn.getAttribute('data-cat') === AppState.category);
  });
}

function initEventListeners() {
  document.querySelectorAll('#categoryFilter .pill-opt').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('#categoryFilter .pill-opt').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      AppState.category = btn.getAttribute('data-cat');
      AppState.selectedForecastItems = [];
      fetchTrendData();
    });
  });

  const geoSelect = document.getElementById('geoSelect');
  if (geoSelect) {
    geoSelect.addEventListener('change', (e) => {
      AppState.geo = e.target.value;
      AppState.selectedForecastItems = [];
      fetchTrendData();
    });
  }

  const timeframeSelect = document.getElementById('timeframeSelect');
  if (timeframeSelect) {
    timeframeSelect.addEventListener('change', (e) => {
      AppState.timeframe = e.target.value;
      fetchTrendData();
    });
  }

  const searchInput = document.getElementById('searchInput');
  if (searchInput) {
    searchInput.addEventListener('input', (e) => {
      AppState.searchQuery = e.target.value.toLowerCase().trim();
      renderItemsTable();
    });
  }

  const customForm = document.getElementById('customItemForm');
  if (customForm) {
    customForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const input = document.getElementById('customItemInput');
      const keyword = input.value.trim();
      if (!keyword) return;

      try {
        const res = await fetch('/api/custom-item', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': getCsrfToken()
          },
          body: JSON.stringify({ keyword, geo: AppState.geo })
        });
        const data = await res.json().catch(() => ({}));
        if (res.status === 401) {
          if (confirm('Log in to request a new keyword. Would you like to log in now?')) {
            window.location.href = data.login_url || '/login';
          }
          return;
        }
        if (res.ok) {
          input.value = '';
          alert(data.message || `Submitted '${keyword}' for tracking.`);
        } else {
          alert(data.error || 'Could not submit keyword request.');
        }
      } catch (err) {
        alert('Network error while submitting request.');
      }
    });
  }

  const csvBtn = document.getElementById('downloadCsvBtn');
  if (csvBtn) {
    csvBtn.addEventListener('click', () => {
      const url = `/api/export-csv?category=${encodeURIComponent(AppState.category)}&geo=${encodeURIComponent(AppState.geo)}&timeframe=${encodeURIComponent(AppState.timeframe)}`;
      window.location.href = url;
    });
  }

  document.querySelectorAll('#itemsTable th[data-sort]').forEach(th => {
    th.addEventListener('click', () => {
      const sortField = th.getAttribute('data-sort');
      if (AppState.sortCol === sortField) {
        AppState.sortDir = AppState.sortDir === 'asc' ? 'desc' : 'asc';
      } else {
        AppState.sortCol = sortField;
        AppState.sortDir = 'desc';
      }
      renderItemsTable();
    });
  });

  // Delegated click handler for heart save buttons & forecast chips (XSS-safe)
  document.addEventListener('click', (event) => {
    const heartBtn = event.target.closest('.btn-heart[data-keyword-id], .btn-heart[data-item-name]');
    if (heartBtn) {
      toggleFavourite(heartBtn.dataset.keywordId || '', heartBtn.dataset.itemName || '', heartBtn);
      return;
    }
    const chipBtn = event.target.closest('.forecast-chip[data-item]');
    if (chipBtn) {
      toggleForecastItem(chipBtn.dataset.item);
    }
  });
}

function updateFreshnessUI(lastUpdated, isStale, staleNotice, dataAvailable) {
  const formatted = formatTimestamp(lastUpdated);
  const staleSuffix = isStale ? ' (stale — refresh failed or overdue)' : '';

  const heroEl = document.getElementById('heroLastUpdated');
  if (heroEl) heroEl.textContent = dataAvailable ? `Last updated: ${formatted}${staleSuffix}` : 'No real data loaded yet';

  const moversEl = document.getElementById('moversLastUpdated');
  if (moversEl) moversEl.textContent = `Last updated: ${formatted}${staleSuffix}`;

  const banner = document.getElementById('dataFreshnessBanner');
  const icon = document.getElementById('dataFreshnessIcon');
  const text = document.getElementById('dataFreshnessText');
  if (!banner || !text || !icon) return;

  if (isStale) {
    banner.style.display = 'flex';
    icon.textContent = '⚠️';
    text.textContent = staleNotice || `Showing last real data from ${formatted}. Latest refresh failed.`;
  } else if (!dataAvailable) {
    banner.style.display = 'flex';
    icon.textContent = 'ℹ️';
    text.textContent = 'No real search trend data has been fetched for this selection yet. Run the background fetch job to populate Supabase.';
  } else {
    banner.style.display = 'none';
  }
}

function showLoadingSkeletons() {
  const container = document.getElementById('hangTagsContainer');
  if (container) {
    container.innerHTML = [1, 2, 3]
      .map(() => '<div class="skeleton skeleton-card" aria-hidden="true"></div>')
      .join('');
  }
  const tbody = document.getElementById('itemsTableBody');
  if (tbody) {
    tbody.innerHTML = [1, 2, 3, 4]
      .map(() => '<tr><td colspan="7"><div class="skeleton skeleton-line" style="height:26px;"></div></td></tr>')
      .join('');
  }
}

async function fetchTrendData() {
  showLoadingSkeletons();
  const url = `/api/trends?category=${encodeURIComponent(AppState.category)}&geo=${encodeURIComponent(AppState.geo)}&timeframe=${encodeURIComponent(AppState.timeframe)}`;

  try {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }

    AppState.items = data.items || [];
    AppState.dates = data.dates || [];
    AppState.lastUpdated = data.last_updated || null;
    AppState.isStale = Boolean(data.is_stale);

    updateFreshnessUI(data.last_updated, data.is_stale, data.stale_notice, data.data_available);

    const heroTitle = document.getElementById('heroHeadline');
    if (heroTitle && data.hero_headline) {
      const words = String(data.hero_headline).split(' ');
      const highlightWord = escapeHtml(words.slice(-2).join(' '));
      const prefix = escapeHtml(words.slice(0, -2).join(' '));
      heroTitle.innerHTML = `${prefix} <span class="highlight">${highlightWord}</span>`;
    }

    renderHangTags(data.top_rising || []);
    renderMoversChart();
    renderForecastChips();
    fetchAndRenderForecast();
    renderItemsTable();
    if (window.BeTrendyUI) window.BeTrendyUI.observeReveals();
  } catch (err) {
    const container = document.getElementById('hangTagsContainer');
    if (container) {
      container.innerHTML = `<div class="state-panel" style="grid-column: 1/-1;">
        <h3>Unable to load real trend data</h3>
        <p style="color: var(--text-muted); margin: 0.5rem 0 1rem;">${escapeHtml(err.message)}</p>
        <button type="button" class="btn btn-primary btn-sm" id="retryTrendsBtn">Retry</button>
      </div>`;
      const retry = document.getElementById('retryTrendsBtn');
      if (retry) retry.addEventListener('click', fetchTrendData);
    }
    updateFreshnessUI(null, true, err.message, false);
    const tbody = document.getElementById('itemsTableBody');
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="7" style="text-align: center; padding: 2rem; color: var(--text-muted);">No data could be loaded from the database.</td></tr>`;
    }
  }
}

function renderHangTags(topRising) {
  const container = document.getElementById('hangTagsContainer');
  if (!container) return;

  if (!topRising || topRising.length === 0) {
    container.innerHTML = `<div class="hang-tag-card" style="grid-column: 1/-1; text-align: center; padding: 2rem;">
      <h3>No rising styles with enough real data yet</h3>
      <p style="color: var(--text-muted); margin-top: 0.5rem;">Once the scheduled refresh stores weekly search interest, top rising items appear here.</p>
    </div>`;
    return;
  }

  container.innerHTML = topRising.slice(0, 3).map((item, idx) => {
    const slug = toSlug(item.slug || item.name);
    const displayName = escapeHtml(item.display_name || item.name);
    const growthVal = item.growth_rate;
    const growthLabel = growthVal === null || growthVal === undefined ? '—' : `${growthVal > 0 ? '+' : ''}${growthVal}%`;
    const scoreLabel = item.current_score === null || item.current_score === undefined ? '—' : `${item.current_score}/100`;
    const heartActive = item.is_favourite ? 'active' : '';
    const initial = escapeHtml((item.display_name || item.name || '?').charAt(0).toUpperCase());

    return `
      <article class="hang-tag-card" data-item="${escapeHtml(item.name)}">
        <div class="hang-tag-hole"></div>
        <span class="hang-tag-rank">#${idx + 1} RISING</span>
        <button
          type="button"
          class="btn-icon btn-heart hang-tag-heart ${heartActive}"
          title="Save to Favourites"
          aria-label="Save ${displayName} to favourites"
          data-keyword-id="${escapeHtml(item.id || '')}"
          data-item-name="${escapeHtml(item.name)}"
        >♥</button>
        <div class="hang-tag-image-wrap">
          <a href="/trend/${encodeURIComponent(slug)}" aria-label="View ${displayName} details">
            <img
              src="/static/images/${encodeURIComponent(slug)}.jpg"
              alt="${displayName}"
              class="hang-tag-img"
              onerror="this.onerror=null; this.src='/static/images/default-item.svg';"
            >
          </a>
        </div>
        <div class="hang-tag-info">
          <h3 class="hang-tag-name"><a href="/trend/${encodeURIComponent(slug)}">${displayName}</a></h3>
          <span class="hang-tag-category">${escapeHtml(item.category)}${item.is_stale ? ' • STALE' : ''}</span>
          <div class="hang-tag-stats">
            <div>
              <span style="font-size: 0.72rem; color: var(--text-muted); display: block; font-weight: 700;">GROWTH</span>
              <div class="growth-badge-large" data-growth-target="${growthVal !== null && growthVal !== undefined ? escapeHtml(growthVal) : ''}">${escapeHtml(growthLabel)}</div>
            </div>
            <div style="text-align: right;">
              <span style="font-size: 0.72rem; color: var(--text-muted); display: block; font-weight: 700;">SCORE</span>
              <span class="interest-score" data-score-target="${item.current_score !== null && item.current_score !== undefined ? escapeHtml(item.current_score) : ''}">${escapeHtml(scoreLabel)}</span>
            </div>
          </div>
          <canvas class="sparkline-canvas" data-sparkline='${JSON.stringify(item.sparkline || [])}'></canvas>
        </div>
      </article>
    `;
  }).join('');

  if (window.BeTrendyUI) {
    container.querySelectorAll('[data-growth-target]').forEach(el => {
      const raw = el.getAttribute('data-growth-target');
      if (raw !== '') {
        const num = Number(raw);
        window.BeTrendyUI.animateCounter(el, num, { prefix: num > 0 ? '+' : '', suffix: '%', decimals: 1 });
      }
    });
    container.querySelectorAll('[data-score-target]').forEach(el => {
      const raw = el.getAttribute('data-score-target');
      if (raw !== '') {
        window.BeTrendyUI.animateCounter(el, Number(raw), { suffix: '/100', decimals: 1 });
      }
    });
  }

  container.querySelectorAll('.sparkline-canvas').forEach(canvas => {
    try {
      const data = JSON.parse(canvas.getAttribute('data-sparkline'));
      drawSparkline(canvas, data, '#ff2e93');
    } catch (e) {}
  });
}

function drawSparkline(canvas, data, color) {
  if (!data || data.length < 2) return;
  const ctx = canvas.getContext('2d');
  const w = canvas.width = canvas.parentElement.clientWidth || 180;
  const h = canvas.height = 38;
  const min = Math.min(...data);
  const max = Math.max(...data);
  const range = max - min || 1;

  ctx.clearRect(0, 0, w, h);
  ctx.beginPath();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2.5;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';

  data.forEach((val, i) => {
    const x = (i / (data.length - 1)) * (w - 12) + 6;
    const y = h - ((val - min) / range) * (h - 12) - 6;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

function renderMoversChart() {
  const canvas = document.getElementById('moversChart');
  if (!canvas) return;
  if (AppState.charts.movers) {
    AppState.charts.movers.destroy();
    AppState.charts.movers = null;
  }

  const computable = AppState.items.filter(i => i.growth_rate !== null && i.growth_rate !== undefined);
  if (computable.length === 0) return;

  const displayItems = [...computable].sort((a, b) => b.growth_rate - a.growth_rate).slice(0, 10);
  const ctx = canvas.getContext('2d');
  AppState.charts.movers = new Chart(ctx, {
    type: 'bar',
    data: {
      labels: displayItems.map(i => (i.display_name || i.name).toUpperCase()),
      datasets: [{
        label: 'Growth Rate (%)',
        data: displayItems.map(i => i.growth_rate),
        backgroundColor: displayItems.map(i =>
          i.status === 'Rising' ? '#10b981' : (i.status === 'Declining' ? '#ef4444' : '#f59e0b')
        ),
        borderRadius: 6,
        borderSkipped: false
      }]
    },
    options: {
      indexAxis: 'y',
      responsive: true,
      maintainAspectRatio: false,
      animation: window.BeTrendyUI && window.BeTrendyUI.prefersReducedMotion ? false : { duration: 650 },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: (ctx) => {
              const item = displayItems[ctx.dataIndex];
              return ` Growth: ${item.growth_rate}% | Score: ${item.current_score} | Status: ${item.status}`;
            }
          }
        }
      },
      scales: {
        x: {
          grid: { color: 'rgba(255, 255, 255, 0.08)' },
          ticks: { color: '#b6bfd3', callback: (v) => `${v}%` }
        },
        y: {
          grid: { display: false },
          ticks: { color: '#e2e8f0' }
        }
      }
    }
  });
}

function renderForecastChips() {
  const container = document.getElementById('forecastChipsContainer');
  if (!container) return;

  if (AppState.selectedForecastItems.length === 0 && AppState.items.length > 0) {
    AppState.selectedForecastItems = AppState.items.slice(0, 3).map(i => i.name);
  }

  const candidateItems = AppState.items.slice(0, 12);
  if (candidateItems.length === 0) {
    container.innerHTML = '<span style="font-size: 0.85rem; color: var(--text-muted);">No items available to compare yet.</span>';
    return;
  }

  container.innerHTML = candidateItems.map(item => {
    const isSelected = AppState.selectedForecastItems.includes(item.name);
    const colorIdx = AppState.selectedForecastItems.indexOf(item.name);
    const colorPill = isSelected && colorIdx >= 0 && colorIdx < CHART_COLORS.length
      ? `<span class="forecast-legend-pill" style="background:${CHART_COLORS[colorIdx].solid};"></span>`
      : '';
    return `
      <button
        type="button"
        class="forecast-chip ${isSelected ? 'selected' : ''}"
        data-item="${escapeHtml(item.name)}"
      >
        ${colorPill}
        <span>${escapeHtml(item.display_name || item.name)}</span>
      </button>
    `;
  }).join('');
}

function toggleForecastItem(itemName) {
  const idx = AppState.selectedForecastItems.indexOf(itemName);
  if (idx > -1) {
    if (AppState.selectedForecastItems.length <= 1) return;
    AppState.selectedForecastItems.splice(idx, 1);
  } else {
    if (AppState.selectedForecastItems.length >= 5) {
      alert('You can compare up to 5 items simultaneously.');
      return;
    }
    AppState.selectedForecastItems.push(itemName);
  }
  renderForecastChips();
  fetchAndRenderForecast();
}

async function fetchAndRenderForecast() {
  const canvas = document.getElementById('forecastChart');
  const trajContainer = document.getElementById('forecastTrajectoriesList');
  const fcLastUpdated = document.getElementById('forecastLastUpdated');
  if (!canvas) return;

  if (AppState.selectedForecastItems.length === 0) {
    if (trajContainer) trajContainer.innerHTML = '';
    if (fcLastUpdated) fcLastUpdated.textContent = 'Last updated: Not fetched yet';
    return;
  }

  const itemsParam = encodeURIComponent(AppState.selectedForecastItems.join(','));
  const url = `/api/forecast?items=${itemsParam}&geo=${encodeURIComponent(AppState.geo)}&timeframe=${encodeURIComponent(AppState.timeframe)}`;

  try {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);

    if (fcLastUpdated) {
      const suffix = data.is_stale ? ' (stale)' : '';
      fcLastUpdated.textContent = `Last updated: ${formatTimestamp(data.last_updated)}${suffix}`;
    }

    const histDates = data.historical_dates || [];
    const futureDates = data.future_dates || [];
    const allDates = data.all_dates || [...histDates, ...futureDates];
    const forecasts = data.forecasts || {};

    const datasets = [];
    const pills = [];
    let colorCounter = 0;

    for (const [term, fc] of Object.entries(forecasts)) {
      const palette = CHART_COLORS[colorCounter % CHART_COLORS.length];
      colorCounter++;
      const labelName = escapeHtml(fc.display_name || term);
      const histValues = (data.historical_series && data.historical_series[term]) || [];

      const solidData = [...histValues, ...futureDates.map(() => null)];
      datasets.push({
        label: `${fc.display_name || term} (Actual)`,
        data: solidData,
        borderColor: palette.solid,
        backgroundColor: 'transparent',
        borderWidth: 2.5,
        tension: 0.3,
        pointRadius: 0,
        pointHoverRadius: 5,
        spanGaps: true
      });

      if (fc.is_reliable && Array.isArray(fc.forecast_values) && fc.forecast_values.length > 0) {
        const lastIdx = histValues.length - 1;
        const lastVal = lastIdx >= 0 ? histValues[lastIdx] : null;
        const dashedData = histValues.map((_, i) => (i === lastIdx ? lastVal : null));
        for (const v of fc.forecast_values) dashedData.push(v);

        datasets.push({
          label: `${fc.display_name || term} (Forecast ±${fc.mae ?? '?'} pts)`,
          data: dashedData,
          borderColor: palette.solid,
          backgroundColor: palette.fill,
          borderWidth: 2.5,
          borderDash: [6, 6],
          tension: 0.2,
          pointRadius: 3,
          fill: false
        });

        const trajClass = fc.label === 'Expected to rise' ? 'rise' : (fc.label === 'Expected to fall' ? 'fall' : 'hold');
        const errText = fc.mae !== null && fc.mae !== undefined
          ? ` • Typical error: ±${fc.mae} pts (${fc.backtest_weeks}w backtest)`
          : '';
        pills.push(`
          <div class="traj-pill ${trajClass}">
            <span style="background:${palette.solid}; width:8px; height:8px; border-radius:50%; display:inline-block;"></span>
            <strong>${labelName}:</strong> ${escapeHtml(fc.label)}${escapeHtml(errText)}
          </div>
        `);
      } else {
        const reason = fc.unreliable_reason || 'Forecast hidden due to insufficient reliability.';
        pills.push(`
          <div class="traj-pill hold">
            <span style="background:${palette.solid}; width:8px; height:8px; border-radius:50%; display:inline-block;"></span>
            <strong>${labelName}:</strong> ${escapeHtml(reason)}
          </div>
        `);
      }
    }

    if (trajContainer) trajContainer.innerHTML = pills.join('');

    if (AppState.charts.forecast) {
      AppState.charts.forecast.destroy();
    }
    const ctx = canvas.getContext('2d');
    AppState.charts.forecast = new Chart(ctx, {
      type: 'line',
      data: { labels: allDates, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: window.BeTrendyUI && window.BeTrendyUI.prefersReducedMotion ? false : { duration: 700 },
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: { labels: { color: '#e2e8f0' } }
        },
        scales: {
          x: { grid: { display: false }, ticks: { color: '#b6bfd3', maxTicksLimit: 10 } },
          y: { min: 0, max: 100, grid: { color: 'rgba(255, 255, 255, 0.08)' }, ticks: { color: '#b6bfd3' } }
        }
      }
    });
  } catch (err) {
    if (trajContainer) {
      trajContainer.innerHTML = `<div class="traj-pill fall">Could not load forecast data: ${escapeHtml(err.message)}</div>`;
    }
  }
}

function renderItemsTable() {
  const tbody = document.getElementById('itemsTableBody');
  const countSpan = document.getElementById('tableSummaryCount');
  if (!tbody) return;

  const filtered = AppState.items.filter(item => {
    if (!AppState.searchQuery) return true;
    return (item.name || '').toLowerCase().includes(AppState.searchQuery)
      || (item.display_name || '').toLowerCase().includes(AppState.searchQuery)
      || (item.category || '').toLowerCase().includes(AppState.searchQuery);
  });

  filtered.sort((a, b) => {
    const dir = AppState.sortDir === 'asc' ? 1 : -1;
    if (AppState.sortCol === 'name') return String(a.display_name || a.name).localeCompare(String(b.display_name || b.name)) * dir;
    if (AppState.sortCol === 'category') return String(a.category).localeCompare(String(b.category)) * dir;
    if (AppState.sortCol === 'status') return String(a.status).localeCompare(String(b.status)) * dir;
    const key = AppState.sortCol === 'score' ? 'current_score' : 'growth_rate';
    const av = a[key] === null || a[key] === undefined ? -9999 : a[key];
    const bv = b[key] === null || b[key] === undefined ? -9999 : b[key];
    return (av - bv) * dir;
  });

  if (countSpan) {
    countSpan.textContent = `Showing ${filtered.length} of ${AppState.items.length} tracked fashion items`;
  }

  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" style="text-align: center; padding: 2.5rem; color: var(--text-muted);">No tracked items match this view yet.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered.map(item => {
    const slug = toSlug(item.slug || item.name);
    const displayName = escapeHtml(item.display_name || item.name);
    const hasScore = item.current_score !== null && item.current_score !== undefined;
    const hasGrowth = item.growth_rate !== null && item.growth_rate !== undefined;
    const statusClass = item.status === 'Rising' ? 'status-rising'
      : (item.status === 'Declining' ? 'status-declining' : 'status-stable');
    const growthColor = !hasGrowth ? 'var(--text-muted)'
      : (item.growth_rate >= 15 ? '#059669' : (item.growth_rate <= -15 ? '#dc2626' : '#d97706'));
    const heartActive = item.is_favourite ? 'active' : '';
    const initial = escapeHtml((item.display_name || item.name || '?').charAt(0).toUpperCase());

    return `
      <tr>
        <td>
          <div class="item-cell">
            <div class="item-thumb">
              <a href="/trend/${encodeURIComponent(slug)}">
                <img
                  src="/static/images/${encodeURIComponent(slug)}.jpg"
                  alt="${displayName}"
                  class="item-thumb-img"
                  onerror="this.onerror=null; this.src='/static/images/default-item.svg';"
                >
              </a>
            </div>
            <div class="item-info-text">
              <a href="/trend/${encodeURIComponent(slug)}" class="item-title-bold">${displayName}</a>
            </div>
          </div>
        </td>
        <td><span class="item-category-tag">${escapeHtml(item.category)}</span></td>
        <td>
          ${hasScore ? `
            <div class="score-bar-wrap">
              <span style="font-weight: 700; width: 32px;">${item.current_score}</span>
              <div class="score-bar-bg"><div class="score-bar-fill" style="width: ${item.current_score}%;"></div></div>
            </div>
          ` : '<span style="color: var(--text-muted);">No data yet</span>'}
        </td>
        <td>
          <span style="font-weight: 800; color: ${growthColor};">
            ${hasGrowth ? `${item.growth_rate > 0 ? '+' : ''}${item.growth_rate}%` : '—'}
          </span>
        </td>
        <td><span class="status-pill ${statusClass}">${escapeHtml(item.status)}${item.is_stale ? ' (Stale)' : ''}</span></td>
        <td>
          ${item.sparkline && item.sparkline.length >= 2
            ? `<canvas class="table-sparkline" data-sparkline='${JSON.stringify(item.sparkline)}'></canvas>`
            : '<span style="color: var(--text-muted); font-size: 0.78rem;">Too little data</span>'}
        </td>
        <td>
          <button
            type="button"
            class="btn-icon btn-heart ${heartActive}"
            title="Save ${displayName}"
            aria-label="Save ${displayName}"
            data-keyword-id="${escapeHtml(item.id || '')}"
            data-item-name="${escapeHtml(item.name)}"
          >♥</button>
        </td>
      </tr>
    `;
  }).join('');

  tbody.querySelectorAll('.table-sparkline').forEach(canvas => {
    try {
      drawSparkline(canvas, JSON.parse(canvas.getAttribute('data-sparkline')), '#8b5cf6');
    } catch (e) {}
  });
}

async function toggleFavourite(keywordId, itemName, buttonEl) {
  try {
    const res = await fetch('/api/favourites/toggle', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': getCsrfToken()
      },
      body: JSON.stringify({ keyword_id: keywordId, item_name: itemName, geo: AppState.geo })
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) {
      if (confirm('Log in to save items to your favourites. Would you like to log in now?')) {
        window.location.href = data.login_url || '/login';
      }
      return;
    }
    if (!res.ok) {
      alert(data.error || 'Could not update favourite.');
      return;
    }
    const isSaved = Boolean(data.saved);
    if (buttonEl) {
      buttonEl.classList.toggle('active', isSaved);
      if (isSaved && window.BeTrendyUI) window.BeTrendyUI.triggerHeartPop(buttonEl);
    }
    document.querySelectorAll(`.btn-heart[data-item-name="${CSS.escape(itemName)}"]`).forEach(btn => {
      btn.classList.toggle('active', isSaved);
    });
    const match = AppState.items.find(i => i.id === keywordId || i.name === itemName);
    if (match) match.is_favourite = isSaved;
  } catch (err) {
    alert('Network error while updating favourite.');
  }
}
