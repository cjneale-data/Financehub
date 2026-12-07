"""Encrypted backups of the database.

- Consistent snapshot via SQLite's online backup API (safe while the dashboard is open)
- gzip + Fernet (AES-128-CBC + HMAC) encryption; key lives in your OS keychain (Windows Credential Manager / macOS Keychain)
- IMPORTANT: copy the key into your password manager once, or backups die with this PC:
    .venv/Scripts/python -c "from finance.backup import export_key; print(export_key())"
"""
from __future__ import annotations

import gzip
import io
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

import keyring
from cryptography.fernet import Fernet

from finance import db

SERVICE, USER = "personal-finance-backup", "fernet_key"
DEFAULT_DEST = Path.home() / "Documents" / "FinanceBackups"
KEEP = 30


def _key(create: bool = True) -> bytes:
    k = keyring.get_password(SERVICE, USER)
    if not k and create:
        k = Fernet.generate_key().decode()
        keyring.set_password(SERVICE, USER, k)
    if not k:
        raise RuntimeError("No backup key in the OS keychain.")
    return k.encode()


def export_key() -> str:
    """Print once and paste into your password manager."""
    return _key().decode()


def run(dest: str | None = None) -> str:
    out_dir = Path(dest) if dest else DEFAULT_DEST
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        snap = Path(td) / "snap.db"
        src = sqlite3.connect(db.DB_PATH)
        dst = sqlite3.connect(snap)
        src.backup(dst)
        dst.close(); src.close()
        raw = gzip.compress(snap.read_bytes())
    token = Fernet(_key()).encrypt(raw)
    path = out_dir / f"finance_{datetime.now():%Y%m%d_%H%M%S}.db.gz.enc"
    path.write_bytes(token)
    old = sorted(out_dir.glob("finance_*.db.gz.enc"))[:-KEEP]
    for f in old:
        f.unlink()
    return f"Encrypted backup written: {path} ({len(token)/1024:.0f} KB); kept last {KEEP}."


def restore(backup_file: str, target: str, key: str | None = None) -> str:
    data = Fernet((key or _key(create=False).decode()).encode()).decrypt(Path(backup_file).read_bytes())
    Path(target).write_bytes(gzip.decompress(data))
    return f"Restored to {target}"
