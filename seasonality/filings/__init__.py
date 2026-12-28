"""A year of each followed company's SEC filings, read into a database the news desk answers questions from.

    parse.py     one filed document -> passages of plain text with their section; Forms 3/4/5 and 144 -> a sentence and trades
    store.py     cache/filings.db: companies, filings, passages with a full-text index, insider trades
    retrieve.py  the few passages that bear on a question, because a year of filings is far more than the model can read
    runner.py    the background loop that keeps the year up to date, and what the API calls
"""
