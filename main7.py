import os
import json
import time
import math
import threading
import fcntl
import requests
from flask import Flask, jsonify, render_template_string, request

app = Flask(__name__)

BASE_URL = "https://data-api.binance.vision"
FEE_RATE = 0.001
START_BALANCE = 100.0
MIN_PROFIT_PERCENT = 0.15
SCAN_INTERVAL = 10
REQUEST_TIMEOUT = 15
MAX_TRADES_PER_HOUR = 30
MAX_HISTORY = 100
ROUTE_COOLDOWN = 60

STATE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "main7_demo_state.json"
)

session = requests.Session()
session.headers.update({"User-Agent": "Binance-Paper-Trading-Bot"})

lock = threading.RLock()
markets = {}
prices = {}
assets = set()

demo_balance = START_BALANCE
demo_trades = []
last_opportunities = []
last_error = ""
last_update = 0
scanner_status = "Starting"
scanner_started = False
_scanner_lock_handle = None
trade_times = []
route_times = {}


def floor_step(value, step):
    if step <= 0:
        return value
    return math.floor((value + 1e-12) / step) * step


def save_state():
    with lock:
        data = {
            "balance": demo_balance,
            "trades": demo_trades[:MAX_HISTORY],
            "trade_times": trade_times,
            "route_times": route_times
        }

        temp_file = STATE_FILE + ".tmp"

        with open(temp_file, "w") as f:
            json.dump(data, f)

        os.replace(temp_file, STATE_FILE)


def load_state():
    global demo_balance, demo_trades
    global trade_times, route_times

    try:
        with open(STATE_FILE, "r") as f:
            data = json.load(f)

        balance = float(data.get("balance", START_BALANCE))

        if math.isfinite(balance) and balance >= 0:
            demo_balance = balance

        trades = data.get("trades", [])
        if isinstance(trades, list):
            demo_trades = trades[:MAX_HISTORY]

        saved_times = data.get("trade_times", [])
        if isinstance(saved_times, list):
            now = time.time()
            trade_times = [
                float(t) for t in saved_times
                if now - float(t) < 3600
                and float(t) <= now
            ]

        saved_routes = data.get("route_times", {})
        if isinstance(saved_routes, dict):
            route_times = {
                str(k): float(v)
                for k, v in saved_routes.items()
                if float(v) <= time.time()
            }

    except FileNotFoundError:
        pass
    except Exception as exc:
        print("State load error:", exc)


def load_markets():
    global markets, assets

    response = session.get(
        BASE_URL + "/api/v3/exchangeInfo",
        timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()

    result = {}
    found_assets = set()

    for item in response.json().get("symbols", []):
        if (
            item.get("status") != "TRADING"
            or not item.get("isSpotTradingAllowed", True)
        ):
            continue

        filters = {
            f["filterType"]: f
            for f in item.get("filters", [])
        }

        lot = filters.get("LOT_SIZE", {})
        market_lot = filters.get("MARKET_LOT_SIZE", {})

        step = float(
            market_lot.get("stepSize", 0)
            or lot.get("stepSize", 0)
        )

        min_qty = float(
            market_lot.get("minQty", 0)
            or lot.get("minQty", 0)
        )

        notional = filters.get("NOTIONAL", {})
        old_notional = filters.get("MIN_NOTIONAL", {})

        min_notional = float(
            notional.get("minNotional")
            or old_notional.get("minNotional", 0)
            or 0
        )

        result[item["symbol"]] = {
            "base": item["baseAsset"],
            "quote": item["quoteAsset"],
            "step": step,
            "min_qty": min_qty,
            "min_notional": min_notional
        }

        found_assets.add(item["baseAsset"])
        found_assets.add(item["quoteAsset"])

    with lock:
        markets = result
        assets = found_assets

    return result


def load_prices():
    global prices

    response = session.get(
        BASE_URL + "/api/v3/ticker/bookTicker",
        timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()

    result = {}

    for item in response.json():
        try:
            bid = float(item["bidPrice"])
            ask = float(item["askPrice"])
            bid_qty = float(item["bidQty"])
            ask_qty = float(item["askQty"])

            if bid > 0 and ask > 0 and bid_qty > 0 and ask_qty > 0:
                result[item["symbol"]] = {
                    "bid": bid,
                    "ask": ask,
                    "bid_qty": bid_qty,
                    "ask_qty": ask_qty
                }

        except (KeyError, ValueError, TypeError):
            continue

    with lock:
        prices = result

    return result


def build_routes(market_data, price_data):
    adjacency = {}

    for symbol, market in market_data.items():
        if symbol not in price_data:
            continue

        base = market["base"]
        quote = market["quote"]

        adjacency.setdefault(base, []).append({
            "to": quote,
            "symbol": symbol,
            "side": "SELL"
        })

        adjacency.setdefault(quote, []).append({
            "to": base,
            "symbol": symbol,
            "side": "BUY"
        })

    routes = []
    seen = set()

    for first in adjacency.get("USDT", []):
        asset_b = first["to"]

        if asset_b == "USDT":
            continue

        for second in adjacency.get(asset_b, []):
            asset_c = second["to"]

            if asset_c in ("USDT", asset_b):
                continue

            for third in adjacency.get(asset_c, []):
                if third["to"] != "USDT":
                    continue

                route = [first, second, third]

                key = tuple(
                    (leg["symbol"], leg["side"])
                    for leg in route
                )

                if key not in seen:
                    seen.add(key)
                    routes.append(route)

    return routes


def execute_leg(amount, leg, market_data, price_data):
    market = market_data.get(leg["symbol"])
    quote = price_data.get(leg["symbol"])

    if not market or not quote or amount <= 0:
        return None

    step = market["step"]
    min_qty = market["min_qty"]
    min_notional = market["min_notional"]

    if leg["side"] == "BUY":
        price = quote["ask"]
        quantity = floor_step(amount / price, step)

        if quantity <= 0 or quantity < min_qty:
            return None

        if quantity > quote["ask_qty"]:
            return None

        cost = quantity * price

        if cost < min_notional or cost > amount:
            return None

        received = quantity * (1 - FEE_RATE)

        return {
            "side": "BUY",
            "symbol": leg["symbol"],
            "price": price,
            "quantity": quantity,
            "input": amount,
            "spent": cost,
            "dust": amount - cost,
            "dust_asset": market["quote"],
            "output": received,
            "fee": quantity * FEE_RATE,
            "fee_asset": market["base"]
        }

    if leg["side"] == "SELL":
        price = quote["bid"]
        quantity = floor_step(amount, step)

        if quantity <= 0 or quantity < min_qty:
            return None

        if quantity > quote["bid_qty"]:
            return None

        notional = quantity * price

        if notional < min_notional:
            return None

        received = notional * (1 - FEE_RATE)

        return {
            "side": "SELL",
            "symbol": leg["symbol"],
            "price": price,
            "quantity": quantity,
            "input": amount,
            "dust": amount - quantity,
            "dust_asset": market["base"],
            "output": received,
            "fee": notional * FEE_RATE,
            "fee_asset": market["quote"]
        }

    return None

def simulate_route(route, market_data, price_data, balance):
    if balance <= 0:
        return None

    amount = balance
    executions = []
    dust_records = []

    for index, leg in enumerate(route):
        result = execute_leg(
            amount, leg, market_data, price_data
        )

        if result is None:
            return None

        executions.append(result)

        if result["dust"] > 0:
            dust_records.append({
                "asset": result["dust_asset"],
                "quantity": result["dust"],
                "leg": index + 1
            })

        amount = result["output"]

    # Only USDT dust is added to the final balance.
    usdt_dust = sum(
        item["quantity"]
        for item in dust_records
        if item["asset"] == "USDT"
    )

    final_amount = amount + usdt_dust
    profit = final_amount - balance

    return {
        "legs": executions,
        "final_amount": final_amount,
        "profit": profit,
        "profit_percent": profit / balance * 100,
        "usdt_dust": usdt_dust,
        "intermediate_dust": [
            item for item in dust_records
            if item["asset"] != "USDT"
        ]
    }


def scan_opportunities(market_data, price_data, balance):
    routes = build_routes(market_data, price_data)
    opportunities = []

    for route in routes:
        result = simulate_route(
            route, market_data, price_data, balance
        )

        if result is None:
            continue

        if result["profit_percent"] < MIN_PROFIT_PERCENT:
            continue

        opportunities.append({
            "route": "USDT -> {} -> {} -> USDT".format(
                route[0]["to"], route[1]["to"]
            ),
            "route_key": "|".join(
                leg["symbol"] + ":" + leg["side"]
                for leg in route
            ),
            "profit_percent": round(
                result["profit_percent"], 5
            ),
            "estimated_profit": round(result["profit"], 8),
            "legs": [
                {
                    "symbol": leg["symbol"],
                    "side": leg["side"]
                }
                for leg in route
            ]
        })

    opportunities.sort(
        key=lambda item: item["profit_percent"],
        reverse=True
    )

    return opportunities[:30]


def record_trade(opportunity, balance):
    global demo_balance, trade_times

    now = time.time()
    key = opportunity["route_key"]

    with lock:
        trade_times = [
            stamp for stamp in trade_times
            if now - stamp < 3600
        ]

        if now - route_times.get(key, 0) < ROUTE_COOLDOWN:
            return False

        if len(trade_times) >= MAX_TRADES_PER_HOUR:
            return False

        if abs(demo_balance - balance) > 1e-8:
            return False

        simulation = simulate_route(
            opportunity["legs"], markets, prices, balance
        )

        if simulation is None:
            return False

        if simulation["profit_percent"] < MIN_PROFIT_PERCENT:
            return False

        if simulation["profit"] <= 0:
            return False

        demo_balance = simulation["final_amount"]

        trade = {
            "time": time.strftime(
                "%Y-%m-%d %H:%M:%S UTC", time.gmtime()
            ),
            "route": opportunity["route"],
            "profit_percent": round(
                simulation["profit_percent"], 5
            ),
            "profit": round(simulation["profit"], 8),
            "starting_balance": round(balance, 8),
            "final_balance": round(demo_balance, 8),
            "usdt_dust": simulation["usdt_dust"],
            "intermediate_dust": simulation["intermediate_dust"],
            "legs": simulation["legs"]
        }

        demo_trades.insert(0, trade)
        del demo_trades[MAX_HISTORY:]

        trade_times.append(now)
        route_times[key] = now

        save_state()

    return True

def background_scanner():
    global last_opportunities
    global last_error, last_update, scanner_status

    while True:
        try:
            market_data = load_markets()
            price_data = load_prices()

            with lock:
                balance = demo_balance

            opportunities = scan_opportunities(
                market_data, price_data, balance
            )

            with lock:
                last_opportunities = opportunities
                last_update = time.time()
                last_error = ""
                scanner_status = "Running"

                if opportunities and demo_balance > 0:
                    record_trade(
                        opportunities[0], demo_balance
                    )

        except Exception as exc:
            with lock:
                last_error = str(exc)
                scanner_status = "Feed Error"

        time.sleep(SCAN_INTERVAL)


def start_scanner():
    global scanner_started, _scanner_lock_handle

    lock_file = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "main7_scanner.lock"
    )

    try:
        _scanner_lock_handle = open(lock_file, "a")

        fcntl.flock(
            _scanner_lock_handle,
            fcntl.LOCK_EX | fcntl.LOCK_NB
        )

    except BlockingIOError:
        _scanner_lock_handle.close()
        _scanner_lock_handle = None
        return

    except Exception as exc:
        print("Scanner lock error:", exc)
        if _scanner_lock_handle:
            _scanner_lock_handle.close()
            _scanner_lock_handle = None
        return

    with lock:
        if scanner_started:
            return

        scanner_started = True

    thread = threading.Thread(
        target=background_scanner,
        daemon=True
    )
    thread.start()

@app.route("/")
def dashboard():
    return render_template_string("""
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Binance Triangular Arbitrage Demo</title>
<style>
body {
    font-family: Arial;
    background: #101827;
    color: white;
    margin: 0;
    padding: 16px;
}
.card {
    background: #1b2940;
    padding: 16px;
    border-radius: 12px;
    margin: 12px 0;
    overflow-wrap: anywhere;
}
.muted {color: #b8c4d8;font-size: 14px;}
.good {color: #72e6a1;}
.bad {color: #ff9b9b;}
button {
    padding: 12px;
    background: #f0b90b;
    border: 0;
    border-radius: 7px;
    font-weight: bold;
}
input {
    padding: 12px;
    width: 120px;
}
table {
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
}
td,th {
    padding: 8px 4px;
    border-bottom: 1px solid #40506a;
    text-align: left;
}
</style>
</head>
<body>
<h2>BINANCE TRIANGULAR ARBITRAGE</h2>

<div class="card">
<strong>DEMO MODE — REAL TRADING OFF</strong>
<p>Status: <span id="status">Starting</span></p>
<p>Markets: <span id="markets">0</span></p>
<p>Prices: <span id="prices">0</span></p>
<p>Available assets: <span id="assets">0</span></p>
<p>Demo balance: $<strong id="balance">100</strong></p>
<p>Demo trades: <span id="count">0</span></p>
<p>Last scan: <span id="updated">Waiting</span></p>
<p class="bad" id="error"></p>
</div>

<div class="card">
<h3>Change Demo Balance</h3>
<input id="amount" type="number" min="0" step="0.01">
<button onclick="changeBalance()">Update</button>
<p id="message" class="muted"></p>
</div>

<div class="card">
<h3>Estimated Opportunities</h3>
<div id="opportunities">Loading...</div>
</div>

<div class="card">
<h3>Automatic Demo BUY / SELL History</h3>
<div id="history">No trades yet.</div>
</div>

<p class="muted">
Paper simulation only. No Binance orders are placed.
Top-of-book simulation does not guarantee real execution.
Intermediate asset dust is recorded but not added to balance.
</p>

<script>
async function refresh() {
    try {
        const response = await fetch("/status", {
            cache: "no-store"
        });

        const d = await response.json();

        document.getElementById("status").textContent = d.status;
        document.getElementById("markets").textContent = d.markets;
        document.getElementById("prices").textContent = d.prices;
        document.getElementById("assets").textContent = d.assets;

        document.getElementById("balance").textContent =
            Number(d.balance).toFixed(4);

        document.getElementById("count").textContent = d.count;

        document.getElementById("updated").textContent =
            d.updated
            ? new Date(d.updated * 1000).toLocaleString()
            : "Waiting";

        document.getElementById("error").textContent =
            d.error || "";

        if (d.opportunities.length) {
            let html = "<table><tr><th>Route</th><th>Profit</th></tr>";

            for (const x of d.opportunities) {
                html += "<tr><td>" + x.route +
                    "</td><td class='good'>" +
                    x.profit_percent + "%</td></tr>";
            }

            document.getElementById("opportunities").innerHTML =
                html + "</table>";
        } else {
            document.getElementById("opportunities").textContent =
                "No qualifying opportunity.";
        }

        if (d.trades.length) {
            let html = "";

            for (const t of d.trades) {
                html += "<div class='card'><b>" + t.route +
                    "</b><p>" + t.time + "</p>";

                for (const leg of t.legs) {
                    html += "<p>" + leg.side + " " + leg.symbol +
                        " | Qty: " + leg.quantity +
                        " | Price: " + leg.price + "</p>";
                }

                html += "<p class='good'>Profit: " + t.profit +
                    " USDT</p><p>Balance: " +
                    t.final_balance + " USDT</p></div>";
            }

            document.getElementById("history").innerHTML = html;
        } else {
            document.getElementById("history").textContent =
                "No completed demo trades yet.";
        }

    } catch(e) {
        document.getElementById("status").textContent =
            "Dashboard error";

        document.getElementById("error").textContent = String(e);
    }
}

async function changeBalance() {
    const amount = Number(
        document.getElementById("amount").value
    );

    if (!Number.isFinite(amount) || amount < 0) {
        document.getElementById("message").textContent =
            "Invalid amount";
        return;
    }

    const response = await fetch("/api/demo/balance", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({balance: amount})
    });

    const data = await response.json();

    document.getElementById("message").textContent =
        data.ok ? "Balance updated." : data.error;

    refresh();
}

refresh();
setInterval(refresh, 10000);
</script>
</body>
</html>
""")


@app.route("/status")
def status():
    with lock:
        return jsonify({
            "status": scanner_status,
            "markets": len(markets),
            "prices": len(prices),
            "assets": len(assets),
            "balance": round(demo_balance, 8),
            "count": len(demo_trades),
            "updated": last_update,
            "error": last_error,
            "opportunities": last_opportunities,
            "trades": demo_trades[:20]
        })


@app.route("/api/demo/balance", methods=["POST"])
def update_balance():
    global demo_balance

    data = request.get_json(silent=True) or {}

    try:
        amount = float(data.get("balance"))

        if (
            not math.isfinite(amount)
            or amount < 0
            or amount > 100000000
        ):
            raise ValueError()

    except (TypeError, ValueError):
        return jsonify({
            "ok": False,
            "error": "Invalid balance"
        }), 400

    with lock:
        demo_balance = amount
        save_state()

    return jsonify({
        "ok": True,
        "balance": demo_balance
    })


@app.route("/api/demo")
def demo():
    with lock:
        return jsonify({
            "mode": "DEMO ONLY",
            "balance": demo_balance,
            "trades": demo_trades
        })


@app.route("/health")
def health():
    return jsonify({
        "ok": True,
        "mode": "DEMO ONLY",
        "scanner": scanner_status
    })


load_state()
start_scanner()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )
