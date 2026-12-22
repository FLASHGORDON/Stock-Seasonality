"""Intraday predictor: a per-stock model that forecasts the day's price path once, before the open, then tracks how far
the real price strays from it. Forecasts, actual prices and errors go in a SQLite database (cache/predictor.db) that
the next morning's model learns from."""
