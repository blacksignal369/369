"""
BTCUSDT perp: rolling 30s taker CVD + rolling percentile -> Telegram alerts.

Setup:
    pip install websockets aiohttp
    export BOT_TOKEN="your_new_token"
    export CHAT_ID="your_chat_id"
    python cvd_alert.py
"""
import asyncio
import json
import os
import time
from collections import deque

import aiohttp
import websockets

BOT_TOKEN = "7541584197:AAGZuuVygk54j3P6p_pcXZzplXEmQSpT7bs"
CHAT_ID = "6263967739"

WS_URL = "wss://fstream.binance.com/market/ws/btcusdt@aggTrade"

CVD_WINDOW = 30      # seconds of taker volume summed into CVD
PCT_LOOKBACK = 30    # seconds of CVD readings used for the percentile
SAMPLE_EVERY = 1.0   # seconds between CVD readings
MIN_SAMPLES = 20     # don't alert until this many readings exist
HI_PCT = 84.0        # above = buy pressure (outside middle 68%)
LO_PCT = 16.0        # below = sell pressure
COOLDOWN = 30        # seconds between alerts of the same side

trades = deque()     # (ts, signed_qty)
samples = deque()    # (ts, cvd)
last_price = 0.0
tick = 0
last_alert = {"BUY": 0.0, "SELL": 0.0}


async def send_telegram(session, text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    try:
        async with session.post(url, json={"chat_id": CHAT_ID, "text": text}) as r:
            if r.status != 200:
                print("Telegram error:", r.status, await r.text())
    except Exception as e:
        print("Telegram exception:", e)


async def trade_stream():
    global last_price
    while True:
        try:
            async with websockets.connect(WS_URL, ping_interval=20) as ws:
                print("Connected to aggTrade stream")
                async for raw in ws:
                    m = json.loads(raw)
                    qty = float(m["q"])
                    last_price = float(m["p"])
                    # m = True -> buyer is maker -> aggressor is SELLER
                    signed = -qty if m["m"] else qty
                    trades.append((m["T"] / 1000.0, signed))
        except Exception as e:
            print("WS error, reconnecting in 3s:", e)
            await asyncio.sleep(3)


async def sampler(session):
    while True:
        await asyncio.sleep(SAMPLE_EVERY)
        now = time.time()

        while trades and trades[0][0] < now - CVD_WINDOW:
            trades.popleft()
        cvd = sum(q for _, q in trades)

        samples.append((now, cvd))
        while samples and samples[0][0] < now - PCT_LOOKBACK:
            samples.popleft()

        if len(samples) < MIN_SAMPLES:
            print(f"warming up {len(samples)}/{MIN_SAMPLES} | price {last_price:,.1f} | cvd {cvd:+.3f}", flush=True)
            continue

        vals = [v for _, v in samples]
        pct = 100.0 * sum(1 for v in vals if v <= cvd) / len(vals)

        global tick
        tick += 1
        if tick % 10 == 0:
            print(f"alive | price {last_price:,.1f} | cvd {cvd:+.3f} | pct {pct:.0f} | trades in window {len(trades)}", flush=True)

        side = None
        if pct >= HI_PCT and cvd > 0:
            side = "BUY"
        elif pct <= LO_PCT and cvd < 0:
            side = "SELL"

        if side and now - last_alert[side] >= COOLDOWN:
            last_alert[side] = now
            icon = "🟢" if side == "BUY" else "🔴"
            msg = (
                f"{icon} {side} PRESSURE | BTCUSDT.P\n"
                f"Price: {last_price:,.1f}\n"
                f"30s CVD: {cvd:+.3f} BTC\n"
                f"Percentile: {pct:.0f}th (rolling {PCT_LOOKBACK}s)"
            )
            print(msg.replace("\n", " | "))
            await send_telegram(session, msg)


async def main():
    async with aiohttp.ClientSession() as session:
        await send_telegram(session, "CVD alert bot started (BTCUSDT.P)")
        await asyncio.gather(trade_stream(), sampler(session))


if __name__ == "__main__":
    asyncio.run(main())
