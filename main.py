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

    url = "wss://stream.binance.com:9443/ws/!miniTicker@arr"

    while True:
        try:
            async with websockets.connect(
                url,
                ping_interval=20
            ) as ws:

                market_status["connected"] = True

                while True:
                    data = await ws.recv()
                    tickers = json.loads(data)

                    with lock:
                        for ticker in tickers:
                            symbol = ticker.get("s")

                            if symbol and symbol.endswith("USDT"):
                                prices[symbol] = {
                                    "price": float(ticker["c"]),
                                    "volume": float(ticker["v"])
                                }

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
