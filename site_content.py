"""Homepage and About information that administrators can edit (v18).

The beneficiary figure is public only after an administrator records which documents support it. The site says
whose figure it is and never presents it as audited.
"""
import json

KEY = "site_content_v18"
DEFAULTS = {
    "founded_year": "2023",
    "statement": ("Established in 2023, Africa ScholarBridge is committed to expanding access to education funding and "
                  "international university opportunities for students across Africa."),
    "beneficiaries": 500000, "beneficiaries_label": "Students Benefited Across Africa",
    "beneficiaries_published": False, "evidence": "", "confirmed_by": "", "confirmed_at": "",
}


def load(db):
    row = db.execute("SELECT value FROM app_settings WHERE key=?", (KEY,)).fetchone()
    try:
        saved = json.loads(row[0]) if row else {}
    except ValueError:
        saved = {}
    content = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}
    if not content["evidence"]:
        content["beneficiaries_published"] = False
    return content


def save(db, content):
    db.execute("""INSERT INTO app_settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
               (KEY, json.dumps({k: content[k] for k in DEFAULTS}, ensure_ascii=False)))


# v25: photographs chosen by staff. The website ships with one banner picture; the other places stay empty until used.
PICTURES_KEY = "site_pictures_v25"
PICTURES = {"hero": "Homepage, top of the page", "campus": "Homepage, introduction", "library": "Homepage, how it works",
            "graduation": "About page"}


def pictures(db):
    """{slot: {"path", "alt"}} for the places that have a photograph."""
    row = db.execute("SELECT value FROM app_settings WHERE key=?", (PICTURES_KEY,)).fetchone()
    try:
        saved = json.loads(row[0]) if row else {}
    except ValueError:
        saved = {}
    return {k: v for k, v in saved.items() if k in PICTURES and isinstance(v, dict) and v.get("path", "").startswith("media/site/")}


def save_picture(db, slot, picture):
    saved = pictures(db)
    saved.pop(slot, None)
    if picture:
        saved[slot] = picture
    db.execute("""INSERT INTO app_settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
               (PICTURES_KEY, json.dumps(saved, ensure_ascii=False)))
