import sqlite3
from typing import Optional, List, Dict, Any, Literal

def _apply_time_filters(where: list, params: list, since: Optional[str], until: Optional[str]):
    if since:
        where.append("(timestamp IS NULL OR timestamp >= ?)")
        params.append(since)
    if until:
        where.append("(timestamp IS NULL OR timestamp < ?)")
        params.append(until)

def get_distinct_currencies(conn: sqlite3.Connection) -> List[str]:
    rows = conn.execute(
        "SELECT DISTINCT currency_symbol "
        "FROM transactions "
        "WHERE currency_symbol IS NOT NULL "
        "ORDER BY currency_symbol"
    ).fetchall()
    return [r[0] for r in rows if r[0]]

def get_address_stats(conn: sqlite3.Connection, address: str) -> Optional[Dict[str, Any]]:
    exists = conn.execute(
        "SELECT 1 FROM transactions WHERE sender = ? OR receiver = ? LIMIT 1",
        (address, address)
    ).fetchone()

    inbound = conn.execute(
        "SELECT COALESCE(SUM(amount),0) FROM transactions WHERE receiver = ?",
        (address,)
    ).fetchone()[0]
    outbound = conn.execute(
        "SELECT COALESCE(SUM(amount),0) FROM transactions WHERE sender = ?",
        (address,)
    ).fetchone()[0]
    first_seen = conn.execute(
        "SELECT MIN(timestamp) FROM transactions WHERE sender = ? OR receiver = ?",
        (address, address)
    ).fetchone()[0]
    last_seen = conn.execute(
        "SELECT MAX(timestamp) FROM transactions WHERE sender = ? OR receiver = ?",
        (address, address)
    ).fetchone()[0]
    counterparties = conn.execute("""
        SELECT COUNT(DISTINCT other) FROM (
            SELECT receiver AS other FROM transactions WHERE sender = ?
            UNION
            SELECT sender  AS other FROM transactions WHERE receiver = ?
        )
    """, (address, address)).fetchone()[0]

    att = conn.execute(
        "SELECT label, address_type FROM attribution WHERE address = ?",
        (address,)
    ).fetchone()
    attribution = {"label": att[0], "address_type": att[1]} if att else {"label": None, "address_type": None}

    if not exists and not att:
        return None

    return {
        "address": address,
        "total_inbound": float(inbound) if exists else 0.0,
        "total_outbound": float(outbound) if exists else 0.0,
        "first_seen": first_seen if exists else None,
        "last_seen": last_seen if exists else None,
        "distinct_counterparties": int(counterparties) if exists else 0,
        "attribution": attribution,
    }

def query_top_counterparties(
    conn: sqlite3.Connection,
    address: str,
    direction: Literal["inbound", "outbound", "both"] = "both",
    currency: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    limit: int = 10,
) -> List[Dict[str, Any]]:
    where = []
    params: list = []

    if direction == "inbound":
        where.append("receiver = ?")
        params.append(address)
        select_counterparty = "sender"
    elif direction == "outbound":
        where.append("sender = ?")
        params.append(address)
        select_counterparty = "receiver"
    else:
        where.append("(sender = ? OR receiver = ?)")
        params.extend([address, address])
        select_counterparty = "CASE WHEN sender = ? THEN receiver ELSE sender END"

    if currency:
        where.append("currency_symbol = ?")
        params.append(currency)

    _apply_time_filters(where, params, since, until)
    where_sql = " AND ".join(where) if where else "1=1"

    if direction == "both":
        subquery_sql = f"""
            SELECT
                {select_counterparty} AS counterparty,
                amount,
                sender,
                receiver,
                currency_symbol
            FROM transactions
            WHERE {where_sql}
        """
        sub_params = [address] + params
    else:
        subquery_sql = f"""
            SELECT
                {select_counterparty} AS counterparty,
                amount,
                sender,
                receiver,
                currency_symbol
            FROM transactions
            WHERE {where_sql}
        """
        sub_params = params

    sql = f"""
        WITH t AS ({subquery_sql})
        SELECT
            t.counterparty,
            COALESCE(SUM(t.amount), 0) AS total_amount,
            COUNT(*) AS tx_count,
            COALESCE(SUM(CASE WHEN t.receiver = ? THEN t.amount ELSE 0 END), 0) AS inbound_sum,
            COALESCE(SUM(CASE WHEN t.sender  = ? THEN t.amount ELSE 0 END), 0) AS outbound_sum,
            t.currency_symbol AS currency,
            a.label AS att_label,
            a.address_type AS att_type
        FROM t
        LEFT JOIN attribution a ON a.address = t.counterparty
        GROUP BY t.counterparty, t.currency_symbol
        ORDER BY total_amount DESC
        LIMIT ?
    """
    rows = conn.execute(sql, sub_params + [address, address, limit]).fetchall()

    return [
        {
            "counterparty": r["counterparty"],
            "total_amount": r["total_amount"],
            "tx_count": r["tx_count"],
            "direction_breakdown": {
                "inbound_sum": r["inbound_sum"],
                "outbound_sum": r["outbound_sum"]
            },
            "currency": r["currency"],
            "attribution": {"label": r["att_label"], "address_type": r["att_type"]},
        }
        for r in rows
    ]
