"""Senja FX Compass live bot for predicted-forex-week-01 (paper, fx only).

Runs on the entrant's machine against https://api.predicted.gg. Prices and
hourly history come from Kraken's public API (predicted.gg serves no
quotes); the signal is seeded from Kraken hourly candles so the bot can
take its first stance immediately instead of warming up for hours.

Every race order is tagged client_order_id mf1.<commit8>.<n> with n
monotonic across restarts (persisted in the state file).

Env: CT_API_KEY, RACE_COMMIT8. Optional: PREDICTED_API_URL,
     POLL_INTERVAL_SEC (default 600), STATE_FILE (default bot-state.json),
     ONCE=1 for a single cycle.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from strategy import (
    PAIRS,
    guard_scale,
    market_open,
    plan_order,
    scale_to_gross,
    target_weight,
    trend_score,
    unit_value_usd,
)

USER_AGENT = "senja-fx-compass"
MIN_ORDER_GAP_SEC = 50 * 60  # per pair, after its first stance is built


def log(message: str) -> None:
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"[{stamp}] {message}", flush=True)


def http_json(url: str, api_key: str | None = None,
              payload: dict | None = None) -> dict:
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        url, data=data, headers=headers,
        method="POST" if payload is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {url}: {body[:300]}") from exc


def kraken_pair(symbol: str) -> str:
    return symbol.split(".")[0].replace("-", "")


def fetch_hourly_closes(symbols: tuple[str, ...]) -> dict[str, list[float]]:
    """Hourly closes per pair from Kraken public OHLC (one call per pair)."""
    out: dict[str, list[float]] = {}
    for symbol in symbols:
        pair = kraken_pair(symbol)
        doc = http_json(
            f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=60"
        )
        result = doc.get("result") or {}
        candles = next(
            (v for k, v in result.items() if k != "last" and isinstance(v, list)),
            None,
        )
        if not candles:
            raise RuntimeError(f"Kraken OHLC empty for {pair}: {doc.get('error')}")
        # candle: [time, open, high, low, close, vwap, volume, count]
        out[symbol] = [float(c[4]) for c in candles]
    return out


def fetch_mids(symbols: tuple[str, ...]) -> dict[str, float]:
    query = ",".join(kraken_pair(s) for s in symbols)
    doc = http_json(
        f"https://api.kraken.com/0/public/Ticker?assetVersion=1&pair={query}"
    )
    result = doc.get("result") or {}
    if not result:
        raise RuntimeError(f"Kraken ticker empty: {doc.get('error')}")
    mids: dict[str, float] = {}
    for symbol in symbols:
        plain = symbol.split(".")[0].replace("-", "/")
        ticker = result.get(plain)
        if ticker:
            ask, bid = float(ticker["a"][0]), float(ticker["b"][0])
            if ask > 0 and bid > 0:
                mids[symbol] = (ask + bid) / 2.0
    return mids


class Bot:
    def __init__(self) -> None:
        self.base = os.environ.get(
            "PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
        self.api_key = os.environ.get("CT_API_KEY", "").strip()
        self.commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
        if not self.api_key:
            raise RuntimeError("missing env CT_API_KEY")
        if len(self.commit8) != 8 or any(
                c not in "0123456789abcdef" for c in self.commit8):
            raise RuntimeError("RACE_COMMIT8 must be 8 hex chars")
        self.poll_sec = max(60, int(os.environ.get("POLL_INTERVAL_SEC", "600")))
        self.state_path = Path(os.environ.get("STATE_FILE", "bot-state.json"))
        self.state = self._load_state()

    def _load_state(self) -> dict:
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        return {"seq": int(time.time()), "peak_equity": 0.0,
                "last_order_at": {}, "orders_sent": 0}

    def _save_state(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state), encoding="utf-8")
        tmp.replace(self.state_path)

    def listed_pairs(self) -> tuple[str, ...]:
        """Configured pairs that predicted.gg currently lists for fx."""
        try:
            doc = http_json(f"{self.base}/v1/instruments?asset_class=fx",
                            self.api_key)
            listed = {str(item.get("symbol")) for item in doc.get("items", [])}
            chosen = tuple(s for s in PAIRS if s in listed)
            log(f"instruments fx listed={sorted(listed)} trading={list(chosen)}")
            return chosen or PAIRS
        except Exception as exc:  # fall back to the kit's pair list
            log(f"instruments check failed ({exc}); using configured pairs")
            return PAIRS

    def cycle(self, symbols: tuple[str, ...]) -> None:
        now = datetime.now(timezone.utc)
        if not market_open(now):
            log("market closed / rollover pause; holding")
            return
        account = http_json(f"{self.base}/v1/account", self.api_key)
        equity = float(account.get("equity") or 0.0)
        if not math.isfinite(equity) or equity <= 0:
            raise RuntimeError(f"bad equity {account.get('equity')!r}")
        self.state["peak_equity"] = max(
            float(self.state.get("peak_equity") or 0.0), equity)
        scale = guard_scale(equity, self.state["peak_equity"])

        positions_doc = http_json(f"{self.base}/v1/positions", self.api_key)
        held_qty: dict[str, float] = {}
        for item in positions_doc.get("items", []):
            held_qty[str(item["symbol"])] = float(item.get("qty") or 0.0)

        closes = fetch_hourly_closes(symbols)
        mids = fetch_mids(symbols)
        weights = scale_to_gross({
            sym: target_weight(trend_score(closes[sym])) * scale
            for sym in symbols if sym in mids
        })
        log(f"equity={equity:.2f} guard={scale} weights="
            + " ".join(f"{s}={weights.get(s, 0.0):+.3f}" for s in symbols))

        for symbol in symbols:
            if symbol not in mids:
                continue
            price = mids[symbol]
            unit = unit_value_usd(symbol, price)
            qty = held_qty.get(symbol, 0.0)
            current_usd = qty * unit
            target_usd = weights.get(symbol, 0.0) * equity
            plan = plan_order(symbol, current_usd, target_usd, equity)
            if plan is None:
                continue
            last = float(self.state["last_order_at"].get(symbol) or 0.0)
            building = abs(current_usd) < 0.85 * abs(target_usd)
            if not building and time.time() - last < MIN_ORDER_GAP_SEC:
                continue
            self._send(plan.side, symbol, qty, unit, plan.delta_usd)

    def _send(self, side: str, symbol: str, held_qty: float, unit: float,
              delta_usd: float) -> None:
        self.state["seq"] = int(self.state["seq"]) + 1
        client_order_id = f"mf1.{self.commit8}.{self.state['seq']}"
        order: dict = {
            "client_order_id": client_order_id,
            "symbol": symbol,
            "asset_class": "fx",
            "side": side,
            "type": "market",
            "time_in_force": "gtc",
        }
        if side == "buy" and held_qty >= 0:
            order["notional"] = f"{abs(delta_usd):.2f}"
            size = f"${order['notional']}"
        else:
            qty = math.floor(abs(delta_usd) / unit * 100.0) / 100.0
            if qty <= 0:
                log(f"{symbol} step too small to size; skipped")
                return
            order["qty"] = f"{qty:.2f}"
            size = f"qty {order['qty']}"
        self._save_state()  # seq is spent even if the venue refuses
        try:
            accepted = http_json(f"{self.base}/v1/orders", self.api_key, order)
        except RuntimeError as exc:
            log(f"{symbol} {side} refused: {exc}")
            return
        self.state["last_order_at"][symbol] = time.time()
        self.state["orders_sent"] = int(self.state.get("orders_sent") or 0) + 1
        self._save_state()
        placed = accepted.get("order") or {}
        log(f"{side} {size} {symbol} id={client_order_id} "
            f"status={placed.get('status')} filled={placed.get('filled_qty')}")

    def run(self) -> int:
        symbols = self.listed_pairs()
        log(f"Senja FX Compass live: pairs={list(symbols)} "
            f"commit8={self.commit8} poll={self.poll_sec}s")
        while True:
            try:
                self.cycle(symbols)
            except Exception as exc:
                log(f"cycle error: {exc}")
            if os.environ.get("ONCE") == "1":
                return 0
            time.sleep(self.poll_sec)


if __name__ == "__main__":
    try:
        raise SystemExit(Bot().run())
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
