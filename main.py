"""
BTCUSDT perp: rolling 30s taker CVD dashboard (Railway logs) + Telegram alerts.
pip install websockets aiohttp
"""
import asyncio
import json
import math
import time
from collections import deque

import aiohttp
import websockets

BOT_TOKEN = "7541584197:AAGZuuVygk54j3P6p_pcXZzplXEmQSpT7bs"
CHAT_ID = "6263967739"

WS_URL = "wss://fstream.binance.com/market/ws/btcusdt@aggTrade"

CVD_WINDOW = 30      # seconds of taker volume summed into CVD
PCT_LOOKBACK = 30    # seconds of CVD readings used for percentile / std
SAMPLE_EVERY = 1.0   # seconds between readings (one log line each)
MIN_SAMPLES = 20     # warm-up readings before dashboard/alerts start
HI_PCT = 84.0        # above = buy pressure (outside middle 68%)
LO_PCT = 16.0        # below = sell pressure
COOLDOWN = 30        # seconds between alerts of the same side
BAR_HALF = 6         # bar width on each side of center

GREEN, RED, DIM, RESET = "\033[92m", "\033[91m", "\033[90m", "\033[0m"
 
trades = deque()     # (ts, signed_qty)
samples = deque()    # (ts, cvd)
last_price = 0.0
last_alert = {"BUY": 0.0, "SELL": 0.0}


async def send_telegram(session, text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    try:
        async with session.post(url, json={"chat_id": CHAT_ID, "text": text}) as r:
            if r.status != 200:
                print("Telegram error:", r.status, await r.text(), flush=True)
    except Exception as e:
        print("Telegram exception:", e, flush=True)


async def trade_stream():
    global last_price
    while True:
        try:
            async with websockets.connect(WS_URL, ping_interval=20) as ws:
                print("Connected to aggTrade stream", flush=True)
                async for raw in ws:
                    m = json.loads(raw)
                    qty = float(m["q"])
                    last_price = float(m["p"])
                    # m = True -> buyer is maker -> aggressor is SELLER
                    signed = -qty if m["m"] else qty
                    trades.append((m["T"] / 1000.0, signed))
        except Exception as e:
            print("WS error, reconnecting in 3s:", e, flush=True)
            await asyncio.sleep(3)


def make_bar(norm):
    """norm in [-1, 1] -> bar like ░░░░░░|███░░░"""
    n = int(round(abs(norm) * BAR_HALF))
    if norm >= 0:
        return "░" * BAR_HALF + "|" + "█" * n + "░" * (BAR_HALF - n)
    return "░" * (BAR_HALF - n) + "█" * n + "|" + "░" * BAR_HALF


async def sampler(session):
    while True:
        await asyncio.sleep(SAMPLE_EVERY)
        now = time.time()

        while trades and trades[0][0] < now - CVD_WINDOW:
            trades.popleft()
        buy = sum(q for _, q in trades if q > 0)
        sell = -sum(q for _, q in trades if q < 0)
        cvd = buy - sell
        total = buy + sell
        norm = cvd / total if total else 0.0          # -1 .. +1
        buy_pct = 100.0 * buy / total if total else 50.0

        samples.append((now, cvd))
        while samples and samples[0][0] < now - PCT_LOOKBACK:
            samples.popleft()

        ts = time.strftime("%H:%M:%S", time.gmtime(now))
        if len(samples) < MIN_SAMPLES:
            print(f"{ts} warming up {len(samples)}/{MIN_SAMPLES} | {last_price:,.1f}", flush=True)
            continue

        vals = [v for _, v in samples]
        mean = sum(vals) / len(vals)
        std = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
        z = (cvd - mean) / std if std > 0 else 0.0
        pct = 100.0 * sum(1 for v in vals if v <= cvd) / len(vals)

        color = GREEN if z >= 1 else RED if z <= -1 else DIM
        tag = " BUY " if z >= 1 else " SELL" if z <= -1 else "     "
        print(
            f"{color}{ts} {last_price:,.1f} {make_bar(norm)} {norm:+.2f} "
            f"B{buy_pct:.0f}/S{100 - buy_pct:.0f} z{z:+.1f}{tag}{RESET}",
            flush=True,
        )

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
                f"30s CVD: {cvd:+.3f} BTC ({norm:+.2f})\n"
                f"Buy/Sell: {buy_pct:.0f}/{100 - buy_pct:.0f}\n"
                f"Percentile: {pct:.0f}th | z {z:+.1f}"
            )
            await send_telegram(session, msg)


async def main():
    async with aiohttp.ClientSession() as session:
        await send_telegram(session, "CVD alert bot started (BTCUSDT.P)")
        await asyncio.gather(trade_stream(), sampler(session))


if __name__ == "__main__":
    asyncio.run(main())
