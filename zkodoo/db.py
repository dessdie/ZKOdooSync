"""Base SQLite locale : paramètres, pointages bruts, présences, synchronisations et journaux."""
import os
import sqlite3
import sys
import threading
from contextlib import contextmanager
from datetime import datetime

from . import secrets


def data_dir():
    base = os.environ.get("ZKODOO_DATA")
    if not base:
        if getattr(sys, "frozen", False):
            # Version installée : Program Files n'est pas modifiable, les données vont dans ProgramData,
            # partagé entre le logiciel et la tâche planifiée (compte SYSTÈME).
            base = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "ZK Odoo Sync")
        else:
            base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
    os.makedirs(base, exist_ok=True)
    return base


DB_PATH = os.path.join(data_dir(), "zkodoo.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    trigger TEXT,
    date_from TEXT,
    date_to TEXT,
    status TEXT DEFAULT 'en cours',
    fetched INTEGER DEFAULT 0,
    created INTEGER DEFAULT 0,
    updated INTEGER DEFAULT 0,
    skipped INTEGER DEFAULT 0,
    failed INTEGER DEFAULT 0,
    ignored INTEGER DEFAULT 0,
    message TEXT
);
CREATE TABLE IF NOT EXISTS punches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    biotime_id INTEGER,
    emp_code TEXT NOT NULL,
    emp_name TEXT,
    punch_time TEXT NOT NULL,
    punch_state TEXT,
    terminal_sn TEXT,
    terminal_alias TEXT,
    fetched_at TEXT,
    run_id INTEGER,
    UNIQUE (emp_code, punch_time)
);
CREATE INDEX IF NOT EXISTS idx_punches_time ON punches (punch_time);
CREATE TABLE IF NOT EXISTS attendances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_code TEXT NOT NULL,
    employee_id INTEGER,
    employee_name TEXT,
    work_date TEXT NOT NULL,
    check_in_local TEXT NOT NULL,
    check_out_local TEXT,
    check_in_utc TEXT NOT NULL,
    check_out_utc TEXT,
    status TEXT NOT NULL DEFAULT 'en attente',
    odoo_id INTEGER,
    error TEXT,
    attempts INTEGER DEFAULT 0,
    last_run_id INTEGER,
    synced_at TEXT,
    updated_at TEXT,
    UNIQUE (emp_code, check_in_utc)
);
CREATE INDEX IF NOT EXISTS idx_att_date ON attendances (work_date);
CREATE INDEX IF NOT EXISTS idx_att_status ON attendances (status);
CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    ts TEXT NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_logs_run ON logs (run_id);
-- Correspondance code ZKBio Time → employé Odoo, mise à jour à chaque synchro ou vérification
CREATE TABLE IF NOT EXISTS employees (
    emp_code TEXT PRIMARY KEY,
    bt_name TEXT,
    mapped INTEGER NOT NULL DEFAULT 0,
    odoo_id INTEGER,
    odoo_name TEXT,
    odoo_active INTEGER,
    checked_at TEXT
);
-- Pointeuses : numéro de série → nom affiché comme lieu de pointage dans Odoo
CREATE TABLE IF NOT EXISTS devices (
    sn TEXT PRIMARY KEY,
    alias TEXT,
    label TEXT,
    first_seen TEXT,
    last_seen TEXT
);
CREATE INDEX IF NOT EXISTS idx_att_emp ON attendances (emp_code);
CREATE INDEX IF NOT EXISTS idx_punch_emp ON punches (emp_code);
"""

DEFAULTS = {
    "odoo_url": "",
    "odoo_db": "",
    "odoo_login": "",
    "odoo_key": "",
    "odoo_version": "18",
    "odoo_protocol": "auto",
    "odoo_match_field": "id",
    "bt_url": "http://localhost:8081",
    "bt_user": "",
    "bt_password": "",
    "verify_ssl": "1",
    "timezone": "Africa/Dakar",
    "rule": "first_last",
    "merge_enabled": "1",
    "merge_in": "earliest",
    "merge_out": "device",
    "merge_closed_before": "separate",
    "location_field": "auto",
    "location_template": "Pointeuse {appareil}",
    "device_mode": "kiosk",
    "single_cutoff": "13:00",
    "single_before": "checkin",
    "single_after": "ignore",
    "min_gap_minutes": "2",
    "catchup_days": "3",
    "auto_enabled": "1",
    "auto_time": "23:59",
    "start_with_windows": "1",
    "close_to_tray": "1",
}

SECRET_KEYS = {"odoo_key", "bt_password"}

_lock = threading.Lock()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


@contextmanager
def session():
    """Connexion validée (commit) puis fermée à la sortie du bloc."""
    con = connect()
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    with _lock, session() as con:
        con.executescript(SCHEMA)
        for k, v in DEFAULTS.items():
            con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
        # Version 1.0 : synchro à 00:15 désactivée par défaut → passe à 23:59 activée (une seule fois).
        if con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('schedule_v2', '1')").rowcount:
            con.execute("UPDATE settings SET value='23:59' WHERE key='auto_time' AND value='00:15'")
            con.execute("UPDATE settings SET value='1' WHERE key='auto_enabled'")
        # Version 1.4 : l'ancien réglage unique « single_punch » est remplacé par avant/après une heure limite.
        con.execute("DELETE FROM settings WHERE key='single_punch'")
        # Version 1.6 : origine de la présence (pointeuse ou fusion avec une présence faite dans Odoo) et traçabilité
        cols = {r[1] for r in con.execute("PRAGMA table_info(attendances)")}
        for col, typ in (("origin", "TEXT DEFAULT 'pointeuse'"), ("note", "TEXT"), ("odoo_before", "TEXT"),
                         ("in_device", "TEXT"), ("out_device", "TEXT")):
            if col not in cols:
                con.execute(f"ALTER TABLE attendances ADD COLUMN {col} {typ}")
        # Une synchro restée « en cours » après un arrêt brutal est marquée interrompue.
        con.execute(
            "UPDATE runs SET status='interrompue', finished_at=? "
            "WHERE status='en cours' AND started_at < datetime('now', 'localtime', '-3 hours')",
            (now(),),
        )


def get_settings():
    with session() as con:
        rows = con.execute("SELECT key, value FROM settings").fetchall()
    out = dict(DEFAULTS)
    for r in rows:
        v = r["value"] or ""
        out[r["key"]] = secrets.unprotect(v) if r["key"] in SECRET_KEYS else v
    return out


def save_settings(values):
    with _lock, session() as con:
        for k, v in values.items():
            v = "" if v is None else str(v)
            if k in SECRET_KEYS and v:
                v = secrets.protect(v)
            con.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (k, v),
            )


def query(sql, params=()):
    with session() as con:
        return [dict(r) for r in con.execute(sql, params).fetchall()]


def execute(sql, params=()):
    with _lock, session() as con:
        cur = con.execute(sql, params)
        return cur.lastrowid


def execute_count(sql, params=()):
    """Comme execute, mais renvoie le nombre de lignes touchées (0 si un doublon est ignoré)."""
    with _lock, session() as con:
        return con.execute(sql, params).rowcount
