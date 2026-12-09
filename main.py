"""
BTCUSDT perp: 30s taker CVD dashboard + percentile alerts + OI regime label.
pip install websockets aiohttp
"""
import asyncio, json, math, time
from collections import deque
import aiohttp, websockets

BOT_TOKEN = "7541584197:AAGZuuVygk54j3P6p_pcXZzplXEmQSpT7bs"
CHAT_ID   = "6263967739"

WS_URL     = "wss://fstream.binance.com/market/ws/btcusdt@aggTrade"
OI_URL     = "https://fapi.binance.com/fapi/v1/openInterest"

CVD_WINDOW   = 30
PCT_LOOKBACK = 30
SAMPLE_EVERY = 1.0
MIN_SAMPLES  = 20
HI_PCT, LO_PCT = 84.0, 16.0
COOLDOWN     = 30
BAR_HALF     = 6
OI_LOOKBACK  = 30      # OI now vs OI 30s ago, same window as CVD
OI_POLL      = 1.0

GREEN, RED, DIM, RESET = "\033[92m", "\033[91m", "\033[90m", "\033[0m"

trades   = deque()   # (ts, signed_qty)
samples  = deque()   # (ts, cvd)
oi_buf   = deque()   # (ts, oi)
last_price = 0.0
last_alert = {}      # label -> ts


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
    backoff = 3
    while True:
        try:
            async with websockets.connect(WS_URL, ping_interval=20) as ws:
                print("Connected to aggTrade stream", flush=True)
                backoff = 3
                async for raw in ws:
                    m = json.loads(raw)
                    qty = float(m["q"])
                    last_price = float(m["p"])
                    signed = -qty if m["m"] else qty   # buyer is maker -> aggressor sold
                    trades.append((m["T"] / 1000.0, signed))
        except Exception as e:
            print(f"WS error, reconnect in {backoff}s:", e, flush=True)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)


async def oi_poll(session):
    while True:
        try:
            async with session.get(OI_URL, params={"symbol": "BTCUSDT"}) as r:
                d = await r.json()
                oi_buf.append((time.time(), float(d["openInterest"])))
        except Exception as e:
            print("OI error:", e, flush=True)
        await asyncio.sleep(OI_POLL)


def oi_delta(now):
    while oi_buf and oi_buf[0][0] < now - OI_LOOKBACK:
        oi_buf.popleft()
    if len(oi_buf) < 2:
        return 0.0
    return oi_buf[-1][1] - oi_buf[0][1]


def regime(side, oid):
    """side: BUY/SELL ; oid: OI delta over window."""
    if side == "BUY":
        return "LONGS_OPENING" if oid > 0 else "SHORTS_CLOSING"
    return "SHORTS_OPENING" if oid > 0 else "LONGS_CLOSING"


def make_bar(norm):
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
        buy  = sum(q for _, q in trades if q > 0)
        sell = -sum(q for _, q in trades if q < 0)
        cvd  = buy - sell
        total = buy + sell
        norm = cvd / total if total else 0.0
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
        std  = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
        z    = (cvd - mean) / std if std > 0 else 0.0
        pct  = 100.0 * sum(1 for v in vals if v <= cvd) / len(vals)

        oid = oi_delta(now)
        color = GREEN if z >= 1 else RED if z <= -1 else DIM
        tag = " BUY " if z >= 1 else " SELL" if z <= -1 else "     "
        print(f"{color}{ts} {last_price:,.1f} {make_bar(norm)} {norm:+.2f} "
              f"B{buy_pct:.0f}/S{100-buy_pct:.0f} z{z:+.1f} oiD{oid:+.0f}{tag}{RESET}",
              flush=True)

        side = None
        if pct >= HI_PCT and cvd > 0:
            side = "BUY"
        elif pct <= LO_PCT and cvd < 0:
            side = "SELL"
        if not side:
            continue

        label = regime(side, oid)
        if now - last_alert.get(label, 0) >= COOLDOWN:
            last_alert[label] = now
            icon = "🟢" if side == "BUY" else "🔴"
            msg = (
                f"{icon} {label} | BTCUSDT.P\n"
                f"Price: {last_price:,.1f}\n"
                f"30s CVD: {cvd:+.3f} BTC ({norm:+.2f})\n"
                f"OI Δ{oi_buf and OI_LOOKBACK}s: {oid:+.0f} contracts\n"
                f"Buy/Sell: {buy_pct:.0f}/{100-buy_pct:.0f}\n"
                f"Percentile: {pct:.0f}th | z {z:+.1f}"
            )
            await send_telegram(session, msg)


async def main():
    async with aiohttp.ClientSession() as session:
        await send_telegram(session, "CVD+OI alert bot started (BTCUSDT.P)")
        await asyncio.gather(trade_stream(), oi_poll(session), sampler(session))


if __name__ == "__main__":
    asyncio.run(main())