// Detects German leftovers in English text: umlauts, ß, German quotation marks and common German words of the UI.
// Used by dev/i18n-test.mjs (dictionary) and dev/english-test.mjs (visible UI in English).
const WORDS = [
  "und", "oder", "nicht", "der", "die", "das", "dem", "den", "des", "ein", "eine", "einen", "mit", "für", "fuer", "ist", "sind", "wird", "werden", "bitte",
  "bis", "von", "vor", "nach", "noch", "kein", "keine", "alle", "jetzt", "seit", "hier", "gespeichert", "speichern", "abbrechen", "löschen", "entfernen",
  "schließen", "übernehmen", "bearbeiten", "umbenennen", "anmelden", "abmelden", "passwort", "benutzer", "benutzername", "reihe", "reihen", "diagramm",
  "diagramme", "kachel", "kennzahl", "kennzahlen", "zähler", "momentwert", "aufzeichnen", "aufzeichnung", "einstellungen", "darstellung", "zeitraum",
  "vergleich", "verbrauch", "kosten", "ertrag", "preis", "schlüssel", "quelle", "quellen", "muster", "ebene", "wert", "werte", "uhr", "stunde", "stunden",
  "tag", "tage", "woche", "monat", "jahr", "vortag", "vorwoche", "vormonat", "vorjahr", "hintergrund", "vordergrund", "akzent", "farbe", "farben",
  "gruppe", "lesbarkeit", "metadaten", "aufbewahrung", "eingang", "ereignisse", "fehler", "laden", "wählen", "zeigen", "anzeigen", "hinzufügen",
  "neu", "neue", "neues", "letzte", "letzter", "aktuell", "automatisch", "eigene", "eigenes", "standard", "verbunden", "getrennt", "läuft",
];
const PATTERN = new RegExp(`(^|[^\\p{L}\\p{N}])(${WORDS.join("|")})(?=$|[^\\p{L}\\p{N}])`, "giu");
/** List of the leftovers found (empty = clean). */
export function germanLeftovers(text) {
  const t = String(text);
  const aus = [];
  for (const m of t.matchAll(/[äöüÄÖÜß„“]/g)) aus.push(m[0]);
  for (const m of t.matchAll(PATTERN)) aus.push(m[2]);
  return [...new Set(aus)];
}
