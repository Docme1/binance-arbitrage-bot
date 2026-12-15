import threading
import time
import requests
from flask import Flask, jsonify

app = Flask(__name__)

BASE_URL = "https://data-api.binance.vision"
FEE = 0.001
START_BALANCE = 100.0
REFRESH_SECONDS = 5

prices = {}
opportunities = []
status = "Starting..."
lock = threading.Lock()
started = False
session = requests.Session()


def fetch_exchange_markets():
    response = session.get(
        BASE_URL + "/api/v3/exchangeInfo",
        timeout=20
    )
    response.raise_for_status()

    info = response.json()
    markets = {}

    for item in info.get("symbols", []):
        if item.get("status") != "TRADING":
            continue

        if item.get("isSpotTradingAllowed") is False:
            continue

        symbol = item.get("symbol")
        base = item.get("baseAsset")
        quote = item.get("quoteAsset")

        if symbol and base and quote:
            markets[symbol] = (base, quote)

    return markets


def calculate_opportunities(price_data, market_symbols):
    edges = {}

    for symbol, (base, quote) in market_symbols.items():
        ticker = price_data.get(symbol)

        if not ticker:
            continue

        bid = ticker["bid"]
        ask = ticker["ask"]

        if bid <= 0 or ask <= 0:
            continue

        edges.setdefault(base, []).append((quote, bid))
        edges.setdefault(quote, []).append((base, 1.0 / ask))

    results = []

    for asset_a, rate_1 in edges.get("USDT", []):
        if asset_a == "USDT":
            continue

        for asset_b, rate_2 in edges.get(asset_a, []):
            if asset_b in ("USDT", asset_a):
                continue

            for asset_c, rate_3 in edges.get(asset_b, []):
                if asset_c != "USDT":
                    continue

                final_amount = rate_1 * rate_2 * rate_3
                final_amount *= (1.0 - FEE) ** 3

                profit_pct = (final_amount - 1.0) * 100.0

                if profit_pct > 0:
                    results.append({
                        "route": (
                            "USDT -> " + asset_a +
                            " -> " + asset_b + " -> USDT"
                        ),
                        "profit": round(profit_pct, 5),
                        "demo_result": round(
                            START_BALANCE * final_amount, 4
                        )
                    })

    results.sort(
        key=lambda item: item["profit"],
        reverse=True
    )

    return results[:20]


def fetch_prices():
    global prices, opportunities, status

    try:
        market_symbols = fetch_exchange_markets()

        with lock:
            status = "Market list loaded; waiting for prices..."

        while True:
            response = session.get(
                BASE_URL + "/api/v3/ticker/bookTicker",
                timeout=20
            )

            response.raise_for_status()
            data = response.json()

            new_prices = {}

            for item in data:
                symbol = item.get("symbol")

                try:
                    bid = float(item.get("bidPrice", 0))
                    ask = float(item.get("askPrice", 0))
                except (TypeError, ValueError):
                    continue

                if bid > 0 and ask > 0 and symbol:
                    new_prices[symbol] = {
                        "bid": bid,
                        "ask": ask
                    }

            new_opportunities = calculate_opportunities(
                new_prices,
                market_symbols
            )

            with lock:
                prices = new_prices
                opportunities = new_opportunities
                status = "Live REST feed connected"

            time.sleep(REFRESH_SECONDS)

    except Exception as error:
        with lock:
            status = "Feed error: " + str(error)


@app.route("/")
def dashboard():
    with lock:
        current_status = status
        current_prices = len(prices)
        results = list(opportunities)

    rows = ""

    for item in results:
        rows += (
            "<tr><td>" + item["route"] + "</td>"
            "<td>" + str(item["profit"]) + "%</td>"
            "<td>$" + str(item["demo_result"]) + "</td></tr>"
        )

    return """
    <!doctype html>
    <html>
    <head>
    <meta http-equiv="refresh" content="10">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Binance Arbitrage Demo</title>
    <style>
    body {
        font-family: Arial, sans-serif;
        background: #101820;
        color: white;
        padding: 20px;
    }
    table {
        width: 100%;
        border-collapse: collapse;
        overflow-wrap: anywhere;
    }
    td, th {
        padding: 10px;
        border-bottom: 1px solid #555;
        text-align: left;
    }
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
    <tr>
    <th>Route</th>
    <th>Estimated return</th>
    <th>Demo result</th>
    </tr>
    """ + rows + """
    </table>
    <p>Estimates only. Not executable trading signals.
    Fees are estimated; liquidity, slippage, precision
    and minimum-order rules are not simulated.</p>
    </body>
    </html>
    """


@app.route("/status")
def get_status():
    with lock:
        return jsonify({
            "status": status,
            "markets": len(prices),
            "opportunities": list(opportunities)
        })


def start_feed():
    global started

    with lock:
        if started:
            return
        started = True

    threading.Thread(
        target=fetch_prices,
        daemon=True
    ).start()


start_feed()


if __name__ == "__main__":
    app.run()
