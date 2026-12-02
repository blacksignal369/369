#!/usr/bin/env python3
"""
BTCUSDT Futures — 1m CLOSED candle metrics (WebSocket)

Each closed 1m:
  CVD (+1..-1), OBI top10 TWA (+1..-1), avg mid TWA,
  max trade $, close price, Jeddah AM/PM time

First close after start is skipped (partial); then every close alerts.
"""

from __future__ import annotations

import json
import time
import threading
import traceback
from datetime import datetime, timezone, timedelta
from typing import Optional

import requests

try:
    import websocket
except ImportError:
    raise SystemExit("pip install websocket-client requests")

BOT_TOKEN = "7541584197:AAGZuuVygk54j3P6p_pcXZzplXEmQSpT7bs"
CHAT_ID = "6263967739"

SYMBOL = "btcusdt"
JEDDAH = timezone(timedelta(hours=3))
WS_URL = (
    "wss://fstream.binance.com/stream?streams="
    f"{SYMBOL}@kline_1m/{SYMBOL}@aggTrade/{SYMBOL}@depth20@100ms"
)

_lock = threading.Lock()

buy_vol = 0.0
sell_vol = 0.0
max_trade_usd = 0.0
last_book_ts: Optional[float] = None
last_mid: Optional[float] = None
last_obi: Optional[float] = None
mid_acc = 0.0
obi_acc = 0.0
time_acc = 0.0

skip_first_close = True
closes_seen = 0
ws_ok = False
_started = False


def jeddah_ampm(ms: int) -> str:
    dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).astimezone(JEDDAH)
    return dt.strftime("%d %b %I:%M:%S %p")


def send_tg(text: str, silent: bool = False) -> bool:
    for attempt in range(5):
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": CHAT_ID,
                    "text": text[:4000],
                    "parse_mode": "HTML",
                    "disable_notification": silent,
                    "disable_web_page_preview": True,
                },
                timeout=15,
            )
            if r.status_code == 200 and r.json().get("ok"):
                return True
            print("TG status", r.status_code, r.text[:150])
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
        except Exception as e:
            print("TG err", e)
        time.sleep(0.7 * (attempt + 1))
    return False


def flush_book_time(now: float) -> None:
    global mid_acc, obi_acc, time_acc, last_book_ts
    if last_book_ts is None or last_mid is None or last_obi is None:
        last_book_ts = now
        return
    dt = now - last_book_ts
    if dt > 0:
        mid_acc += last_mid * dt
        obi_acc += last_obi * dt
        time_acc += dt
    last_book_ts = now


def reset_acc() -> None:
    global buy_vol, sell_vol, max_trade_usd
    global last_book_ts, mid_acc, obi_acc, time_acc
    buy_vol = 0.0
    sell_vol = 0.0
    max_trade_usd = 0.0
    last_book_ts = time.time()
    mid_acc = 0.0
    obi_acc = 0.0
    time_acc = 0.0


def on_agg_trade(data: dict) -> None:
    global buy_vol, sell_vol, max_trade_usd
    try:
        price = float(data["p"])
        qty = float(data["q"])
        is_sell_taker = bool(data.get("m"))
    except (KeyError, TypeError, ValueError):
        return
    usd = price * qty
    with _lock:
        if is_sell_taker:
            sell_vol += qty
        else:
            buy_vol += qty
        if usd > max_trade_usd:
            max_trade_usd = usd


def on_depth(data: dict) -> None:
    global last_mid, last_obi
    try:
        bids = data.get("bids") or data.get("b") or []
        asks = data.get("asks") or data.get("a") or []
        if not bids or not asks:
            return
        mid = (float(bids[0][0]) + float(asks[0][0])) / 2.0
        bid_qty = sum(float(x[1]) for x in bids[:10])
        ask_qty = sum(float(x[1]) for x in asks[:10])
        denom = bid_qty + ask_qty
        obi = (bid_qty - ask_qty) / denom if denom > 0 else 0.0
    except (TypeError, ValueError, IndexError):
        return
    now = time.time()
    with _lock:
        flush_book_time(now)
        last_mid = mid
        last_obi = obi


def on_kline_close(k: dict) -> None:
    global skip_first_close, closes_seen
    try:
        close_ms = int(k["T"])
        close_px = float(k["c"])
    except (KeyError, TypeError, ValueError):
        return

    with _lock:
        closes_seen += 1
        flush_book_time(time.time())

        total = buy_vol + sell_vol
        cvd = ((buy_vol - sell_vol) / total) if total > 0 else 0.0
        avg_mid = (mid_acc / time_acc) if time_acc > 0 else (last_mid or close_px)
        avg_obi = (obi_acc / time_acc) if time_acc > 0 else (last_obi or 0.0)
        mx = max_trade_usd

        snap = {
            "close_ms": close_ms,
            "close_px": close_px,
            "cvd": cvd,
            "avg_mid": avg_mid,
            "avg_obi": avg_obi,
            "mx": mx,
            "total": total,
            "time_acc": time_acc,
        }
        reset_acc()

    print(
        f"[CLOSE #{closes_seen}] {jeddah_ampm(close_ms)} "
        f"px={close_px:.2f} cvd={snap['cvd']:+.3f} "
        f"obi={snap['avg_obi']:+.3f} max$={snap['mx']:.0f} "
        f"vol={snap['total']:.4f} book_s={snap['time_acc']:.1f}"
    )

    if skip_first_close:
        skip_first_close = False
        send_tg(
            f"<b>⏭️ Skipped partial</b>\n"
            f"First close after start (incomplete)\n"
            f"Next 1m close will alert\n"
            f"{jeddah_ampm(close_ms)}"
        )
        print("Skipped first partial close — next one will alert")
        return

    msg = (
        f"<b>1m CLOSE</b> · BTC\n"
        f"Time: <b>{jeddah_ampm(snap['close_ms'])}</b>\n"
        f"Close: <b>{snap['close_px']:,.2f}</b>\n"
        f"Avg mid: <b>{snap['avg_mid']:,.2f}</b>\n"
        f"CVD: <b>{snap['cvd']:+.3f}</b>\n"
        f"OBI top10: <b>{snap['avg_obi']:+.3f}</b>\n"
        f"Max trade $: <b>{snap['mx']:,.0f}</b>"
    )
    ok = send_tg(msg)
    print("TG sent" if ok else "TG FAILED")


def handle_msg(raw: str) -> None:
    try:
        msg = json.loads(raw)
    except json.JSONDecodeError:
        return
    data = msg.get("data")
    stream = (msg.get("stream") or "").lower()
    if not isinstance(data, dict):
        return

    if "kline" in stream:
        k = data.get("k")
        if isinstance(k, dict) and k.get("x") is True:
            on_kline_close(k)
    elif "aggtrade" in stream:
        on_agg_trade(data)
    elif "depth" in stream:
        on_depth(data)


def on_open(ws) -> None:
    global ws_ok, _started
    ws_ok = True
    print("WS connected:", WS_URL[:60], "...")
    if not _started:
        _started = True
        send_tg(
            "<b>✅ READY</b>\n"
            "BTCUSDT 1m WS live\n"
            "Collecting… first close may skip (partial)\n"
            "Then every 1m close → alert"
        )


def on_error(ws, err) -> None:
    print("WS error:", err)


def on_close(ws, status, msg) -> None:
    global ws_ok
    ws_ok = False
    print("WS closed:", status, msg)


def main() -> None:
    print("Starting…")
    while True:
        try:
            ws = websocket.WebSocketApp(
                WS_URL,
                on_open=on_open,
                on_message=lambda w, m: handle_msg(m),
                on_error=on_error,
                on_close=on_close,
            )
            ws.run_forever(ping_interval=20, ping_timeout=10)
        except Exception:
            traceback.print_exc()
        print("Reconnect in 5s…")
        time.sleep(5)


if __name__ == "__main__":
    main()