import sqlite3
from backend.queries import query_top_counterparties, get_address_stats

def make_conn(tmp_path):
    db_path = tmp_path / "test.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
    CREATE TABLE transactions (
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
    CREATE TABLE attribution (
        address TEXT PRIMARY KEY,
        label TEXT,
        address_type TEXT
    );
    """)
    conn.executemany("INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?)", [
        ("t1","2021-01-01T00:00:00Z","A","X",5.0,"BTC",8,"Bitcoin"),
        ("t2","2021-01-02T00:00:00Z","X","A",2.0,"BTC",8,"Bitcoin"),
        ("t3","2021-01-03T00:00:00Z","A","Y",10.0,"BTC",8,"Bitcoin"),
        ("t4","2021-01-04T00:00:00Z","Z","A",7.0,"BTC",8,"Bitcoin"),
        ("t4","2021-01-04T00:00:00Z","Z","A",7.0,"BTC",8,"Bitcoin"),
    ])
    conn.executemany("INSERT INTO attribution VALUES (?,?,?)", [
        ("X","BINANCE 7","exchange"),
        ("Y","Titan Large Holder","whale"),
    ])
    conn.commit()
    return conn

def test_counterparties_both(tmp_path):
    conn = make_conn(tmp_path)
    res = query_top_counterparties(conn, address="A", direction="both", currency="BTC", limit=10)
    assert res[0]["counterparty"] == "Y"
    assert res[0]["total_amount"] == 10.0
    cps = {r["counterparty"] for r in res}
    assert {"X","Y","Z"} <= cps

def test_address_stats(tmp_path):
    conn = make_conn(tmp_path)
    stats = get_address_stats(conn, "A")
    assert stats["total_inbound"] == 9.0
    assert stats["total_outbound"] == 15.0
    assert stats["distinct_counterparties"] == 3
