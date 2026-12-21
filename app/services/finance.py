"""Personal Finance engine: manual ledger, safe CSV import, auto-categorization & budgets."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

from app.db import utc_now

FINANCE_CATEGORIES = [
    "Income & Salary",
    "Tech & Cloud",
    "Food & Dining",
    "Transport",
    "Bills & Utilities",
    "Shopping",
    "Health",
    "General",
]

_FINANCE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("Income & Salary", ("salary", "payroll", "freelance", "dividend", "refund", "client payment", "bonus", "deposit")),
    ("Tech & Cloud", ("aws", "gcp", "azure", "openai", "github", "vercel", "cloudflare", "hosting", "software", "gpu", "domain")),
    ("Food & Dining", ("coffee", "cafe", "restaurant", "swiggy", "zomato", "uber eats", "lunch", "dinner", "grocery", "groceries")),
    ("Transport", ("uber", "ola", "fuel", "petrol", "diesel", "metro", "flight", "train", "parking", "cab")),
    ("Bills & Utilities", ("electric", "electricity", "water", "internet", "wifi", "broadband", "rent", "mobile bill", "recharge")),
    ("Health", ("pharmacy", "hospital", "clinic", "doctor", "medicine", "gym", "fitness")),
    ("Shopping", ("amazon", "flipkart", "clothes", "shoes", "electronics", "order")),
]


def classify_finance_category(description: str, kind: str = "expense") -> str:
    text = (description or "").lower()
    if kind == "income":
        return "Income & Salary"
    for cat, kws in _FINANCE_KEYWORDS:
        if any(kw in text for kw in kws):
            return cat
    return "General"


def add_transaction(
    db: Any,
    kind: str,
    amount: float,
    description: str,
    category: str = "",
    tx_date: str = "",
    source: str = "manual",
) -> dict[str, Any]:
    clean_kind = "income" if str(kind).strip().lower() == "income" else "expense"
    clean_amt = round(abs(float(amount)), 2)
    clean_desc = str(description or "").strip()[:240] or "Transaction"
    clean_cat = str(category or "").strip() or classify_finance_category(clean_desc, clean_kind)
    clean_date = str(tx_date or "").strip()[:10] or date.today().isoformat()
    clean_src = "csv" if source == "csv" else "manual"
    now = utc_now()
    with db.connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO finance_transactions (kind, amount, category, description, tx_date, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (clean_kind, clean_amt, clean_cat, clean_desc, clean_date, clean_src, now),
        )
        row = conn.execute("SELECT * FROM finance_transactions WHERE id = ?", (cur.lastrowid,)).fetchone()
    db.log_activity("finance.tx", f"{clean_kind.upper()} {clean_amt:.2f} [{clean_cat}] - {clean_desc[:60]}")
    return dict(row)


def import_csv_transactions(db: Any, csv_text: str) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    imported: list[dict[str, Any]] = []
    skipped = 0
    for row in reader:
        norm = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
        raw_amt = norm.get("amount") or norm.get("value") or ""
        desc = norm.get("description") or norm.get("memo") or norm.get("title") or norm.get("note") or ""
        if not raw_amt or not desc:
            skipped += 1
            continue
        try:
            amt_val = float(raw_amt.replace(",", "").replace("$", "").replace("₹", ""))
        except ValueError:
            skipped += 1
            continue
        raw_kind = (norm.get("kind") or norm.get("type") or "").lower()
        kind = "income" if raw_kind in ("income", "credit", "deposit") or (not raw_kind and amt_val > 0 and "salary" in desc.lower()) else "expense"
        if amt_val < 0:
            kind = "expense"
        tx_date = norm.get("date") or norm.get("tx_date") or date.today().isoformat()
        cat = norm.get("category") or ""
        imported.append(add_transaction(db, kind=kind, amount=abs(amt_val), description=desc, category=cat, tx_date=tx_date, source="csv"))
    return {"ok": True, "imported_count": len(imported), "skipped_count": skipped, "summary": get_finance_summary(db)}


def upsert_budget(db: Any, category: str, monthly_limit: float) -> dict[str, Any]:
    clean_cat = str(category or "").strip() or "General"
    clean_lim = round(max(0.0, float(monthly_limit)), 2)
    now = utc_now()
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO finance_budgets (category, monthly_limit, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(category) DO UPDATE SET monthly_limit = excluded.monthly_limit, updated_at = excluded.updated_at
            """,
            (clean_cat, clean_lim, now),
        )
        row = conn.execute("SELECT * FROM finance_budgets WHERE category = ?", (clean_cat,)).fetchone()
    return dict(row)


def delete_transaction(db: Any, tx_id: int) -> bool:
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM finance_transactions WHERE id = ?", (tx_id,))
        return cur.rowcount > 0


def get_finance_summary(db: Any) -> dict[str, Any]:
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM finance_transactions ORDER BY tx_date DESC, id DESC LIMIT 100").fetchall()
        budget_rows = conn.execute("SELECT * FROM finance_budgets ORDER BY category ASC").fetchall()

    total_income = 0.0
    total_expense = 0.0
    by_category: dict[str, float] = {}
    for r in rows:
        amt = float(r["amount"])
        if r["kind"] == "income":
            total_income += amt
        else:
            total_expense += amt
            by_category[r["category"]] = round(by_category.get(r["category"], 0.0) + amt, 2)

    budgets: list[dict[str, Any]] = []
    alerts: list[str] = []
    for b in budget_rows:
        cat = str(b["category"])
        lim = float(b["monthly_limit"])
        spent = round(by_category.get(cat, 0.0), 2)
        pct = round((spent / lim) * 100.0, 1) if lim > 0 else 0.0
        exceeded = lim > 0 and spent >= lim
        if exceeded:
            alerts.append(f"{cat} exceeded ({spent:.0f} / {lim:.0f})")
        budgets.append({"category": cat, "monthly_limit": lim, "spent": spent, "pct": pct, "exceeded": exceeded})

    return {
        "total_income": round(total_income, 2),
        "total_expense": round(total_expense, 2),
        "net_balance": round(total_income - total_expense, 2),
        "by_category": by_category,
        "categories": FINANCE_CATEGORIES,
        "budgets": budgets,
        "alerts": alerts,
        "recent_transactions": [dict(r) for r in rows[:25]],
    }
