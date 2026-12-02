export type Art = "momentwert" | "zaehler";
export type Typ = "zahl" | "zustand" | "json" | "text";
/** Status laut Collector: verbunden, getrennt; inaktiv, wenn der Broker ausgeschaltet ist. HTTP-Eingang: bereit (nimmt Werte an). */
export type BrokerStatus = "verbunden" | "getrennt" | "inaktiv" | "bereit";
/** Quelle: MQTT-Broker oder HTTP-Eingang (virtueller Ausgang eines Geräts). */
export type QuellenTyp = "mqtt" | "http" | "ha";
/** Home Assistant als Quelle: Adresse, ob ein Token gesetzt ist (nie das Token), Supervisor (Add-on), Abbildung der Zustände auf 1/0 */
export interface HaEinstellung { url: string; tokenGesetzt: boolean; supervisor: boolean; zustaende: Record<string, number>; zustaendeEigen: boolean }
export interface HttpEinstellung { erlaubteIps: string[]; direkt: boolean; ratePro: number; schluesselGesetzt: boolean; schluesselErneuert: number | null; adresse: string }

export interface Broker {
  id: string; name: string; host: string; port: number; benutzer: string;
  passwortGesetzt: boolean; aktiv: boolean; status: BrokerStatus; hinweis: string; seit: number | null; letzteNachricht: number | null; topics: number;
  typ: QuellenTyp; http?: HttpEinstellung; ha?: HaEinstellung;
}
export interface Eingang { zeit: number; name: string; wert: string; ergebnis: string }
export interface Beispiel { adresse: string; befehl_get: string; befehl_post: string; body_post: string; url: string }
export interface TopicEintrag {
  topic: string; typ: Typ; broker: string; letzter: string; zeit: number; anzahl: number; felder?: { name: string; wert: string }[];
  /** Home Assistant: Anzeigename, Bereich und Anzeigepfad im Baum (Bereich/Domain/Objekt) */
  name?: string; bereich?: string; pfad?: string;
}
export interface Reihe {
  id: string; topic: string; feld?: string; broker: string; name: string; einheit: string; beschreibung: string;
  raum: string; tags: string[]; art: Art; typ: "zahl" | "zustand"; pausiert: boolean; beendet: boolean; auswahlId: string | null; muster: string | null; auswahlMehrere: boolean; metaAuto: string[];
  /** "nutzer" oder "agent/<name>"; zweck: wozu ein Agent sie angelegt hat; metaAgent: von einem Agenten gesetzte Felder */
  angelegtVon: string; zweck: string; metaAgent: string[];
  /** Linienfarbe aus der Palette (Hex) oder null = automatisch */
  farbe: string | null;
  /** Verbrauch und Kosten (nur Zähler): Richtung, Preis fest (Euro je Einheit) oder aus einer Preisreihe (Cent oder Euro je Einheit) */
  richtung: Richtung; preisArt: PreisArt; preisFest: number | null; preisReihe: string | null; preisEinheit: "ct" | "eur";
  /** Felder, die der Nutzer gesetzt hat (Agenten ändern sie nie) */
  metaManuell: string[];
}
export type Richtung = "bezug" | "erzeugung";
export type PreisArt = "ohne" | "fest" | "reihe";
/** Darstellung einer Reihe im Diagramm: Linie oder Balken je Rasterabschnitt (Verbrauch bzw. Mittel, oder Kosten) */
export type Darstellung = "linie" | "verbrauch" | "kosten";
export type Raster = "stunde" | "tag" | "woche" | "monat" | "jahr";
export interface Auswahl { id: string; broker: string; muster: string; feld: string; aktiv: boolean; angelegtVon: string; zweck: string }
export type Achse = "auto" | "links" | "rechts";
export interface KachelReihe { reiheId: string; farbe: string; achse: Achse; glatt: boolean; /** fehlt = Linie */ art?: Darstellung }
/** vergleich: false = ohne, true = gegen den im Dashboard gewählten Vergleich, "vortag" … "vorjahr" = fest für diese Kachel */
export type KachelVergleich = boolean | "vortag" | "vorwoche" | "vormonat" | "vorjahr";
export interface Kachel { id: string; titel: string; reihen: KachelReihe[]; vergleich: KachelVergleich; /** zuletzt eingeschalteter Vergleich, solange der Schalter aus ist */ vergleichZuletzt?: KachelVergleich; breit: boolean; angelegtVon?: string; zweck?: string; /** Raster der Balken; fehlt = automatisch nach Zeitraum */ raster?: Raster | "auto" }
export interface Dashboard { id: string; name: string; kacheln: Kachel[]; /** Reihen-IDs der Kennzahl-Kacheln in Anzeigereihenfolge; fehlt = die ersten vier Reihen */ kennzahlen?: string[]; angelegtVon: string; zweck: string }
/** art: Code des Ereignisses (übersetzt die Oberfläche), roh: gespeicherter Text dazu */
export interface Ereignis { id: string; zeit: number; stufe: "info" | "warnung" | "fehler"; art: string; roh: string }
export interface Zeitraum { id: string; label: string }
export interface Uebersicht {
  reiheId: string; letzterWert: number | null; letzterZeit: number | null; verlauf: number[];
  minimum: number | null; maximum: number | null; mittel: number | null; anzahl: number; verbrauch: number | null;
}
export interface SystemStatus {
  collector: boolean; datenbank: boolean; schluesselVorhanden: boolean; schluesselModusOk: boolean; verworfen: number | null; puffer: number | null;
}
export interface Aufbewahrung { rohTage: number | null; datenbankBytes: number; rohBytes: number; kennzahlBytes: number; freiBytes: number }
