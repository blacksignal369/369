import asyncio
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
import websockets

# ================== CONFIG ==================
TELEGRAM_BOT_TOKEN = "7541584197:AAGZuuVygk54j3P6p_pcXZzplXEmQSpT7bs"
TELEGRAM_CHAT_ID = "6263967739"

WS_URL = "wss://fstream.binance.com/ws/btcusdt@depth20@100ms"
ALERT_THRESHOLD = 0.89
HEARTBEAT_INTERVAL = 8 * 60          # 8 minutes
JEDDAH = ZoneInfo("Asia/Riyadh")
TOP_LEVELS = 20
# ============================================


def send_telegram(message: str):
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
    alert_cooldown = 10
    failure_notified = False

    send_telegram(
        f"🚀 <b>Bot Started</b>\n"
        f"Symbol: BTCUSDT (Binance)\n"
        f"Using: Top {TOP_LEVELS} levels\n"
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

                    # Top 20 levels volume
                    bid_vol = sum(float(size) for _, size in bids[:TOP_LEVELS])
                    ask_vol = sum(float(size) for _, size in asks[:TOP_LEVELS])

                    total = bid_vol + ask_vol
                    if total == 0:
                        continue

                    ratio = (bid_vol - ask_vol) / total
                    now = time.time()

                    # Ratio Alert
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

                    # Heartbeat every 8 minutes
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
    asyncio.run(run_bot())