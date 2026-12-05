# -*- coding: utf-8 -*-
"""
資料快遞員 (data_fetcher.py)
負責抓取：
1. 美股關鍵風向球（盤前預警用）
2. 台股上市＋上櫃全市場日收盤價量與估值（本益比、殖利率、股價淨值比）
3. 維護本地滾動歷史日線檔 (parquet)
"""

import os
from datetime import datetime, timezone, timedelta
import requests
import pandas as pd
import yfinance as yf
import config

# 台灣時區 (UTC+8)
TW_TZ = timezone(timedelta(hours=8))

# 模擬一般瀏覽器標頭，避免被官方伺服器擋下
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def _to_float(val):
    """安全將字串轉成小數，遇到空值或 '--' 則回傳 None"""
    if val is None:
        return None
    s = str(val).replace(",", "").strip()
    if s in ("", "--", "---", "N/A", "NaN", "X0.00"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _is_valid_stock_or_etf(code: str) -> bool:
    """
    只保留一般上市櫃個股與 ETF，過濾掉權證與認購售憑證。
    - 一般股票：4 碼純數字且不以 0 開頭（例如 2330, 2317）
    - ETF：00 開頭、長度 4~6 碼（例如 0050, 00878, 00679B）
    """
    code = str(code).strip()
    if len(code) == 4 and code.isdigit() and not code.startswith("0"):
        return True
    if code.startswith("00") and 4 <= len(code) <= 6:
        return True
    return False


def fetch_us_market() -> dict:
    """抓取美股關鍵指標最新收盤表現，供早上 08:00 盤前預警使用"""
    results = []
    alerts = []

    for symbol, name in config.US_WATCHLIST.items():
        try:
            ticker = yf.Ticker(symbol)
            hist = ticker.history(period="5d")
            if len(hist) < 2:
                continue

            prev_close = float(hist["Close"].iloc[-2])
            last_close = float(hist["Close"].iloc[-1])
            change_pct = round((last_close - prev_close) / prev_close * 100, 2)
            trade_date = hist.index[-1].strftime("%Y-%m-%d")

            item = {
                "symbol": symbol,
                "name": name,
                "close": round(last_close, 2),
                "change_pct": change_pct,
                "date": trade_date,
            }
            results.append(item)

            # 檢查是否超過波動警戒門檻
            if abs(change_pct) >= config.US_ALERT_THRESHOLD_PCT:
                direction = "大漲" if change_pct > 0 else "重挫"
                alerts.append(f"{name} {direction} {change_pct:+.2f}%")

        except Exception as e:
            print(f"[美股抓取警告] {symbol} 失敗：{e}")

    # 綜合判斷開盤氛圍
    sox = next((x for x in results if x["symbol"] == "^SOX"), None)
    tsm = next((x for x in results if x["symbol"] == "TSM"), None)

    mood = "平穩震盪"
    advice = "昨晚美股波動溫和，今日照原定計畫觀察個股支撐即可。"
    if sox and tsm:
        avg_tech = (sox["change_pct"] + tsm["change_pct"]) / 2
        if avg_tech <= -config.US_ALERT_THRESHOLD_PCT:
            mood = "偏空跳空預警"
            advice = "費半與台積電 ADR 走弱，台股開盤易有跳空低點。別急著開盤接刀，可等盤中回穩再分批用零股撿好股。"
        elif avg_tech >= config.US_ALERT_THRESHOLD_PCT:
            mood = "偏多強勢氣氛"
            advice = "費半與台積電 ADR 強漲，台股開盤易跳空開高。切忌盲目追高，留意手中持股是否達分批獲利點。"

    return {
        "updated_at": datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M"),
        "mood": mood,
        "advice": advice,
        "alerts": alerts,
        "indicators": results,
    }


def _fetch_twse_data() -> pd.DataFrame:
    """抓取證交所（上市）全市場每日收盤行情與本益比／殖利率"""
    price_url = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
    val_url = "https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL"

    p_res = requests.get(price_url, headers=HEADERS, timeout=20).json()
    v_res = requests.get(val_url, headers=HEADERS, timeout=20).json()

    # 整理估值對照表
    val_map = {}
    for row in v_res:
        code = str(row.get("Code", "")).strip()
        val_map[code] = {
            "pe": _to_float(row.get("PEratio")),
            "yield_pct": _to_float(row.get("DividendYield")),
            "pb": _to_float(row.get("PBratio")),
        }

    records = []
    today_str = datetime.now(TW_TZ).strftime("%Y-%m-%d")
    for row in p_res:
        code = str(row.get("Code", "")).strip()
        if not _is_valid_stock_or_etf(code):
            continue

        close_p = _to_float(row.get("ClosingPrice"))
        vol_shares = _to_float(row.get("TradeVolume"))
        if close_p is None or vol_shares is None:
            continue

        val = val_map.get(code, {})
        records.append({
            "date": today_str,
            "code": code,
            "name": str(row.get("Name", "")).strip(),
            "market": "上市",
            "open": _to_float(row.get("OpeningPrice")) or close_p,
            "high": _to_float(row.get("HighestPrice")) or close_p,
            "low": _to_float(row.get("LowestPrice")) or close_p,
            "close": close_p,
            "change": _to_float(row.get("Change")) or 0.0,
            "volume_lots": round(vol_shares / 1000.0, 1),  # 換算成「張」
            "pe": val.get("pe"),
            "yield_pct": val.get("yield_pct"),
            "pb": val.get("pb"),
        })

    return pd.DataFrame(records)


def _fetch_tpex_data() -> pd.DataFrame:
    """抓取櫃買中心（上櫃）全市場每日收盤行情與本益比／殖利率"""
    price_url = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
    val_url = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis"

    p_res = requests.get(price_url, headers=HEADERS, timeout=20).json()
    v_res = requests.get(val_url, headers=HEADERS, timeout=20).json()

    val_map = {}
    for row in v_res:
        code = str(row.get("SecuritiesCompanyCode", "")).strip()
        val_map[code] = {
            "pe": _to_float(row.get("PriceEarningRatio")),
            "yield_pct": _to_float(row.get("YieldRatio")),
            "pb": _to_float(row.get("PriceBookRatio")),
        }

    records = []
    today_str = datetime.now(TW_TZ).strftime("%Y-%m-%d")
    for row in p_res:
        code = str(row.get("SecuritiesCompanyCode", "")).strip()
        if not _is_valid_stock_or_etf(code):
            continue

        close_p = _to_float(row.get("Close"))
        vol_shares = _to_float(row.get("TradingShares"))
        if close_p is None or vol_shares is None:
            continue

        val = val_map.get(code, {})
        records.append({
            "date": today_str,
            "code": code,
            "name": str(row.get("CompanyName", "")).strip(),
            "market": "上櫃",
            "open": _to_float(row.get("Open")) or close_p,
            "high": _to_float(row.get("High")) or close_p,
            "low": _to_float(row.get("Low")) or close_p,
            "close": close_p,
            "change": _to_float(row.get("Change")) or 0.0,
            "volume_lots": round(vol_shares / 1000.0, 1),
            "pe": val.get("pe"),
            "yield_pct": val.get("yield_pct"),
            "pb": val.get("pb"),
        })

    return pd.DataFrame(records)


def fetch_tw_daily_market() -> pd.DataFrame:
    """合併上市與上櫃全市場當日行情，回傳完整 DataFrame"""
    dfs = []
    try:
        twse_df = _fetch_twse_data()
        print(f"[資料快遞] 上市抓取完成：{len(twse_df)} 檔")
        dfs.append(twse_df)
    except Exception as e:
        print(f"[資料快遞警告] 上市資料抓取失敗：{e}")

    try:
        tpex_df = _fetch_tpex_data()
        print(f"[資料快遞] 上櫃抓取完成：{len(tpex_df)} 檔")
        dfs.append(tpex_df)
    except Exception as e:
        print(f"[資料快遞警告] 上櫃資料抓取失敗：{e}")

    if not dfs:
        return pd.DataFrame()

    return pd.concat(dfs, ignore_index=True)


def update_history_parquet(today_df: pd.DataFrame) -> pd.DataFrame:
    """
    將今日全市場資料合併進歷史檔，並只保留最近 N 個交易日以節省空間。
    回傳合併後的完整歷史 DataFrame 供策略模組計算均線與 KD。
    """
    history_path = config.PATHS["history_file"]
    os.makedirs(os.path.dirname(history_path), exist_ok=True)

    if os.path.exists(history_path):
        hist_df = pd.read_parquet(history_path)
        combined = pd.concat([hist_df, today_df], ignore_index=True)
        # 若同一天重跑，保留最新一筆不重複堆疊
        combined = combined.drop_duplicates(subset=["date", "code"], keep="last")
    else:
        combined = today_df.copy()

    # 依日期排序，只保留最近 N 個交易日
    unique_dates = sorted(combined["date"].unique())
    keep_days = config.PATHS["history_keep_days"]
    if len(unique_dates) > keep_days:
        cutoff_dates = set(unique_dates[-keep_days:])
        combined = combined[combined["date"].isin(cutoff_dates)]

    combined = combined.sort_values(["code", "date"]).reset_index(drop=True)
    combined.to_parquet(history_path, index=False)
    print(f"[歷史資料庫] 已更新至 {history_path}，累計 {len(unique_dates)} 個交易日。")
    return combined