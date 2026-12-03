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

# ------------ Checkout ------------------
class BookingRequest(BaseModel):
    customer_email: str
    service: str
    slot: str # for example "2026-12-15T10:00"
    price_cents: int = Field(gt=0) # reject 0 and negative prices

@app.post("/bookings/checkout")
def create_checkout(req: BookingRequest):
    # 1. Hold the slot by saving a 'ppending' booking.
    try:
        with db() as conn:
            cur = conn.execute(
                "INSERT INTO bookings (customer_email, service, slot, price_cents, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (req.customer_email, req.service, req.slot, req.price_cents, now()),
            )
            booking_id = cur.lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="That time slot is already taken")

    # 2. Ask Stripe for a hosted payment page. We tuck our booking id inside
    #    "metadata" so the webhook can tell us which booking got paid.
    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            customer_email=req.customer_email,
            line_items=[{
                "quantity": 1,
                "price_data": {
                    "currency": "usd",
                    "unit_amount": req.price_cents,
                    "product_data": {"name": f"{req.service} - {req.slot}"},
                },
            }],
            metadata={"booking_id": str(booking_id)},
            success_url=f"{BASE_URL}/health",
            cancel_url=f"{BASE_URL}/health",
        )
    except stripe.StripeError:
        # Payment page could not be created: free the slot so it is not stuck.
        with db() as conn:
            conn.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
        raise HTTPException(status_code=502, detail="Could not start payment. Please try again.")

    return {"booking_id": booking_id, "checkout_url": session.url}


# ---------- Webhook ----------

@app.post("/webhooks/stripe")
async def stripe_webhook(request: Request):
    # Use the RAW body. Stripe signed those exact bytes.
    payload = await request.body()
    signature = request.headers.get("stripe-signature", "")

    # 1. Is this really from Stripe? If not, reject it.
    try:
        stripe.Webhook.construct_event(payload, signature, WEBHOOK_SECRET)
    except (ValueError, stripe.SignatureVerificationError):
        raise HTTPException(status_code=400, detail="Invalid signature")

    # The signature is good, so now read the event as a plain Python dictionary.
    event = json.loads(payload)

    # 2. Everything below happens in ONE transaction: either all of it is saved,
    #    or none of it is (so a crash lets Stripe's retry try again cleanly).
    with db() as conn:
        # 2a. Have we seen this event before?
        try:
            conn.execute(
                "INSERT INTO processed_events (event_id, event_type, received_at) VALUES (?, ?, ?)",
                (event["id"], event["type"], now()),
            )
        except sqlite3.IntegrityError:
            return {"received": True, "duplicate": True}  # already handled: do nothing

        # 2b. Do the real work for the event types we care about.
        if event["type"] == "checkout.session.completed":
            session = event["data"]["object"]
            booking_id = (session.get("metadata") or {}).get("booking_id")

            if session.get("payment_status") != "paid":
                pass  # not paid yet (some payment methods are delayed); ignore for now
            elif not booking_id:
                log_incident(conn, "paid_no_booking_id",
                             f"session {session['id']} paid but had no booking_id")
            else:
                cur = conn.execute(
                    "UPDATE bookings SET status = 'confirmed' WHERE id = ? AND status = 'pending'",
                    (booking_id,),
                )
                if cur.rowcount == 0:
                    log_incident(conn, "paid_not_booked",
                                 f"session {session['id']} paid but booking {booking_id} was not pending")

    return {"received": True, "duplicate": False}
