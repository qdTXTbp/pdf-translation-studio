"""External request counters and optional provider-reported charges. No payloads or credentials."""

import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from . import store

SCHEMA = """
CREATE TABLE IF NOT EXISTS provider_requests(
    job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL, reported INTEGER, amount TEXT, currency TEXT,
    PRIMARY KEY(job,seq));
"""


def reserve(key, attempt, limit):
    from .engines import BudgetExhausted

    with store.db(True) as c:
        store.check_attempt(c, key, attempt)
        state, calls = c.execute("SELECT state,calls FROM jobs WHERE id=?", (key,)).fetchone()
        if state == "正在停止":
            raise InterruptedError()
        # Older jobs have only a total. Start counting at that number on first migration.
        previous = c.execute("SELECT MAX(seq) FROM provider_requests WHERE job=?", (key,)).fetchone()[0]
        seq = (calls if previous is None else previous) + 1
        if limit and seq > limit:
            raise BudgetExhausted("请求预算已用尽，已暂停。可在任务菜单调整上限后继续。")
        c.execute("INSERT INTO provider_requests(job,seq) VALUES(?,?)", (key, seq))
        c.execute("UPDATE jobs SET calls=calls+1 WHERE id=?", (key,))
        return seq


def tokens(usage):
    total = usage.get("total_tokens")
    return total if type(total) is int and 0 <= total < 10**10 else None


def charge(usage):
    name = usage.get("currency") or usage.get("cost_currency")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Z]{3}", name):
        return None, None
    try:
        price = Decimal(str(usage.get("cost"))) if len(str(usage.get("cost"))) < 64 else None
        if (
            price is not None
            and price.is_finite()
            and 0 <= price < 10**8
            and -16 <= price.as_tuple().exponent <= 7
        ):
            return format(price, "f"), name
    except (InvalidOperation, ValueError):
        pass
    return None, None


def record(key, attempt, seq, usage):
    total = tokens(usage)
    amount, name = charge(usage)
    with store.db(True) as c:
        store.check_attempt(c, key, attempt)
        changed = c.execute(
            """UPDATE provider_requests SET reported=?,amount=?,currency=?
            WHERE job=? AND seq=? AND reported IS NULL AND amount IS NULL""",
            (total, amount, name, key, seq),
        )
        if changed.rowcount and total:
            c.execute("UPDATE jobs SET tokens=tokens+? WHERE id=?", (total, key))


def summary(key, legacy_calls=0):
    with store.db() as c:
        rows = c.execute(
            """SELECT seq, reported, amount, currency FROM provider_requests
            WHERE job=? ORDER BY seq""",
            (key,),
        ).fetchall()
    count = rows[-1][0] if rows else legacy_calls
    amounts = defaultdict(Decimal)
    known = 0
    for item in rows:
        if item["amount"] is not None:
            amounts[item["currency"]] += Decimal(item["amount"])
            known += 1
    tokens_reported = sum(row["reported"] is not None for row in rows)
    amount = " + ".join(f"{n} {unit}" for unit, n in sorted(amounts.items()))
    price = "服务报告 " + amount if amount else "费用未知"
    if known and count > known:
        price += f"（另有 {count - known} 次未知）"
    return dict(count=count, token_unknown=count - tokens_reported, price=price, missing=count - known)
