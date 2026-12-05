import requests

url = "https://data-api.binance.vision/api/v3/ticker/bookTicker?symbol=BTCUSDT"

try:
    r = requests.get(url, timeout=20)
    print("STATUS:", r.status_code)
    print("RESULT:", r.text)
except Exception as e:
    print("ERROR:", e)
