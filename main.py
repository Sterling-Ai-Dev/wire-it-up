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
