// Erkennt deutsche Reste in englischem Text: Umlaute, ß, deutsche Anführungszeichen und häufige deutsche Wörter der Oberfläche.
// Genutzt von dev/texte-test.mjs (Wörterbuch) und dev/englisch-test.mjs (sichtbare Oberfläche in Englisch).
const WOERTER = [
  "und", "oder", "nicht", "der", "die", "das", "dem", "den", "des", "ein", "eine", "einen", "mit", "für", "fuer", "ist", "sind", "wird", "werden", "bitte",
  "bis", "von", "vor", "nach", "noch", "kein", "keine", "alle", "jetzt", "seit", "hier", "gespeichert", "speichern", "abbrechen", "löschen", "entfernen",
  "schließen", "übernehmen", "bearbeiten", "umbenennen", "anmelden", "abmelden", "passwort", "benutzer", "benutzername", "reihe", "reihen", "diagramm",
  "diagramme", "kachel", "kennzahl", "kennzahlen", "zähler", "momentwert", "aufzeichnen", "aufzeichnung", "einstellungen", "darstellung", "zeitraum",
  "vergleich", "verbrauch", "kosten", "ertrag", "preis", "schlüssel", "quelle", "quellen", "muster", "ebene", "wert", "werte", "uhr", "stunde", "stunden",
  "tag", "tage", "woche", "monat", "jahr", "vortag", "vorwoche", "vormonat", "vorjahr", "hintergrund", "vordergrund", "akzent", "farbe", "farben",
  "gruppe", "lesbarkeit", "metadaten", "aufbewahrung", "eingang", "ereignisse", "fehler", "laden", "wählen", "zeigen", "anzeigen", "hinzufügen",
  "neu", "neue", "neues", "letzte", "letzter", "aktuell", "automatisch", "eigene", "eigenes", "standard", "verbunden", "getrennt", "läuft",
];
const MUSTER = new RegExp(`(^|[^\\p{L}\\p{N}])(${WOERTER.join("|")})(?=$|[^\\p{L}\\p{N}])`, "giu");
/** Liste der gefundenen Reste (leer = sauber). */
export function deutscheReste(text) {
  const t = String(text);
  const aus = [];
  for (const m of t.matchAll(/[äöüÄÖÜß„“]/g)) aus.push(m[0]);
  for (const m of t.matchAll(MUSTER)) aus.push(m[2]);
  return [...new Set(aus)];
}
