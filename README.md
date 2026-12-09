# Wire It Up

A tiny booking backend that **takes payment with Stripe and confirms the booking safely, even when Stripe sends the same event twice.**

Built with Python, FastAPI, SQLite, and Stripe Checkout. It is small enough to read in one sitting, which makes it a good way to learn how payments *really* work behind the scenes.

---

## The big idea (start here)

When a customer pays online, three things have to line up:

1. **Our app** says "I'm holding this time slot for you."
2. **Stripe** takes the money.
3. **Our app** hears about the payment and marks the booking as confirmed.

Step 3 is where beginners get burned. Stripe tells your server about a payment with a **webhook**, which is a message Stripe sends to a URL you give it. Webhooks have three problems:

| Problem | What can go wrong | How Wire It Up handles it |
|---|---|---|
| **Fakes** | Anyone can POST to your webhook URL and pretend they paid | Verify Stripe's **signature** on every request |
| **Duplicates** | Stripe retries, so the same event can arrive more than once | Record every event ID. The database refuses to save the same one twice |
| **Double booking** | Two customers grab the same slot at the same moment | A **unique index** makes the database itself reject the second one |

The point to remember: **let the database enforce the rules instead of trusting your code to remember them.**

---

## How a booking flows

```
 Customer            Wire It Up                 Stripe
    |                     |                        |
    |-- POST /bookings/checkout ->                 |
    |                     |-- save 'pending' booking (slot is now held)
    |                     |-- create Checkout Session -->
    |<-- checkout_url ----|                        |
    |                                              |
    |------------- pays on Stripe's page --------->|
    |                                              |
    |                     |<-- webhook: checkout.session.completed
    |                     |-- check signature
    |                     |-- have we seen this event ID? (no)
    |                     |-- booking: pending -> confirmed
```

A booking's status moves through: `pending` → `confirmed` (or `cancelled` if Stripe could not start the payment).

---

## What's in the project

| File | What it does |
|---|---|
| [main.py](main.py) | The whole server: database setup, checkout endpoint, webhook endpoint, admin views |
| [send_test_event.py](send_test_event.py) | Sends a fake, correctly signed Stripe event **twice** so you can watch the duplicate get ignored |
| [reconcile.py](reconcile.py) | Safety net: compares Stripe's paid sessions against your bookings to find customers who paid but were never confirmed |
| [requirements.txt](requirements.txt) | Python dependencies |
| `.env` | Your secret keys (never committed) |

### The three database tables

- **`bookings`** holds who booked what, which slot, the price, and the status. A *partial unique index* allows only one `pending` or `confirmed` booking per slot.
- **`processed_events`** holds every Stripe event ID we've handled. The `PRIMARY KEY` on `event_id` is what makes duplicates impossible to process twice.
- **`incidents`** is a notebook for anything weird (like a payment with no booking attached) so a human can look into it later.

### The endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Is the server up? |
| `POST` | `/bookings/checkout` | Hold a slot and get a Stripe payment link |
| `POST` | `/webhooks/stripe` | Where Stripe reports payments |
| `GET` | `/bookings` | Admin view of all bookings |
| `GET` | `/incidents` | Admin view of anything that needed attention |

FastAPI also gives you free interactive docs at **http://localhost:8000/docs**, which is handy on camera.

---

## Setup

You need Python 3.10+ and a free [Stripe account](https://dashboard.stripe.com/register) in **test mode**.

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv
.venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt
```

Create a file named `.env` in the project folder:

```
STRIPE_SECRET_KEY=sk_test_...
STRIPE_WEBHOOK_SECRET=whsec_...
```

- `STRIPE_SECRET_KEY` is in the Stripe Dashboard under *Developers → API keys*. Use the **test** key.
- `STRIPE_WEBHOOK_SECRET` is the signing secret Stripe uses to prove a webhook is real. The next section shows where to get it.

Optional settings: `DB_PATH` (default `wire_it_up.db`) and `BASE_URL` (default `http://localhost:8000`).

> Use test keys only, and never put real keys in a video. `.env` is already in `.gitignore`.

---

## Run it

```powershell
uvicorn main:app --reload
```

Then open http://localhost:8000/health. You should see `{"status":"ok"}`.

The database file and tables are created automatically on startup.

---

## Demo walkthrough

Follow these in order. Each step teaches one idea.

### 1. Hold a slot

Open http://localhost:8000/docs, or use curl:

```powershell
curl -X POST http://localhost:8000/bookings/checkout `
  -H "Content-Type: application/json" `
  -d '{\"customer_email\":\"sam@example.com\",\"service\":\"Haircut\",\"slot\":\"2026-12-15T10:00\",\"price_cents\":5000}'
```

You get back a `booking_id` and a `checkout_url`. Open `/bookings` and the booking is **pending**.

**Teaching moment:** the slot is held *before* the customer pays. That is what stops two people from paying for the same time.

### 2. Try to double-book

Send the exact same request again. You get **409: That time slot is already taken**.

**Teaching moment:** our Python code didn't check for this. The database's unique index refused the insert.

### 3. Watch a duplicate event get ignored

With the server running, in a second terminal:

```powershell
python send_test_event.py 1
```

(The `1` is the booking ID.) Expected output:

```
Delivery 1: HTTP 200 -> {'received': True, 'duplicate': False}
Delivery 2: HTTP 200 -> {'received': True, 'duplicate': True}
```

Check `/bookings` and booking 1 is now **confirmed**.

**Teaching moment:** the same event arrived twice. The first one did the work. The second hit the `processed_events` primary key and was skipped. This is the main lesson of the project.

> This needs a `STRIPE_WEBHOOK_SECRET` in `.env`. The test script signs its fake event with that same secret, exactly the way Stripe would.

### 4. Try a fake event

Send a request to `/webhooks/stripe` with a bad or missing `Stripe-Signature` header. You get **400: Invalid signature**.

**Teaching moment:** without that check, anyone could mark their own booking as paid.

### 5. Use real Stripe events (optional)

Install the [Stripe CLI](https://docs.stripe.com/stripe-cli) and forward real test events to your laptop:

```powershell
stripe listen --forward-to localhost:8000/webhooks/stripe
```

It prints a `whsec_...` secret. Put that in `.env` as `STRIPE_WEBHOOK_SECRET` and restart the server. Then pay on the `checkout_url` with Stripe's test card `4242 4242 4242 4242` (any future date, any CVC) and watch the booking flip to confirmed.

### 6. Run the safety net

```powershell
python reconcile.py
```

It asks Stripe for recent paid sessions and flags any that don't have a confirmed booking.

**Teaching moment:** webhooks can still be missed (your server was down, say). A reconcile job is the backup that catches those cases. Real payment systems always have one.

---

## Why it's built this way

- **One transaction per webhook.** Recording the event ID and confirming the booking happen together. If the server crashes in the middle, *nothing* is saved and Stripe's retry starts clean.
- **Read the raw request body.** Stripe signed those exact bytes, so we verify them before parsing any JSON.
- **Free the slot on failure.** If Stripe can't create the payment page, the pending booking is cancelled so the slot isn't stuck.
- **Log, don't crash.** A payment with no booking ID, or for a booking that wasn't pending, goes into `incidents` for a human to review.
- **Secrets stay in `.env`.** They never appear in the code.

---

## Ideas to extend it

- Expire `pending` bookings that were never paid
- Handle delayed payment methods (`payment_status` other than `paid`)
- Add a real success and cancel page (both currently point to `/health`)
- Send a confirmation email when a booking is confirmed
- Handle refunds with `charge.refunded` events

---

## Tech stack

Python · FastAPI · SQLite · Stripe Checkout · Uvicorn
