/**
 * 晨光聚財雷達前端邏輯 (docs/app.js)
 * 包含：盤前美股預警、5:3:2 零股試算、全市場選股分頁、以及私密本機「我的庫存」損益與出場提醒。
 */

let appData = null;
let quotesMap = {};
let currentCategory = "dividend_core";
let editingCode = null;

const HOLDINGS_KEY = "sunny_wealth_holdings_v1";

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

// ==========================================
// 本機私密庫存存取工具 (localStorage)
// ==========================================
function loadHoldings() {
  try {
    const raw = localStorage.getItem(HOLDINGS_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function saveHoldings(list) {
  localStorage.setItem(HOLDINGS_KEY, JSON.stringify(list));
  updateHoldingBadge();
}

function updateHoldingBadge() {
  const badge = document.getElementById("holdingCountBadge");
  if (badge) {
    badge.textContent = `${loadHoldings().length} 檔`;
  }
}

function lookupQuote(code) {
  const clean = String(code || "").trim().toUpperCase();
  if (quotesMap[clean]) return quotesMap[clean];

  // 若尚未產生新版 quotes.json，先從 latest.json 的精選名單備援尋找
  const cats = appData?.tw_market?.categories || {};
  for (const list of Object.values(cats)) {
    const found = (list || []).find((s) => s.code === clean);
    if (found) {
      return {
        n: found.name,
        m: found.market || "上市",
        c: found.close,
        p: found.change_pct,
        ma20: found.ma20,
        sl: found.stop_loss,
        sn: found.stop_note,
      };
    }
  }
  return null;
}

// ==========================================
// 畫面渲染：盤前美股 & 預算試算
// ==========================================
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

// ==========================================
// 畫面渲染：三大策略選股名單
// ==========================================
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
        請到 GitHub 的 <strong>Actions → Sunny Wealth Stock Radar → Run workflow</strong> 按一次執行！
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
            <div class="stock-title-group">
              <span class="stock-code">${escapeHtml(stock.code)}</span>
              <span class="stock-name">${escapeHtml(stock.name)}</span>
              <span class="market-tag">${escapeHtml(stock.market || "台股")}</span>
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

// ==========================================
// 畫面渲染：我的庫存分頁（損益＋出場防守提醒）
// ==========================================
function renderHoldings() {
  const holdings = loadHoldings();
  const listEl = document.getElementById("holdingsList");
  const totalCostEl = document.getElementById("totalCostVal");
  const totalMarketEl = document.getElementById("totalMarketVal");
  const totalPnlEl = document.getElementById("totalPnlVal");

  updateHoldingBadge();

  if (holdings.length === 0) {
    totalCostEl.textContent = "$0";
    totalMarketEl.textContent = "$0";
    totalPnlEl.textContent = "$0 (0.0%)";
    totalPnlEl.className = "pm-val flat";
    listEl.innerHTML = `
      <div class="empty-state">
        🌱 還沒有記錄任何持股喔！<br /><br />
        在上方輸入已買進的股票代號、零股股數與買進均價，系統就會每天自動幫你算損益、盯防守出場價 ✨
      </div>
    `;
    return;
  }

  let totalCost = 0;
  let totalMarket = 0;

  const cardsHtml = holdings
    .map((item) => {
      const q = lookupQuote(item.code);
      const costTotal = item.shares * item.avgCost;
      const currentPrice = q ? Number(q.c) : item.avgCost;
      const marketTotal = item.shares * currentPrice;
      const pnl = marketTotal - costTotal;
      const roiPct = costTotal > 0 ? (pnl / costTotal) * 100 : 0;

      totalCost += costTotal;
      totalMarket += marketTotal;

      const pnlCls = getTrendClass(pnl);
      const pnlSign = pnl > 0 ? "+" : "";
      const dayCls = q ? getTrendClass(q.p) : "flat";
      const dayArrow = q ? (q.p > 0 ? "▲" : q.p < 0 ? "▼" : "－") : "";

      let bannerCls = "healthy";
      let bannerText = "☀️ 守穩防守價之上，安心續抱";
      let defenseInfo = "等待更新報價";

      if (q) {
        defenseInfo = `防守 ${Number(q.sl).toFixed(2)}`;
        if (q.sl && currentPrice < q.sl) {
          bannerCls = "warn";
          bannerText = "🚨 跌破防守價！請檢視出場紀律";
        } else if (q.ma20 && currentPrice < q.ma20) {
          bannerCls = "warn";
          bannerText = `⚠️ 跌破月線 (${Number(q.ma20).toFixed(1)})，短線轉弱留意`;
        } else if (roiPct >= 15) {
          bannerCls = "profit";
          bannerText = `🎉 獲利達 +${roiPct.toFixed(1)}%，可考慮分批停利`;
        }
      } else {
        bannerCls = "profit";
        bannerText = "⏳ 請至 GitHub Actions 執行一次掃描以同步報價";
      }

      const marketLabel = q ? q.m : "台股";
      const yahooSuffix = marketLabel === "上櫃" ? ".TWO" : ".TW";
      const yahooUrl = `https://tw.stock.yahoo.com/quote/${encodeURIComponent(item.code)}${yahooSuffix}`;
      const goodinfoUrl = `https://goodinfo.tw/tw/StockDetail.asp?STOCK_ID=${encodeURIComponent(item.code)}`;

      return `
        <article class="stock-card">
          <div class="stock-top">
            <div class="stock-title-group">
              <span class="stock-code">${escapeHtml(item.code)}</span>
              <span class="stock-name">${escapeHtml(q ? q.n : "自訂持股")}</span>
              <span class="market-tag">${escapeHtml(marketLabel)}</span>
            </div>
            <div class="price-box">
              <div class="stock-price ${dayCls}">${q ? currentPrice.toFixed(2) : "待更新"}</div>
              ${
                q
                  ? `<span class="stock-change ${dayCls}">${dayArrow} ${Math.abs(q.p).toFixed(2)}%</span>`
                  : `<span class="stock-change flat">尚無報價</span>`
              }
            </div>
          </div>

          <div class="exit-banner ${bannerCls}">
            <span>${bannerText}</span>
            <span style="font-size:11px; white-space:nowrap;">${escapeHtml(defenseInfo)}</span>
          </div>

          <div class="metrics-grid">
            <div class="metric-cell">
              <div class="metric-label">持有 / 均價</div>
              <div class="metric-val">${item.shares}股 / ${Number(item.avgCost).toFixed(2)}</div>
            </div>
            <div class="metric-cell">
              <div class="metric-label">最新市值</div>
              <div class="metric-val">$${Math.round(marketTotal).toLocaleString()}</div>
            </div>
            <div class="metric-cell">
              <div class="metric-label">預估損益</div>
              <div class="metric-val ${pnlCls}">${pnlSign}$${Math.round(pnl).toLocaleString()} (${pnlSign}${roiPct.toFixed(1)}%)</div>
            </div>
          </div>

          <div class="link-row">
            <a class="action-link primary" href="${yahooUrl}" target="_blank" rel="noopener">📈 Yahoo K線圖</a>
            <a class="action-link" href="${goodinfoUrl}" target="_blank" rel="noopener">🔍 Goodinfo</a>
          </div>

          <div class="holding-actions">
            <button type="button" class="mini-action-btn" data-edit="${escapeHtml(item.code)}">✏️ 編輯持股</button>
            <button type="button" class="mini-action-btn danger" data-del="${escapeHtml(item.code)}">🗑️ 移除</button>
          </div>
        </article>
      `;
    })
    .join("");

  const totalPnl = totalMarket - totalCost;
  const totalRoi = totalCost > 0 ? (totalPnl / totalCost) * 100 : 0;
  const totalCls = getTrendClass(totalPnl);
  const totalSign = totalPnl > 0 ? "+" : "";

  totalCostEl.textContent = `$${Math.round(totalCost).toLocaleString()}`;
  totalMarketEl.textContent = `$${Math.round(totalMarket).toLocaleString()}`;
  totalPnlEl.textContent = `${totalSign}$${Math.round(totalPnl).toLocaleString()} (${totalSign}${totalRoi.toFixed(1)}%)`;
  totalPnlEl.className = `pm-val ${totalCls}`;

  listEl.innerHTML = cardsHtml;

  listEl.querySelectorAll("[data-edit]").forEach((btn) => {
    btn.addEventListener("click", () => startEditHolding(btn.dataset.edit));
  });
  listEl.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", () => deleteHolding(btn.dataset.del));
  });
}

function startEditHolding(code) {
  const found = loadHoldings().find((h) => h.code === code);
  if (!found) return;
  editingCode = code;
  document.getElementById("hCode").value = found.code;
  document.getElementById("hCode").readOnly = true;
  document.getElementById("hShares").value = found.shares;
  document.getElementById("hCost").value = found.avgCost;
  document.getElementById("formTitle").textContent = `✏️ 編輯持股：${found.code}`;
  document.getElementById("saveHoldingBtn").textContent = "💾 儲存修改";
  document.getElementById("cancelEditBtn").style.display = "inline-block";
  updateCodePreview(found.code);
  document.getElementById("holdingForm").scrollIntoView({ behavior: "smooth" });
}

function resetHoldingForm() {
  editingCode = null;
  document.getElementById("holdingForm").reset();
  document.getElementById("hCode").readOnly = false;
  document.getElementById("formTitle").textContent = "➕ 記錄已買入股票（零股）";
  document.getElementById("saveHoldingBtn").textContent = "＋ 加入 / 加碼合併計算均價";
  document.getElementById("cancelEditBtn").style.display = "none";
  document.getElementById("codePreview").textContent = "輸入代號會自動對照最新收盤價與防守點";
}

function deleteHolding(code) {
  const q = lookupQuote(code);
  const label = q ? `${code} ${q.n}` : code;
  if (!confirm(`確定要從庫存移除「${label}」嗎？`)) return;
  const updated = loadHoldings().filter((h) => h.code !== code);
  saveHoldings(updated);
  if (editingCode === code) resetHoldingForm();
  renderHoldings();
}

function updateCodePreview(rawCode) {
  const preview = document.getElementById("codePreview");
  const code = String(rawCode || "").trim().toUpperCase();
  if (!code) {
    preview.textContent = "輸入代號會自動對照最新收盤價與防守點";
    return;
  }
  const q = lookupQuote(code);
  if (q) {
    preview.innerHTML = `✅ 找到：<strong>${escapeHtml(q.n)}</strong>（最新收盤 <strong>${Number(q.c).toFixed(2)}</strong>｜防守 ${Number(q.sl).toFixed(2)}）`;
  } else if (Object.keys(quotesMap).length === 0) {
    preview.textContent = "⏳ 全市場報價檔尚未產生（可先記錄，再執行一次雲端掃描就會自動帶出股名與現價）";
  } else {
    preview.textContent = "🔎 報價庫暫查無此代號（仍可手動記錄，請確認為 4～6 碼台股/ETF 代號）";
  }
}

function switchTab(cat) {
  currentCategory = cat;
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.cat === cat);
  });

  const radarPanel = document.getElementById("radarPanel");
  const holdingsPanel = document.getElementById("holdingsPanel");

  if (cat === "my_holdings") {
    radarPanel.style.display = "none";
    holdingsPanel.style.display = "block";
    renderHoldings();
  } else {
    radarPanel.style.display = "block";
    holdingsPanel.style.display = "none";
    renderStockList();
  }
}

async function loadData() {
  const statusEl = document.getElementById("systemStatus");
  const scanEl = document.getElementById("scanSummary");
  statusEl.textContent = "正在同步最新行情資料...";

  const ts = Date.now();
  try {
    const res = await fetch(`./data/latest.json?t=${ts}`);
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
  } catch {
    appData = null;
    statusEl.textContent = "系統就緒！等待第一次雲端掃描資料";
    scanEl.textContent = "";
  }

  try {
    const qRes = await fetch(`./data/quotes.json?t=${ts}`);
    if (qRes.ok) {
      const qData = await qRes.json();
      quotesMap = qData.quotes || {};
    }
  } catch {
    quotesMap = {};
  }

  renderPreMarket();
  renderAllocationSummary();
  updateHoldingBadge();
  if (currentCategory === "my_holdings") {
    renderHoldings();
  } else {
    renderStockList();
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const savedBudget = localStorage.getItem("sunny_wealth_budget");
  const budgetInput = document.getElementById("budgetInput");
  if (savedBudget) budgetInput.value = savedBudget;

  budgetInput.addEventListener("input", () => {
    localStorage.setItem("sunny_wealth_budget", budgetInput.value);
    renderAllocationSummary();
    if (currentCategory !== "my_holdings") renderStockList();
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.cat));
  });

  document.getElementById("refreshBtn").addEventListener("click", loadData);

  document.getElementById("hCode").addEventListener("input", (e) => {
    updateCodePreview(e.target.value);
  });

  document.getElementById("cancelEditBtn").addEventListener("click", resetHoldingForm);

  document.getElementById("holdingForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const code = document.getElementById("hCode").value.trim().toUpperCase();
    const shares = parseInt(document.getElementById("hShares").value, 10);
    const avgCost = parseFloat(document.getElementById("hCost").value);

    if (!code || isNaN(shares) || shares <= 0 || isNaN(avgCost) || avgCost <= 0) {
      alert("請輸入正確的股票代號、股數與買進均價喔！");
      return;
    }

    const list = loadHoldings();
    const idx = list.findIndex((h) => h.code === code);

    if (editingCode) {
      if (idx >= 0) {
        list[idx] = { code, shares, avgCost: Number(avgCost.toFixed(2)) };
      }
    } else if (idx >= 0) {
      const old = list[idx];
      const totalShares = old.shares + shares;
      const weightedCost = (old.shares * old.avgCost + shares * avgCost) / totalShares;
      list[idx] = { code, shares: totalShares, avgCost: Number(weightedCost.toFixed(2)) };
    } else {
      list.unshift({ code, shares, avgCost: Number(avgCost.toFixed(2)) });
    }

    saveHoldings(list);
    resetHoldingForm();
    renderHoldings();
  });

  document.getElementById("exportHoldingsBtn").addEventListener("click", async () => {
    const data = JSON.stringify(loadHoldings());
    try {
      await navigator.clipboard.writeText(data);
      alert("已複製庫存備份文字！可以貼到自己的 LINE Keep 或記事本保存。");
    } catch {
      prompt("請全選複製以下備份文字：", data);
    }
  });

  document.getElementById("importHoldingsBtn").addEventListener("click", () => {
    const raw = prompt("請貼上先前複製的庫存備份文字：");
    if (!raw) return;
    try {
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) throw new Error();
      saveHoldings(parsed);
      renderHoldings();
      alert(`成功還原 ${parsed.length} 檔庫存！`);
    } catch {
      alert("備份文字格式不正確，請確認是否完整複製。");
    }
  });

  loadData();
});