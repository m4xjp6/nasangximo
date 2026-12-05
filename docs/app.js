/**
 * 晨光聚財雷達前端邏輯 (docs/app.js)
 * 讀取 docs/data/latest.json，呈現盤前預警、5:3:2 零股試算與全市場精選個股卡片。
 */

let appData = null;
let currentCategory = "dividend_core";

// 預設配置比例（若尚未有資料檔時仍可先試算）
const DEFAULT_ALLOCATION = {
  dividend_core: { label: "穩健領息型", ratio: 50, desc: "安心底座・穩定配息抗跌，適合零股定期分批累積。" },
  value_pullback: { label: "價值拉回型", ratio: 30, desc: "潛力主力・基本面穩健且短線回測支撐，適合撿便宜黑馬。" },
  momentum_swing: { label: "強勢波段型", ratio: 20, desc: "靈活衛星・帶量轉強賺波段，務必嚴守參考防守價。" },
};

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function getTrendClass(val) {
  if (val > 0) return "up";
  if (val < 0) return "down";
  return "flat";
}

function formatPct(val) {
  const num = Number(val || 0);
  const sign = num > 0 ? "+" : "";
  return `${sign}${num.toFixed(2)}%`;
}

function getBudget() {
  const input = document.getElementById("budgetInput");
  const val = parseFloat(input.value);
  return isNaN(val) || val < 0 ? 0 : val;
}

function renderAllocationSummary() {
  const budget = getBudget();
  const alloc = (appData && appData.allocation) || DEFAULT_ALLOCATION;
  const container = document.getElementById("allocationSummary");

  container.innerHTML = Object.entries(alloc)
    .map(([key, meta]) => {
      const money = Math.round((budget * meta.ratio) / 100);
      return `
        <div class="alloc-pill">
          <div class="label">${escapeHtml(meta.label)} ${meta.ratio}%</div>
          <div class="amount">$${money.toLocaleString()}</div>
        </div>
      `;
    })
    .join("");
}

function renderPreMarket() {
  const us = appData && appData.us_market;
  const moodEl = document.getElementById("usMoodBadge");
  const gridEl = document.getElementById("usIndicators");
  const adviceEl = document.getElementById("usAdvice");

  if (!us || !us.indicators || us.indicators.length === 0) {
    moodEl.textContent = "等待同步";
    gridEl.innerHTML = "";
    adviceEl.textContent = "尚未執行盤前抓取，請先至 GitHub Actions 手動點擊一次 Run workflow。";
    return;
  }

  moodEl.textContent = us.mood || "平穩震盪";
  moodEl.className = "mood-badge";
  if (us.mood && us.mood.includes("偏空")) moodEl.classList.add("bearish");
  if (us.mood && us.mood.includes("偏多")) moodEl.classList.add("bullish");

  gridEl.innerHTML = us.indicators
    .map((item) => {
      const cls = getTrendClass(item.change_pct);
      return `
        <div class="us-item">
          <div class="us-name">${escapeHtml(item.name)}</div>
          <div class="us-val-row">
            <span class="us-close">${Number(item.close).toLocaleString()}</span>
            <span class="us-pct ${cls}">${formatPct(item.change_pct)}</span>
          </div>
        </div>
      `;
    })
    .join("");

  adviceEl.innerHTML = `💡 <strong>零股節奏：</strong>${escapeHtml(us.advice || "")}`;
}

function renderStockList() {
  const listEl = document.getElementById("stockList");
  const descEl = document.getElementById("categoryDesc");
  const alloc = (appData && appData.allocation) || DEFAULT_ALLOCATION;
  const meta = alloc[currentCategory] || DEFAULT_ALLOCATION[currentCategory];

  descEl.textContent = meta ? `${meta.label}（建議配置 ${meta.ratio}%）：${meta.desc}` : "";

  const tw = appData && appData.tw_market;
  if (!tw || !tw.categories) {
    listEl.innerHTML = `
      <div class="empty-state">
        ☀️ 尚無掃描資料<br /><br />
        請到 GitHub 的 <strong>Actions → Sunny Wealth Stock Radar → Run workflow</strong> 按一次執行，約 1 分鐘後重新整理這裡就會出現精選台股清單！
      </div>
    `;
    return;
  }

  const picks = tw.categories[currentCategory] || [];
  if (picks.length === 0) {
    listEl.innerHTML = `
      <div class="empty-state">
        今日「${escapeHtml(meta.label)}」暫無完全符合嚴格濾網的標的，保留現金耐心等待也是一種好操作 ✨
      </div>
    `;
    return;
  }

  // 計算該類別預算，並平分給當日入選檔數，估算每檔可買幾股零股
  const totalBudget = getBudget();
  const catBudget = (totalBudget * (meta ? meta.ratio : 30)) / 100;
  const perStockBudget = catBudget / picks.length;

  listEl.innerHTML = picks
    .map((stock) => {
      const cls = getTrendClass(stock.change_pct);
      const arrow = stock.change_pct > 0 ? "▲" : stock.change_pct < 0 ? "▼" : "－";
      const estShares = stock.close > 0 ? Math.floor(perStockBudget / stock.close) : 0;

      const yieldText = stock.yield_pct != null ? `${stock.yield_pct}%` : "－";
      const peText = stock.pe != null ? `${stock.pe}倍` : "－";
      const volText = `${Math.round(stock.volume_lots).toLocaleString()}張`;

      const signalsHtml = (stock.signals || [])
        .map((s) => `<span class="signal-tag">✦ ${escapeHtml(s)}</span>`)
        .join("");

      return `
        <article class="stock-card">
          <div class="stock-top">
            <div>
              <div class="stock-title-group">
                <span class="stock-code">${escapeHtml(stock.code)}</span>
                <span class="stock-name">${escapeHtml(stock.name)}</span>
                <span class="market-tag">${escapeHtml(stock.market || "台股")}</span>
              </div>
            </div>
            <div class="price-box">
              <div class="stock-price ${cls}">${Number(stock.close).toFixed(2)}</div>
              <span class="stock-change ${cls}">${arrow} ${Math.abs(stock.change_pct).toFixed(2)}%</span>
            </div>
          </div>

          <div class="signal-tags">${signalsHtml}</div>

          <div class="metrics-grid">
            <div class="metric-cell">
              <div class="metric-label">殖利率</div>
              <div class="metric-val">${yieldText}</div>
            </div>
            <div class="metric-cell">
              <div class="metric-label">本益比</div>
              <div class="metric-val">${peText}</div>
            </div>
            <div class="metric-cell">
              <div class="metric-label">今日成交量</div>
              <div class="metric-val">${volText}</div>
            </div>
          </div>

          <div class="defense-row">
            <div>
              🛡️ 防守參考：<span class="defense-price">${Number(stock.stop_loss).toFixed(2)}</span>
              <span style="font-size:11px; color:#7D6E63;">(${escapeHtml(stock.stop_note || "")})</span>
            </div>
            <span class="odd-lot-est">約可買 ${estShares} 股</span>
          </div>

          <div class="link-row">
            <a class="action-link primary" href="${escapeHtml(stock.links?.yahoo || "#")}" target="_blank" rel="noopener">
              📈 Yahoo K線圖
            </a>
            <a class="action-link" href="${escapeHtml(stock.links?.goodinfo || "#")}" target="_blank" rel="noopener">
              🔍 Goodinfo 查體質
            </a>
          </div>
        </article>
      `;
    })
    .join("");
}

async function loadData() {
  const statusEl = document.getElementById("systemStatus");
  const scanEl = document.getElementById("scanSummary");
  statusEl.textContent = "正在同步最新行情資料...";

  try {
    // 加上時間戳防止手機瀏覽器讀到舊快取
    const res = await fetch(`./data/latest.json?t=${Date.now()}`);
    if (!res.ok) throw new Error("尚未產生資料檔");
    appData = await res.json();

    const tw = appData.tw_market;
    statusEl.textContent = `最後更新：${appData.last_system_run || "剛剛"}`;
    if (tw) {
      scanEl.innerHTML = `
        <span>📅 交易日：<strong>${escapeHtml(tw.trade_date || "")}</strong></span>
        <span>｜🔎 掃描 <strong>${tw.total_scanned || 0}</strong> 檔 ➔ 合格 <strong>${tw.passed_liquidity || 0}</strong> 檔</span>
        <span style="width:100%;">⚙️ ${escapeHtml(tw.stage_label || "")}</span>
      `;
    }
  } catch (err) {
    appData = null;
    statusEl.textContent = "系統就緒！等待第一次雲端掃描資料";
    scanEl.textContent = "";
  }

  renderPreMarket();
  renderAllocationSummary();
  renderStockList();
}

// 綁定互動事件
document.addEventListener("DOMContentLoaded", () => {
  // 還原上次輸入的零股預算
  const savedBudget = localStorage.getItem("sunny_wealth_budget");
  const budgetInput = document.getElementById("budgetInput");
  if (savedBudget) budgetInput.value = savedBudget;

  budgetInput.addEventListener("input", () => {
    localStorage.setItem("sunny_wealth_budget", budgetInput.value);
    renderAllocationSummary();
    renderStockList();
  });

  // 切換三大策略分頁
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      currentCategory = btn.dataset.cat;
      renderStockList();
    });
  });

  // 手動重新整理
  document.getElementById("refreshBtn").addEventListener("click", loadData);

  loadData();
});