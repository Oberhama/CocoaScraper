"""
Author: rahn
Datum: 02.11.2026
Version: 2.0
Beschreibung: Gemeinsame Spaltenliste und SQLite-Typen des Cocoa-Herstellerprofils.
              Pro Hersteller/Domain entsteht genau eine Zeile in roaster_lot_raw
              bzw. roaster_lot_clean.
"""
# AENDERUNG [09.10.2026]: Eine Spaltenquelle fuer Schema, Migration,
# Persistenz und Uebernahme in roaster_lot_clean.
# AENDERUNG [02.11.2026]: Test 2 — Umstellung von Lots auf ein Profil je
# Hersteller. Die Quellen berichten Anteile, Laenderlisten und Labels, aber
# keine Lots. Mehrwertige Angaben liegen als JSON-Liste in einer TEXT-Spalte,
# Mengen in Tonnen, jedes Label in zwei Spalten (Anteil am Kakao in Prozent,
# Unternehmen zertifiziert). Die Tabellennamen (roaster_lot_*) bleiben aus
# Kompatibilitaetsgruenden erhalten.

# Je Label entstehen <label>_cocoa_pct und <label>_company. "Unspecified"
# nimmt Angaben wie "92 % mit Nachhaltigkeitslabel" auf, wenn die Quelle kein
# Label benennt.
COCOA_LABELS = (
    "Fairtrade",
    "Rainforest_Alliance_UTZ",
    "EU_Organic",
    "Swiss_Bio",
    "Organic",
    "Demeter",
    "Natureland",
    "ISO_34101",
    "Fair_for_Life",
    "FSC",
    "Unspecified",
)

COCOA_LIST_FIELDS = (
    "product_types",
    "product_source_types",
    "product_source_countries",
    "cocoa_varieties",
    "bean_source_world_regions",
    "bean_source_countries",
    "bean_source_regions",
    "source_of_information_type",
    "source_of_information",
)
COCOA_TONNE_FIELDS = ("cocoa_volume_t", "chocolate_volume_t")
COCOA_LABEL_PCT_FIELDS = tuple(
    f"label_{label}_cocoa_pct" for label in COCOA_LABELS
) + ("label_company_specific_cocoa_pct",)
COCOA_LABEL_COMPANY_FIELDS = tuple(
    f"label_{label}_company" for label in COCOA_LABELS
)

# AENDERUNG [02.11.2026]: Datei und Konstanten von COCOA_LOT_* auf
# COCOA_PROFILE_* umbenannt (keine Lots mehr).
COCOA_PROFILE_COLUMN_TYPES = (
    ("company", "TEXT"),
    ("product_types", "TEXT"),
    ("product_source_types", "TEXT"),
    ("product_source_countries", "TEXT"),
    ("cocoa_varieties", "TEXT"),
    ("bean_source_world_regions", "TEXT"),
    ("bean_source_countries", "TEXT"),
    ("bean_source_regions", "TEXT"),
    ("cocoa_volume_t", "REAL"),
    ("chocolate_volume_t", "REAL"),
    ("reported_product_scope", "TEXT"),
    *(
        column
        for label in COCOA_LABELS
        for column in (
            (f"label_{label}_cocoa_pct", "REAL"),
            (f"label_{label}_company", "INTEGER"),
        )
    ),
    ("label_company_specific", "TEXT"),
    ("label_company_specific_cocoa_pct", "REAL"),
    ("source_of_information_type", "TEXT"),
    ("source_of_information", "TEXT"),
)

COCOA_PROFILE_COLUMNS = tuple(name for name, _ in COCOA_PROFILE_COLUMN_TYPES)
COCOA_PROFILE_CONTENT_FIELDS = tuple(
    name for name in COCOA_PROFILE_COLUMNS
    if name not in {
        "company",
        "reported_product_scope",
        "source_of_information_type",
        "source_of_information",
    }
)
COCOA_PROFILE_CONTENT_WHERE_SQL = " OR ".join(
    f"{name} IS NOT NULL" for name in COCOA_PROFILE_CONTENT_FIELDS
)
COCOA_PROFILE_COLUMNS_SQL = ",\n            ".join(
    f"{name} {column_type}" for name, column_type in COCOA_PROFILE_COLUMN_TYPES
)
