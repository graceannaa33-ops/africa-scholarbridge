"""Loaded automatically by ``gunicorn wsgi:app``.

One worker with twelve threads: SQLite and the login limits work with several workers too, but one worker keeps memory
free for the passport and visa reader, and the daily backup then runs once.
"""
import small_memory

small_memory.return_unused()  # freed memory goes back to the system, which the document reader needs

workers = 1
worker_class = "gthread"
threads = 12             # at most 5 of them can be busy with document scans (reading_queue.py)
timeout = 120            # reading a scanned passport can take up to a minute
graceful_timeout = 30
keepalive = 5
max_requests = 2000      # a fresh worker now and then keeps memory use flat
max_requests_jitter = 200
accesslog = None         # addresses can contain one-time password reset links, so they are not logged
errorlog = "-"
