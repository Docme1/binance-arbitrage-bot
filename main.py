import requests
import threading
import time
from flask import Flask, jsonify

app = Flask(__name__)

API = "https://data-api.binance.vision"
FEE = 0.001
START_BALANCE = 100.0

prices = {}
opportunities = []
status = "Starting..."
lock = threading.Lock()
started = False


def fetch_prices():
    global prices, status

    while True:
        try:
            response = requests.get(
                API + "/api/v3/ticker/bookTicker",
                timeout=20
            )
            response.raise_for_status()

            data = response.json()
            new_prices = {}

            for item in data:
                symbol = item["symbol"]

                try:
                    bid = float(item["bidPrice"])
                    ask = float(item["askPrice"])

                    if bid > 0 and ask > 0:
                        new_prices[symbol] = {
                            "bid": bid,
                            "ask": ask
                        }
                except (ValueError, KeyError):
                    continue

            with lock:
                prices = new_prices
                status = "Live REST feed connected"

            scan_opportunities()

        except Exception as error:
            with lock:
                status = "Feed error: " + str(error)

        time.sleep(5)


def scan_opportunities():
    global opportunities

    with lock:
        market_data = prices.copy()

    markets = {}

    for symbol, data in market_data.items():
        if symbol.endswith("USDT"):
            base = symbol[:-4]
            markets[(base, "USDT")] = data

        elif symbol.startswith("USDT"):
            quote = symbol[4:]
            markets[("USDT", quote)] = data

    currencies = set()

    for base, quote in markets:
        currencies.add(base)
        currencies.add(quote)

    results = []

    def rate(source, target, amount):
        direct = markets.get((source, target))

        if direct:
            return amount * direct["bid"]

        reverse = markets.get((target, source))

        if reverse:
            return amount / reverse["ask"]

        return None

    for a in currencies:
        if a == "USDT":
            continue

        for b in currencies:
            if b in ("USDT", a):
                continue

            first = rate("USDT", a, 1)

            if first is None:
                continue

            second = rate(a, b, first)

            if second is None:
                continue

            third = rate(b, "USDT", second)

            if third is None:
                continue

            final_amount = third * ((1 - FEE) ** 3)
            profit = (final_amount - 1) * 100

            if profit > 0:
                results.append({
                    "route": "USDT → " + a + " → " + b + " → USDT",
                    "profit": round(profit, 4),
                    "demo_result": round(
                        START_BALANCE * (1 + profit / 100), 4
                    )
                })

    results.sort(key=lambda x: x["profit"], reverse=True)

    with lock:
        opportunities = results[:20]


@app.route("/")
def dashboard():
    with lock:
        current_status = status
        current_prices = len(prices)
        results = opportunities.copy()

    rows = ""

    for item in results:
        rows += (
            "<tr><td>" + item["route"] + "</td>"
            "<td>" + str(item["profit"]) + "%</td>"
            "<td>$" + str(item["demo_result"]) + "</td></tr>"
        )

    return """
    <html>
    <head>
    <meta http-equiv="refresh" content="10">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Binance Arbitrage Demo</title>
    <style>
    body {font-family:Arial;background:#101820;color:white;padding:20px}
    table {width:100%;border-collapse:collapse}
    td,th {padding:10px;border-bottom:1px solid #555;text-align:left}
    </style>
    </head>
    <body>
    <h2>Binance Arbitrage Dashboard</h2>
    <h3>Mode: DEMO ONLY</h3>
    <p>Status: """ + current_status + """</p>
    <p>Markets loaded: """ + str(current_prices) + """</p>
    <p>Virtual balance: $100</p>
    <h3>Detected opportunities</h3>
    <table>
    <tr><th>Route</th><th>Estimated return</th><th>Demo result</th></tr>
    """ + rows + """
    </table>
    <p>Estimates only. Not executable trading signals.</p>
    </body>
    </html>
    """


@app.route("/status")
def get_status():
    with lock:
        return jsonify({
            "status": status,
            "markets": len(prices),
            "opportunities": opportunities
        })


def start_feed():
    global started

    if not started:
        started = True
        thread = threading.Thread(
            target=fetch_prices,
            daemon=True
        )
        thread.start()


start_feed()


if __name__ == "__main__":
    app.run()
