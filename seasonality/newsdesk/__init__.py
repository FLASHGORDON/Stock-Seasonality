"""The news desk: a local model (Ollama) reads every story for the stocks you follow, keeps what's worth knowing under each
ticker with its source, rolls up what brokers did, and answers questions from what it has stored.

    llm.py      the local model: JSON answers only, one at a time, your questions ahead of background reading
    reader.py   one story -> what happened, to which company, and is it worth knowing (checked against the article's text)
    digest.py   two weeks of broker actions -> one line per stock (plain rules; the numbers are already structured)
    answer.py   a brief or an answer about a stock, every sentence tied to its sources
    store.py    cache/news.db
    runner.py   the background loop and what the API calls
"""
