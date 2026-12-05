# -*- coding: utf-8 -*-
"""
LINE 傳令兵 (notifier.py)
負責將盤前美股預警與盤後台股精選名單，排版成精簡暖心的訊息，透過 LINE Messaging API 推播。
"""

import os
import requests
import config

LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"


def send_line_message(text: str) -> bool:
    """
    透過 LINE Messaging API 發送單則推播訊息。
    Token 與 User ID 從環境變數 (GitHub Secrets) 安全讀取。
    """
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    user_id = os.getenv("LINE_USER_ID", "").strip()

    if not token or not user_id:
        print("==========================================")
        print("[LINE 傳令兵提醒] 尚未設定 LINE Secrets，以下為訊息預覽：")
        print(text)
        print("==========================================")
        return False

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    payload = {
        "to": user_id,
        "messages": [{"type": "text", "text": text[:4900]}],  # LINE 單則文字上限 5000 字
    }

    try:
        res = requests.post(LINE_PUSH_URL, headers=headers, json=payload, timeout=15)
        if res.status_code == 200:
            print("[LINE 傳令兵] 推播發送成功！")
            return True
        else:
            print(f"[LINE 傳令兵錯誤] 狀態碼 {res.status_code}：{res.text}")
            return False
    except Exception as e:
        print(f"[LINE 傳令兵例外] 發送失敗：{e}")
        return False


def format_premarket_message(us_data: dict, web_url: str = "") -> str:
    """排版早上 08:00 美股盤前預警訊息"""
    lines = [
        f"☀️ 早安！台股盤前晨光預警 ({us_data.get('updated_at', '')})",
        f"今日氛圍：【{us_data.get('mood', '平穩')}】",
        "━━━━━━━━━━━━━━",
    ]

    for item in us_data.get("indicators", []):
        pct = item["change_pct"]
        icon = "🔴" if pct > 0 else ("🟢" if pct < 0 else "⚪")
        lines.append(f"{icon} {item['name']}：{pct:+.2f}% ({item['close']})")

    alerts = us_data.get("alerts", [])
    if alerts:
        lines.append("")
        lines.append("⚠️ 波動重點提醒：")
        for a in alerts:
            lines.append(f" • {a}")

    lines.append("")
    lines.append(f"💡 零股節奏建議：\n{us_data.get('advice', '')}")

    if web_url:
        lines.append(f"\n📱 開啟我的財富雷達：\n{web_url}")

    lines.append("\n祝今天平安順心、好運連連 ✨")
    return "\n".join(lines)


def format_postmarket_message(tw_data: dict, web_url: str = "") -> str:
    """排版下午 14:40 台股全市場盤後精選訊息"""
    if "error" in tw_data:
        return f"📊 台股盤後掃描提醒：{tw_data['error']}"

    lines = [
        f"✨ 台股全市場盤後精選 ({tw_data.get('trade_date', '')})",
        f"掃描 {tw_data.get('total_scanned', 0)} 檔 ➔ 流動性合格 {tw_data.get('passed_liquidity', 0)} 檔",
        f"模式：{tw_data.get('stage_label', '')}",
        "━━━━━━━━━━━━━━",
    ]

    cat_icons = {
        "dividend_core": "🛡️",
        "value_pullback": "💎",
        "momentum_swing": "🚀",
    }

    categories = tw_data.get("categories", {})
    for key, meta in config.ALLOCATION.items():
        picks = categories.get(key, [])
        icon = cat_icons.get(key, "📌")
        lines.append(f"\n{icon} {meta['label']}（配置 {meta['ratio']}%）")

        if not picks:
            lines.append("  今日暫無完全符合條件標的，保持耐心觀望。")
            continue

        for stock in picks:
            pct = stock["change_pct"]
            trend = "▲" if pct > 0 else ("▼" if pct < 0 else "-")
            sig_text = "、".join(stock["signals"][:2])
            lines.append(
                f"• {stock['code']} {stock['name']}｜{stock['close']} ({trend}{abs(pct):.2f}%)"
            )
            lines.append(
                f"  訊號：{sig_text}｜防守參考：{stock['stop_loss']}"
            )

    if web_url:
        lines.append(f"\n📱 點開完整圖表與公司查核：\n{web_url}")

    lines.append("\n※ 客觀技術條件篩選，零股請分批布局並嚴守紀律。")
    return "\n".join(lines)