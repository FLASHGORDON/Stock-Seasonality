"""Background analyst: keeps screening the market and writes up a case when it finds an opportunity.

    evidence.py  which stocks to look at, and everything known about one (signals, filings, balance sheet, news)
    assess.py    the opportunity score: deterministic rules, with a veto for red-flag filings
    writer.py    turns a qualifying case into a short write-up: one Claude call, or a template without a key
    store.py     the cases, kept in cache/opportunities.json
    runner.py    the loop the server runs in a background thread

Screening is all rules and data. Claude is only asked to write, and only for a case that is new or whose evidence
changed, within a daily cap (see writer.py), so a quiet market costs nothing.
"""
