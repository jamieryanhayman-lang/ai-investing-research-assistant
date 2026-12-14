# portfolio_config.example.py
# Copy this file to portfolio_config.py and replace the example values with your own portfolio.
# portfolio_config.py is listed in .gitignore, so your real holdings never reach GitHub.

# Tickers whose news is easier to find under a US-listed counterpart (leave empty if you don't need it).
news_ticker_map = {
    # "1211.HK": "BYDDY",
}

# What each company is. Each stock appears exactly once, so these add up to 100%.
sectors = {
    "Technology": ["AAPL", "MSFT"],
    "Healthcare": ["JNJ"],
}

# What tends to move together. Stocks can be in several themes, so these overlap.
themes = {
    "Big tech": ["AAPL", "MSFT"],
}

# A sentence telling the model about holdings that are NOT in transactions.csv (use "" if there are none).
NOT_SHOWN_NOTE = ""

# Realized profit from before your ledger starts, in EUR.
REALIZED_BEFORE_LEDGER = 0.0
