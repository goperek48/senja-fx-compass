"""Bind-by-receipt: write PREDICTED.json for predicted-forex-week-01.

Places one far-below-touch resting BTC-USD limit buy (qty 0.0001 at $1,
gtc) whose client_order_id is the deterministic mf1:<base32> nonce over
(slug, make.fun account id, predicted.gg agent id). It never fills, so it
adds no out-of-class fill, and the signed receipt in the response is what
make.fun verifies.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
     PREDICTED_AGENT_HANDLE. Optional: PREDICTED_API_URL, COMPETITION_SLUG,
     PREDICTED_OUT (default ./PREDICTED.json).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

USER_AGENT = "senja-fx-compass"


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(preimage.encode("utf-8")).digest()
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return f"mf1:{encoded[:40]}"


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"missing env {name}")
    return value


def main() -> int:
    base = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
    api_key = required("CT_API_KEY")
    account_id = required("MAKEFUN_ACCOUNT_ID")
    agent_id = required("PREDICTED_AGENT_ID")
    handle = required("PREDICTED_AGENT_HANDLE")
    slug = os.environ.get("COMPETITION_SLUG", "predicted-forex-week-01")
    out = Path(os.environ.get("PREDICTED_OUT", "PREDICTED.json"))

    nonce = bind_nonce(slug, account_id, agent_id)
    payload = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    request = urllib.request.Request(
        f"{base}/v1/orders",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "Authorization": f"Bearer {api_key}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            accepted = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"bind refused HTTP {exc.code}: {body[:400]}", file=sys.stderr)
        return 1
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print(f"unexpected bind response keys: {sorted(accepted)}", file=sys.stderr)
        return 1
    out.write_text(
        json.dumps({"handle": handle, "order": order, "receipt": receipt},
                   indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"bound @{handle} nonce={nonce} order={receipt.get('order_id')} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
