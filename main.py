import os
import json
import time
import threading
import asyncio
import requests
import websockets

from flask import Flask, jsonify, render_template_string

app = Flask(__name__)

BASE_URL = "https://data-api.binance.vision"
WS_URL = "wss://data-stream.binance.vision/ws/!bookTicker"

START_BALANCE = 100.0
FEE = 0.001
SCAN_INTERVAL = 1.0

markets = []
prices = {}
opportunities = []

connected = False
last_update = 0
last_scan = 0

lock = threading.Lock()


def load_markets():
    global markets

    response = requests.get(
        BASE_URL + "/api/v3/exchangeInfo",
        timeout=30
    )
    response.raise_for_status()

    data = response.json()

    markets = [
        {
            "symbol": item["symbol"],
            "base": item["baseAsset"],
            "quote": item["quoteAsset"]
        }
        for item in data["symbols"]
        if item["status"] == "TRADING"
        and item["isSpotTradingAllowed"]
    ]

    return len(markets)


def update_price(data):
    global last_update

    symbol = data.get("s")
    if not symbol:
        return

    try:
        price = {
            "bid": float(data["b"]),
            "ask": float(data["a"]),
            "bid_qty": float(data["B"]),
            "ask_qty": float(data["A"])
        }

        with lock:
            prices[symbol] = price
            last_update = time.time()

    except (ValueError, KeyError):
        pass


def get_conversion_rate(source, target):
    """
    Returns how many target units are received
    for one source unit, before fees.
    """

    direct = source + target
    reverse = target + source

    p = prices.get(direct)

    if p and p["bid"] > 0:
        return p["bid"]

    p = prices.get(reverse)

    if p and p["ask"] > 0:
        return 1 / p["ask"]

    return None


def scan_opportunities():
    global opportunities, last_scan

    with lock:
        price_snapshot = dict(prices)

    results = []

    usdt_assets = {
        market["base"]
        for market in markets
        if market["quote"] == "USDT"
    }

    cross_markets = [
        market for market in markets
        if market["base"] in usdt_assets
        and market["quote"] in usdt_assets
        and market["base"] != market["quote"]
    ]

    for market in cross_markets:

        a = market["base"]
        b = market["quote"]

        first_price = price_snapshot.get(a + "USDT")
        third_price = price_snapshot.get(b + "USDT")
        cross_price = price_snapshot.get(market["symbol"])

        if not first_price or not third_price or not cross_price:
            continue

        if min(
            first_price["ask"],
            cross_price["bid"],
            third_price["bid"]
        ) <= 0:
            continue

        amount = START_BALANCE

        # USDT -> A
        coin_a = amount / first_price["ask"]
        coin_a *= (1 - FEE)

        # A -> B
        coin_b = coin_a * cross_price["bid"]
        coin_b *= (1 - FEE)

        # B -> USDT
        final_usdt = coin_b * third_price["bid"]
        final_usdt *= (1 - FEE)

        profit = final_usdt - amount
        percent = (profit / amount) * 100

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

        last_scan = time.time()


async def websocket_loop():
    global connected

    while True:
        try:
            async with websockets.connect(
                WS_URL,
                ping_interval=20,
                ping_timeout=20,
                close_timeout=10
            ) as ws:

                connected = True
                print("Binance live feed connected")

                async for message in ws:
                    data = json.loads(message)

                    if isinstance(data, dict):
                        update_price(data)

                    if time.time() - last_scan >= SCAN_INTERVAL:
                        scan_opportunities()

        except Exception as error:
            connected = False
            print("WebSocket error:", error)
            await asyncio.sleep(5)


def start_feed():
    asyncio.run(websocket_loop())


@app.route("/")
def home():
    return render_template_string("""
    <!DOCTYPE html>
    <html>
    <head>
        <meta name="viewport"
              content="width=device-width, initial-scale=1">
        <title>Binance Arbitrage Scanner</title>

        <style>
            body {
                font-family: Arial;
                background: #111;
                color: white;
                padding: 15px;
            }

            .box {
                background: #222;
                padding: 15px;
                margin: 10px 0;
                border-radius: 10px;
            }

            h2 {
                color: #f0b90b;
            }

            .green {
                color: #00d084;
            }

            .red {
                color: #ff5555;
            }
        </style>
    </head>

    <body>
        <h2>BINANCE ARBITRAGE SCANNER</h2>

        <div class="box">
            <h3>DEMO MODE</h3>
            <p>Starting Balance: $100</p>
            <p id="status">Connecting...</p>
            <p id="prices">Prices loaded: 0</p>
            <p id="markets">Markets: 0</p>
        </div>

        <div class="box">
            <h3>Arbitrage Opportunities</h3>
            <div id="results">Waiting for market data...</div>
        </div>

        <script>
        async function refresh() {
            try {
                const response = await fetch('/api/status');
                const data = await response.json();

                document.getElementById('status').innerText =
                    data.connected
                    ? 'LIVE FEED CONNECTED'
                    : 'FEED DISCONNECTED';

                document.getElementById('prices').innerText =
                    'Prices loaded: ' + data.prices;

                document.getElementById('markets').innerText =
                    'Markets: ' + data.markets;

                const result = await fetch('/api/arbitrage');
                const items = await result.json();

                document.getElementById('results').innerHTML =
                    items.length
                    ? items.map(x =>
                        '<p class="green">' +
                        x.route +
                        '<br>Estimated profit: $' + x.profit +
                        '<br>Estimated return: ' + x.percent + '%' +
                        '<br>Final balance: $' + x.final_balance +
                        '</p>'
                    ).join('')
                    : 'No positive opportunities found.';

            } catch(error) {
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
    try:
        print("Loading Binance markets...")
        print("Markets loaded:", load_markets())

        thread = threading.Thread(
            target=start_feed,
            daemon=True
        )
        thread.start()

        app.run(
            host="0.0.0.0",
            port=int(os.environ.get("PORT", 5000))
        )

    except Exception as error:
        print("Startup error:", error)
