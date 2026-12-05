import os
import time
import threading
import requests

from flask import Flask, jsonify, render_template_string

app = Flask(__name__)

BASE_URL = "https://data-api.binance.vision"

START_BALANCE = 100.0
FEE = 0.001
SCAN_INTERVAL = 2

markets = []
prices = {}
opportunities = []

connected = False
last_update = 0

lock = threading.Lock()


def load_markets():
    global markets

    r = requests.get(
        BASE_URL + "/api/v3/exchangeInfo",
        timeout=30
    )
    r.raise_for_status()

    data = r.json()

    markets = [
        {
            "symbol": x["symbol"],
            "base": x["baseAsset"],
            "quote": x["quoteAsset"]
        }
        for x in data["symbols"]
        if x["status"] == "TRADING"
        and x["isSpotTradingAllowed"]
    ]

    return len(markets)


def fetch_prices():
    global prices, connected, last_update

    while True:
        try:
            r = requests.get(
                BASE_URL + "/api/v3/ticker/bookTicker",
                timeout=30
            )
            r.raise_for_status()

            data = r.json()
            new_prices = {}

            for item in data:
                symbol = item["symbol"]

                new_prices[symbol] = {
                    "bid": float(item["bidPrice"]),
                    "ask": float(item["askPrice"]),
                    "bid_qty": float(item["bidQty"]),
                    "ask_qty": float(item["askQty"])
                }

            with lock:
                prices = new_prices
                connected = True
                last_update = time.time()

            scan_opportunities()

            print("Prices updated:", len(new_prices))

        except Exception as error:
            connected = False
            print("REST Feed Error:", error)

        time.sleep(SCAN_INTERVAL)


def scan_opportunities():
    global opportunities

    with lock:
        snapshot = dict(prices)

    usdt_assets = {
        m["base"]
        for m in markets
        if m["quote"] == "USDT"
    }

    results = []

    for market in markets:

        a = market["base"]
        b = market["quote"]

        if a not in usdt_assets or b not in usdt_assets:
            continue

        first = snapshot.get(a + "USDT")
        cross = snapshot.get(market["symbol"])
        third = snapshot.get(b + "USDT")

        if not first or not cross or not third:
            continue

        if min(first["ask"], cross["bid"], third["bid"]) <= 0:
            continue

        coin_a = START_BALANCE / first["ask"]
        coin_a *= (1 - FEE)

        coin_b = coin_a * cross["bid"]
        coin_b *= (1 - FEE)

        final_usdt = coin_b * third["bid"]
        final_usdt *= (1 - FEE)

        profit = final_usdt - START_BALANCE
        percent = profit / START_BALANCE * 100

        if profit > 0:
            results.append({
                "route": f"USDT -> {a} -> {b} -> USDT",
                "profit": round(profit, 6),
                "percent": round(percent, 5),
                "final_balance": round(final_usdt, 6)
            })

    with lock:
        opportunities = sorted(
            results,
            key=lambda x: x["profit"],
            reverse=True
        )[:20]


@app.route("/")
def home():
    return render_template_string("""
    <html>
    <head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Binance Arbitrage Scanner</title>
    <style>
    body {
        background:#111;
        color:white;
        font-family:Arial;
        padding:15px;
    }
    .box {
        background:#222;
        padding:15px;
        margin:10px 0;
        border-radius:10px;
    }
    h2 {color:#f0b90b;}
    .green {color:#00d084;}
    </style>
    </head>

    <body>
    <h2>BINANCE ARBITRAGE SCANNER</h2>

    <div class="box">
    <h3>DEMO MODE</h3>
    <p>Starting Balance: $100</p>
    <p id="status">Connecting...</p>
    <p id="prices">Prices: 0</p>
    <p id="markets">Markets: 0</p>
    </div>

    <div class="box">
    <h3>Arbitrage Opportunities</h3>
    <div id="results">Waiting for data...</div>
    </div>

    <script>
    async function refresh() {
        try {
            let r = await fetch('/api/status');
            let d = await r.json();

            document.getElementById('status').innerText =
                d.connected ? 'LIVE FEED CONNECTED' : 'FEED DISCONNECTED';

            document.getElementById('prices').innerText =
                'Prices: ' + d.prices;

            document.getElementById('markets').innerText =
                'Markets: ' + d.markets;

            let response = await fetch('/api/arbitrage');
            let items = await response.json();

            document.getElementById('results').innerHTML =
                items.length
                ? items.map(x =>
                    '<p class="green">' +
                    x.route +
                    '<br>Estimated profit: $' + x.profit +
                    '<br>Return: ' + x.percent + '%' +
                    '<br>Final balance: $' + x.final_balance +
                    '</p>'
                ).join('')
                : 'No positive opportunities found.';

        } catch(e) {
            document.getElementById('status').innerText =
                'Dashboard connection error';
        }
    }

    setInterval(refresh, 2000);
    refresh();
    </script>
    </body>
    </html>
    """)


@app.route("/api/status")
def status():
    with lock:
        return jsonify({
            "connected": connected,
            "prices": len(prices),
            "markets": len(markets),
            "last_update": last_update
        })


@app.route("/api/arbitrage")
def arbitrage():
    with lock:
        return jsonify(opportunities)


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":

    print("Loading Binance markets...")
    print("Markets loaded:", load_markets())

    thread = threading.Thread(
        target=fetch_prices,
        daemon=True
    )
    thread.start()

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000))
    )
