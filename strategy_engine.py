# -*- coding: utf-8 -*-
"""
專家選股師 (strategy_engine.py)
負責四層漏斗排雷、K 線型態與技術指標計算、三大策略分類評分（5:3:2）與防守價位計算。
"""

import numpy as np
import pandas as pd
import config


def _calc_technical_indicators(hist_df: pd.DataFrame) -> pd.DataFrame:
    """
    針對全市場歷史資料批次計算：
    - 單日 K 線特徵（漲跌幅、實體比例、上下影線比例）
    - 均線（MA5、MA20、MA60，資料天數足夠時自動啟用）
    - 5 日均量與量能放大倍數
    - 簡易 KD(9) 與 ATR(14) 波動幅度
    - 經典多頭 K 線訊號（長下影線止跌、帶量紅吞噬、實體強紅 K）
    """
    df = hist_df.sort_values(["code", "date"]).copy()
    rules = config.SCREENING_RULES

    # 計算前一日數值（供判斷漲跌幅與雙日 K 線如「紅吞噬」）
    grp = df.groupby("code")
    df["prev_close"] = grp["close"].shift(1)
    df["prev_open"] = grp["open"].shift(1)

    # 若無前一日資料（剛建庫第一天），用當日 close - change 反推昨收
    df["prev_close"] = df["prev_close"].fillna(df["close"] - df["change"])
    df["change_pct"] = np.where(
        df["prev_close"] > 0,
        ((df["close"] - df["prev_close"]) / df["prev_close"]) * 100,
        0.0,
    ).round(2)

    # K 棒幾何結構計算
    full_range = (df["high"] - df["low"]).replace(0, np.nan)
    body = (df["close"] - df["open"]).abs()
    lower_shadow = np.minimum(df["open"], df["close"]) - df["low"]
    upper_shadow = df["high"] - np.maximum(df["open"], df["close"])

    df["is_red_k"] = df["close"] > df["open"]
    df["body_ratio"] = (body / full_range).fillna(0.0)
    df["lower_shadow_ratio"] = (lower_shadow / full_range).fillna(0.0)
    df["upper_shadow_ratio"] = (upper_shadow / full_range).fillna(0.0)

    # 均線與量能（滾動計算）
    df["ma5"] = grp["close"].transform(lambda s: s.rolling(rules["ma_short"], min_periods=5).mean())
    df["ma20"] = grp["close"].transform(lambda s: s.rolling(rules["ma_mid"], min_periods=20).mean())
    df["ma60"] = grp["close"].transform(lambda s: s.rolling(rules["ma_long"], min_periods=60).mean())
    df["vol_ma5"] = grp["volume_lots"].transform(lambda s: s.rolling(5, min_periods=1).mean())
    df["vol_ratio"] = np.where(df["vol_ma5"] > 0, df["volume_lots"] / df["vol_ma5"], 1.0).round(2)

    # 簡易 RSV / K 值（滿 9 天自動啟用）
    low9 = grp["low"].transform(lambda s: s.rolling(9, min_periods=9).min())
    high9 = grp["high"].transform(lambda s: s.rolling(9, min_periods=9).max())
    rsv = np.where((high9 - low9) > 0, (df["close"] - low9) / (high9 - low9) * 100, np.nan)
    df["rsv9"] = rsv
    df["k_val"] = grp["rsv9"].transform(lambda s: s.ewm(com=2, adjust=False).mean())
    df["d_val"] = grp["k_val"].transform(lambda s: s.ewm(com=2, adjust=False).mean())

    # ATR(14) 平均真實波幅（用來算科學停損防守價）
    tr1 = df["high"] - df["low"]
    tr2 = (df["high"] - df["prev_close"]).abs()
    tr3 = (df["low"] - df["prev_close"]).abs()
    df["tr"] = np.maximum(tr1, np.maximum(tr2, tr3))
    df["atr14"] = grp["tr"].transform(lambda s: s.rolling(14, min_periods=5).mean())

    # 單日與雙日 K 線型態標籤
    # 1. 長下影線止跌（下影線佔整根 K 棒 >= 45%，代表低檔有買盤承接）
    df["pat_hammer"] = (df["lower_shadow_ratio"] >= 0.45) & (df["close"] >= df["open"] * 0.995)
    # 2. 實體強紅 K（紅 K 且實體佔比 >= 60%，漲幅 > 1.5%）
    df["pat_strong_red"] = df["is_red_k"] & (df["body_ratio"] >= 0.60) & (df["change_pct"] >= 1.5)
    # 3. 紅吞噬（前一天黑 K，今天紅 K 完整包住前一天實體）
    df["pat_engulfing"] = (
        df["prev_open"].notna()
        & (df["prev_close"] < df["prev_open"])
        & df["is_red_k"]
        & (df["open"] <= df["prev_close"])
        & (df["close"] >= df["prev_open"])
    )

    return df


def _build_stock_card(row: pd.Series, category_key: str, reasons: list, score: float) -> dict:
    """將篩選出的單檔股票整理成乾淨卡片資料（供 LINE 與網頁共用）"""
    code = str(row["code"])
    close = float(row["close"])
    atr = row["atr14"] if pd.notna(row.get("atr14")) else None

    # 計算參考防守價（優先用 1.5 倍 ATR；資料未滿 5 天時用當日低點與 -5% 較保守值）
    if atr and atr > 0:
        stop_loss = round(close - atr * config.SCREENING_RULES["atr_stop_multiplier"], 2)
        stop_note = "1.5×ATR 波動防守"
    else:
        stop_loss = round(min(float(row["low"]) * 0.99, close * 0.95), 2)
        stop_note = "短線低點防守"

    # Yahoo 股市與 Goodinfo 快速查核連結
    yahoo_suffix = ".TW" if row.get("market") == "上市" else ".TWO"
    yahoo_url = f"https://tw.stock.yahoo.com/quote/{code}{yahoo_suffix}"
    goodinfo_url = f"https://goodinfo.tw/tw/StockDetail.asp?STOCK_ID={code}"

    return {
        "code": code,
        "name": str(row["name"]),
        "market": str(row.get("market", "")),
        "category": category_key,
        "close": round(close, 2),
        "change_pct": round(float(row["change_pct"]), 2),
        "volume_lots": round(float(row["volume_lots"]), 1),
        "vol_ratio": round(float(row["vol_ratio"]), 2),
        "pe": round(float(row["pe"]), 2) if pd.notna(row.get("pe")) else None,
        "yield_pct": round(float(row["yield_pct"]), 2) if pd.notna(row.get("yield_pct")) else None,
        "pb": round(float(row["pb"]), 2) if pd.notna(row.get("pb")) else None,
        "ma20": round(float(row["ma20"]), 2) if pd.notna(row.get("ma20")) else None,
        "ma60": round(float(row["ma60"]), 2) if pd.notna(row.get("ma60")) else None,
        "k_val": round(float(row["k_val"]), 1) if pd.notna(row.get("k_val")) else None,
        "stop_loss": stop_loss,
        "stop_note": stop_note,
        "score": round(float(score), 1),
        "signals": reasons,
        "links": {
            "yahoo": yahoo_url,
            "goodinfo": goodinfo_url,
        },
    }


def run_screening(hist_df: pd.DataFrame) -> dict:
    """執行台股全市場四層漏斗掃描，回傳三大策略（5:3:2）的 Top 精選名單"""
    if hist_df.empty:
        return {"error": "尚無台股行情資料", "categories": {}}

    rules = config.SCREENING_RULES
    top_n = rules["top_n_per_category"]

    # 計算技術指標並取出「最新一個交易日」快照
    enriched = _calc_technical_indicators(hist_df)
    latest_date = enriched["date"].max()
    total_days = int(enriched["date"].nunique())
    today = enriched[enriched["date"] == latest_date].copy()
    total_scanned = len(today)

    # 判斷目前指標解鎖階段（友善提示使用者）
    if total_days >= 60:
        stage_label = f"完整專家模式（已累積 {total_days} 日，全均線＋KD＋K線啟用）"
    elif total_days >= 20:
        stage_label = f"進階波段模式（已累積 {total_days} 日，月線＋KD＋K線啟用）"
    else:
        stage_label = f"暖機啟動模式（已累積 {total_days} 日，基本面＋單日K線啟用，滿20日自動升級均線）"

    # ==========================================
    # 第一層漏斗：排雷與流動性過濾
    # ==========================================
    liquid = today[
        (today["close"] >= rules["min_price"])
        & (today["volume_lots"] >= rules["min_volume_lots"])
    ].copy()

    results = {
        "dividend_core": [],
        "value_pullback": [],
        "momentum_swing": [],
    }
    used_codes = set()  # 避免同一檔重複出現在多個分類

    # ==========================================
    # 策略一（50% 安心底座）：穩健領息型
    # ==========================================
    div_candidates = []
    for _, row in liquid.iterrows():
        yld = row.get("yield_pct")
        pe = row.get("pe")
        if pd.isna(yld) or yld < rules["dividend_min_yield"]:
            continue
        if pd.notna(pe) and (pe <= 0 or pe > rules["dividend_max_pe"]):
            continue

        score = yld * 6.0  # 殖利率核心分數
        reasons = [f"高殖利率 {yld:.2f}%"]

        if pd.notna(pe):
            score += max(0, (rules["dividend_max_pe"] - pe)) * 1.2
            reasons.append(f"本益比合理 ({pe:.1f})")
        if row["pat_hammer"]:
            score += 12
            reasons.append("長下影線低檔承接")
        if row["pat_engulfing"]:
            score += 15
            reasons.append("紅吞噬轉強")
        if pd.notna(row["ma60"]) and row["close"] >= row["ma60"]:
            score += 10
            reasons.append("站穩季線多頭")
        if pd.notna(row["k_val"]) and row["k_val"] <= 35:
            score += 10
            reasons.append(f"KD低檔區 (K={row['k_val']:.0f})")

        # 避免追高當日已暴漲 > 6% 的定存股
        if row["change_pct"] > 6.0:
            score -= 15

        div_candidates.append((score, row, reasons))

    div_candidates.sort(key=lambda x: x[0], reverse=True)
    for score, row, reasons in div_candidates:
        if len(results["dividend_core"]) >= top_n:
            break
        results["dividend_core"].append(_build_stock_card(row, "dividend_core", reasons, score))
        used_codes.add(row["code"])

    # ==========================================
    # 策略二（30% 潛力主力）：價值拉回型（黑馬撿便宜）
    # ==========================================
    val_candidates = []
    for _, row in liquid.iterrows():
        if row["code"] in used_codes:
            continue
        pe = row.get("pe")
        pb = row.get("pb")
        # 需具備基本面獲利能力（本益比為正且未過熱）
        if pd.isna(pe) or pe <= 0 or pe > rules["value_max_pe"]:
            continue
        if pd.notna(pb) and pb > rules["value_max_pb"]:
            continue

        score = 0.0
        reasons = [f"本益比 {pe:.1f}"]

        # 技術面：抓「拉回支撐」或「止跌 K 線」
        has_k_signal = False
        if row["pat_hammer"]:
            score += 25
            reasons.append("長下影線止跌訊號")
            has_k_signal = True
        if row["pat_engulfing"]:
            score += 28
            reasons.append("紅吞噬反轉K棒")
            has_k_signal = True

        # 若已有月線/季線，偏好「季線之上、回測月線附近」
        if pd.notna(row["ma20"]):
            dist_ma20 = (row["close"] - row["ma20"]) / row["ma20"] * 100
            if -3.0 <= dist_ma20 <= 2.5:
                score += 22
                reasons.append("回測月線支撐區")
                has_k_signal = True
        if pd.notna(row["ma60"]) and row["close"] >= row["ma60"]:
            score += 12
            reasons.append("大方向站穩季線")
        if pd.notna(row["k_val"]) and row["k_val"] <= 30:
            score += 18
            reasons.append(f"KD超賣低檔 (K={row['k_val']:.0f})")
            has_k_signal = True

        # 暖機期輔助：如果剛建庫還沒滿 20 天，挑選微幅拉回或平盤整理且具殖利率的好股
        if not has_k_signal and total_days < 20 and (-2.5 <= row["change_pct"] <= 1.5):
            score += 14
            reasons.append("低估績優整理區")
            has_k_signal = True

        if not has_k_signal:
            continue

        if pd.notna(row.get("yield_pct")) and row["yield_pct"] >= 3.0:
            score += row["yield_pct"] * 2.5
            reasons.append(f"殖利率 {row['yield_pct']:.1f}%")
        if pd.notna(pb) and pb < 1.5:
            score += 10
            reasons.append(f"低淨值比 ({pb:.2f})")

        val_candidates.append((score, row, reasons))

    val_candidates.sort(key=lambda x: x[0], reverse=True)
    for score, row, reasons in val_candidates:
        if len(results["value_pullback"]) >= top_n:
            break
        results["value_pullback"].append(_build_stock_card(row, "value_pullback", reasons, score))
        used_codes.add(row["code"])

    # ==========================================
    # 策略三（20% 靈活衛星）：強勢波段型（帶量轉強）
    # ==========================================
    mom_candidates = []
    for _, row in liquid.iterrows():
        if row["code"] in used_codes:
            continue
        # 強勢波段需收紅且有明確漲勢，排除漲停鎖死買不到的標的 (>9.5%)
        if not (1.5 <= row["change_pct"] <= 9.2 and row["is_red_k"]):
            continue

        score = row["change_pct"] * 4.5
        reasons = []

        if row["pat_strong_red"]:
            score += 20
            reasons.append("實體強紅K表態")
        if row["pat_engulfing"]:
            score += 22
            reasons.append("帶量紅吞噬突破")
        if row["vol_ratio"] >= 1.5:
            score += min(row["vol_ratio"] * 8, 25)
            reasons.append(f"量能放大 {row['vol_ratio']:.1f}倍")
        elif row["volume_lots"] >= 2000:
            score += 12
            reasons.append(f"人氣交投活絡 ({int(row['volume_lots'])}張)")

        if pd.notna(row["ma20"]) and row["close"] > row["ma20"]:
            score += 12
            reasons.append("站上月線轉強")
        if pd.notna(row["ma5"]) and pd.notna(row["ma20"]) and row["ma5"] > row["ma20"]:
            score += 10
            reasons.append("短均線多頭排列")

        if not reasons:
            reasons.append(f"波段收紅 +{row['change_pct']:.2f}%")

        mom_candidates.append((score, row, reasons))

    mom_candidates.sort(key=lambda x: x[0], reverse=True)
    for score, row, reasons in mom_candidates:
        if len(results["momentum_swing"]) >= top_n:
            break
        results["momentum_swing"].append(_build_stock_card(row, "momentum_swing", reasons, score))
        used_codes.add(row["code"])

    return {
        "trade_date": latest_date,
        "total_scanned": total_scanned,
        "passed_liquidity": len(liquid),
        "history_days": total_days,
        "stage_label": stage_label,
        "categories": results,
    }