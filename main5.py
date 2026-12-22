import time
import threading
import requests
from flask import Flask, jsonify, render_template_string, request

app = Flask(__name__)

BASE_URL = "https://data-api.binance.vision"
FEE_RATE = 0.001
START_BALANCE = 100.0
MIN_PROFIT_PERCENT = 0.15
REQUEST_TIMEOUT = 15
ROUTE_COOLDOWN = 60
MAX_TRADES_PER_HOUR = 30

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 Binance-Demo-Arbitrage-Scanner"
})

lock = threading.RLock()

markets_cache = []
markets_loaded_at = 0
prices_cache = {}
prices_loaded_at = 0

last_error = ""
last_status = "Starting..."
last_opportunities = []
last_scan_timestamp = 0

demo_balance = START_BALANCE
demo_trades = []
auto_trade_times = []
route_last_traded = {}


def load_markets():
    global markets_cache, markets_loaded_at

    if markets_cache and time.time() - markets_loaded_at < 3600:
        return markets_cache

    response = session.get(
        BASE_URL + "/api/v3/exchangeInfo",
        timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()

    data = response.json()
    result = []

    for item in data.get("symbols", []):
        if (
            item.get("status") == "TRADING"
            and item.get("isSpotTradingAllowed", True)
        ):
            result.append({
                "symbol": item["symbol"],
                "base": item["baseAsset"],
                "quote": item["quoteAsset"]
            })

    markets_cache = result
    markets_loaded_at = time.time()

    return markets_cache


def load_prices():
    global prices_cache, prices_loaded_at

    if prices_cache and time.time() - prices_loaded_at < 5:
        return prices_cache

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

            if bid > 0 and ask > 0:
                result[item["symbol"]] = {
                    "bid": bid,
                    "ask": ask
                }

        except (KeyError, TypeError, ValueError):
            continue

    prices_cache = result
    prices_loaded_at = time.time()

    return prices_cache


def find_opportunities(markets, prices):
    edges = {}

    for market in markets:
        q = prices.get(market["symbol"])

        if not q:
            continue

        base = market["base"]
        quote = market["quote"]

        edges.setdefault(base, []).append(
            (quote, q["bid"], market["symbol"], "SELL")
        )

        edges.setdefault(quote, []).append(
            (base, 1.0 / q["ask"], market["symbol"], "BUY")
        )

    found = []
    seen = set()

    for asset_b, r1, s1, d1 in edges.get("USDT", []):

        for asset_c, r2, s2, d2 in edges.get(asset_b, []):

            if asset_c in ("USDT", asset_b):
                continue

            for asset_end, r3, s3, d3 in edges.get(asset_c, []):

                if asset_end != "USDT":
                    continue

                key = (s1, d1, s2, d2, s3, d3)

                if key in seen:
                    continue

                seen.add(key)

                final_amount = (
                    START_BALANCE * r1 * r2 * r3
                    * ((1 - FEE_RATE) ** 3)
                )

                profit = final_amount - START_BALANCE
                pct = profit / START_BALANCE * 100

                if pct >= MIN_PROFIT_PERCENT:
                    found.append({
                        "route": "USDT -> {} -> {} -> USDT".format(
                            asset_b, asset_c
                        ),
                        "route_key": "|".join(key),
                        "pairs": [s1, s2, s3],
                        "directions": [d1, d2, d3],
                        "profit_percent": round(pct, 5),
                        "estimated_profit_usdt": round(profit, 5)
                    })

    found.sort(
        key=lambda x: x["profit_percent"],
        reverse=True
    )

    return found[:30]


def add_auto_paper_trade(opportunity):
    global demo_balance, auto_trade_times

    now = time.time()

    auto_trade_times = [
        t for t in auto_trade_times
        if now - t < 3600
    ]

    route_key = opportunity["route_key"]

    if now - route_last_traded.get(route_key, 0) < ROUTE_COOLDOWN:
        return False

    if len(auto_trade_times) >= MAX_TRADES_PER_HOUR:
        return False

    if demo_balance <= 0:
        return False

    stake = demo_balance

    profit = (
        stake * opportunity["profit_percent"] / 100
    )

    demo_balance += profit

    demo_trades.insert(0, {
        "time": time.strftime(
            "%Y-%m-%d %H:%M:%S UTC",
            time.gmtime()
        ),
        "route": opportunity["route"],
        "pairs": opportunity["pairs"],
        "profit_percent": opportunity["profit_percent"],
        "stake_usdt": round(stake, 5),
        "profit_usdt": round(profit, 5),
        "balance_after": round(demo_balance, 5)
    })

    del demo_trades[30:]

    auto_trade_times.append(now)
    route_last_traded[route_key] = now

    return True


def get_scan():
    global last_error
    global last_status
    global last_opportunities
    global last_scan_timestamp

    with lock:
        try:
            markets = load_markets()
            prices = load_prices()

            if not markets or not prices:
                raise RuntimeError(
                    "Binance returned no market or ticker data."
                )

            last_opportunities = find_opportunities(
                markets, prices
            )

            last_scan_timestamp = time.time()
            last_error = ""
            last_status = "Running"

            # Best qualifying route only.
            if last_opportunities:
                add_auto_paper_trade(last_opportunities[0])

        except Exception as exc:
            last_error = str(exc)
            last_status = "Feed Error"
            last_opportunities = []

        return {
            "markets": len(markets_cache),
            "prices": len(prices_cache),
            "opportunities": last_opportunities,
            "status": last_status,
            "error": last_error,
            "last_scan": last_scan_timestamp,
            "last_price_update": prices_loaded_at,
            "demo_balance": round(demo_balance, 5),
            "demo_trades": len(demo_trades),
            "recent_trades": demo_trades[:10]
        }


@app.route("/")
def dashboard():
    return render_template_string("""
<!DOCTYPE html>
<html>
<head>
<meta name="viewport"
content="width=device-width,initial-scale=1">

<title>Binance Demo Arbitrage Scanner</title>

<style>
body {
    font-family: Arial;
    background: #101827;
    color: #f4f6fb;
    margin: 0;
    padding: 18px;
}
.card {
    background: #1b2940;
    padding: 16px;
    border-radius: 12px;
    margin: 12px 0;
}
h1 {font-size: 22px;}
.muted {color: #b8c4d8;font-size: 14px;}
button {
    padding: 12px 18px;
    border: 0;
    border-radius: 8px;
    background: #f0b90b;
    font-weight: bold;
}
input {
    padding: 12px;
    width: 130px;
    border-radius: 6px;
    border: 0;
}
table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
}
td, th {
    padding: 9px 5px;
    border-bottom: 1px solid #40506a;
    text-align: left;
}
.good {color: #72e6a1;}
.bad {color: #ff9b9b;}
</style>
</head>

<body>

<h1>BINANCE ARBITRAGE SCANNER</h1>

<div class="card">

<strong>DEMO MODE ONLY — NO REAL TRADES</strong>

<p class="muted">Starting balance is adjustable.</p>

<p>Status: <strong id="status">Checking...</strong></p>

<p>Markets: <span id="markets">0</span></p>

<p>Prices: <span id="prices">0</span></p>

<p>Demo balance: $<strong id="balance">100.00</strong></p>

<p>Demo trades: <span id="tradecount">0</span></p>

<p>Last update: <span id="updated">Waiting...</span></p>

<p id="error" class="bad"></p>

</div>

<div class="card">

<h3>Change Demo Balance</h3>

<input
type="number"
id="newbalance"
min="0"
step="0.01"
placeholder="Enter amount">

<button onclick="updateBalance()">
Update Balance
</button>

<p id="balanceMessage" class="muted"></p>

</div>

<div class="card">

<h3>Estimated Opportunities</h3>

<div id="results" class="muted">
Loading...
</div>

</div>

<div class="card">

<h3>Automatic Demo Trade History</h3>

<div id="history" class="muted">
No simulated trades yet.
</div>

</div>

<p class="muted">
Simulation only. No Binance orders are placed.
Estimated profits are not guaranteed executable profits.
Order-book depth, slippage, exchange filters and execution
delays are not simulated.
</p>

<script>

async function scan() {
    try {
        const r = await fetch("/status", {
            cache: "no-store"
        });

        const d = await r.json();

        document.getElementById("status").textContent =
            d.status;

        document.getElementById("markets").textContent =
            d.markets;

        document.getElementById("prices").textContent =
            d.prices;

        document.getElementById("balance").textContent =
            Number(d.demo_balance).toFixed(2);

        document.getElementById("tradecount").textContent =
            d.demo_trades;

        document.getElementById("updated").textContent =
            d.last_price_update
            ? new Date(
                d.last_price_update * 1000
              ).toLocaleString()
            : "Waiting...";

        document.getElementById("error").textContent =
            d.error || "";

        if (d.opportunities && d.opportunities.length) {

            let h = "<table><tr>" +
                "<th>Route</th>" +
                "<th>Profit %</th>" +
                "<th>Est. USDT</th></tr>";

            for (const x of d.opportunities) {
                h += "<tr><td>" + x.route +
                    "<br>" + x.pairs.join(" / ") +
                    "</td><td class='good'>" +
                    x.profit_percent +
                    "%</td><td>" +
                    x.estimated_profit_usdt +
                    "</td></tr>";
            }

            document.getElementById("results").innerHTML =
                h + "</table>";

        } else {
            document.getElementById("results").textContent =
                "No qualifying opportunity at this scan.";
        }

        if (d.recent_trades && d.recent_trades.length) {

            let h = "<table><tr>" +
                "<th>Time</th><th>Route</th>" +
                "<th>Profit</th><th>Balance</th></tr>";

            for (const t of d.recent_trades) {
                h += "<tr><td>" + t.time +
                    "</td><td>" + t.route +
                    "</td><td class='good'>" +
                    t.profit_usdt +
                    "</td><td>" + t.balance_after +
                    "</td></tr>";
            }

            document.getElementById("history").innerHTML =
                h + "</table>";

        } else {
            document.getElementById("history").textContent =
                "No simulated trades yet.";
        }

    } catch (e) {
        document.getElementById("status").textContent =
            "Dashboard Error";

        document.getElementById("error").textContent =
            String(e);
    }
}


async function updateBalance() {

    const amount = Number(
        document.getElementById("newbalance").value
    );

    if (!Number.isFinite(amount) || amount < 0) {
        document.getElementById("balanceMessage").textContent =
            "Enter a valid amount.";
        return;
    }

    try {
        const r = await fetch("/api/demo/balance", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                balance: amount
            })
        });

        const d = await r.json();

        if (!r.ok) {
            throw new Error(d.error || "Update failed.");
        }

        document.getElementById("balanceMessage").textContent =
            "Demo balance updated successfully.";

        document.getElementById("newbalance").value = "";

        scan();

    } catch (e) {
        document.getElementById("balanceMessage").textContent =
            String(e);
    }
}

scan();
setInterval(scan, 10000);

</script>

</body>
</html>
""")


@app.route("/status")
def status():
    return jsonify(get_scan())


@app.route("/api/demo/balance", methods=["POST"])
def update_demo_balance():
    global demo_balance

    data = request.get_json(silent=True) or {}

    try:
        amount = float(data.get("balance"))

        if amount < 0 or amount > 100000000:
            raise ValueError()

    except (TypeError, ValueError):
        return jsonify({
            "ok": False,
            "error": "Enter a valid balance between 0 and 100000000."
        }), 400

    with lock:
        demo_balance = amount

    return jsonify({
        "ok": True,
        "balance": round(demo_balance, 5)
    })


@app.route("/api/demo")
def demo_history():
    with lock:
        return jsonify({
            "balance": round(demo_balance, 5),
            "starting_balance": START_BALANCE,
            "trades": demo_trades,
            "mode": "DEMO ONLY"
        })


@app.route("/api/demo/reset", methods=["POST"])
def reset_demo():
    global demo_balance, demo_trades
    global auto_trade_times, route_last_traded

    with lock:
        demo_balance = START_BALANCE
        demo_trades = []
        auto_trade_times = []
        route_last_traded = {}

    return jsonify({
        "ok": True,
        "balance": demo_balance
    })


@app.route("/health")
def health():
    return jsonify({
        "ok": True,
        "app": "Binance Demo Arbitrage Scanner",
        "mode": "DEMO ONLY"
    })


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )
