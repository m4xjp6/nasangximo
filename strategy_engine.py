# -*- coding: utf-8 -*-
"""
專家選股師 (strategy_engine.py)
負責：
1. 計算均線、ATR 防守價、短線動能與 K 線型態（支援冷啟動與多階段自動解鎖）
2. 輸出全市場輕量報價檔 (docs/data/quotes.json)，供網頁「我的庫存」即時查價與出場監控
3. 執行四層漏斗，產出 5:3:2 三大策略每日精選名單
"""

import json
import os
import numpy as np
import pandas as pd
import config


def _safe_float(val, digits=2):
    """安全轉換為 Python float，避免 NaN 造成 JSON 錯誤"""
    if val is None or pd.isna(val):
        return None
    return round(float(val), digits)


def _export_quotes_json(latest_df: pd.DataFrame, trade_date: str):
    """輸出全市場收盤報價與防守價給「我的庫存」分頁使用"""
    out_dir = os.path.dirname(config.PATHS["web_data_json"]) or "docs/data"
    os.makedirs(out_dir, exist_ok=True)
    quotes_path = os.path.join(out_dir, "quotes.json")

    quotes = {}
    for _, row in latest_df.iterrows():
        code = str(row["code"]).strip()
        quotes[code] = {
            "n": str(row["name"]).strip(),
            "m": str(row["market"]).strip(),
            "c": _safe_float(row["close"], 2),
            "p": _safe_float(row["change_pct"], 2) or 0.0,
            "ma20": _safe_float(row.get("ma20"), 2),
            "sl": _safe_float(row.get("stop_loss"), 2),
            "sn": str(row.get("stop_note", "")),
        }

    payload = {
        "trade_date": trade_date,
        "count": len(quotes),
        "quotes": quotes,
    }
    with open(quotes_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    print(f"[報價資料庫] 已輸出全市場 {len(quotes)} 檔報價至 {quotes_path}")


def _build_stock_item(row: pd.Series, signals: list, score: float) -> dict:
    """整理單檔精選股票的輸出格式"""
    code = str(row["code"]).strip()
    market = str(row["market"]).strip()
    yahoo_suffix = ".TWO" if market == "上櫃" else ".TW"

    return {
        "code": code,
        "name": str(row["name"]).strip(),
        "market": market,
        "close": _safe_float(row["close"], 2),
        "change_pct": _safe_float(row["change_pct"], 2) or 0.0,
        "volume_lots": _safe_float(row["volume_lots"], 1) or 0.0,
        "pe": _safe_float(row.get("pe"), 2),
        "yield_pct": _safe_float(row.get("yield_pct"), 2),
        "pb": _safe_float(row.get("pb"), 2),
        "ma20": _safe_float(row.get("ma20"), 2),
        "stop_loss": _safe_float(row["stop_loss"], 2),
        "stop_note": str(row["stop_note"]),
        "signals": signals,
        "score": round(float(score), 2),
        "links": {
            "yahoo": f"https://tw.stock.yahoo.com/quote/{code}{yahoo_suffix}",
            "goodinfo": f"https://goodinfo.tw/tw/StockDetail.asp?STOCK_ID={code}",
        },
    }


def run_screening(hist_df: pd.DataFrame) -> dict:
    """執行台股全市場指標計算、報價輸出與 5:3:2 選股"""
    if hist_df is None or hist_df.empty:
        return {"error": "歷史資料為空，無法進行選股掃描。"}

    rules = config.SCREENING_RULES
    df = hist_df.copy()

    # 確保數值欄位格式正確
    num_cols = ["open", "high", "low", "close", "change", "volume_lots", "pe", "yield_pct", "pb"]
    for col in num_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["close"]).sort_values(["code", "date"]).reset_index(drop=True)
    unique_dates = sorted(df["date"].unique())
    num_days = len(unique_dates)
    trade_date = str(unique_dates[-1])

    # 計算漲跌幅
    df["change"] = df["change"].fillna(0.0)
    prev_price = df["close"] - df["change"]
    df["change_pct"] = np.where(prev_price > 0, (df["change"] / prev_price) * 100.0, 0.0)

    # 依個股分組計算均線、量能、ATR 與短線 RSV
    g = df.groupby("code", sort=False)
    df["ma5"] = g["close"].transform(lambda s: s.rolling(rules["ma_short"], min_periods=rules["ma_short"]).mean())
    df["ma20"] = g["close"].transform(lambda s: s.rolling(rules["ma_mid"], min_periods=rules["ma_mid"]).mean())
    df["ma60"] = g["close"].transform(lambda s: s.rolling(rules["ma_long"], min_periods=rules["ma_long"]).mean())
    df["vol_ma5"] = g["volume_lots"].transform(lambda s: s.rolling(5, min_periods=1).mean())

    prev_close = g["close"].shift(1)
    df["prev_open"] = g["open"].shift(1)
    df["prev_close"] = prev_close

    tr1 = df["high"] - df["low"]
    tr2 = (df["high"] - prev_close).abs()
    tr3 = (df["low"] - prev_close).abs()
    df["tr"] = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    df["atr"] = df.groupby("code", sort=False)["tr"].transform(lambda s: s.rolling(14, min_periods=1).mean())

    low9 = g["low"].transform(lambda s: s.rolling(9, min_periods=5).min())
    high9 = g["high"].transform(lambda s: s.rolling(9, min_periods=5).max())
    denom = (high9 - low9).replace(0, np.nan)
    df["rsv"] = ((df["close"] - low9) / denom * 100.0).clip(0, 100)

    # 只取出最新交易日進行報價輸出與選股
    latest_df = df[df["date"] == trade_date].copy()
    total_scanned = len(latest_df)

    # 計算每一檔的參考防守停損價
    atr_mult = rules.get("atr_stop_multiplier", 1.5)
    stop_losses = []
    stop_notes = []
    for _, row in latest_df.iterrows():
        c = float(row["close"])
        ma20 = row.get("ma20")
        atr = row.get("atr")

        if pd.notna(ma20) and c >= ma20 and ma20 >= c * 0.88:
            stop_losses.append(round(float(ma20) * 0.98, 2))
            stop_notes.append("月線下方2%")
        elif pd.notna(atr) and atr > 0 and num_days >= 2:
            stop_losses.append(round(max(0.01, c - atr_mult * float(atr)), 2))
            stop_notes.append(f"{atr_mult}xATR防守")
        else:
            stop_losses.append(round(c * 0.95, 2))
            stop_notes.append("收盤價-5%防守")

    latest_df["stop_loss"] = stop_losses
    latest_df["stop_note"] = stop_notes

    # 輸出全市場報價給「我的庫存」分頁
    _export_quotes_json(latest_df, trade_date)

    # 判斷系統資料累積階段
    if num_days < 5:
        stage_label = f"冷啟動階段：基本面＋單日 K 線判讀（已累積 {num_days} 日，滿 5 日解鎖均線動能）"
    elif num_days < 20:
        stage_label = f"成長階段：基本面＋週線／RSV 動能（已累積 {num_days} 日，滿 20 日解鎖月線支撐）"
    elif num_days < 60:
        stage_label = f"進階階段：月線支撐＋K 線型態（已累積 {num_days} 日，滿 60 日解鎖季線多空濾網）"
    else:
        stage_label = f"完全體模式：季線多空＋月線支撐＋K 線共振（已累積 {num_days} 日）"

    # 第一層漏斗：排雷與流動性篩選（保留高價績優股，適合零股買進）
    liquid_df = latest_df[
        (latest_df["close"] >= rules["min_price"])
        & (latest_df["vol_ma5"] >= rules["min_volume_lots"])
    ].copy()
    passed_liquidity = len(liquid_df)

    dividend_picks = []
    value_picks = []
    momentum_picks = []

    for _, row in liquid_df.iterrows():
        o = float(row["open"])
        h = float(row["high"])
        l = float(row["low"])
        c = float(row["close"])
        chg_pct = float(row["change_pct"])
        vol = float(row["volume_lots"])
        vol_ma5 = float(row["vol_ma5"]) if pd.notna(row["vol_ma5"]) and row["vol_ma5"] > 0 else vol
        vol_ratio = vol / vol_ma5 if vol_ma5 > 0 else 1.0

        pe = row.get("pe")
        yld = row.get("yield_pct")
        pb = row.get("pb")
        ma5 = row.get("ma5")
        ma20 = row.get("ma20")
        ma60 = row.get("ma60")
        rsv = row.get("rsv")
        prev_o = row.get("prev_open")
        prev_c = row.get("prev_close")

        # 單日 K 線型態判讀
        candle_range = max(h - l, 0.0001)
        body = abs(c - o)
        lower_shadow = min(o, c) - l
        is_red = c > o
        has_long_lower_shadow = (lower_shadow / candle_range) >= 0.40 and (lower_shadow >= body)
        is_strong_red = is_red and (body / candle_range) >= 0.55 and chg_pct >= 1.5
        is_bullish_engulfing = (
            pd.notna(prev_o)
            and pd.notna(prev_c)
            and prev_c < prev_o
            and is_red
            and c >= prev_o
            and o <= prev_c
        )

        # ------------------------------------------
        # 策略 1：穩健領息型 (50%)
        # ------------------------------------------
        if pd.notna(yld) and yld >= rules["dividend_min_yield"]:
            if pd.isna(pe) or (0 < pe <= rules["dividend_max_pe"]):
                sigs = [f"殖利率 {yld:.1f}%"]
                score = float(yld) * 2.0

                if pd.notna(pe) and pe > 0:
                    sigs.append(f"本益比 {pe:.1f}倍")
                    score += max(0, (rules["dividend_max_pe"] - pe) * 0.4)
                if pd.notna(ma60) and c >= ma60:
                    sigs.append("站穩季線多頭")
                    score += 3.0
                if has_long_lower_shadow:
                    sigs.append("長下影線承接")
                    score += 2.0
                elif -1.5 <= chg_pct <= 2.0:
                    sigs.append("走勢溫和抗震")
                    score += 1.0

                dividend_picks.append(_build_stock_item(row, sigs, score))

        # ------------------------------------------
        # 策略 2：價值拉回型 (30%)
        # ------------------------------------------
        val_ok = (
            (pd.notna(pe) and 0 < pe <= rules["value_max_pe"])
            and (pd.isna(pb) or pb <= rules["value_max_pb"])
        )
        if val_ok:
            sigs = []
            score = (rules["value_max_pe"] - float(pe)) * 0.5

            if pd.notna(ma60) and pd.notna(ma20):
                near_ma20 = (ma20 * 0.97) <= c <= (ma20 * 1.03)
                if c >= ma60 and near_ma20:
                    sigs.append("多頭回測月線支撐")
                    score += 6.0
            elif pd.notna(ma20):
                if (ma20 * 0.97) <= c <= (ma20 * 1.03):
                    sigs.append("回測月線支撐")
                    score += 4.0

            if pd.notna(rsv) and rsv <= 30:
                sigs.append(f"短線超賣區 (RSV {rsv:.0f})")
                score += 4.0
            if has_long_lower_shadow:
                sigs.append("長下影線止跌訊號")
                score += 4.5
            if is_bullish_engulfing:
                sigs.append("紅吞噬反轉型態")
                score += 5.0
            if not sigs and -3.5 <= chg_pct <= -0.5 and (pd.notna(yld) and yld >= 3.0):
                sigs.append("績優股短線拉回")
                score += 2.5

            if sigs:
                sigs.append(f"本益比 {pe:.1f}倍")
                value_picks.append(_build_stock_item(row, sigs, score))

        # ------------------------------------------
        # 策略 3：強勢波段型 (20%)
        # ------------------------------------------
        sigs = []
        score = 0.0
        if chg_pct >= 2.0 and is_red:
            if is_strong_red:
                sigs.append("實體強勢紅 K")
                score += 4.0
            if is_bullish_engulfing:
                sigs.append("帶量紅吞噬")
                score += 4.5
            if vol_ratio >= 1.5:
                sigs.append(f"量能放大 {vol_ratio:.1f}倍")
                score += min(vol_ratio * 2.0, 6.0)
            if pd.notna(ma5) and pd.notna(ma20) and c > ma5 > ma20:
                sigs.append("短中期均線多頭排列")
                score += 4.0
            elif pd.notna(ma5) and c > ma5:
                sigs.append("站上週線轉強")
                score += 2.0

            if sigs and (score >= 4.0 or chg_pct >= 3.0):
                score += min(chg_pct, 8.0) * 0.5
                momentum_picks.append(_build_stock_item(row, sigs, score))

    # 依評分由高到低排序，取各類別前 N 名（避免重複入選）
    top_n = rules.get("top_n_per_category", 3)
    used_codes = set()

    def _select_top(candidates):
        candidates.sort(key=lambda x: x["score"], reverse=True)
        picked = []
        for item in candidates:
            if item["code"] in used_codes:
                continue
            used_codes.add(item["code"])
            picked.append(item)
            if len(picked) >= top_n:
                break
        return picked

    return {
        "trade_date": trade_date,
        "total_scanned": total_scanned,
        "passed_liquidity": passed_liquidity,
        "history_days": num_days,
        "stage_label": stage_label,
        "categories": {
            "dividend_core": _select_top(dividend_picks),
            "value_pullback": _select_top(value_picks),
            "momentum_swing": _select_top(momentum_picks),
        },
    }