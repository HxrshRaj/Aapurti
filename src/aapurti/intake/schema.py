"""Canonical schema for partner shipment feeds: mapping, parsing, validation.

Each row either becomes one clean canonical row, or goes to quarantine with
exactly one reason: the FIRST rule it breaks, in the order of ``RULES_IN_ORDER``
(same "first failing rule wins" convention as pipeline/silver.py). Among rows
that pass every rule, only the first per (partner, shipment_ref, sku_id) is
kept; later ones are quarantined as ``duplicate``.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import pandas as pd

CANONICAL_COLUMNS = [
    "partner_id", "supplier_id", "shipment_ref", "sku_id", "plant_id", "ship_date",
    "quantity_units", "unit_price", "currency", "source_file", "source_row",
]
REQUIRED = ["shipment_ref", "sku_id", "plant_id", "ship_date", "quantity"]
CURRENCIES = {"INR", "USD", "EUR"}
CURRENCY_ALIASES = {"RS": "INR", "RS.": "INR", "₹": "INR", "INR": "INR", "$": "USD", "US$": "USD", "USD": "USD",
                    "€": "EUR", "EUR": "EUR", "EURO": "EUR"}
SYMBOLS = {"₹": "INR", "$": "USD", "€": "EUR"}
MIN_DATE = date(2020, 1, 1)

RULES_IN_ORDER = [
    "malformed_row", "missing_shipment_ref", "missing_sku_id", "missing_plant_id", "missing_ship_date",
    "missing_quantity", "unparseable_date", "date_before_2020", "date_in_future", "non_numeric_quantity",
    "non_integer_quantity", "non_positive_quantity", "non_numeric_price", "negative_price", "missing_currency",
    "unknown_currency", "unknown_sku", "unknown_plant", "sku_not_supplied_by_partner", "duplicate",
]


@dataclass
class PartnerConfig:
    partner_id: str
    supplier_id: str
    file: str
    format: str  # csv | xlsx | json
    columns: dict[str, str]  # source column -> canonical field (or "quantity"/"unit_price"/"currency")
    date_formats: list[str]
    decimal: str = "."
    quantity_multiplier: int = 1  # e.g. 12 when a partner reports cases of 12
    default_currency: str | None = None
    reader_options: dict = field(default_factory=dict)


@dataclass
class MasterData:
    skus: dict[str, str]  # sku_id -> supplier_id
    plants: set[str]


# ------------------------------------------------------------------ parsing
def normalize_code(value: str, prefix: str, width: int) -> tuple[str, bool]:
    """'s-7', 'S 007', 's007' -> 'S007'. Returns (value, changed)."""
    raw = value
    v = re.sub(r"[\s\-_.]", "", value.upper())
    m = re.fullmatch(rf"{prefix}0*(\d{{1,{width}}})", v)
    if m:
        v = f"{prefix}{int(m.group(1)):0{width}d}"
    return v, v != raw


def parse_date(value: str, formats: list[str]) -> date | None:
    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def parse_number(value: str, decimal: str) -> float | None:
    v = value.strip().replace("\u00a0", "").replace(" ", "")
    for sym in SYMBOLS:
        v = v.replace(sym, "")
    v = re.sub(r"(?i)^(rs\.?|inr|usd|eur)", "", v)
    if decimal == ",":
        v = v.replace(".", "").replace(",", ".")
    else:
        v = v.replace(",", "")
    if not re.fullmatch(r"-?\d+(\.\d+)?", v):
        return None
    return float(v)


def currency_from(value: str, price_text: str, default: str | None) -> tuple[str | None, str]:
    """Returns (currency or None, how) with how in {'given', 'symbol', 'default', 'missing'}."""
    if value.strip():
        return CURRENCY_ALIASES.get(value.strip().upper(), value.strip().upper()), "given"
    for sym, code in SYMBOLS.items():
        if sym in price_text:
            return code, "symbol"
    if default:
        return default, "default"
    return None, "missing"


# ---------------------------------------------------------------- validate
def map_columns(raw: pd.DataFrame, cfg: PartnerConfig) -> tuple[pd.DataFrame, list[str]]:
    """Renames partner columns to canonical field names. Returns (frame, unmapped source columns)."""
    missing = [c for c in cfg.columns if c not in raw.columns]
    if missing:
        raise ValueError(f"{cfg.partner_id}: expected columns not found in {cfg.file}: {missing}; got {list(raw.columns)}")
    mapped = raw.rename(columns=cfg.columns)
    unmapped = [c for c in raw.columns if c not in cfg.columns and not c.startswith("_")]
    for f in ["shipment_ref", "sku_id", "plant_id", "ship_date", "quantity", "unit_price", "currency"]:
        if f not in mapped.columns:
            mapped[f] = ""
    if "_structure_error" not in mapped.columns:
        mapped["_structure_error"] = ""
    return mapped, unmapped


def validate(mapped: pd.DataFrame, cfg: PartnerConfig, master: MasterData, as_of: date):
    clean, quarantine = [], []
    counters = {"sku_code_normalized": 0, "plant_code_normalized": 0, "currency_from_symbol": 0,
                "currency_defaulted": 0, "quantity_unit_converted": 0}
    seen: set[tuple[str, str]] = set()
    raw_cols = [c for c in mapped.columns if not c.startswith("_")]
    for rec in mapped.to_dict("records"):
        reason, out = _check_row(rec, cfg, master, as_of, counters)
        if reason is None:
            key = (out["shipment_ref"], out["sku_id"])
            if key in seen:
                reason = "duplicate"
            else:
                seen.add(key)
                clean.append(out)
                continue
        quarantine.append({
            "partner_id": cfg.partner_id, "source_file": cfg.file, "source_row": rec["_source_row"],
            "reason": reason, "raw": json.dumps({c: rec[c] for c in raw_cols}, ensure_ascii=False),
        })
    return (pd.DataFrame(clean, columns=CANONICAL_COLUMNS),
            pd.DataFrame(quarantine, columns=["partner_id", "source_file", "source_row", "reason", "raw"]),
            counters)


def _check_row(rec: dict, cfg: PartnerConfig, master: MasterData, as_of: date, counters: dict):
    if rec.get("_structure_error"):
        return "malformed_row", None
    for f in REQUIRED:
        if not str(rec.get(f, "")).strip():
            return f"missing_{f}", None
    d = parse_date(rec["ship_date"].strip(), cfg.date_formats)
    if d is None:
        return "unparseable_date", None
    if d < MIN_DATE:
        return "date_before_2020", None
    if d > as_of:
        return "date_in_future", None
    q = parse_number(rec["quantity"], cfg.decimal)
    if q is None:
        return "non_numeric_quantity", None
    if not float(q).is_integer():
        return "non_integer_quantity", None
    units = int(q) * cfg.quantity_multiplier
    if units <= 0:
        return "non_positive_quantity", None
    price = None
    price_text = str(rec.get("unit_price", ""))
    if price_text.strip():
        price = parse_number(price_text, cfg.decimal)
        if price is None:
            return "non_numeric_price", None
        if price < 0:
            return "negative_price", None
        if cfg.quantity_multiplier != 1:
            price = price / cfg.quantity_multiplier  # price per case -> per unit
    currency, how = currency_from(str(rec.get("currency", "")), price_text, cfg.default_currency)
    if currency is None:
        return "missing_currency", None
    if currency not in CURRENCIES:
        return "unknown_currency", None
    sku, sku_changed = normalize_code(rec["sku_id"], "S", 3)
    plant, plant_changed = normalize_code(rec["plant_id"], "P", 2)
    if sku not in master.skus:
        return "unknown_sku", None
    if plant not in master.plants:
        return "unknown_plant", None
    if master.skus[sku] != cfg.supplier_id:
        return "sku_not_supplied_by_partner", None
    counters["sku_code_normalized"] += sku_changed
    counters["plant_code_normalized"] += plant_changed
    counters["currency_from_symbol"] += how == "symbol"
    counters["currency_defaulted"] += how == "default"
    counters["quantity_unit_converted"] += cfg.quantity_multiplier != 1
    return None, {
        "partner_id": cfg.partner_id, "supplier_id": cfg.supplier_id, "shipment_ref": rec["shipment_ref"].strip(),
        "sku_id": sku, "plant_id": plant, "ship_date": d.isoformat(), "quantity_units": units,
        "unit_price": None if price is None else round(price, 4), "currency": currency,
        "source_file": cfg.file, "source_row": rec["_source_row"],
    }
