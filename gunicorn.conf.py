"""
gunicorn.conf.py - loaded automatically by `gunicorn wsgi:app` (Render's
start command). Sized for Render's 512 MB / 0.5 CPU instance.

* workers = 1
* threads = 8
* timeout = 120
* graceful_timeout = 30
"""
workers = 1
worker_class = "gthread"
threads = 8
timeout = 120
graceful_timeout = 30
