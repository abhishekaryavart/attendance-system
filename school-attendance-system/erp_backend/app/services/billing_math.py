"""Deterministic Decimal financial calculations, rounding & canonical billing keys (Step 8)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from typing import Any

from app.utils.exceptions import ValidationError

ZERO = Decimal("0.00")
HUNDRED = Decimal("100.00")
TWOPLACES = Decimal("0.01")

ROUNDING_MODES: dict[str, Any] = {
    "HALF_UP": ROUND_HALF_UP,
    "FLOOR": ROUND_FLOOR,
    "CEILING": ROUND_CEILING,
}


def parse_decimal(
    raw: Any,
    field_name: str,
    *,
    min_value: Decimal | None = ZERO,
    max_value: Decimal | None = None,
    allow_none: bool = False,
) -> Decimal | None:
    """Parse monetary inputs strictly into quantized Decimal(0.01) without binary float math."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if allow_none:
            return None
        raise ValidationError(f"Field '{field_name}' is required.", error_code="MISSING_FIELD")
    if isinstance(raw, bool):
        raise ValidationError(f"Field '{field_name}' must be a numeric monetary amount.")
    try:
        dec = Decimal(str(raw).strip()).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"Field '{field_name}' must be a valid decimal amount.") from exc
    if min_value is not None and dec < min_value:
        raise ValidationError(f"Field '{field_name}' must be >= {min_value}.")
    if max_value is not None and dec > max_value:
        raise ValidationError(f"Field '{field_name}' must be <= {max_value}.")
    return dec


def to_money(value: Decimal | int | str | None, rounding_mode: str = "HALF_UP") -> Decimal:
    """Quantize a Decimal cleanly to NUMERIC(12,2) using configured rounding policy."""
    if value is None:
        return ZERO
    mode = ROUNDING_MODES.get((rounding_mode or "HALF_UP").upper(), ROUND_HALF_UP)
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    return dec.quantize(TWOPLACES, rounding=mode)


def money_str(value: Decimal | int | str | None) -> str:
    return f"{to_money(value):.2f}"


def canonical_obligation_key(
    frequency: str,
    *,
    academic_year_code: str,
    billing_period_code: str,
    installment_no: int | None = None,
) -> tuple[str, bool]:
    """Build canonical billing obligation key & one-time charge flag.

    Separates monthly/quarterly/half-yearly/annual/exam/custom obligations so coexisting
    frequencies never falsely collide, while enforcing strict ONE_TIME charge uniqueness.
    """
    freq = (frequency or "MONTHLY").strip().upper()
    bp_clean = billing_period_code.strip().upper()
    ay_clean = academic_year_code.strip().upper()
    inst_suffix = f":INST-{int(installment_no)}" if installment_no is not None else ""

    if freq == "ONE_TIME":
        return (f"ONE_TIME{inst_suffix}", installment_no is None)
    if freq == "ANNUAL":
        return (f"ANNUAL:{ay_clean}{inst_suffix}", False)
    if freq == "EXAM_SPECIFIC":
        return (f"EXAM:{bp_clean}{inst_suffix}", False)
    return (f"{freq}:{bp_clean}{inst_suffix}", False)


def compute_mid_session_amount(
    base_amount: Decimal,
    *,
    enrolled_date: date | None,
    period_start: date | None,
    period_end: date | None,
    mid_session_policy: str,
    rounding_mode: str = "HALF_UP",
) -> tuple[Decimal, bool]:
    """Apply explicit school mid-session billing policy without silent proration.

    Returns (adjusted_base_amount, should_skip_period).
    """
    clean_base = to_money(base_amount, rounding_mode)
    if (
        enrolled_date is None
        or period_start is None
        or period_end is None
        or enrolled_date <= period_start
    ):
        return clean_base, False

    policy = (mid_session_policy or "FULL_PERIOD").upper()
    if policy == "FULL_PERIOD":
        return clean_base, False
    if policy == "NEXT_PERIOD":
        # Enrolled strictly after period began -> defer to next billing period
        return ZERO, True
    if policy == "PRORATE_BY_DAYS":
        if enrolled_date > period_end:
            return ZERO, True
        total_days = Decimal((period_end - period_start).days + 1)
        active_days = Decimal((period_end - enrolled_date).days + 1)
        if total_days <= 0:
            return clean_base, False
        prorated = to_money((clean_base * active_days) / total_days, rounding_mode)
        return prorated, False
    return clean_base, False


def _single_discount_value(
    amount_base: Decimal,
    *,
    discount_type: str,
    discount_value: Decimal,
    max_discount_amount: Decimal | None,
    rounding_mode: str,
) -> Decimal:
    if amount_base <= ZERO:
        return ZERO
    if discount_type == "PERCENTAGE":
        disc = to_money((amount_base * discount_value) / HUNDRED, rounding_mode)
    else:
        disc = to_money(discount_value, rounding_mode)
    if max_discount_amount is not None:
        cap = to_money(max_discount_amount, rounding_mode)
        if disc > cap:
            disc = cap
    if disc > amount_base:
        disc = amount_base
    if disc < ZERO:
        disc = ZERO
    return disc


def compute_line_concessions(
    base_amount: Decimal,
    fee_head_id: str,
    eligible_discounts: list[Any],
    *,
    allow_discount_stacking: bool,
    discount_stacking_mode: str,
    max_total_discount_percent: Decimal,
    rounding_mode: str = "HALF_UP",
) -> tuple[Decimal, list[dict[str, Any]]]:
    """Deterministically apply eligible approved concessions without negative totals.

    Default behavior (`allow_discount_stacking=False`): picks the single highest effective
    discount only; never auto-stacks unless explicitly configured on `school_billing_policies`.
    """
    base = to_money(base_amount, rounding_mode)
    if base <= ZERO or not eligible_discounts:
        return ZERO, []

    matching = [d for d in eligible_discounts if d.fee_head_id is None or d.fee_head_id == fee_head_id]
    if not matching:
        return ZERO, []

    max_cap = to_money((base * to_money(max_total_discount_percent, rounding_mode)) / HUNDRED, rounding_mode)
    if max_cap > base:
        max_cap = base

    # Sort deterministically: head-specific first (0 vs 1), stacking_order ASC, id ASC
    ordered = sorted(
        matching,
        key=lambda d: (0 if d.fee_head_id == fee_head_id else 1, d.stacking_order, d.id),
    )

    effective_mode = (discount_stacking_mode or "HIGHEST_ONLY").upper()
    if not allow_discount_stacking or effective_mode == "HIGHEST_ONLY":
        best_disc = ZERO
        best_row = None
        for d in ordered:
            amt = _single_discount_value(
                base,
                discount_type=d.discount_type,
                discount_value=d.discount_value,
                max_discount_amount=d.max_discount_amount,
                rounding_mode=rounding_mode,
            )
            if amt > best_disc:
                best_disc = amt
                best_row = d
        best_disc = min(best_disc, max_cap, base)
        if best_row is None or best_disc <= ZERO:
            return ZERO, []
        return best_disc, [
            {
                "discount_id": best_row.id,
                "concession_category": best_row.concession_category,
                "discount_type": best_row.discount_type,
                "discount_value": money_str(best_row.discount_value),
                "applied_amount": money_str(best_disc),
            }
        ]

    running_disc = ZERO
    snapshots: list[dict[str, Any]] = []
    remaining = base

    for d in ordered:
        if running_disc >= max_cap or remaining <= ZERO:
            break
        basis = remaining if effective_mode == "SEQUENTIAL_HEAD_FIRST" else base
        raw_d = _single_discount_value(
            basis,
            discount_type=d.discount_type,
            discount_value=d.discount_value,
            max_discount_amount=d.max_discount_amount,
            rounding_mode=rounding_mode,
        )
        room = max_cap - running_disc
        applied = min(raw_d, room, remaining)
        if applied <= ZERO:
            continue
        running_disc = to_money(running_disc + applied, rounding_mode)
        remaining = to_money(base - running_disc, rounding_mode)
        snapshots.append(
            {
                "discount_id": d.id,
                "concession_category": d.concession_category,
                "discount_type": d.discount_type,
                "discount_value": money_str(d.discount_value),
                "applied_amount": money_str(applied),
            }
        )
        if not d.is_stackable:
            break

    return running_disc, snapshots
