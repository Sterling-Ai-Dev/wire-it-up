"""Wire It Up - a tiny booking backend that takes payment with Stripe
and confirms the booking safely, even when Stripe sends the same event twice."""

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

import stripe
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

load_dotenv()  # reads the .env file so secrets stay out of the code

stripe.api_key = os.getenv("STRIPE_SECRET_KEY")
WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
DB_PATH = os.getenv("DB_PATH", "wire_it_up.db")
BASE_URL = os.getenv("BASE_URL", "http://localhost:8000")

app = FastAPI(title="Wire It Up")


# ---------- Health ----------

@app.get("/health")
def health():
    return {"status": "ok"}


# ----------------- Database ---------------------

@contextmanager
def db():
    """ Open the database, save on success, undo on error, always close."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # lets us read columns by name
    try:
        with conn: # commits if the block succeeds, rolls back if it crashes
            yield conn
    finally:
        conn.close()


def now():
    return datetime.now(timezone.utc).isoformat()


def setup_db():
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS bookings (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_email  TEXT NOT NULL,
            service         TEXT NOT NULL,
            slot            TEXT NOT NULL,
            price_cents     INTEGER NOT NULL,
            status          TEXT NOT NULL DEFAULT 'pending',
            created_at      TEXT NOT NULL
        );
        -- Only ONE active booking per time slot. The database enforces this,
        -- so two people can never grab the same slot.
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_booking_per_slot
            On bookings(slot) WHERE status IN ('pending', 'confirmed');

        -- Every Stripe event we have handled. The PRIMARY KEY is what makes
        -- duplicates impossible to process twice
        CREATE TABLE IF NOT EXISTS processed_events (
            event_id    TEXT PRIMARY KEY,
            event_type  TEXT NOT NULL,
            received_at TEXT NOT NULL
        );

        -- a place to write down anything weird, so a human can look at it
        CREATE TABLE IF NOT EXISTS incidents (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            kind        TEXT NOT NULL,
            detail      TEXT NOT NULL,
            created_at  TEXT NOT NULL
        );
        """
    )

setup_db()


def log_incident(conn, kind, detail):
    conn.execute(
        "INSERT INTO incidents (kind, detail, created_at) VALUES (?, ?, ?)",
        (kind, detail, now()),
    )


# ------------- Admin views ---------------------

@app.get("/bookings")
def list_bookings():
    with db() as conn:
        rows = conn.execute("SELECT * FROM bookings ORDER BY id").fetchall()
    return [dict(r) for r in rows]


@app.get("/incidents")
def list_incidents():
    with db() as conn:
            rows = conn.execute("SELECT * FROM incidents ORDER BY id").fetchall()
    return [dict(r) for r in rows]
