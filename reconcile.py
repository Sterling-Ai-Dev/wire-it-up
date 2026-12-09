"""Safety net: finds customers who PAID in Stripe but whose booking is not confirmed

Run: python reconcile.py
"""

import os
import sqlite3
from contextlib import closing

import stripe
from dotenv import load_dotenv

load_dotenv()
stripe.api_key = os.getenv("STRIPE_SECRET_KEY")
DB_PATH = os.getenv("DB_PATH", "wire_it_up.db")


def find_paid_not_confirmed(sessions, conn):
        """Compare Stripe's paid sessions against our bookings table."""
        problems = []
        for s in sessions:
                if s.get("payment_status") != "paid":
                        continue
                booking_id = (s.get("metadata") or {}).get("booking_id")
                if not booking_id:
                        problems.append((s["id"], "no booking_id on the payment"))
                        continue
                row = conn.execute("SELECT status FROM bookings WHERE id = ?", (booking_id,)).fetchone()
                if row is None:
                        problems.append((s["id"], f"booking {booking_id} does not exist"))
                elif row[0] != "confirmed":
                        problems.append((s["id"], f"booking {booking_id} is '{row[0]}', not confirmed"))
        return problems

if __name__ == "__main__":
        sessions = [s.to_dict() for s in stripe.checkout.Session.list(limit=100).data]
        with closing(sqlite3.connect(DB_PATH)) as conn:
                problems = find_paid_not_confirmed(sessions, conn)
        if not problems:
                print("All paid sessions have confirmed bookings.")
        for session_id, why in problems:
                print(f"PROBLEM: {session_id} - {why}")