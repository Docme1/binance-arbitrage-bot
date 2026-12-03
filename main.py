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

DEMO_BALANCE = 100.0
FEE = 0.001

prices = {}
markets = []
opportunities = []
last_update = 0
connected = False


def load_markets():
    global markets

    response = requests.get(
        BASE_URL + "/api/v3/exchangeInfo",
        timeout=20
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
        and item["quoteAsset"] == "USDT"
        or (
            item["status"] == "TRADING"
            and item["baseAsset"] == "USDT"
        )
    ]

    return len(markets)


def update_price(data):
    global last_update

    symbol = data.get("s")
    if not symbol:
        return

    prices[symbol] = {
        "bid": float(data.get("b", 0)),
        "ask": float(data.get("a", 0)),
        "bid_qty": float(data.get("B", 0)),
        "ask_qty": float(data.get("A", 0))
    }

    last_update = time.time()


def scan_opportunities():
    global opportunities

    results = []
    usdt_pairs = {
        market["base"]: market["symbol"]
        for market in markets
        if market["quote"] == "USDT"
    }

    for market in markets:
        a = market["base"]
        b = market["quote"]

        if b == "USDT" or a == "USDT":
            continue

        first = usdt_pairs.get(a)
        third = usdt_pairs.get(b)

        if not first or not third:
            continue

        if (
            first not in prices
            or market["symbol"] not in prices
            or third not in prices
        ):
            continue

        p1 = prices[first]
        p2 = prices[market["symbol"]]
        p3 = prices[third]

        if min(p1["ask"], p2["bid"], p3["bid"]) <= 0:
            continue

        amount = DEMO_BALANCE

        coin_a = amount / p1["ask"]
        coin_a *= (1 - FEE)

        coin_b = coin_a * p2["bid"]
        coin_b *= (1 - FEE)

        final_usdt = coin_b * p3["bid"]
        final_usdt *= (1 - FEE)

        profit = final_usdt - amount
        percent = (profit / amount) * 100

        if profit > 0:
            results.append({
                "route": f"USDT → {a} → {b} → USDT",
                "profit": round(profit, 4),
                "percent": round(percent, 4),
                "final_balance": round(final_usdt, 4)
            })

    opportunities = sorted(
        results,
        key=lambda x: x["profit"],
        reverse=True
    )[:20]


async def websocket_loop():
    global connected

    while True:
        try:
            async with websockets.connect(
                WS_URL,
                ping_interval=20
            ) as ws:

                connected = True

                async for message in ws:
                    data = json.loads(message)
                    update_price(data)

                    if len(prices) % 20 == 0:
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
    <html>
    <head>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Binance Arbitrage Scanner</title>
        <style>
            body {font-family:Arial; background:#111; color:white; padding:15px}
            .box {background:#222; padding:15px; margin:10px 0; border-radius:10px}
            h2 {color:#f0b90b}
            .green {color:#00d084}
        </style>
    </head>
    <body>
        <h2>BINANCE ARBITRAGE SCANNER</h2>
        <div class="box">
            <h3>DEMO MODE</h3>
            <p>Starting Balance: $100</p>
            <p id="status">Connecting...</p>
            <p id="prices">Prices loaded: 0</p>
        </div>
        <div class="box">
            <h3>Arbitrage Opportunities</h3>
            <div id="results">Waiting for market data...</div>
        </div>
        <script>
        async function refresh() {
            try {
                let r = await fetch('/api/status');
                let d = await r.json();

                document.getElementById('status').innerText =
                    d.connected ? 'LIVE FEED CONNECTED' : 'FEED DISCONNECTED';

                document.getElementById('prices').innerText =
                    'Prices loaded: ' + d.prices;

                let a = await fetch('/api/arbitrage');
                let opportunities = await a.json();

                document.getElementById('results').innerHTML =
                    opportunities.length
                    ? opportunities.map(x =>
                        '<p class="green">' + x.route +
                        '<br>Profit: $' + x.profit +
                        ' (' + x.percent + '%)</p>'
                      ).join('')
                    : 'No positive opportunities found.';
            } catch(e) {
                document.getElementById('status').innerText = 'Error';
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
    return jsonify({
        "connected": connected,
        "prices": len(prices),
        "markets": len(markets),
        "last_update": last_update
    })


@app.route("/api/arbitrage")
def arbitrage():
    scan_opportunities()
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
