"""Spend tracking + hard caps. Call `guard()` BEFORE a paid call and `record()` after."""
from __future__ import annotations
from datetime import datetime
from zoneinfo import ZoneInfo
from core.config import budget as cfg
from database import db


class BudgetExceeded(RuntimeError):
    pass


def month_key(now: datetime | None = None) -> str:
    now = now or datetime.now(ZoneInfo("Asia/Kolkata"))
    return now.strftime("%Y-%m")


def spent(service: str | None = None, month: str | None = None) -> float:
    month = month or month_key()
    if service:
        r = db.one("SELECT COALESCE(SUM(cost_inr),0) s FROM costs WHERE month=? AND service=?", (month, service))
    else:
        r = db.one("SELECT COALESCE(SUM(cost_inr),0) s FROM costs WHERE month=?", (month,))
    return float(r["s"])


def usage(service: str, unit_name: str, month: str | None = None) -> float:
    r = db.one("SELECT COALESCE(SUM(units),0) u FROM costs WHERE month=? AND service=? AND unit_name=?",
               (month or month_key(), service, unit_name))
    return float(r["u"])


def guard(service: str, est_cost_inr: float) -> None:
    c = cfg()
    cap_total = float(c["monthly_cap_inr"])
    cap_svc = c["per_service_cap_inr"].get(service)
    if cap_svc is not None and float(cap_svc) <= 0 and est_cost_inr > 0:
        raise BudgetExceeded(f"{service} is disabled (cap 0). Approve it in config/budget.yaml first.")
    if spent() + est_cost_inr > cap_total:
        raise BudgetExceeded(f"Monthly cap ₹{cap_total:.0f} would be exceeded (spent ₹{spent():.2f}, +₹{est_cost_inr:.2f})")
    if cap_svc is not None and spent(service) + est_cost_inr > float(cap_svc):
        raise BudgetExceeded(f"{service} cap ₹{cap_svc} would be exceeded (spent ₹{spent(service):.2f})")


def record(service: str, operation: str, units: float, unit_name: str, cost_inr: float, ref: str = "") -> None:
    db.ex("INSERT INTO costs(month,service,operation,units,unit_name,cost_inr,ref) VALUES(?,?,?,?,?,?,?)",
          (month_key(), service, operation, units, unit_name, round(cost_inr, 4), ref))
    c = cfg()
    if spent() >= c["monthly_cap_inr"] * c["warn_at_fraction"]:
        db.event("warn", "budget", f"Spend ₹{spent():.0f} passed {int(c['warn_at_fraction']*100)}% of cap")


def usd(x: float) -> float:
    return x * float(cfg()["usd_inr"])


# ---- estimators ---------------------------------------------------------
def gemini_cost(in_tokens: int, out_tokens: int, grounded: bool = False) -> float:
    r = cfg()["rates_usd"]
    c = in_tokens / 1e6 * r["gemini_input_per_m"] + out_tokens / 1e6 * r["gemini_output_per_m"]
    if grounded:
        c += r["gemini_grounding_per_request"]
    return usd(c)


def claude_cost(in_tokens: int, out_tokens: int) -> float:
    r = cfg()["rates_usd"]
    return usd(in_tokens / 1e6 * r["claude_input_per_m"] + out_tokens / 1e6 * r["claude_output_per_m"])


def elevenlabs_cost(chars: int) -> float:
    """Marginal cost: 0 while inside plan allowance, overage rate beyond it."""
    r = cfg()["rates_usd"]
    used = usage("elevenlabs", "chars")
    over = max(0, used + chars - r["elevenlabs_plan_chars"]) - max(0, used - r["elevenlabs_plan_chars"])
    return usd(over / 1000 * r["elevenlabs_overage_per_1k_chars"])


def report(month: str | None = None) -> dict:
    month = month or month_key()
    rows = db.q("SELECT service, SUM(cost_inr) cost, SUM(units) units, unit_name, COUNT(*) calls "
                "FROM costs WHERE month=? GROUP BY service, unit_name", (month,))
    subs = cfg().get("subscriptions_inr", {})
    metered = sum(r["cost"] for r in rows)
    return {"month": month, "metered_inr": round(metered, 2), "subscriptions_inr": subs,
            "total_inr": round(metered + sum(subs.values()), 2), "cap_inr": cfg()["monthly_cap_inr"],
            "by_service": rows}
