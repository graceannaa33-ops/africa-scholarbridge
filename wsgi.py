"""
wsgi.py - production entry point.

Render / any WSGI server:
    gunicorn wsgi:app

Importing app.py creates/upgrades the database (DATABASE_PATH) and the
upload folders (UPLOAD_ROOT) automatically; no separate setup step is
needed for the schema. Create the administrator once with:
    python create_admin.py
"""
import os

from app import app  # noqa: F401

if os.environ.get("AUTO_BACKUP") == "1":
    import backup_data
    backup_data.run_daily(app.logger)

import database  # noqa: E402
import outbox  # noqa: E402
from app import _queue_email  # noqa: E402

if not app.testing and os.environ.get("EMAIL_RECOVERY", "1") == "1":
    outbox.run_recovery(database.get_db, _queue_email, app.logger)

if __name__ == "__main__":
    app.run()
