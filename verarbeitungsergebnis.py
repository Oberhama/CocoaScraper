"""
Author: rahn
Datum: 26.08.2026
Version: 1.0
Beschreibung: Gemeinsame Ergebnismeldung fuer verarbeitende Funktionen —
              zaehlt, was TATSAECHLICH geschehen ist, und begruendet den Rest.
"""
# AENDERUNG [26.08.2026]: Neue Datei.
#
# Warum es diese Datei gibt: Innerhalb von zwei Tagen ist DREIMAL derselbe
# Fehler aufgetreten, an drei unabhaengigen Stellen.
#
#   llm_importer.save_importer_lots   Job meldete 2 Lots, gespeichert waren 0
#   lot_persistence.save_lots         Job meldete 1233 Lots, gespeichert 1078
#   routes_gapfill._apply_gap_fill    Job meldete 2355 Felder, gefuellt ~209
#
# Das Muster ist jedes Mal dasselbe: gezaehlt wurde die ABSICHT (wie viele
# Datensaetze uebergeben, wie viele Felder angeboten), nicht die WIRKUNG (wie
# viele wirklich geschrieben wurden). Verworfen wurde still per `continue`
# oder lautlos per COALESCE.
#
# Das ist nicht bloss ein Zaehlfehler. "0 Lots" liest sich wie "hier gab es
# nichts", waehrend in Wahrheit etwas gefunden und verworfen wurde. Ohne diese
# Unterscheidung laesst sich nicht beurteilen, ob ein Filter zu scharf steht
# oder die Quelle wirklich leer ist — genau die Frage, die man nach einem Lauf
# mit magerem Ertrag stellt.
#
# Statt den Fehler ein viertes Mal einzeln zu beheben, gibt es hier eine
# gemeinsame Form. Wer sie benutzt, kann den Erfolg nur zaehlen, indem er ihn
# meldet, und muss fuer jedes Verwerfen einen Grund angeben.

from dataclasses import dataclass, field


@dataclass
class Verarbeitungsergebnis:
    """Zaehlt Erfolge und begruendete Ablehnungen einer Verarbeitung.

    Beispiel:
        ergebnis = Verarbeitungsergebnis()
        for lot in lots:
            if not brauchbar(lot):
                ergebnis.verwirf("ohne_kennzeichnendes_feld")
                continue
            speichere(lot)
            ergebnis.zaehle()
        return ergebnis.als_dict()
    """

    erledigt: int = 0
    verworfen: dict[str, int] = field(default_factory=dict)

    def zaehle(self, anzahl: int = 1) -> None:
        """Meldet, was tatsaechlich geschrieben wurde."""
        self.erledigt += anzahl

    def verwirf(self, grund: str, anzahl: int = 1) -> None:
        """Meldet eine Ablehnung mit Begruendung.

        Der Grund landet im Job-Summary und ist damit die einzige Chance zu
        erkennen, warum ein Lauf wenig geliefert hat.
        """
        if not grund:
            raise ValueError("Jedes Verwerfen braucht einen Grund.")
        self.verworfen[grund] = self.verworfen.get(grund, 0) + anzahl

    def uebernimm(self, anderes: "Verarbeitungsergebnis") -> None:
        """Fuehrt das Ergebnis eines Teilschritts in dieses ein."""
        self.erledigt += anderes.erledigt
        for grund, anzahl in anderes.verworfen.items():
            self.verwirf(grund, anzahl)

    @property
    def betrachtet(self) -> int:
        """Erledigte plus verworfene — die Gesamtzahl der Kandidaten."""
        return self.erledigt + sum(self.verworfen.values())

    def als_dict(self, schluessel: str = "gespeichert") -> dict:
        """Liefert die Form, die die Aufrufer erwarten.

        Args:
            schluessel: Bezeichnung fuer die erledigten Einheiten —
                "gespeichert" bei Lots, "gefuellt" bei Feldern.
        """
        return {schluessel: self.erledigt, "verworfen": dict(self.verworfen)}
