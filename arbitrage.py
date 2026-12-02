import time
import json
import urllib.request
from itertools import permutations

START_BALANCE = 100.0
TRADING_FEE = 0.001
MIN_PROFIT_PERCENT = 0.15


class TriangularArbitrage:

    def __init__(self):
        self.books = {}
        self.opportunities = []
        self.last_scan = 0
        self.pairs = {}
        self.load_pairs()

    def load_pairs(self):
        url = "https://data-api.binance.vision/api/v3/exchangeInfo"

        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0"}
            )

            with urllib.request.urlopen(
                request, timeout=15
            ) as response:
                data = json.loads(response.read())

            for item in data["symbols"]:
                if item["status"] != "TRADING":
                    continue

                if not item["isSpotTradingAllowed"]:
                    continue

                symbol = item["symbol"]

                self.pairs[symbol] = {
                    "base": item["baseAsset"],
                    "quote": item["quoteAsset"]
                }

            print("Binance pairs loaded:", len(self.pairs))

        except Exception as error:
            print("Exchange info error:", error)

    def update_book(self, symbol, bid, bid_qty,
                    ask, ask_qty):

        self.books[symbol] = {
            "bid": float(bid),
            "bid_qty": float(bid_qty),
            "ask": float(ask),
            "ask_qty": float(ask_qty),
            "updated": time.time()
        }

    def build_routes(self):

        routes = {}

        for symbol, book in self.books.items():

            pair = self.pairs.get(symbol)

            if not pair:
                continue

            base = pair["base"]
            quote = pair["quote"]

            if book["bid"] <= 0 or book["ask"] <= 0:
                continue

            if book["bid_qty"] <= 0 or book["ask_qty"] <= 0:
                continue

            if time.time() - book["updated"] > 15:
                continue

            routes.setdefault(base, []).append({
                "to": quote,
                "rate": book["bid"] * (1 - TRADING_FEE),
                "capacity": book["bid_qty"],
                "symbol": symbol
            })

            routes.setdefault(quote, []).append({
                "to": base,
                "rate": (1 / book["ask"]) * (1 - TRADING_FEE),
                "capacity": book["ask"] * book["ask_qty"],
                "symbol": symbol
            })

        return routes

    def scan(self):

        routes = self.build_routes()
        results = []

        start_asset = "USDT"

        first_assets = set(
            edge["to"]
            for edge in routes.get(start_asset, [])
        )

        for asset_a, asset_b in permutations(first_assets, 2):

            first = next(
                (e for e in routes.get(start_asset, [])
                 if e["to"] == asset_a), None
            )

            second = next(
                (e for e in routes.get(asset_a, [])
                 if e["to"] == asset_b), None
            )

            third = next(
                (e for e in routes.get(asset_b, [])
                 if e["to"] == start_asset), None
            )

            if not first or not second or not third:
                continue

            if len({
                first["symbol"],
                second["symbol"],
                third["symbol"]
            }) != 3:
                continue

            amount = START_BALANCE
            valid = True

            for step in [first, second, third]:

                if amount > step["capacity"]:
                    valid = False
                    break

                amount *= step["rate"]

            if not valid:
                continue

            profit = amount - START_BALANCE

            profit_percent = (
                profit / START_BALANCE
            ) * 100

            if profit_percent >= MIN_PROFIT_PERCENT:

                results.append({
                    "route": (
                        f"USDT → {asset_a} → "
                        f"{asset_b} → USDT"
                    ),
                    "profit": round(profit, 6),
                    "profit_percent": round(
                        profit_percent, 4
                    ),
                    "final_balance": round(amount, 6),
                    "mode": "DEMO"
                })

        self.last_scan = time.time()

        self.opportunities = sorted(
            results,
            key=lambda x: x["profit_percent"],
            reverse=True
        )

        return self.opportunities


engine = TriangularArbitrage()
