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

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 Binance-Demo-Arbitrage-Scanner"
})

lock = threading.Lock()

markets_cache = []
markets_loaded_at = 0
prices_cache = {}
prices_loaded_at = 0

last_error = ""
last_status = "Starting..."
last_opportunities = []

demo_balance = START_BALANCE
demo_trades = []
last_scan_timestamp = 0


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

        # SELL base at bid
        edges.setdefault(base, []).append(
            (quote, q["bid"], market["symbol"], "SELL")
        )

        # BUY base at ask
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
                    START_BALANCE
                    * r1
                    * r2
                    * r3
                    * ((1 - FEE_RATE) ** 3)
                )

                profit = final_amount - START_BALANCE

                pct = profit / START_BALANCE * 100

                if pct >= MIN_PROFIT_PERCENT:

                    found.append({
                        "route": "USDT → {} → {} → USDT".format(
                            asset_b, asset_c
                        ),
                        "pairs": [s1, s2, s3],
                        "directions": [d1, d2, d3],
                        "profit_percent": round(pct, 5),
                        "estimated_profit_usdt": round(profit, 5),
                        "final_balance_usdt": round(final_amount, 5)
                    })

    found.sort(
        key=lambda x: x["profit_percent"],
        reverse=True
    )

    return found[:30]


def get_scan():

    global last_error
    global last_status
    global last_opportunities
    global last_scan_timestamp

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

    except Exception as exc:

        last_error = str(exc)
        last_status = "Feed Error"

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
        "fee_per_leg_percent": FEE_RATE * 100,
        "minimum_profit_percent": MIN_PROFIT_PERCENT
    }


def add_paper_trade(opportunity):

    global demo_balance

    stake = min(demo_balance, START_BALANCE)

    if stake <= 0:
        return False

    profit = (
        stake
        * opportunity["profit_percent"]
        / 100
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
        "profit_usdt": round(profit, 5),
        "balance_after": round(demo_balance, 5)
    })

    del demo_trades[20:]

    return True


@app.route("/")
def dashboard():

    return render_template_string("""
<!doctype html>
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

h1 {
    font-size: 22px;
}

.muted {
    color: #b8c4d8;
    font-size: 14px;
}

button {
    padding: 12px 18px;
    border: 0;
    border-radius: 8px;
    background: #f0b90b;
    font-weight: bold;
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

.good {
    color: #72e6a1;
}

.bad {
    color: #ff9b9b;
}

</style>

</head>

<body>

<h1>BINANCE ARBITRAGE SCANNER</h1>

<div class="card">

<strong>DEMO MODE ONLY — NO REAL TRADES</strong>

<p class="muted">
Virtual starting balance: $100 USDT
</p>

<p>
Status:
<strong id="status">Checking...</strong>
</p>

<p>
Markets: <span id="markets">0</span>
|
Prices: <span id="prices">0</span>
</p>

<p>
Demo balance: $
<span id="balance">100.00</span>
</p>

<p>
Last price update:
<span id="updated">Waiting...</span>
</p>

<p id="error" class="bad"></p>

<button onclick="scan()">
Refresh scan
</button>

</div>

<div class="card">

<h3>Estimated opportunities</h3>

<div id="results" class="muted">
Loading...
</div>

</div>

<p class="muted">
Estimates only. No order-book depth, slippage,
exchange filters, minimum quantities or execution
delays are simulated. Positive estimates are not
guaranteed executable profits.
</p>

<script>

async function scan() {

    document.getElementById("status").textContent =
        "Checking Binance...";

    try {

        const r = await fetch(
            "/status",
            {cache: "no-store"}
        );

        const d = await r.json();

        document.getElementById("status").textContent =
            d.status;

        document.getElementById("markets").textContent =
            d.markets;

        document.getElementById("prices").textContent =
            d.prices;

        document.getElementById("balance").textContent =
            Number(d.demo_balance || 100).toFixed(2);

        document.getElementById("updated").textContent =
            d.last_price_update
            ? new Date(
                d.last_price_update * 1000
              ).toLocaleString()
            : "Waiting...";

        document.getElementById("error").textContent =
            d.error || "";

        if (d.opportunities && d.opportunities.length) {

            let h =
                "<table><tr>" +
                "<th>Route</th>" +
                "<th>Profit %</th>" +
                "<th>Est. USDT</th>" +
                "</tr>";

            for (const x of d.opportunities) {

                h +=
                    "<tr><td>" +
                    x.route +
                    "<br><span class='muted'>" +
                    x.pairs.join(" / ") +
                    "</span></td><td class='good'>" +
                    x.profit_percent +
                    "%</td><td>" +
                    x.estimated_profit_usdt +
                    "</td></tr>";

            }

            document.getElementById("results").innerHTML =
                h + "</table>";

        } else {

            document.getElementById("results").textContent =
                "No qualifying opportunity at this scan. " +
                "Scanner will keep checking.";

        }

    } catch (e) {

        document.getElementById("status").textContent =
            "Dashboard Error";

        document.getElementById("error").textContent =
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

    with lock:
        return jsonify(get_scan())


@app.route("/api/prices")
def price_table():

    try:

        markets = load_markets()
        prices = load_prices()

        rows = [
            {
                "symbol": m["symbol"],
                "bid": prices[m["symbol"]]["bid"],
                "ask": prices[m["symbol"]]["ask"]
            }
            for m in markets
            if m["symbol"] in prices
        ]

        rows.sort(
            key=lambda x: x["symbol"]
        )

        return jsonify({
            "count": len(rows),
            "updated_at": prices_loaded_at,
            "prices": rows[:200]
        })

    except Exception as exc:

        return jsonify({
            "error": str(exc),
            "prices": []
        }), 503


@app.route("/api/demo")
def demo_history():

    return jsonify({
        "balance": round(demo_balance, 5),
        "starting_balance": START_BALANCE,
        "trades": demo_trades,
        "mode": "DEMO ONLY"
    })


@app.route("/api/paper-trade", methods=["POST"])
def paper_trade():

    payload = request.get_json(silent=True) or {}

    index = payload.get("opportunity_index")

    with lock:

        get_scan()

        if (
            not isinstance(index, int)
            or index < 0
            or index >= len(last_opportunities)
        ):

            return jsonify({
                "ok": False,
                "error": "Opportunity expired; refresh scan."
            }), 400

        if not add_paper_trade(last_opportunities[index]):

            return jsonify({
                "ok": False,
                "error": "Demo balance is zero."
            }), 400

        return jsonify({
            "ok": True,
            "balance": round(demo_balance, 5),
            "trades": demo_trades
        })


@app.route("/api/demo/reset", methods=["POST"])
def reset_demo():

    global demo_balance, demo_trades

    with lock:

        demo_balance = START_BALANCE
        demo_trades = []

    return jsonify({
        "ok": True,
        "balance": demo_balance
    })


@app.route("/health")
def health():

    return jsonify({
        "ok": True,
        "app": "Binance Demo Arbitrage Scanner"
    })


if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )
