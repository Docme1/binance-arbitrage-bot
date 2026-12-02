import os
import json
import time
import threading
import asyncio
import websockets

from flask import Flask, jsonify, render_template
from arbitrage import engine
app = Flask(__name__)

# Market data storage
prices = {}
market_status = {
    "connected": False,
    "markets": 0,
    "last_update": None
}

lock = threading.Lock()

# Binance LIVE WebSocket
async def binance_stream():

        url = "wss://data-stream.binance.vision/ws/!bookTicker"

    while True:
        try:
            async with websockets.connect(
                url,
                ping_interval=20
            ) as ws:

                market_status["connected"] = True

                while True:
                    data = await ws.recv()
                    ticker = json.loads(data)

                    symbol = ticker.get("s")

                    if not symbol:
                        continue

                    bid = float(ticker["b"])
                    bid_qty = float(ticker["B"])
                    ask = float(ticker["a"])
                    ask_qty = float(ticker["A"])

                    with lock:
                        prices[symbol] = {
                            "price": (bid + ask) / 2,
                            "volume": bid_qty
                        }

                        engine.update_book(
                            symbol,
                            bid,
                            bid_qty,
                            ask,
                            ask_qty
                        )

                        market_status["markets"] = len(prices)
                        market_status["last_update"] = time.time()

        except Exception as e:
            market_status["connected"] = False
            print("WebSocket error:", e)
            await asyncio.sleep(5)


# Background connection
def start_market_data():
    asyncio.run(binance_stream())


# Dashboard
@app.route("/")
def dashboard():
    return render_template("index.html")


# Market status API
@app.route("/api/status")
def status():
    return jsonify(market_status)


# Live prices API
@app.route("/api/prices")
def get_prices():
    with lock:
        return jsonify(prices)
@app.route("/api/arbitrage")
def arbitrage_scan():
    opportunities = engine.scan()

    return jsonify({
        "mode": "DEMO",
        "scanned_markets": len(engine.books),
        "opportunities": opportunities
    })

# Health check
@app.route("/health")
def health():
    return jsonify({"status": "running"})


if __name__ == "__main__":

    thread = threading.Thread(
        target=start_market_data,
        daemon=True
    )

    thread.start()

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
