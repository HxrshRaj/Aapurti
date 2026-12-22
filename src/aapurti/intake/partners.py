"""Per-partner intake configuration: one entry per supplier feed.

Adding a partner = adding one PartnerConfig here (format, column mapping, date
formats, decimal separator, unit conversion). No code changes.
"""
from aapurti.intake.schema import PartnerConfig

PARTNERS = [
    PartnerConfig(  # clean-ish CSV, UTF-8 with BOM, ISO dates
        partner_id="northwind", supplier_id="SUP01", file="northwind_shipments.csv", format="csv",
        columns={"Shipment Ref": "shipment_ref", "SKU": "sku_id", "Plant": "plant_id", "Ship Date": "ship_date",
                 "Qty": "quantity", "Unit Price": "unit_price", "Currency": "currency"},
        date_formats=["%Y-%m-%d"],
    ),
    PartnerConfig(  # European export: semicolons, cp1252, DD.MM.YYYY, decimal comma, German headers
        partner_id="rheinwerk", supplier_id="SUP02", file="rheinwerk_lieferungen.csv", format="csv",
        columns={"Lieferschein": "shipment_ref", "Artikel": "sku_id", "Werk": "plant_id", "Datum": "ship_date",
                 "Menge": "quantity", "Preis": "unit_price", "Währung": "currency"},
        date_formats=["%d.%m.%Y"], decimal=",",
    ),
    PartnerConfig(  # UTF-16 pipe-delimited dump, US dates, price with currency symbol, no currency column
        partner_id="bayline", supplier_id="SUP03", file="bayline_export.txt", format="csv",
        columns={"ref_no": "shipment_ref", "item_code": "sku_id", "dest": "plant_id", "shipped": "ship_date",
                 "units": "quantity", "price_each": "unit_price"},
        date_formats=["%m/%d/%Y"],
    ),
    PartnerConfig(  # Excel report: title row, two-row merged header, quantities in cases of 12, totals row
        partner_id="deccan", supplier_id="SUP04", file="deccan_dispatch_report.xlsx", format="xlsx",
        columns={"Dispatch / Challan No": "shipment_ref", "Dispatch / Date": "ship_date", "Item / Code": "sku_id",
                 "Item / Plant": "plant_id", "Amounts / Cases": "quantity", "Amounts / Rate per case": "unit_price"},
        date_formats=["%Y-%m-%d", "%d-%m-%Y"], quantity_multiplier=12, default_currency="INR",
        reader_options={"header_rows": [2, 3]},
    ),
    PartnerConfig(  # API-style nested JSON: one record per shipment, a list of lines inside
        partner_id="kaveri", supplier_id="SUP05", file="kaveri_asn.json", format="json",
        columns={"shipment_ref": "shipment_ref", "sku_id": "sku_id", "plant_id": "plant_id", "ship_date": "ship_date",
                 "quantity": "quantity", "unit_price": "unit_price", "currency": "currency"},
        date_formats=["%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"],
        reader_options={"record_path": ["data", "shipments"], "line_path": "lines", "fields": {
            "shipment_ref": "asn_id", "plant_id": "ship_to.plant", "ship_date": "shipped_at",
            "currency": "currency", "sku_id": "line.sku", "quantity": "line.qty", "unit_price": "line.unit_price"}},
    ),
]
