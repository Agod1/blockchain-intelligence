# Blockchain Intelligence (Flask + SQLite + Vanilla JS)

Minimal system to compute **top 10 counterparties** for a given blockchain address.

---

## Stack

- **Backend:** Flask + SQLite (streaming loader via `ijson`, Swagger UI at `/docs`)
- **Frontend:** Vanilla JS + Chart.js (CDN)
- **Docker:** Backend container + static frontend (Nginx). Frontend proxies **`/api/*`** to backend.  
  Nginx also proxies **`/docs`** and **`/openapi.json`** so Swagger works on port 8080.
- **CLI tooling:** Image includes the `sqlite3` CLI for in-container debugging.

---

## Data you provide

Place these in `./data/` **before running** (or delete `data/app.db` to force a reload):

- `tx_data.json` - supports:
  - Top-level arrays: `[ {...}, ... ]`
  - JSON Lines (one JSON object per line)
  - Nested arrays (e.g. `{"ethereum":{"data":[ ... ]}}`)
- `fake_attribution.csv` - columns: `address,label,address_type`

**Field mapping / normalization**

- Handles nested fields: `transaction.hash`, `sender.address`, `receiver.address`, `transaction.time.iso8601`, etc.
- Accepts `amount` (human units) or base-unit `value` + `decimals` (auto-scaled).
- Currency symbols normalized (strip zero-widths, map Cyrillic lookalikes to ASCII, uppercase), so variants like `UЅDС` become `USDC`.

---

## How to run (Docker)

```bash
# (Optional) Start clean so data is re-ingested
# Windows PowerShell:
del data\app.db
# macOS/Linux:
# rm -f data/app.db

# Build & start
docker compose build --no-cache backend frontend
docker compose up
```

Open:

- Frontend (UI): **http://localhost:8080**
- Backend health: **http://localhost:8000/health**
- Swagger UI (backend): **http://localhost:8000/docs**
- Swagger UI (via frontend proxy): **http://localhost:8080/docs**

Sanity checks:

```bash
curl http://localhost:8000/health
curl http://localhost:8000/currencies
curl "http://localhost:8000/counterparties?address=0xYOURADDRESS"
```

In-container SQLite:

```bash
docker exec -it blockchain-backend sh -lc 'sqlite3 /data/app.db ".tables"; sqlite3 /data/app.db "SELECT COUNT(*) FROM transactions;"; sqlite3 /data/app.db "SELECT COUNT(*) FROM attribution;"'
```

---

## Endpoints

- `GET /health` - service up check
- `GET /currencies` - distinct, **normalized** currency symbols
- `GET /address/<address>` - totals (inbound/outbound), first/last seen, distinct counterparties, **plus attribution** (returns zeros if address is only in attribution)
- `GET /counterparties` - **top 10 counterparties**  
  **Query params:**
  - `address` *(required)*
  - `direction` ∈ `inbound|outbound|both` *(default: both)*
  - `currency` *(optional, e.g. `USDC`)*
  - `since`, `until` *(optional ISO-8601; inclusive/exclusive)*

---

## Example queries (curl)

Both directions:

```bash
curl "http://localhost:8000/counterparties?address=0xc0b182caf37c8ea77cfc85f920e85e24fad434e6"
```

Inbound only:

```bash
curl "http://localhost:8000/counterparties?address=0xc0b182caf37c8ea77cfc85f920e85e24fad434e6&direction=inbound"
```

Outbound only:

```bash
curl "http://localhost:8000/counterparties?address=0xc0b182caf37c8ea77cfc85f920e85e24fad434e6&direction=outbound"
```

Filter by currency:

```bash
curl "http://localhost:8000/counterparties?address=0xc0b182caf37c8ea77cfc85f920e85e24fad434e6&currency=USDC"
```

Time window:

```bash
curl "http://localhost:8000/counterparties?address=0xc0b182caf37c8ea77cfc85f920e85e24fad434e6&since=2025-04-01T00:00:00Z&until=2025-06-01T00:00:00Z"
```

Address stats & attribution:

```bash
curl "http://localhost:8000/address/0x50e286c136d27eb53c7dc74acf4dca665cd24118"
```

---

## Schema (SQLite)

**transactions**

```
txid TEXT NOT NULL,
timestamp TEXT,
sender TEXT NOT NULL,
receiver TEXT NOT NULL,
amount REAL NOT NULL,
currency_symbol TEXT,
currency_decimals INTEGER,
currency_name TEXT,
PRIMARY KEY (txid, sender, receiver)
```

**Indexes**

- `idx_tx_sender(sender)` - speeds up outbound lookups
- `idx_tx_receiver(receiver)` - speeds up inbound lookups
- `idx_tx_timestamp(timestamp)` - speeds up `since/until` ranges
- `idx_tx_currency(currency_symbol)` - speeds up currency filters

> For heavier workloads, consider composite indexes to cover common filters:
> ```sql
> CREATE INDEX IF NOT EXISTS idx_tx_sender_curr_time
>   ON transactions(sender, currency_symbol, timestamp);
> CREATE INDEX IF NOT EXISTS idx_tx_receiver_curr_time
>   ON transactions(receiver, currency_symbol, timestamp);
> ```

**attribution**

```
address TEXT PRIMARY KEY,
label TEXT,
address_type TEXT
```

**Deduplication:** composite PK `(txid, sender, receiver)`.

---

## How it works

- On container start, `db_init.py`:
  - Creates schema and indexes.
  - Loads **both** `fake_attribution.csv` and `tx_data.json` (idempotent).
  - Streams JSON with `ijson` from several common array paths (e.g., `ethereum.data`), falling back to JSON Lines if needed.
  - **Normalizes currency symbols** (zero-width stripping, confusables ASCII, uppercase).
- `/counterparties`:
  - Filters by address/direction/time/currency.
  - Resolves counterparty per row (`CASE WHEN sender=addr THEN receiver ELSE sender END`).
  - Aggregates sums & counts, computes inbound/outbound breakdown relative to the focus address.
  - LEFT JOINs attribution, sorts by total, `LIMIT 10`.

---

## Performance notes

- **Indexes** target hot paths:
  - `sender`, `receiver`: primary WHERE conditions
  - `timestamp`: efficient time windows
  - `currency_symbol`: quick currency slices  
- **SQLite pragmas** during ingest: `WAL`, `synchronous=NORMAL` for a good read/write balance.
- **SQL-first aggregation:** single `GROUP BY` query avoids Python loops; `LIMIT 10` keeps sorts cheap.
- On typical developer hardware, `/counterparties` returns in well under **500 ms** at the provided data scale. Very broad scans may take longer; consider pagination or pre-aggregations for larger datasets.

---

## Local dev (no Docker)

```bash
# Backend
cd backend
python -m venv .venv && . .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python db_init.py
python app.py   # http://localhost:8000

# Frontend (static)
# Serve with any static server; example:
python -m http.server 8080 -d ../frontend
# (UI expects /api; use Docker nginx, or edit API_BASE in frontend/script.js)
```

---

## Notes / Tradeoffs

- Amounts stored as floats for simplicity; production should use **integer base units** to avoid precision loss.
- Attribution-only addresses return zeros + attribution in `/address/<addr>`.
- CORS is permissive for demo convenience. Add auth/rate-limits for real deployments.
- A row-oriented RDBMS meets the needs of the current aggregation, if we have a complex and analytics-heavy aggregates, a columnar database may be preferred.
- A composite indexes on (sender, currency_symbol, timestamp) and (receiver, currency_symbol, timestamp) may be needed.
- Use of keyset pagination over OFFSET to avoid scanning and discarding earlier rows will help performance.
- Caching repeated /counterparties requests with a short TTL may help to cut repeated work.
- Enforcing sensible limits (max page size, time-range clamps) and enable gzip/br compression can improve performance.
