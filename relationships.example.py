# relationships.example.py
# Copy this file to relationships.py and write one short line per holding.
# The news filter reads these lines to recognise INDIRECT news (a supplier, a rival, a regulator).
# Keep each line short: every word is sent to the model on every run. relationships.py is in .gitignore.

portfolio_map = {
    "AAPL": "Apple (iPhone, services). Rivals: Samsung, Google. Depends on: TSMC, Foxconn. Sells to: consumers. Watch: China sales, App Store regulation, tariffs.",
    "MSFT": "Microsoft (Azure cloud, Office, AI). Rivals: Amazon AWS, Google Cloud. Depends on: Nvidia chips, OpenAI. Sells to: businesses. Watch: cloud growth, AI spending, antitrust.",
    "JNJ": "Johnson & Johnson (pharmaceuticals, medical devices). Rivals: Pfizer, Merck. Depends on: patents, FDA approvals. Watch: drug trial results, lawsuits, patent expiries.",
}
