# -*- coding: utf-8 -*-
"""
流程總指揮 (main.py)
負責依照模式執行盤前預警或盤後台股全市場掃描，輸出 JSON 給網頁 App 並發送 LINE 通知。
"""

import argparse
import json
import os
from datetime import datetime, timezone, timedelta
import config
import data_fetcher
import strategy_engine
import notifier

TW_TZ = timezone(timedelta(hours=8))


def _load_existing_json(path: str) -> dict:
    """讀取現有的網頁資料檔，確保盤前與盤後資訊不會互相覆蓋"""
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_web_json(data: dict, path: str):
    """將最新結果輸出給 GitHub Pages 網頁 App 讀取"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # 同步寫入設定檔中的資金配置與開運配色，讓前後端永遠一致
    data["allocation"] = config.ALLOCATION
    data["theme"] = config.THEME_COLORS
    data["last_system_run"] = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")

    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"[網頁資料] 已成功輸出至 {path}")


def main():
    parser = argparse.ArgumentParser(description="台股全市場智慧雷達")
    parser.add_argument(
        "--mode",
        choices=["premarket", "postmarket", "all"],
        default="all",
        help="執行模式：premarket(盤前美股)、postmarket(盤後台股)、all(全部測試)",
    )
    args = parser.parse_args()

    json_path = config.PATHS["web_data_json"]
    web_url = os.getenv("WEB_APP_URL", "").strip()
    payload = _load_existing_json(json_path)

    # 1. 盤前美股預警模式
    if args.mode in ("premarket", "all"):
        print(">>> 開始執行：盤前美股風向球抓取...")
        us_data = data_fetcher.fetch_us_market()
        payload["us_market"] = us_data
        msg = notifier.format_premarket_message(us_data, web_url)
        notifier.send_line_message(msg)

    # 2. 盤後台股全市場掃描模式
    if args.mode in ("postmarket", "all"):
        print(">>> 開始執行：台股全市場行情抓取與選股掃描...")
        today_df = data_fetcher.fetch_tw_daily_market()
        if not today_df.empty:
            hist_df = data_fetcher.update_history_parquet(today_df)
            tw_result = strategy_engine.run_screening(hist_df)
            payload["tw_market"] = tw_result
            msg = notifier.format_postmarket_message(tw_result, web_url)
            notifier.send_line_message(msg)
        else:
            print("[警告] 今日未取得台股資料（可能為休市或官方 API 維護中）。")

    _save_web_json(payload, json_path)
    print(">>> 任務全部執行完畢！")


if __name__ == "__main__":
    main()