import time
from itertools import permutations

# DEMO SETTINGS
START_BALANCE = 100.0
TRADING_FEE = 0.001
MIN_PROFIT_PERCENT = 0.15


class TriangularArbitrage:

    def __init__(self):
        self.books = {}
        self.opportunities = []
        self.scanned = 0
        self.last_scan = 0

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

            # BASE and QUOTE assets
            assets = [
                "USDT", "BTC", "ETH", "BNB",
                "FDUSD", "USDC", "XRP",
                "SOL", "TRX", "ADA", "DOGE"
            ]

            for quote in assets:

                if symbol.endswith(quote):
                    base = symbol[:-len(quote)]

                    if not base or base not in assets:
                        continue

                    if book["bid"] <= 0 or book["ask"] <= 0:
                        continue

                    if book["bid_qty"] <= 0 or book["ask_qty"] <= 0:
                        continue

                    routes.setdefault(base, []).append({
                        "to": quote,
                        "rate": book["bid"] * (1 - TRADING_FEE),
                        "capacity": book["bid_qty"],
                        "symbol": symbol,
                        "side": "SELL"
                    })

                    routes.setdefault(quote, []).append({
                        "to": base,
                        "rate": (1 / book["ask"]) * (1 - TRADING_FEE),
                        "capacity": book["ask_qty"] * book["ask"],
                        "symbol": symbol,
                        "side": "BUY"
                    })

        return routes

    def scan(self):

        routes = self.build_routes()
        results = []

        start_asset = "USDT"

        first_assets = set(
            edge["to"] for edge in routes.get(start_asset, [])
        )

        for asset_a, asset_b in permutations(first_assets, 2):

            first = next(
                (e for e in routes.get(start_asset, [])
                 if e["to"] == asset_a), None
            )

            if not first:
                continue

            second = next(
                (e for e in routes.get(asset_a, [])
                 if e["to"] == asset_b), None
            )

            if not second:
                continue

            third = next(
                (e for e in routes.get(asset_b, [])
                 if e["to"] == start_asset), None
            )

            if not third:
                continue

            amount = START_BALANCE
            valid = True
            steps = [first, second, third]

            for step in steps:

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

        self.scanned += 1
        self.last_scan = time.time()

        self.opportunities = sorted(
            results,
            key=lambda x: x["profit_percent"],
            reverse=True
        )

        return self.opportunities


engine = TriangularArbitrage()
