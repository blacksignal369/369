import asyncio
import json
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
import websockets

# ================== CONFIG ==================
TELEGRAM_BOT_TOKEN = os.getenv("7541584197:AAGZuuVygk54j3P6p_pcXZzplXEmQSpT7bs")
TELEGRAM_CHAT_ID = os.getenv("6263967739")

WS_URL = "wss://fstream.binance.com/ws/btcusdt@depth5@100ms"
ALERT_THRESHOLD = 0.89
HEARTBEAT_INTERVAL = 8 * 60          # 8 minutes
JEDDAH = ZoneInfo("Asia/Riyadh")
# ============================================


def send_telegram(message: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram credentials missing")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML"
    }
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"Telegram error: {e}")


def jeddah_time():
    return datetime.now(JEDDAH).strftime("%Y-%m-%d %H:%M:%S")


async def run_bot():
    last_heartbeat = time.time()
    last_alert_time = 0
    alert_cooldown = 10          # seconds
    failure_notified = False

    send_telegram(
        f"🚀 <b>Bot Started</b>\n"
        f"Symbol: BTCUSDT (Binance)\n"
        f"Time: {jeddah_time()}"
    )

    while True:
        try:
            async with websockets.connect(WS_URL, ping_interval=20, ping_timeout=20) as ws:
                print("Connected to Binance")

                if failure_notified:
                    send_telegram(f"✅ Recovered at {jeddah_time()}")
                    failure_notified = False

                async for msg in ws:
                    data = json.loads(msg)

                    bids = data.get("b", [])
                    asks = data.get("a", [])

                    if not bids or not asks:
                        continue

                    best_bid_size = float(bids[0][1])
                    best_ask_size = float(asks[0][1])

                    total = best_bid_size + best_ask_size
                    if total == 0:
                        continue

                    ratio = (best_bid_size - best_ask_size) / total
                    now = time.time()

                    # ----- Ratio Alert -----
                    if abs(ratio) >= ALERT_THRESHOLD:
                        if now - last_alert_time > alert_cooldown:
                            direction = "BID heavy" if ratio > 0 else "ASK heavy"
                            msg = (
                                f"🚨 <b>RATIO HIT</b>\n\n"
                                f"Ratio: <b>{ratio:.4f}</b> ({direction})\n"
                                f"Time: <b>{jeddah_time()}</b>"
                            )
                            send_telegram(msg)
                            last_alert_time = now
                            print(f"Alert: {ratio:.4f}")

                    # ----- Heartbeat -----
                    if now - last_heartbeat >= HEARTBEAT_INTERVAL:
                        send_telegram(
                            f"🟢 Bot is running\n"
                            f"Time: {jeddah_time()}"
                        )
                        last_heartbeat = now

        except Exception as e:
            print(f"Error: {e}")
            if not failure_notified:
                send_telegram(
                    f"❌ Failure\n"
                    f"{str(e)[:150]}\n"
                    f"Time: {jeddah_time()}"
                )
                failure_notified = True
            await asyncio.sleep(5)


if __name__ == "__main__":
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
    else:
        asyncio.run(run_bot())