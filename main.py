import os

# Binance Arbitrage Bot

BOT_MODE = "DEMO"
STARTING_BALANCE = 100.00

balance = STARTING_BALANCE
total_trades = 0
winning_trades = 0
losing_trades = 0

def bot_status():
    print("BINANCE ARBITRAGE BOT")
    print("---------------------")
    print("Mode:", BOT_MODE)
    print("Balance: $", balance)
    print("Total Trades:", total_trades)
    print("Winning Trades:", winning_trades)
    print("Losing Trades:", losing_trades)
    print("Status: Ready")

if __name__ == "__main__":
    bot_status()
