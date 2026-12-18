# Backups and recovery

From v27 a backup is one encrypted `.asb` file with the database and all uploads. It is read back and compared, file by file, before it counts as a backup.

## The key

A backup cannot be opened without its key, by anyone. **Keep the key and the backups in different places.**

| Where | Key |
|---|---|
| Live site | `BACKUP_ENCRYPTION_KEY`. Make it with `python backup_crypto.py new-key`, set it in Render and save it in a password manager |
| Live site without that setting | Worked out from `BANK_DATA_ENCRYPTION_KEY`. Backups are still encrypted, but one lost key then loses both |
| Your own computer | A key file, `.africa-scholarbridge\backup.key` in your user folder. Copy it to a second safe place |

To open a backup on another computer, set `BACKUP_ENCRYPTION_KEY` to the same key first (Windows: `set BACKUP_ENCRYPTION_KEY=...`). After changing the key, keep the old one for as long as you keep backups made with it. **Also keep `BANK_DATA_ENCRYPTION_KEY`:** on a live site it is not in the backup, and bank numbers and two-step logins cannot be read without it.

## Make a backup

```bat
python backup_data.py
python backup_data.py D:\ASB-backups --keep 30
```

Safe while the site runs. With `AUTO_BACKUP=1` the live site makes one a day in `BACKUP_DIR` and keeps the newest three. A Super Admin can also use Administration > Settings > **Backups**.

## Keep a copy somewhere else, every week

The backups are on the same disk as the site. Settings > Backups > **Download** (asks for your password, and is written in the audit log). Put the file on a computer, an external disk or private cloud storage that is not connected to the Render account. This is done by hand: no automatic off-site copy is set up, because that needs a storage account of yours.

## Check a backup

```bat
python backup_data.py --verify FILE.asb
python restore_data.py FILE.asb --test
```

`--verify` opens it and compares every file. `--test` restores everything into a temporary folder, counts the records, looks for missing uploads and checks whether bank details can be read with the keys you have. Neither touches the live data. Do the second one every three months.

## Restore

1. Stop the site (your computer: Ctrl+C). On Render, choose a quiet moment.
2. `python restore_data.py FILE.asb` checks the backup and says what would be replaced. Nothing changes.
3. `python restore_data.py FILE.asb --yes` restores it.
4. Start or restart the site. Open `/healthz`, log in, and open one document.

Nothing is deleted. The replaced database and uploads stay beside the restored ones with the ending `.replaced-DATE`. They hold private data and use space: remove them when you are sure.

## Older .zip backups

Backups made before v27 are **not encrypted**. They still work with `restore_data.py`, and no program deletes them. `python backup_data.py --encrypt-old` makes an encrypted copy of each (`.asbx`). Delete the `.zip` files yourself when you have checked the copies.

## Before an upgrade

The first start of a new release copies the database to `before-upgrade` next to it. To go back: stop the site, put the earlier code back, and copy that file over the database. An upgrade does not change uploads. This copy is as private as the database itself.

## When something is wrong

| Message | What to do |
|---|---|
| "needs another key" | Set `BACKUP_ENCRYPTION_KEY` to the key used when it was made. The fingerprint helps to find it |
| "damaged or was cut off" | Nothing was changed. Use another copy |
| "not enough free space" | Make the disk larger, or remove old `.replaced-` files after checking them |
