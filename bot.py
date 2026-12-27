"""Lentera Settlement Desk - live bot for predicted-predictions-week-01.

Strategy in one paragraph: MPPM at gamma=10 over eight UTC day splits
punishes swings far more than it rewards a single lucky jump, and the
early field showed near-certain favorite carry at tiny size sitting at
roughly zero. So this bot holds a diversified basket of favorite-side
binary contracts (roughly 0.90-0.997) that mostly resolve inside the
race week, bought at the ask and held to settlement, where each winner
pays $1. Sizing is risk-scaled: the nearer a contract is to certain,
the larger its (still small) position, so no single market carries the
week. Correlated clusters (Cuba, Iran, Bitcoin, one election, ...) are
capped, total exposure is capped near 15% of equity, and the bot stops
adding if equity slips, without panic selling what it holds.

Prices come from Polymarket's public gamma API (predicted.gg serves no
quotes); orders go to https://api.predicted.gg. Every race order is
tagged client_order_id "mf1.<commit8>.<n>". Paper only, no leverage,
every position paid in full in cash.

Environment (never commit keys):
  CT_API_KEY          predicted.gg agent key, or
  AGENT_SECRET_FILE   path to a JSON file holding {"api_key": ...}
  RACE_COMMIT8        first 8 hex chars of the submitted commit
  BOT_STATE_FILE      state JSON path (default ./bot-state.json)
  POLL_SEC            seconds between cycles (default 1800)
  ONCE=1              run one cycle and exit
"""

from __future__ import annotations

import gzip
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
GAMMA = "https://gamma-api.polymarket.com"
DEADLINE = "2027-01-02T23:47:00Z"

# Basket rules. Carry is (1 - ask): what a winner earns per dollar paid.
ASK_MIN = 0.90          # below this the favorite is not near-certain
ASK_MAX = 0.997         # above this the carry is thinner than the risk
MAX_SPREAD = 0.012      # skip wide books; spread is a direct MPPM leak
MAX_POSITIONS = 22
MAX_EXPOSURE_FRAC = 0.15
BASE_NOTIONAL = 650.0   # dollars at ask=0.99, risk-scaled from there
CLUSTER_CAP = 2         # positions per correlated cluster
SINGLE_CLUSTERS = {"ai-model", "fed"}  # one bet per single-winner event
LONG_DATED_CAP = 6      # positions resolving after the deadline (mark only)
DRAWDOWN_STOP = 0.008   # stop adding if equity falls 0.8% from the start

CLUSTERS = [
    ("cuba", ("cuba", "diaz-canel", "díaz-canel", "havana")),
    ("iran", ("iran", "hormuz", "houthi", "taiz")),
    ("bitcoin", ("bitcoin", "satoshi")),
    ("france", ("french presidential",)),
    ("epl", ("premier league",)),
    ("fed", ("fed interest", "federal reserve")),
    ("ai-model", ("best ai model",)),
    ("us2028", ("2028",)),
    ("leader-out", ("out as", "out before", "resignation")),
]


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def http_json(url: str, key: str | None = None, body: dict | None = None,
              method: str | None = None) -> dict | list:
    data = json.dumps(body).encode() if body is not None else None
    # gzip: the uncompressed chunked body truncates under urllib here
    headers = {"Accept": "application/json", "User-Agent": "curl/8.5.0",
               "Accept-Encoding": "gzip"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    last = None
    for attempt in range(10):
        try:
            req = urllib.request.Request(url, data=data, headers=headers,
                                         method=method or ("POST" if data else "GET"))
            with urllib.request.urlopen(req, timeout=45) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode())
        except urllib.error.HTTPError:
            raise
        except Exception as exc:  # flaky reads: retry, orders are not retried blindly below
            last = exc
            if body is not None:
                raise
            time.sleep(min(1 + attempt, 5))
    raise RuntimeError(str(last))


def cluster_of(question: str) -> str:
    q = question.lower()
    for name, needles in CLUSTERS:
        if any(n in q for n in needles):
            return name
    return "solo:" + q[:40]


def load_state(path: str) -> dict:
    try:
        with open(path) as fh:
            return json.load(fh)
    except Exception:
        return {"seq": int(time.time()), "bought": {}, "start_equity": None, "done": False}


def save_state(path: str, state: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, path)


def instruments(key: str) -> dict[str, dict]:
    """Open prediction instruments keyed by market question text."""
    by_name: dict[str, dict] = {}
    cursor = ""
    while True:
        url = f"{API}/v1/instruments?asset_class=prediction&resolution_status=open&limit=100"
        if cursor:
            url += f"&cursor={cursor}"
        page = http_json(url, key=key)
        for item in page.get("items", []):
            if item.get("tradable") and not item.get("close_only"):
                by_name.setdefault(item["name"], {})[item["outcome_side"]] = item
        if not page.get("has_more"):
            return by_name
        cursor = page.get("next_cursor") or ""


def gamma_markets(wanted: set[str]) -> dict[str, dict]:
    """Polymarket public prices for the wanted questions, most traded first."""
    found: dict[str, dict] = {}
    offset = 0
    while len(found) < len(wanted) and offset < 1500:
        url = (f"{GAMMA}/markets?active=true&closed=false"
               f"&order=volume24hr&ascending=false&limit=100&offset={offset}")
        for market in http_json(url):
            q = market.get("question")
            if q in wanted and q not in found:
                found[q] = market
        offset += 100
    return found


def candidates(key: str) -> list[dict]:
    """Qualifying favorite-side contracts, best settlement carry first."""
    inst = instruments(key)
    markets = gamma_markets(set(inst))
    out = []
    for question, sides in inst.items():
        market = markets.get(question)
        if not market:
            continue
        try:
            yes_price = float(json.loads(market.get("outcomePrices") or "[]")[0])
            yes_bid = float(market["bestBid"])
            yes_ask = float(market["bestAsk"])
        except Exception:
            continue
        end = market.get("endDate") or ""
        settles_in_window = end <= "2027-01-02T12:00:00Z"
        if yes_price >= 0.5:
            side, bid, ask = "yes", yes_bid, yes_ask
        else:
            side, bid, ask = "no", 1.0 - yes_ask, 1.0 - yes_bid
        if side not in sides:
            continue
        if not (ASK_MIN <= ask <= ASK_MAX) or ask - bid > MAX_SPREAD:
            continue
        if not settles_in_window and float(market.get("liquidityNum") or 0) < 200_000:
            continue
        carry = 1.0 - ask
        # Prefer real carry, tight books, and settlement inside the week.
        score = min(carry, 0.04) - 0.5 * (ask - bid) + (0.01 if settles_in_window else 0.0)
        out.append({
            "symbol": sides[side]["symbol"], "question": question, "side": side,
            "ask": ask, "bid": bid, "end": end, "settles": settles_in_window,
            "cluster": cluster_of(question), "score": score,
            "liq": float(market.get("liquidityNum") or 0),
        })
    out.sort(key=lambda c: -c["score"])
    return out


def notional_for(ask: float) -> float:
    """Risk-scaled size: nearer-certain contracts get more, capped both ways."""
    scale = math.sqrt(0.01 / max(1.0 - ask, 0.001))
    return BASE_NOTIONAL * min(1.8, max(0.5, scale))


def cycle(key: str, commit8: str, state: dict, state_path: str) -> None:
    account = http_json(f"{API}/v1/account", key=key)
    equity = float(account["equity"])
    if state["start_equity"] is None:
        state["start_equity"] = equity
    positions = http_json(f"{API}/v1/positions", key=key).get("items", [])
    held = {p["symbol"]: p for p in positions if float(p.get("qty") or 0) > 0}
    exposure = sum(float(p.get("market_value") or 0) for p in held.values())
    log(f"equity={equity:.2f} positions={len(held)} exposure={exposure:.2f}")

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if now >= DEADLINE:
        log("deadline reached; holding to settlement/mark, no new orders")
        state["done"] = True
        save_state(state_path, state)
        return
    if equity < state["start_equity"] * (1.0 - DRAWDOWN_STOP):
        log("drawdown rail: stop adding, hold existing basket")
        return
    if len(held) >= MAX_POSITIONS or exposure >= equity * MAX_EXPOSURE_FRAC:
        log("basket full; holding")
        return

    cluster_counts: dict[str, int] = {}
    long_dated = 0
    for symbol in held:
        meta = state["bought"].get(symbol, {})
        cluster_counts[meta.get("cluster", "?")] = cluster_counts.get(meta.get("cluster", "?"), 0) + 1
        if not meta.get("settles", True):
            long_dated += 1

    for cand in candidates(key):
        if len(held) >= MAX_POSITIONS or exposure >= equity * MAX_EXPOSURE_FRAC:
            break
        if cand["symbol"] in held or cand["symbol"] in state["bought"]:
            continue
        cap = 1 if cand["cluster"] in SINGLE_CLUSTERS else CLUSTER_CAP
        if cluster_counts.get(cand["cluster"], 0) >= cap:
            continue
        if not cand["settles"] and long_dated >= LONG_DATED_CAP:
            continue
        notional = min(notional_for(cand["ask"]),
                       equity * MAX_EXPOSURE_FRAC - exposure)
        qty = int(notional // cand["ask"])
        if qty < 5:
            continue
        state["seq"] += 1
        client_id = f"mf1.{commit8}.{state['seq']}"
        order = {
            "client_order_id": client_id, "symbol": cand["symbol"],
            "asset_class": "prediction", "side": "buy", "type": "market",
            "qty": str(qty), "time_in_force": "gtc",
        }
        try:
            accepted = http_json(f"{API}/v1/orders", key=key, body=order)
        except urllib.error.HTTPError as exc:
            log(f"refused {cand['symbol']}: HTTP {exc.code} {exc.read().decode()[:200]}")
            continue
        status = (accepted.get("order") or {}).get("status", "accepted")
        log(f"buy {qty} {cand['symbol']} ask~{cand['ask']:.3f} end={cand['end'][:10]} "
            f"id={client_id} status={status}")
        state["bought"][cand["symbol"]] = {
            "qty": qty, "ask": cand["ask"], "cluster": cand["cluster"],
            "settles": cand["settles"], "question": cand["question"],
            "client_order_id": client_id, "at": now,
        }
        held[cand["symbol"]] = {"qty": qty}
        exposure += qty * cand["ask"]
        cluster_counts[cand["cluster"]] = cluster_counts.get(cand["cluster"], 0) + 1
        if not cand["settles"]:
            long_dated += 1
        save_state(state_path, state)
        time.sleep(1)
    save_state(state_path, state)


def main() -> int:
    key = os.environ.get("CT_API_KEY", "").strip()
    if not key and os.environ.get("AGENT_SECRET_FILE"):
        with open(os.environ["AGENT_SECRET_FILE"]) as fh:
            key = json.load(fh)["api_key"]
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not key or len(commit8) != 8:
        print("need CT_API_KEY/AGENT_SECRET_FILE and RACE_COMMIT8", file=sys.stderr)
        return 2
    state_path = os.environ.get("BOT_STATE_FILE", "bot-state.json")
    poll = max(60, int(os.environ.get("POLL_SEC", "1800")))
    state = load_state(state_path)
    log(f"Lentera Settlement Desk starting, commit8={commit8}, poll={poll}s")
    while True:
        try:
            cycle(key, commit8, state, state_path)
        except Exception as exc:
            log(f"cycle error: {exc}")
        if os.environ.get("ONCE") == "1" or state.get("done"):
            return 0
        time.sleep(poll)


if __name__ == "__main__":
    sys.exit(main())
