"""Generates SYNTHETIC, deliberately messy partner shipment files for the intake module.

    python scripts/make_partner_samples.py     -> data/partners/incoming/

Five fictional supplier feeds in five shapes (UTF-8-BOM CSV, cp1252 semicolon
CSV with decimal commas, UTF-16 pipe-delimited text, Excel with a merged
two-row header, nested JSON). Good rows carry harmless mess the pipeline must
clean up (lower-case or dashed codes, thousands separators, currency aliases);
about 1 row in 9 carries exactly one injected defect. Every injected defect is
written to _injected_defects.json, which the tests compare with the quarantine.
No real partner, company or shipment is represented.
"""
from __future__ import annotations

import csv
import io
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
OUT = ROOT / "data" / "partners" / "incoming"
SEED = 4242
DEFECT_RATE = 0.11

rng = np.random.default_rng(SEED)
skus = pd.read_csv(ROOT / "powerbi" / "data" / "dim_sku.csv", dtype={"unit_cost": float})
PLANTS = ["P01", "P02", "P03"]


def supplier_skus(sup):
    return skus[skus.supplier_id == sup]


def other_supplier_sku(sup):
    return str(rng.choice(skus[skus.supplier_id != sup].sku_id))


def base_rows(sup: str, n: int, prefix: str):
    s = supplier_skus(sup)
    rows = []
    for i in range(n):
        k = s.iloc[int(rng.integers(0, len(s)))]
        rows.append({
            "ref": f"{prefix}-{2600000 + i * 7 + int(rng.integers(0, 7))}",
            "sku": k.sku_id, "plant": str(rng.choice(PLANTS)),
            "date": date(2026, 9, 1) + timedelta(days=int(rng.integers(0, 105))),
            "qty": int(rng.integers(1, 480)), "price": round(float(k.unit_cost) * float(rng.uniform(0.9, 1.15)) * 83, 2),
            "currency": "INR",
        })
    return rows


def messy_code(code: str) -> str:
    """Harmless variations the pipeline must normalise: 's008', 'S-8', ' S008 '."""
    r = rng.random()
    if r < 0.10:
        return code.lower()
    if r < 0.18:
        return f"{code[0]}-{int(code[1:])}"
    if r < 0.24:
        return f" {code} "
    return code


def pick_defects(n: int, kinds: list[str]):
    out = {}
    for i in range(1, n):  # never the first row, so a duplicate always has an original before it
        if rng.random() < DEFECT_RATE:
            out[i] = str(rng.choice(kinds))
    return out


def apply_defect(row: dict, kind: str, rows: list[dict], i: int, sup: str):
    r = dict(row)
    if kind == "missing_sku_id": r["sku"] = ""
    elif kind == "missing_quantity": r["qty"] = ""
    elif kind == "missing_shipment_ref": r["ref"] = ""
    elif kind == "unparseable_date": r["date"] = "TBC"
    elif kind == "date_in_future": r["date"] = date(2027, 3, 1)
    elif kind == "date_before_2020": r["date"] = date(2019, 6, 30)
    elif kind == "non_numeric_quantity": r["qty"] = "twelve"
    elif kind == "non_integer_quantity": r["qty"] = 2.5
    elif kind == "non_positive_quantity": r["qty"] = int(rng.choice([0, -5]))
    elif kind == "non_numeric_price": r["price"] = "N/A"
    elif kind == "negative_price": r["price"] = -abs(float(r["price"]))
    elif kind == "unknown_currency": r["currency"] = "GBP"
    elif kind == "missing_currency": r["currency"] = ""; r["no_symbol"] = True
    elif kind == "unknown_sku": r["sku"] = "S999"
    elif kind == "unknown_plant": r["plant"] = "P99"
    elif kind == "sku_not_supplied_by_partner": r["sku"] = other_supplier_sku(sup)
    elif kind == "duplicate":
        j = int(rng.integers(0, i))
        while rows[j].get("_defect"):
            j = int(rng.integers(0, i))
        r = {**rows[j], "_dup_of": j}
    elif kind == "malformed_row": r["malformed"] = True
    r["_defect"] = kind
    return r


def build(sup, n, prefix, kinds):
    rows = base_rows(sup, n, prefix)
    defects = pick_defects(n, kinds)
    out = []
    for i, row in enumerate(rows):
        out.append(apply_defect(row, defects[i], out, i, sup) if i in defects else row)
    return out


def fmt_num(x, decimal=".", thousands=False):
    if isinstance(x, str):
        return x
    if isinstance(x, int):
        return str(x)
    s = f"{x:,.2f}" if thousands else f"{x:.2f}"
    if decimal == ",":
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return s


def fmt_date(d, f):
    return d if isinstance(d, str) else d.strftime(f)


def write_delimited(path, header, records, delimiter, encoding, malformed_flags):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter, lineterminator="\r\n")
    w.writerow(header)
    for rec, bad in zip(records, malformed_flags):
        w.writerow(rec + (["EXTRA FIELD"] if bad else []))
    path.write_bytes(buf.getvalue().encode(encoding))


def manifest_entries(partner, rows, row_id):
    return [{"partner_id": partner, "source_row": row_id(i), "reason": r["_defect"]}
            for i, r in enumerate(rows) if r.get("_defect")]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = []

    # 1. northwind: UTF-8 with BOM, comma CSV, ISO dates, thousands separators in price
    rows = build("SUP01", 220, "NW", ["missing_sku_id", "missing_quantity", "unparseable_date", "date_in_future",
                                      "non_numeric_quantity", "non_positive_quantity", "unknown_sku", "unknown_plant",
                                      "unknown_currency", "duplicate", "malformed_row", "sku_not_supplied_by_partner"])
    recs = [[r["ref"], messy_code(r["sku"]) if r["sku"] else "", r["plant"], fmt_date(r["date"], "%Y-%m-%d"),
             str(r["qty"]), fmt_num(r["price"], thousands=rng.random() < 0.3),
             r["currency"] if r["currency"] != "INR" else str(rng.choice(["INR", "inr", "Rs"]))] for r in rows]
    write_delimited(OUT / "northwind_shipments.csv", ["Shipment Ref", "SKU", "Plant", "Ship Date", "Qty", "Unit Price", "Currency"],
                    recs, ",", "utf-8-sig", [r.get("malformed", False) for r in rows])
    manifest += manifest_entries("northwind", rows, lambda i: i + 2)

    # 2. rheinwerk: cp1252, semicolons, DD.MM.YYYY, decimal comma, extra notes column with umlauts
    rows = build("SUP02", 180, "RW", ["missing_shipment_ref", "unparseable_date", "date_before_2020", "non_integer_quantity",
                                      "non_numeric_price", "negative_price", "unknown_plant", "duplicate", "unknown_currency"])
    notes = ["Lieferung für Werk", "Größe geprüft", "Rückfrage – Menge", ""]
    recs = [[r["ref"], messy_code(r["sku"]), r["plant"], fmt_date(r["date"], "%d.%m.%Y"),
             fmt_num(r["qty"], ",") if not isinstance(r["qty"], int) else str(r["qty"]),
             fmt_num(r["price"], ","), r["currency"],
             str(rng.choice(notes))] for r in rows]
    write_delimited(OUT / "rheinwerk_lieferungen.csv", ["Lieferschein", "Artikel", "Werk", "Datum", "Menge", "Preis", "Währung", "Bemerkung"],
                    recs, ";", "cp1252", [False] * len(rows))
    manifest += manifest_entries("rheinwerk", rows, lambda i: i + 2)

    # 3. bayline: UTF-16, pipe-delimited, MM/DD/YYYY, currency only as a price symbol
    rows = build("SUP03", 160, "BL", ["missing_plant_id", "unparseable_date", "non_numeric_quantity", "missing_currency",
                                      "unknown_sku", "duplicate", "sku_not_supplied_by_partner", "malformed_row"])
    recs = []
    for r in rows:
        if r.get("_defect") == "missing_plant_id":
            r["plant"] = ""
        price = r["price"]
        p = price if isinstance(price, str) else ("" if r.get("no_symbol") else "₹") + fmt_num(price)
        recs.append([r["ref"], messy_code(r["sku"]), messy_code(r["plant"]) if r["plant"] else "",
                     fmt_date(r["date"], "%m/%d/%Y"), str(r["qty"]), p])
    write_delimited(OUT / "bayline_export.txt", ["ref_no", "item_code", "dest", "shipped", "units", "price_each"],
                    recs, "|", "utf-16", [r.get("malformed", False) for r in rows])
    manifest += manifest_entries("bayline", rows, lambda i: i + 2)

    # 4. deccan: Excel, title row + two-row merged header, cases of 12, text and real dates, totals row
    from openpyxl import Workbook
    rows = build("SUP04", 150, "DC", ["missing_sku_id", "unparseable_date", "non_numeric_quantity", "non_positive_quantity",
                                      "unknown_plant", "duplicate", "sku_not_supplied_by_partner", "negative_price"])
    wb = Workbook(); ws = wb.active; ws.title = "Dispatch"
    ws["A1"] = "Deccan Components - Dispatch Report (SYNTHETIC SAMPLE)"; ws.merge_cells("A1:F1")
    for col, (parent, a, b) in zip(["A", "C", "E"], [("Dispatch", "Challan No", "Date"), ("Item", "Code", "Plant"),
                                                     ("Amounts", "Cases", "Rate per case")]):
        nxt = chr(ord(col) + 1)
        ws[f"{col}2"] = parent; ws.merge_cells(f"{col}2:{nxt}2")
        ws[f"{col}3"] = a; ws[f"{nxt}3"] = b
    for i, r in enumerate(rows):
        cases = r["qty"] if not isinstance(r["qty"], int) else max(1, r["qty"] // 12) if r["qty"] > 0 else r["qty"]
        d = r["date"]
        dval = d if isinstance(d, str) else (d.strftime("%d-%m-%Y") if rng.random() < 0.25 else datetime(d.year, d.month, d.day))
        price = r["price"] if isinstance(r["price"], str) else round(r["price"] * 12, 2)
        ws.append([r["ref"], dval, r["sku"], r["plant"], cases, price])
    ws.append(["Total", None, None, None, f"=SUM(E4:E{3 + len(rows)})", None])
    wb.save(OUT / "deccan_dispatch_report.xlsx")
    manifest += manifest_entries("deccan", rows, lambda i: i + 4)

    # 5. kaveri: nested JSON, shipment records with line arrays; defects at line and record level
    records, kaveri_manifest = [], []
    s = supplier_skus("SUP05")
    for ri in range(1, 61):
        n_lines = int(rng.integers(1, 5))
        d = date(2026, 9, 1) + timedelta(days=int(rng.integers(0, 105)))
        rec = {"asn_id": f"KV{88000 + ri}", "ship_to": {"plant": str(rng.choice(PLANTS))},
               "shipped_at": d.strftime("%Y-%m-%dT10:30:00Z"), "currency": "INR", "lines": []}
        record_defect = None
        roll = rng.random()
        if roll < 0.04:
            record_defect = "missing_plant_id"; rec["ship_to"] = {}
        elif roll < 0.07:
            record_defect = "date_in_future"; rec["shipped_at"] = "2027-02-10T09:00:00Z"
        elif roll < 0.09:
            record_defect = "missing_sku_id"; n_lines = 0  # an ASN that arrived with no lines
        used = set()
        for li in range(1, n_lines + 1):
            k = s.iloc[int(rng.integers(0, len(s)))]
            while k.sku_id in used:
                k = s.iloc[int(rng.integers(0, len(s)))]
            used.add(k.sku_id)
            line = {"sku": k.sku_id, "qty": int(rng.integers(1, 300)), "unit_price": f"{float(k.unit_cost) * 83:.2f}"}
            reason = record_defect
            if record_defect is None and rng.random() < 0.07:
                reason = str(rng.choice(["non_numeric_quantity", "unknown_sku", "non_numeric_price"]))
                if reason == "non_numeric_quantity": line["qty"] = "n/a"
                elif reason == "unknown_sku": line["sku"] = "S000"
                else: line["unit_price"] = "abc"
            rec["lines"].append(line)
            if reason:
                kaveri_manifest.append({"partner_id": "kaveri", "source_row": f"record {ri} line {li}", "reason": reason})
        if n_lines == 0:
            kaveri_manifest.append({"partner_id": "kaveri", "source_row": f"record {ri} line 1", "reason": "missing_sku_id"})
        records.append(rec)
    (OUT / "kaveri_asn.json").write_text(json.dumps({"partner": "Kaveri Industrial (SYNTHETIC)", "data": {"shipments": records}},
                                                    indent=2), encoding="utf-8")
    manifest += kaveri_manifest

    (OUT / "_injected_defects.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(f"wrote 5 SYNTHETIC partner files and {len(manifest)} injected defects to {OUT}")


if __name__ == "__main__":
    main()
