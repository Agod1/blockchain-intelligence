import os
import sqlite3
import csv
from typing import Optional
import ijson
import json as pyjson
import unicodedata
import re

DEFAULT_DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "app.db")
DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
TX_JSON_PATH = os.path.join(DATA_DIR, "tx_data.json")
ATTR_CSV_PATH = os.path.join(DATA_DIR, "fake_attribution.csv")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS transactions (
    txid TEXT NOT NULL,
    timestamp TEXT,
    sender TEXT NOT NULL,
    receiver TEXT NOT NULL,
    amount REAL NOT NULL,
    currency_symbol TEXT,
    currency_decimals INTEGER,
    currency_name TEXT,
    PRIMARY KEY (txid, sender, receiver)
);
CREATE INDEX IF NOT EXISTS idx_tx_sender    ON transactions(sender);
CREATE INDEX IF NOT EXISTS idx_tx_receiver  ON transactions(receiver);
CREATE INDEX IF NOT EXISTS idx_tx_timestamp ON transactions(timestamp);
CREATE INDEX IF NOT EXISTS idx_tx_currency  ON transactions(currency_symbol);

CREATE TABLE IF NOT EXISTS attribution (
    address TEXT PRIMARY KEY,
    label TEXT,
    address_type TEXT
);
"""

# ---------- Currency symbol normalization ----------

# Common Cyrillic lookalikes → Latin
CONFUSABLES = str.maketrans({
    "А": "A", "В": "B", "С": "C", "Е": "E", "Н": "H", "І": "I", "К": "K",
    "М": "M", "О": "O", "Р": "P", "Т": "T", "Х": "X", "Ў": "U", "Ё": "E",
    "Ѕ": "S", "Я": "R"  # include a few extras; harmless if not present
})
# Invisible/format chars we want to drop
INVISIBLE_CODEPOINTS = {
    0x200B,  # zero width space
    0x200C,  # zero width non-joiner
    0x200D,  # zero width joiner
    0x2060,  # word joiner
    0xFEFF,  # zero width no-break space
    0x200E, 0x200F,             # LRM, RLM
    0x202A, 0x202B, 0x202C,     # embeddings
    0x202D, 0x202E,             # overrides
    0x2066, 0x2067, 0x2068, 0x2069,  # isolating marks
}

def _strip_invisibles_and_spaces(s: str) -> str:
    # Normalize first (NFKC folds some odd widths)
    s = unicodedata.normalize("NFKC", s)
    # Remove format/invisible and all unicode separators (spaces, thin spaces, etc.)
    out = []
    for ch in s:
        cp = ord(ch)
        cat = unicodedata.category(ch)
        if cp in INVISIBLE_CODEPOINTS:
            continue
        if cat.startswith("Z"):  # any space separator
            continue
        if cat in ("Cf", "Mn"):  # format / nonspacing mark
            continue
        out.append(ch)
    return "".join(out).strip()

def normalize_symbol(sym: Optional[str]) -> Optional[str]:
    if not sym:
        return None
    s = _strip_invisibles_and_spaces(sym)
    # Translate common Cyrillic confusables to ASCII
    s = s.translate(CONFUSABLES)
    # Uppercase canonical
    s = s.upper()
    # Keep only safe token-ish chars (A-Z0-9 and a few common separators)
    s = re.sub(r"[^A-Z0-9._\-+]", "", s)
    return s or None

# ---------- DB bootstrap/loaders ----------

def connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = db_path or DEFAULT_DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    # Pragmas: good balance for ingestion + queries
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.row_factory = sqlite3.Row
    return conn

def create_schema(conn: sqlite3.Connection):
    conn.executescript(SCHEMA_SQL)
    conn.commit()

def load_attribution(conn: sqlite3.Connection, csv_path: str):
    """Load/Upsert attribution rows from CSV (address,label,address_type)."""
    if not os.path.exists(csv_path):
        return
    rows = []
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            addr = (r.get("address") or "").strip()
            if not addr:
                continue
            rows.append((
                addr,
                (r.get("label") or None),
                (r.get("address_type") or None),
            ))
    if not rows:
        return
    conn.executemany(
        "INSERT INTO attribution(address, label, address_type) VALUES(?,?,?) "
        "ON CONFLICT(address) DO UPDATE SET label=excluded.label, address_type=excluded.address_type",
        rows
    )
    conn.commit()

# ---------- Helpers for nested/flat JSON ----------

def _get_path(obj: dict, path: str):
    """Get a possibly nested value using 'a.b.c' path (returns None if missing)."""
    if obj is None:
        return None
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur

def _pick(obj: dict, *paths):
    """
    Return the first non-empty value among the given paths.
    Each path can be a simple key ('amount') or dotted ('transaction.hash').
    """
    for p in paths:
        v = _get_path(obj, p)
        if v not in (None, ""):
            return v
    return None

def _insert_tx_row(cur: sqlite3.Cursor, row: dict):
    """
    Insert a single normalized transaction row, tolerating:
    - Nested fields (transaction.hash, sender.address, receiver.address, time.iso8601)
    - Alternative field names (hash/from/to/value/etc.)
    - Base-unit 'value' with 'decimals' → converted to float amount
    """
    # tx id, participants, timestamp
    txid = _pick(row, "txid", "hash", "transaction_hash", "id", "transaction.hash")
    sender = _pick(row, "sender.address", "from", "from_address", "src", "address_from", "sender")
    receiver = _pick(row, "receiver.address", "to", "to_address", "dst", "address_to", "receiver")

    ts = _pick(
        row,
        "timestamp", "time", "block_time", "block_timestamp", "datetime", "date",
        "transaction.time.iso8601", "transaction.time"
    )
    # If timestamp is a dict (e.g., {"iso8601": ...}), use iso8601
    if isinstance(ts, dict):
        ts = ts.get("iso8601") or ts.get("utc") or ts.get("iso") or None
    timestamp = str(ts).strip() if ts else None

    # currency (either nested currency object or flat fields)
    currency_obj = _get_path(row, "currency") if isinstance(_get_path(row, "currency"), dict) else {}
    symbol   = _pick(currency_obj, "symbol") or _pick(row, "symbol", "asset", "token_symbol", "currency_symbol")
    decimals = _pick(currency_obj, "decimals") or _pick(row, "decimals", "token_decimals")
    name     = _pick(currency_obj, "name")     or _pick(row, "token_name", "asset_name", "currency_name")

    # Normalize symbol to collapse confusables / invisibles / casing
    symbol = normalize_symbol(symbol)

    # Amount parsing:
    # Prefer 'amount' if present; otherwise consider 'value'/'quantity'/'qty'.
    # If we used 'value' AND decimals exist, treat as base units and scale down.
    amount = None

    amt = _pick(row, "amount")
    if amt is not None:
        try:
            amount = float(amt)
        except Exception:
            amount = None

    if amount is None:
        val = _pick(row, "value", "quantity", "qty")
        if val is not None:
            try:
                if _pick(row, "value") is not None and decimals not in (None, ""):
                    amount = float(val) / (10 ** int(decimals))
                else:
                    amount = float(val)
            except Exception:
                amount = None

    # Required fields must exist; else skip row
    if not (txid and sender and receiver and amount is not None):
        return

    cur.execute(
        "INSERT OR IGNORE INTO transactions("
        " txid, timestamp, sender, receiver, amount, currency_symbol, currency_decimals, currency_name"
        ") VALUES (?,?,?,?,?,?,?,?)",
        (
            str(txid).strip(),
            timestamp,
            str(sender).strip(),
            str(receiver).strip(),
            float(amount),
            symbol,
            int(decimals) if decimals not in (None, "") else None,
            name
        )
    )

def _iter_possible_paths(json_path: str):
    """
    Stream rows from several likely array locations using ijson.
    Stops at the first path that yields any items.
    """
    candidate_paths = [
        "item",                  # top-level array: [ {...}, ... ]
        "data.item",             # { "data": [ ... ] }
        "result.item",           # { "result": [ ... ] }
        "transactions.item",     # { "transactions": [ ... ] }
        "txs.item",              # { "txs": [ ... ] }
        "ethereum.data.item",    # { "ethereum": { "data": [ ... ] } }
        "records.item",          # { "records": [ ... ] }
    ]
    for path in candidate_paths:
        try:
            with open(json_path, "rb") as f:
                yielded = False
                for row in ijson.items(f, path):
                    yielded = True
                    yield row
                if yielded:
                    return  # we found a good path; stop trying others
        except Exception:
            pass

def load_transactions(conn: sqlite3.Connection, json_path: str):
    """Stream-load transactions from JSON file supporting several common shapes, then fallback to JSON Lines."""
    if not os.path.exists(json_path):
        return
    cur = conn.cursor()
    inserted = 0

    # 1) Try streaming from known nested array paths
    for row in _iter_possible_paths(json_path):
        if isinstance(row, dict):
            _insert_tx_row(cur, row)
            inserted += 1
            if inserted % 10000 == 0:
                conn.commit()

    # 2) Fallback: JSON Lines (one object per line)
    if inserted == 0:
        with open(json_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = pyjson.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict):
                    _insert_tx_row(cur, obj)
                    inserted += 1
                    if inserted % 10000 == 0:
                        conn.commit()

    conn.commit()

def normalize_existing_currency_symbols(conn: sqlite3.Connection):
    """One-time cleanup for already-ingested rows with messy symbols."""
    rows = conn.execute(
        "SELECT DISTINCT currency_symbol FROM transactions WHERE currency_symbol IS NOT NULL"
    ).fetchall()
    to_update = []
    for r in rows:
        old = r[0]
        new = normalize_symbol(old)
        if new and new != old:
            to_update.append((new, old))
    if to_update:
        cur = conn.cursor()
        for new, old in to_update:
            cur.execute("UPDATE transactions SET currency_symbol = ? WHERE currency_symbol = ?", (new, old))
        conn.commit()

def ensure_db(db_path: Optional[str] = None):
    """Create schema and load both attribution + transactions (idempotent)."""
    conn = connect(db_path)
    try:
        create_schema(conn)
        load_attribution(conn, ATTR_CSV_PATH)
        load_transactions(conn, TX_JSON_PATH)
        # Clean up any previously ingested messy currency symbols
        normalize_existing_currency_symbols(conn)
    finally:
        conn.close()

if __name__ == "__main__":
    ensure_db(DEFAULT_DB_PATH)
    print("Database initialized.")
