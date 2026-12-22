"""Partner data intake: per-format readers, per-failure-type rules, end-to-end vs the injected-defect manifest."""
import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from aapurti.intake import readers
from aapurti.intake.partners import PARTNERS
from aapurti.intake.pipeline import INCOMING, OUT, load_master, run_intake
from aapurti.intake.schema import RULES_IN_ORDER, MasterData, PartnerConfig, map_columns, normalize_code, parse_number, validate

AS_OF = date(2026, 12, 20)


# ------------------------------------------------------------ per format
def test_csv_utf8_bom_comma(tmp_path):
    p = tmp_path / "a.csv"
    p.write_bytes("Ref,SKU\nA1,S001\n\nA2,S002\n".encode("utf-8-sig"))
    df, det = readers.read_delimited(p)
    assert det == {"format": "csv", "encoding": "utf-8-sig", "delimiter": ","}
    assert list(df.columns[:2]) == ["Ref", "SKU"]  # BOM not glued to the first header
    assert df["_source_row"].tolist() == [2, 4]  # blank line skipped, original line numbers kept


def test_csv_cp1252_semicolon_keeps_umlauts(tmp_path):
    p = tmp_path / "b.csv"
    p.write_bytes("Lieferschein;Währung;Bemerkung\nX;EUR;Größe – geprüft\n".encode("cp1252"))
    df, det = readers.read_delimited(p)
    assert det["encoding"] == "cp1252" and det["delimiter"] == ";"
    assert "Währung" in df.columns and df.loc[0, "Bemerkung"] == "Größe – geprüft"


def test_utf16_pipe(tmp_path):
    p = tmp_path / "c.txt"
    p.write_bytes("ref|units|price\nB1|4|₹10.00\n".encode("utf-16"))
    df, det = readers.read_delimited(p)
    assert det["encoding"] == "utf-16" and det["delimiter"] == "|"
    assert df.loc[0, "price"] == "₹10.00"


def test_wrong_field_count_is_flagged_not_guessed(tmp_path):
    p = tmp_path / "d.csv"
    p.write_text("a,b,c\n1,2,3\n1,2,3,4\n1,2\n", encoding="utf-8")
    df, _ = readers.read_delimited(p)
    assert df["_structure_error"].tolist() == ["", "4 fields, expected 3", "2 fields, expected 3"]


def test_excel_merged_two_row_header_and_totals_row(tmp_path):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    ws["A1"] = "Report title"; ws.merge_cells("A1:C1")
    ws["A2"] = "Dispatch"; ws.merge_cells("A2:B2"); ws["C2"] = "Amounts"
    ws["A3"], ws["B3"], ws["C3"] = "No", "Date", "Cases"
    ws.append(["D1", datetime(2026, 11, 5), 3.0])
    ws.append(["Total", None, "=SUM(C4:C4)"])
    p = tmp_path / "e.xlsx"; wb.save(p)
    df, det = readers.read_excel_merged(p, [2, 3])
    assert list(df.columns[:3]) == ["Dispatch / No", "Dispatch / Date", "Amounts / Cases"]
    assert df.iloc[0, :3].tolist() == ["D1", "2026-11-05", "3"]
    assert det["skipped_rows"] == [5] and len(df) == 1


def test_json_nested_flatten_one_row_per_line_and_empty_records_kept(tmp_path):
    p = tmp_path / "f.json"
    p.write_text(json.dumps({"data": {"shipments": [
        {"asn_id": "K1", "ship_to": {"plant": "P01"}, "lines": [{"sku": "S1", "qty": 2}, {"sku": "S2", "qty": 3}]},
        {"asn_id": "K2", "ship_to": {}, "lines": []},
    ]}}), encoding="utf-8")
    df, det = readers.read_json_nested(p, ["data", "shipments"], "lines",
                                       {"ref": "asn_id", "plant": "ship_to.plant", "sku": "line.sku", "qty": "line.qty"})
    assert det["records"] == 2
    assert df[["ref", "plant", "sku", "qty"]].values.tolist() == [["K1", "P01", "S1", "2"], ["K1", "P01", "S2", "3"], ["K2", "", "", ""]]
    assert df["_source_row"].tolist() == ["record 1 line 1", "record 1 line 2", "record 2 line 1"]


@pytest.mark.parametrize("cfg", PARTNERS, ids=lambda c: c.partner_id)
def test_every_sample_file_maps_to_the_canonical_schema(cfg):
    from aapurti.intake.pipeline import read_partner_file
    raw, _ = read_partner_file(INCOMING / cfg.file, cfg)
    mapped, _ = map_columns(raw, cfg)
    assert {"shipment_ref", "sku_id", "plant_id", "ship_date", "quantity"} <= set(mapped.columns)
    assert len(mapped) > 100


def test_missing_expected_column_is_a_clear_error():
    cfg = PartnerConfig("x", "SUP01", "x.csv", "csv", {"Ref": "shipment_ref", "Qty": "quantity"}, ["%Y-%m-%d"])
    with pytest.raises(ValueError, match="expected columns not found"):
        map_columns(pd.DataFrame({"Ref": ["1"], "_source_row": [2]}), cfg)


# -------------------------------------------------------- per failure type
MASTER = MasterData(skus={"S001": "SUP01", "S002": "SUP02"}, plants={"P01", "P02"})
CFG = PartnerConfig("t", "SUP01", "t.csv", "csv", {}, ["%Y-%m-%d"])
GOOD = {"shipment_ref": "R1", "sku_id": "S001", "plant_id": "P01", "ship_date": "2026-11-01", "quantity": "10",
        "unit_price": "12.50", "currency": "INR", "_source_row": 2, "_structure_error": ""}

CASES = {
    "malformed_row": {"_structure_error": "4 fields, expected 3"},
    "missing_shipment_ref": {"shipment_ref": " "},
    "missing_sku_id": {"sku_id": ""},
    "missing_plant_id": {"plant_id": ""},
    "missing_ship_date": {"ship_date": ""},
    "missing_quantity": {"quantity": ""},
    "unparseable_date": {"ship_date": "01/11/2026"},
    "date_before_2020": {"ship_date": "2019-12-31"},
    "date_in_future": {"ship_date": "2026-12-21"},
    "non_numeric_quantity": {"quantity": "ten"},
    "non_integer_quantity": {"quantity": "2.5"},
    "non_positive_quantity": {"quantity": "0"},
    "non_numeric_price": {"unit_price": "N/A"},
    "negative_price": {"unit_price": "-1"},
    "missing_currency": {"currency": ""},
    "unknown_currency": {"currency": "GBP"},
    "unknown_sku": {"sku_id": "S999"},
    "unknown_plant": {"plant_id": "P99"},
    "sku_not_supplied_by_partner": {"sku_id": "S002"},
}


def _run(rows, cfg=CFG):
    return validate(pd.DataFrame(rows), cfg, MASTER, AS_OF)


def test_every_rule_has_a_test_case():
    assert set(CASES) | {"duplicate"} == set(RULES_IN_ORDER)


@pytest.mark.parametrize("reason", list(CASES))
def test_each_failure_type_is_quarantined_with_its_reason(reason):
    clean, quarantine, _ = _run([{**GOOD, **CASES[reason]}])
    assert clean.empty
    assert quarantine.reason.tolist() == [reason]
    assert json.loads(quarantine.raw.iloc[0])["shipment_ref"] == {**GOOD, **CASES[reason]}["shipment_ref"]


def test_duplicate_keeps_the_first_and_quarantines_the_second():
    clean, quarantine, _ = _run([GOOD, {**GOOD, "_source_row": 3, "sku_id": "s-1"}])
    assert len(clean) == 1 and clean.source_row.tolist() == [2]
    assert quarantine[["source_row", "reason"]].values.tolist() == [[3, "duplicate"]]


def test_first_failing_rule_wins():
    _, q, _ = _run([{**GOOD, "sku_id": "", "quantity": "ten"}])
    assert q.reason.tolist() == ["missing_sku_id"]


def test_good_row_converts_to_canonical_types():
    clean, q, _ = _run([GOOD])
    assert q.empty
    r = clean.iloc[0]
    assert (r.ship_date, r.quantity_units, r.unit_price, r.currency, r.sku_id) == ("2026-11-01", 10, 12.5, "INR", "S001")


# ---------------------------------------------------- conversions / cleaning
def test_code_normalisation():
    assert normalize_code("s-1", "S", 3) == ("S001", True)
    assert normalize_code(" S001 ", "S", 3) == ("S001", True)
    assert normalize_code("p3", "P", 2) == ("P03", True)
    assert normalize_code("S001", "S", 3) == ("S001", False)


def test_number_parsing_decimal_comma_thousands_and_symbols():
    assert parse_number("1.234,50", ",") == 1234.5
    assert parse_number("1,234.50", ".") == 1234.5
    assert parse_number("₹950.00", ".") == 950.0
    assert parse_number("Rs. 12", ".") == 12.0
    assert parse_number("12a", ".") is None


def test_currency_aliases_symbols_and_defaults():
    clean, _, c = _run([{**GOOD, "currency": "Rs"}, {**GOOD, "shipment_ref": "R2", "currency": "", "unit_price": "₹5"}])
    assert clean.currency.tolist() == ["INR", "INR"] and c["currency_from_symbol"] == 1
    cfg = PartnerConfig("t", "SUP01", "t.csv", "csv", {}, ["%Y-%m-%d"], default_currency="INR")
    clean, _, c = _run([{**GOOD, "currency": ""}], cfg)
    assert clean.currency.tolist() == ["INR"] and c["currency_defaulted"] == 1


def test_cases_are_converted_to_units_and_price_per_unit():
    cfg = PartnerConfig("t", "SUP01", "t.csv", "csv", {}, ["%Y-%m-%d"], quantity_multiplier=12)
    clean, _, _ = _run([{**GOOD, "quantity": "3", "unit_price": "120"}], cfg)
    assert clean.quantity_units.tolist() == [36] and clean.unit_price.tolist() == [10.0]


# --------------------------------------------------------------- end to end
@pytest.fixture(scope="module")
def summary(tmp_path_factory):
    out = tmp_path_factory.mktemp("intake_out")
    return run_intake(out=out), out


def test_quarantine_is_exactly_the_injected_defects(summary):
    _, out = summary
    q = pd.read_csv(out / "quarantine.csv", dtype=str)
    got = sorted(zip(q.partner_id, q.source_row, q.reason))
    manifest = json.loads((INCOMING / "_injected_defects.json").read_text(encoding="utf-8"))
    expected = sorted((m["partner_id"], str(m["source_row"]), m["reason"]) for m in manifest)
    assert got == expected


def test_every_row_is_accounted_for(summary):
    s, out = summary
    for r in s["partners"]:
        assert r["rows_clean"] + r["rows_quarantined"] == r["rows_read"]
    clean = pd.read_csv(out / "partner_shipments_clean.csv")
    assert len(clean) == s["total"]["rows_clean"]
    master = load_master()
    assert clean.sku_id.isin(master.skus).all() and clean.plant_id.isin(master.plants).all()
    assert (clean.quantity_units > 0).all() and clean.currency.isin(["INR", "USD", "EUR"]).all()
    assert not clean.duplicated(["partner_id", "shipment_ref", "sku_id"]).any()


def test_committed_report_matches_a_fresh_run(summary):
    s, _ = summary
    committed = json.loads((OUT / "quality_report.json").read_text(encoding="utf-8"))
    assert committed == json.loads(json.dumps(s))
