"""Money on an order: which supplier offer each item was (or will be) bought from, its cost, what the customer
paid, the payment fee and the profit. All amounts are in the order's currency."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from app.db.models import Order, OrderItem, SupplierOffer
from app.pricing.engine import PricingError, Rates

CENT = Decimal("0.01")
# Item states in which the supplier price is what was actually paid (before that it is the planned cost).
BOUGHT = ("purchased", "delivered", "refunded")


def _dec(v: Any) -> Decimal | None:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


@dataclass
class ItemMoney:
    supplier: str | None
    seller: str | None
    offer_ref: str | None
    cost_unit: Decimal | None  # supplier price per key, in the supplier's currency
    cost_currency: str | None
    cost: Decimal | None  # whole line, in the order currency
    cost_basis: str  # paid | planned | unknown
    revenue: Decimal
    fee: Decimal
    profit: Decimal | None
    margin: Decimal | None  # percent of revenue


def _convert(amount: Decimal, src: str | None, dst: str, rates: Rates) -> Decimal | None:
    if not src or src.upper() == dst.upper():
        return amount
    try:
        return amount * rates.get(src.upper(), dst.upper())
    except PricingError:
        return None


def payment_fee(order: Order, rates: Rates) -> Decimal | None:
    pay = (order.details or {}).get("payment") or {}
    fee = _dec(pay.get("fee"))
    if fee is None:
        return None
    return _convert(fee, pay.get("fee_currency") or order.currency, order.currency, rates)


def item_money(
    order: Order,
    item: OrderItem,
    offer: SupplierOffer | None,
    supplier_name: str | None,
    fee_total: Decimal | None,
    rates: Rates,
) -> ItemMoney:
    revenue = (Decimal(item.unit_price) * item.quantity).quantize(CENT)
    total = Decimal(order.total) if order.total else Decimal("0")
    fee = ((fee_total or Decimal("0")) * revenue / total).quantize(CENT) if total > 0 else Decimal("0")
    unit = _dec(item.supplier_cost) if item.supplier_cost is not None else None
    ccy = item.supplier_currency or (offer.currency if offer else None)
    if unit is None and offer is not None and item.status == "pending":
        unit = _dec(offer.supplier_price)  # not picked yet: the offer it would be bought from
    cost = None
    if unit is not None:
        conv = _convert(unit * item.quantity, ccy, order.currency, rates)
        cost = conv.quantize(CENT) if conv is not None else None
    basis = "unknown" if cost is None else ("paid" if item.status in BOUGHT else "planned")
    profit = (revenue - cost - fee).quantize(CENT) if cost is not None else None
    margin = None
    if profit is not None and revenue > 0:
        margin = (profit / revenue * 100).quantize(Decimal("0.1"))
    return ItemMoney(
        supplier=supplier_name,
        seller=offer.seller_id if offer else None,
        offer_ref=offer.external_offer_id if offer else None,
        cost_unit=unit,
        cost_currency=ccy,
        cost=cost,
        cost_basis=basis,
        revenue=revenue,
        fee=fee,
        profit=profit,
        margin=margin,
    )


def order_money(
    order: Order, lines: list[ItemMoney], fee_total: Decimal | None, deposit: Decimal = Decimal("0")
) -> dict[str, Any]:
    """Whole order: everything the customer paid (also PRO, service fee...) minus supplier cost and the
    payment fee. `deposit`: what a pre-order paid earlier, when this order pays its balance."""
    total = (Decimal(order.total or 0) + deposit).quantize(CENT)
    known = all(line.cost is not None for line in lines)
    cost = sum((line.cost or Decimal("0") for line in lines), Decimal("0")).quantize(CENT)
    fee = (fee_total or Decimal("0")).quantize(CENT)
    profit = (total - cost - fee).quantize(CENT) if known else None
    return {
        "sold": str(total),
        "deposit": str(deposit.quantize(CENT)) if deposit else None,
        "omg_items": str(sum((line.revenue for line in lines), Decimal("0")).quantize(CENT)),
        "supplier_cost": str(cost) if known else None,
        "cost_basis": "paid" if known and all(x.cost_basis == "paid" for x in lines) else "planned",
        "payment_fee": str(fee) if fee_total is not None else None,
        "profit": str(profit) if profit is not None else None,
        "margin": (
            str((profit / total * 100).quantize(Decimal("0.1"))) if profit is not None and total > 0 else None
        ),
    }
