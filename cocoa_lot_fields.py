"""
Author: rahn
Datum: 09.10.2026
Version: 1.0
Beschreibung: Gemeinsame Spaltenliste und SQLite-Typen der Cocoa-Lot-Tabelle.
"""
# AENDERUNG [09.10.2026]: Eine Spaltenquelle fuer Schema, Migration,
# Persistenz und Uebernahme in roaster_lot_clean.

COCOA_LOT_COLUMN_TYPES = (
    ("company", "TEXT"),
    ("product_type", "TEXT"),
    ("product_source_type", "TEXT"),
    ("product_price_fob", "REAL"),
    ("product_price_currency", "TEXT"),
    ("product_volume_kg", "REAL"),
    ("cocoa_variety", "TEXT"),
    ("product_source_country", "TEXT"),
    ("product_source_region", "TEXT"),
    ("quantity", "REAL"),
    ("bean_source_world_region", "TEXT"),
    ("bean_source_country", "TEXT"),
    ("bean_source_region", "TEXT"),
    ("bean_source_village", "TEXT"),
    ("bean_source_farm", "TEXT"),
    ("bean_sort", "TEXT"),
    ("label_Fairtrade", "INTEGER"),
    ("label_Rainforest_Alliance_UTZ", "INTEGER"),
    ("label_EU_Organic", "INTEGER"),
    ("label_Swiss_Bio", "INTEGER"),
    ("label_Demeter", "INTEGER"),
    ("label_Natureland", "INTEGER"),
    ("label_ISO_34101", "INTEGER"),
    ("label_Fair_for_Life", "INTEGER"),
    ("label_FSC", "INTEGER"),
    ("label_company_specific", "TEXT"),
    ("source_of_information_type", "TEXT"),
    ("source_of_information", "TEXT"),
)

COCOA_LOT_COLUMNS = tuple(name for name, _ in COCOA_LOT_COLUMN_TYPES)
COCOA_LOT_CONTENT_FIELDS = tuple(
    name for name in COCOA_LOT_COLUMNS
    if name not in {
        "company",
        "source_of_information_type",
        "source_of_information",
    }
)
COCOA_LOT_COLUMNS_SQL = ",\n            ".join(
    f"{name} {column_type}" for name, column_type in COCOA_LOT_COLUMN_TYPES
)
