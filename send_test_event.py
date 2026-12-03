"""Sends a fake, correctly-signed Stripe event to your server, twice,
so you can watch the duplicate get ignored.

Run:  python send_test_event.py 1
(the 1 is the booking id you want to mark as paid)
"""

import hashlib
import hmac
import json
import os
import sys
import time

import requests
from dotenv import load_dotenv

load_dotenv()
SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
URL = os.getenv("BASE_URL", "http://localhost:8000") + "/webhooks/stripe"

booking_id = sys.argv[1] if len(sys.argv) > 1 else "1"

event = {
    "id": f"evt_test_{booking_id}",
    "object": "event",
    "type": "checkout.session.completed",
    "data": {"object": {
        "id": f"cs_test_{booking_id}",
        "payment_status": "paid",
        "metadata": {"booking_id": booking_id},
    }},
}
payload = json.dumps(event).encode()

timestamp = str(int(time.time()))
signed = hmac.new(SECRET.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
headers = {
    "Stripe-Signature": f"t={timestamp},v1={signed}",
    "Content-Type": "application/json",
}

for attempt in (1, 2):
    r = requests.post(URL, data=payload, headers=headers)
    print(f"Delivery {attempt}: HTTP {r.status_code} -> {r.json()}")
