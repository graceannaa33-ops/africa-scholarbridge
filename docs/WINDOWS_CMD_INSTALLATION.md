# Windows: install, upgrade and run

Use Command Prompt. Run every command in the folder that contains `app.py`. Enter the lines one at a time.

## New installation

```bat
py -3.11 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install --timeout 120 --retries 20 --resume-retries 50 -r requirements.txt
python -c "import rapidocr_onnxruntime, pypdfium2; print('Reader OK')"
python create_admin.py
python app.py
```

- If the install stops because of the internet, run the same line again. It continues where it stopped.
- `create_admin.py` creates the first Super Admin. Nothing shows while you type the password (at least 12 characters).
- No `.env` file is needed on your own computer.

| Page | Address |
|---|---|
| Website | http://127.0.0.1:5000 |
| Staff | http://127.0.0.1:5000/admin/login |
| Version | http://127.0.0.1:5000/version |

Stop with Ctrl+C. Next time only these are needed:

```bat
.venv\Scripts\activate
python app.py
```

## Upgrade and keep your data

1. Stop the old site (Ctrl+C) and extract the new ZIP into a **new** folder. Keep the old folder.
2. Copy your data. Change `OLD` to the path of the old project folder:

```bat
set OLD=C:\path\to\old\ScholarBridge_Production_updated
xcopy "%OLD%\database" database /E /I /H /Y
xcopy "%OLD%\uploads" uploads /E /I /Y
xcopy "%OLD%\static\images\universities" static\images\universities /E /I /Y
xcopy "%OLD%\static\images\providers" static\images\providers /E /I /Y
xcopy "%OLD%\static\images\opportunities" static\images\opportunities /E /I /Y
```

   The last three are needed only if you uploaded pictures in the staff area before v25; "File not found" is fine otherwise.
3. Install as above, without `create_admin.py`, then run `python app.py`. The first start keeps a copy of your database in `database\before-upgrade` and then upgrades it. To only upgrade, run `python database.py`.

## Problems

| Message | Do this |
|---|---|
| `Read timed out` during the install | Run the install line again |
| `DLL load failed` | Install Microsoft Visual C++ Redistributable 2015–2022 (x64) and restart |
| The old design still shows | Press Ctrl+F5 in the browser |
| `Address already in use` | Close the other Command Prompt window that runs the site |
