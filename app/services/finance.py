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


def compute_money_basics_plan(
    db: Any,
    *,
    monthly_income: float | None = None,
    monthly_essentials: float | None = None,
    sip_monthly: float = 5000.0,
    annual_return_pct: float = 12.0,
    years: int = 5,
    current_emergency_fund: float = 0.0,
) -> dict[str, Any]:
    """Compute Boss's 50/30/20 Money Basics breakdown, emergency runway, and compound/SIP projection."""
    summary = get_finance_summary(db)
    by_cat = summary.get("by_category") or {}
    inferred_income = float(summary.get("total_income") or 0.0)
    income = round(float(monthly_income), 2) if monthly_income and float(monthly_income) > 0 else (inferred_income if inferred_income > 0 else 60000.0)

    needs_cats = ("Bills & Utilities", "Health", "Transport", "Food & Dining")
    actual_needs = round(sum(float(by_cat.get(c, 0.0)) for c in needs_cats), 2)
    if monthly_essentials and float(monthly_essentials) > 0:
        actual_needs = round(float(monthly_essentials), 2)
    actual_wants = round(float(by_cat.get("Shopping", 0.0)) + float(by_cat.get("Tech & Cloud", 0.0)) + float(by_cat.get("General", 0.0)), 2)
    actual_expense = round(float(summary.get("total_expense") or (actual_needs + actual_wants)), 2)
    actual_savings = round(max(0.0, income - actual_expense), 2)

    target_needs = round(income * 0.50, 2)
    target_wants = round(income * 0.30, 2)
    target_savings = round(income * 0.20, 2)

    monthly_burn = max(actual_needs, target_needs * 0.65, 1.0)
    target_6m_fund = round(monthly_burn * 6.0, 2)
    runway_months = round(float(current_emergency_fund) / monthly_burn, 1) if current_emergency_fund > 0 else round(actual_savings / monthly_burn, 1)

    # Compound SIP Future Value: P * [((1 + r)^n - 1) / r] * (1 + r)
    p = max(0.0, float(sip_monthly))
    r = max(0.0, float(annual_return_pct)) / 100.0 / 12.0
    n = max(1, int(years)) * 12
    invested = round(p * n, 2)
    if r > 0:
        fv = p * (((1.0 + r) ** n - 1.0) / r) * (1.0 + r)
    else:
        fv = invested
    fv = round(fv, 2)

    tips: list[str] = []
    if actual_wants > target_wants:
        tips.append(f"Wants spend ({actual_wants:.0f}) exceeds the 30% cap ({target_wants:.0f}). Trim discretionary subscriptions/orders.")
    if actual_savings < target_savings:
        tips.append(f"Savings rate is below 20% ({target_savings:.0f} target). Automate savings on payday first.")
    if runway_months < 6.0:
        tips.append(f"Build emergency fund toward 6 months of essentials ({target_6m_fund:.0f}) before taking high-risk bets.")
    if not tips:
        tips.append("Healthy 50/30/20 allocation and cash cushion on track.")

    return {
        "ok": True,
        "monthly_income": income,
        "rule_50_30_20": {
            "needs": {"target": target_needs, "actual": actual_needs, "target_pct": 50},
            "wants": {"target": target_wants, "actual": actual_wants, "target_pct": 30},
            "savings": {"target": target_savings, "actual": actual_savings, "target_pct": 20},
        },
        "emergency_fund": {
            "monthly_burn": round(monthly_burn, 2),
            "target_6m": target_6m_fund,
            "runway_months": runway_months,
        },
        "sip_projection": {
            "monthly_sip": round(p, 2),
            "years": max(1, int(years)),
            "annual_return_pct": round(float(annual_return_pct), 1),
            "total_invested": invested,
            "future_value": fv,
            "wealth_gain": round(fv - invested, 2),
        },
        "tips": tips,
    }
