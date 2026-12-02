#!/usr/bin/env node
/** Zeitfenster-Test ohne Browser: Tagesgrenze, Sommer-/Winterzeit-Tage, Kalenderwoche/-monat/-jahr, Schaltjahr, freie Wahl,
 *  Vergleich in gleicher Kalenderlage, Blättern, Auflösung, Aufbau ab erstem Wert. Aufruf: node dev/fenster-test.mjs */
import { fensterFuer as ff, tagesanfang, linkerRand, MIN_SPANNE, setzeFensterZeitzone, periodenAnfang, verschiebe, blaettern, ebeneFuer, ausDatum, datumText, abschnittEnde, rasterFuer, rasterEnde, rasterMitte, rasterAnfang, mindestVergleich, passendeVergleiche, passenderVergleich, vergleichEbene } from "../src/fenster.ts";
// Kurzform wie bisher: fensterFuer(id, jetzt, vergleich an/aus) mit Vortag
const fensterFuer = (id, _ms, jetzt, vergleich = false) => ff({ zeitraum: id }, jetzt, vergleich ? "vortag" : null);

let n = 0, fehl = 0;
const ok = (name, bed, info = "") => { n++; if (bed) console.log("  bestanden:", name); else { fehl++; console.log("  FEHLGESCHLAGEN:", name, info); } };
const z = (iso) => Date.parse(iso);
const iso = (ms) => new Date(ms).toISOString();
const gleich = (name, a, b) => ok(name, a === b, `${iso(a)} statt ${iso(b)}`);

console.log("Tagesgrenze (Berliner Zeit)");
gleich("Mittag Winterzeit: Tag beginnt 0:00 = 23:00 UTC am Vortag", tagesanfang(z("2026-12-01T11:00:00Z")), z("2026-11-30T23:00:00Z"));
gleich("23:59:59 Berlin gehört noch zum Tag", tagesanfang(z("2026-12-01T22:59:59Z")), z("2026-11-30T23:00:00Z"));
gleich("0:00:00 Berlin beginnt den neuen Tag", tagesanfang(z("2026-12-01T23:00:00Z")), z("2026-12-01T23:00:00Z"));
gleich("0:00:01 Berlin im neuen Tag", tagesanfang(z("2026-12-01T23:00:01Z")), z("2026-12-01T23:00:00Z"));
gleich("Sommerzeit: 0:00 = 22:00 UTC am Vortag", tagesanfang(z("2026-07-15T10:00:00Z")), z("2026-07-14T22:00:00Z"));

console.log("Sommer-/Winterzeit-Tage");
const fruehjahr = tagesanfang(z("2026-03-29T10:00:00Z")), danach = tagesanfang(z("2026-03-30T10:00:00Z"));
gleich("Umstellung Frühjahr (29.03.2026): Tag beginnt 0:00 Winterzeit", fruehjahr, z("2026-03-28T23:00:00Z"));
ok("Frühjahrstag hat 23 Stunden", danach - fruehjahr === 23 * 3600e3, (danach - fruehjahr) / 3600e3 + " h");
const herbst = tagesanfang(z("2026-10-25T12:00:00Z")), nach = tagesanfang(z("2026-10-26T12:00:00Z"));
gleich("Umstellung Herbst (25.10.2026): Tag beginnt 0:00 Sommerzeit", herbst, z("2026-10-24T22:00:00Z"));
ok("Herbsttag hat 25 Stunden", nach - herbst === 25 * 3600e3, (nach - herbst) / 3600e3 + " h");
gleich("Zeit mitten in der doppelten Stunde (01:30 UTC = 3:30 Berlin Winterzeit) bleibt im selben Tag", tagesanfang(z("2026-10-25T01:30:00Z")), herbst);

console.log("Fenster");
const f24 = fensterFuer("24h", 86400e3, z("2026-12-01T10:00:00Z"));
gleich("24 h: linker Rand = jetzt minus 24 h", f24.von, z("2026-11-30T10:00:00Z"));
gleich("24 h: rechter Rand = jetzt", f24.achsenBis, z("2026-12-01T10:00:00Z"));
ok("24 h: gestern = dasselbe Fenster 24 h früher, Versatz 24 h", f24.gVon === f24.von - 86400e3 && f24.versatz === 86400e3 && !f24.tag);
const ft = fensterFuer("tag", 86400e3, z("2026-12-01T10:00:00Z"));
gleich("Tag: linker Rand = heute 0:00 Berlin", ft.von, z("2026-11-30T23:00:00Z"));
gleich("Tag: rechter Rand = jetzt", ft.achsenBis, z("2026-12-01T10:00:00Z"));
gleich("Tag: gestern beginnt am Vortag 0:00", ft.gVon, z("2026-11-29T23:00:00Z"));
gleich("Tag: gestern endet heute 0:00 (ganzer gestriger Kalendertag)", ft.gBis, ft.von);
const fv = fensterFuer("tag", 86400e3, z("2026-12-01T10:00:00Z"), true);
gleich("Tag mit Vergleich: Achse reicht bis zum Tagesende, damit der ganze gestrige Tag zu sehen ist", fv.achsenBis, z("2026-12-01T23:00:00Z"));
const fd = fensterFuer("tag", 86400e3, z("2026-03-29T10:00:00Z"));
ok("Umstellungstag: gestern hat 24 Stunden, Versatz 24 h", fd.versatz === 24 * 3600e3, fd.versatz / 3600e3 + " h");
const fd2 = fensterFuer("tag", 86400e3, z("2026-03-30T10:00:00Z"));
ok("Tag nach der Frühjahrsumstellung: gestern hat 23 Stunden, Versatz 23 h", fd2.versatz === 23 * 3600e3, fd2.versatz / 3600e3 + " h");
const fd3 = fensterFuer("tag", 86400e3, z("2026-10-26T10:00:00Z"));
ok("Tag nach der Herbstumstellung: gestern hat 25 Stunden, Versatz 25 h", fd3.versatz === 25 * 3600e3, fd3.versatz / 3600e3 + " h");
const mitternacht = fensterFuer("tag", 86400e3, z("2026-12-01T23:00:00Z"));
gleich("Um Mitternacht springt das Fenster auf den neuen Tag", mitternacht.von, z("2026-12-01T23:00:00Z"));

console.log("Aufbau ab erstem Wert");
const bis = z("2026-12-01T05:00:00Z"), von = tagesanfang(bis);   // 6:00 Berlin
gleich("Tag am Morgen: erster Wert 4:30 Berlin = linker Rand (Aufbau von links)", linkerRand(von, bis, z("2026-12-01T03:30:00Z")), z("2026-12-01T03:30:00Z"));
gleich("Tag: erster Wert schon gestern: linker Rand = 0:00 heute", linkerRand(von, bis, z("2026-11-30T20:00:00Z")), von);
gleich("Nur ein Wert vor 2 Minuten: Mindestspanne 10 Minuten", linkerRand(von, bis, bis - 120e3), bis - MIN_SPANNE);
gleich("Kein Wert: Fensteranfang", linkerRand(von, bis, Infinity), von);
gleich("Kurz nach Mitternacht (0:03): Mindestspanne, nie Breite null", linkerRand(z("2026-12-01T23:00:00Z"), z("2026-12-01T23:03:00Z"), Infinity), z("2026-12-01T23:03:00Z") - MIN_SPANNE);
const b24 = z("2026-12-01T10:00:00Z");
gleich("24 h mit nur 3 Stunden Daten: Aufbau ab erstem Wert", linkerRand(b24 - 86400e3, b24, b24 - 3 * 3600e3), b24 - 3 * 3600e3);
gleich("24 h mit 50 Stunden Daten: Fenster voll, gleitet wie bisher", linkerRand(b24 - 86400e3, b24, b24 - 50 * 3600e3), b24 - 86400e3);

console.log("\nKalenderzeiträume (Woche ab Montag, Monat, Jahr) in Berliner Zeit");
const j = z("2026-12-01T10:00:00Z");   // Dienstag, 01.12.2026 11:00 Berlin
const fw = ff({ zeitraum: "woche" }, j);
gleich("Woche: beginnt Montag 30.11. 0:00 Berlin", fw.von, z("2026-11-29T23:00:00Z"));
ok("Woche laufend: rechter Rand jetzt, Aufbau ab erstem Wert", fw.achsenBis === j && fw.laufend && fw.kalender === "woche");
gleich("Woche mit Vergleich: Achse bis Sonntag 24:00", ff({ zeitraum: "woche" }, j, "vorwoche").achsenBis, z("2026-12-06T23:00:00Z"));
gleich("Sonntag 23:59 Berlin gehört zur Woche ab Montag davor", periodenAnfang(z("2026-12-06T22:59:00Z"), "woche"), z("2026-11-29T23:00:00Z"));
gleich("Montag 0:00 Berlin beginnt die neue Woche", periodenAnfang(z("2026-12-06T23:00:00Z"), "woche"), z("2026-12-06T23:00:00Z"));
gleich("Woche über die Herbstumstellung: Mo 19.10. 0:00 Sommerzeit", periodenAnfang(z("2026-10-25T12:00:00Z"), "woche"), z("2026-10-18T22:00:00Z"));
ok("Woche über die Herbstumstellung hat 7 Tage plus 1 Stunde", verschiebe(z("2026-10-18T22:00:00Z"), "woche", 1) - z("2026-10-18T22:00:00Z") === 7 * 86400e3 + 3600e3);
const fm = ff({ zeitraum: "monat" }, j);
gleich("Monat: 01.12. 0:00 Berlin (Winterzeit)", fm.von, z("2026-11-30T23:00:00Z"));
gleich("Monat mit Vergleich: Achse bis 01.01. 0:00", ff({ zeitraum: "monat" }, j, "vormonat").achsenBis, z("2026-12-31T23:00:00Z"));
const fo = ff({ zeitraum: "monat", von: "2026-10-15" }, j);
gleich("Oktober (zurückgeblättert): 01.10. 0:00 Sommerzeit", fo.von, z("2026-09-30T22:00:00Z"));
gleich("Oktober endet 01.11. 0:00 Winterzeit (31 Tage + 1 Stunde)", fo.bis, z("2026-10-31T23:00:00Z"));
ok("vergangener Monat: nicht laufend, Achse bis Monatsende", !fo.laufend && fo.achsenBis === fo.bis);
const fmMaerz = ff({ zeitraum: "monat", von: "2026-03-01" }, j);
ok("März 2026: 31 Tage minus 1 Stunde (Frühjahrsumstellung)", fmMaerz.bis - fmMaerz.von === 31 * 86400e3 - 3600e3, (fmMaerz.bis - fmMaerz.von) / 3600e3 + " h");
const fj = ff({ zeitraum: "jahr" }, j);
gleich("Jahr: 01.01.2026 0:00 Berlin", fj.von, z("2025-12-31T23:00:00Z"));
ok("Jahr laufend: Tageskennzahlen nur mit Vergleich (Achse bis Jahresende), sonst nach Spanne", ff({ zeitraum: "jahr" }, j, "vorjahr").ebene === "tag" && fj.ebene === "tag");
const fs = ff({ zeitraum: "jahr", von: "2028-06-01" }, z("2029-01-10T10:00:00Z"));
ok("Schaltjahr 2028 hat 366 Tage", fs.bis - fs.von === 366 * 86400e3, (fs.bis - fs.von) / 86400e3 + " Tage");
const fFeb = ff({ zeitraum: "monat", von: "2028-02-10" }, z("2029-01-10T10:00:00Z"));
ok("Februar 2028 hat 29 Tage", fFeb.bis - fFeb.von === 29 * 86400e3);
gleich("Februar 2027 hat 28 Tage", ff({ zeitraum: "monat", von: "2027-02-10" }, z("2029-01-10T10:00:00Z")).bis, z("2027-02-28T23:00:00Z"));
ok("29.02.2027 ist kein gültiges Datum", Number.isNaN(ausDatum("2027-02-29")) && Number.isFinite(ausDatum("2028-02-29")));
ok("Datum in der Zukunft: laufende Periode", ff({ zeitraum: "monat", von: "2027-05-01" }, j).von === fm.von);

console.log("\nGleitende Zeiträume 30 und 365 Tage, freie Wahl");
const f30 = ff({ zeitraum: "30d" }, j);
gleich("30 Tage: gleiche Uhrzeit vor 30 Kalendertagen", f30.von, z("2026-11-01T10:00:00Z"));
gleich("30 Tage über die Herbstumstellung: 11:00 Berlin bleibt 11:00 (eine Stunde mehr)", ff({ zeitraum: "30d" }, z("2026-11-10T10:00:00Z")).von, z("2026-10-11T09:00:00Z"));
gleich("365 Tage: gleiche Uhrzeit am selben Datum des Vorjahrs", ff({ zeitraum: "365d" }, j).von, z("2025-12-01T10:00:00Z"));
const fr = ff({ zeitraum: "frei", von: "2026-11-01", bis: "2026-11-15" }, j);
gleich("frei: von 01.11. 0:00 Berlin", fr.von, z("2026-10-31T23:00:00Z"));
gleich("frei: bis einschließlich 15.11. (16.11. 0:00)", fr.bis, z("2026-11-15T23:00:00Z"));
ok("frei vergangen: nicht laufend, Stundenkennzahlen (15 Tage)", !fr.laufend && fr.ebene === "stunde");
const frh = ff({ zeitraum: "frei", von: "2026-11-30", bis: "2026-12-01" }, j);
ok("frei bis heute: endet jetzt (laufend)", frh.laufend && frh.bis === j && frh.ebene === "roh");
gleich("frei vertauscht: von und bis werden getauscht", ff({ zeitraum: "frei", von: "2026-11-15", bis: "2026-11-01" }, j).von, fr.von);
ok("frei ohne gültige Daten: Rückfall 24 Std", ff({ zeitraum: "frei", von: "", bis: "x" }, j).von === j - 86400e3);

console.log("\nAuflösung nach Spanne");
ok("bis 2 Tage Rohwerte", ebeneFuer(2 * 86400e3) === "roh" && ebeneFuer(86400e3) === "roh");
ok("über 2 Tage bis 62 Tage Stundenkennzahlen", ebeneFuer(2 * 86400e3 + 1) === "stunde" && ebeneFuer(31 * 86400e3) === "stunde" && ebeneFuer(62 * 86400e3) === "stunde");
ok("über 62 Tage Tageskennzahlen", ebeneFuer(63 * 86400e3) === "tag" && ebeneFuer(366 * 86400e3) === "tag");
gleich("Tagesabschnitt am Umstellungstag endet nach 25 Stunden", abschnittEnde(z("2026-10-24T22:00:00Z"), "tag"), z("2026-10-25T23:00:00Z"));

console.log("\nVergleich in gleicher Kalenderlage");
const v1 = ff({ zeitraum: "monat" }, j, "vormonat");
gleich("Monat gegen Vormonat: Vergleich ab 01.11. 0:00", v1.gVon, z("2026-10-31T23:00:00Z"));
gleich("Vormonat: 30.11. 12:00 liegt auf 30.12. 12:00", v1.abbilden(z("2026-11-30T11:00:00Z")), z("2026-12-30T11:00:00Z"));
const vw = ff({ zeitraum: "woche", von: "2026-10-26" }, j, "vorwoche");
gleich("Woche nach der Herbstumstellung gegen Vorwoche: Mo 12:00 Sommerzeit liegt auf Mo 12:00 Winterzeit", vw.abbilden(z("2026-10-19T10:00:00Z")), z("2026-10-26T11:00:00Z"));
const vj = ff({ zeitraum: "jahr", von: "2029-03-01" }, z("2030-01-10T10:00:00Z"), "vorjahr");
gleich("Vorjahr: 01.03.2028 liegt auf 01.03.2029 (Schaltjahr davor)", vj.abbilden(z("2028-02-29T23:00:00Z")), z("2029-02-28T23:00:00Z"));
gleich("Vorjahr: 28.02.2028 liegt auf 28.02.2029", vj.abbilden(z("2028-02-27T23:00:00Z")), z("2029-02-27T23:00:00Z"));
const vt = ff({ zeitraum: "tag" }, j, "vorjahr");
gleich("Tag gegen Vorjahr: Vergleichstag 01.12.2025", vt.gVon, z("2025-11-30T23:00:00Z"));
gleich("Vormonat geklemmt: 31.03. minus ein Monat = 28.02.", verschiebe(z("2026-03-30T22:00:00Z"), "monat", -1, true), z("2026-02-27T23:00:00Z"));
const v24 = ff({ zeitraum: "24h" }, j, "vorwoche");
ok("24 Std gegen Vorwoche: Fenster 7 Tage früher", v24.gVon === v24.von - 7 * 86400e3 && v24.gBis === j - 7 * 86400e3);

console.log("\nVergleich im Diagramm: Monatsende, Schaltjahr, Zeitumstellung (Achse des gezeigten Zeitraums)");
{
  const spaeter = z("2030-01-10T10:00:00Z");
  // Februar 2027 gegen Januar 2027: 28.01. liegt auf 28.02.; 29. bis 31.01. haben im Februar kein Gegenstück (nicht in den März schieben)
  const feb = ff({ zeitraum: "monat", von: "2027-02-01" }, spaeter, "vormonat");
  gleich("Monatsende: 28.01. 12:00 liegt auf 28.02. 12:00", feb.abbilden(z("2027-01-28T11:00:00Z")), z("2027-02-28T11:00:00Z"));
  ok("Monatsende: 29.01., 30.01. und 31.01. fallen weg (Februar hat 28 Tage)", [29, 30, 31].every((d) => Number.isNaN(feb.abbilden(z(`2027-01-${d}T11:00:00Z`)))));
  ok("Monatsende: 31.01. 23:59 Berliner Zeit fällt weg, 01.02. 0:00 nicht im Vergleich", Number.isNaN(feb.abbilden(z("2027-01-31T22:59:00Z"))));
  // April (30 Tage) gegen März (31 Tage): der 31.03. fehlt, der 30.03. liegt auf dem 30.04.
  const apr = ff({ zeitraum: "monat", von: "2027-04-01" }, spaeter, "vormonat");
  ok("Monatsende: 31.03. hat im April kein Gegenstück", Number.isNaN(apr.abbilden(z("2027-03-31T10:00:00Z"))));
  gleich("Monatsende: 30.03. 12:00 (Sommerzeit) liegt auf 30.04. 12:00", apr.abbilden(z("2027-03-30T10:00:00Z")), z("2027-04-30T10:00:00Z"));
  // März gegen Februar: alle Februartage haben ein Gegenstück; der Vergleich endet am 28.03. (29. bis 31.03. ohne Vergleich)
  const mrz = ff({ zeitraum: "monat", von: "2027-03-01" }, spaeter, "vormonat");
  gleich("März gegen Februar: Vergleich 01.02. bis 01.03. 0:00", mrz.gBis, z("2027-02-28T23:00:00Z"));
  gleich("März gegen Februar: 28.02. 23:00 Winterzeit liegt auf 28.03. 23:00 Sommerzeit", mrz.abbilden(z("2027-02-28T22:00:00Z")), z("2027-03-28T21:00:00Z"));
  // Schaltjahr
  const j29 = ff({ zeitraum: "jahr", von: "2029-01-01" }, spaeter, "vorjahr");
  ok("Schaltjahr: 29.02.2028 hat 2029 kein Gegenstück", Number.isNaN(j29.abbilden(z("2028-02-29T11:00:00Z"))));
  gleich("Schaltjahr: 28.02.2028 liegt auf 28.02.2029", j29.abbilden(z("2028-02-28T11:00:00Z")), z("2029-02-28T11:00:00Z"));
  const j28 = ff({ zeitraum: "jahr", von: "2028-01-01" }, spaeter, "vorjahr");
  gleich("Schaltjahr: 01.03.2027 liegt auf 01.03.2028 (29.02.2028 ohne Vergleich)", j28.abbilden(z("2027-03-01T11:00:00Z")), z("2028-03-01T11:00:00Z"));
  const m28 = ff({ zeitraum: "monat", von: "2028-02-01" }, spaeter, "vorjahr");
  ok("Februar 2028 gegen Vorjahr: Vergleich 01.02. bis 01.03.2027, 28.02.2027 liegt auf 28.02.2028", m28.gVon === z("2027-01-31T23:00:00Z") && m28.gBis === z("2027-02-28T23:00:00Z") && m28.abbilden(z("2027-02-28T11:00:00Z")) === z("2028-02-28T11:00:00Z"));
  // Zeitumstellung: gleiche Wanduhrzeit (der Abstand ist 23 oder 25 Stunden)
  const fr = ff({ zeitraum: "tag", von: "2026-03-29" }, spaeter, "vortag");
  gleich("Frühjahr: 28.03. 01:00 liegt auf 29.03. 01:00 (vor der Umstellung, 24 h)", fr.abbilden(z("2026-03-28T00:00:00Z")), z("2026-03-29T00:00:00Z"));
  gleich("Frühjahr: 28.03. 04:00 liegt auf 29.03. 04:00 Sommerzeit (23 h)", fr.abbilden(z("2026-03-28T03:00:00Z")), z("2026-03-29T02:00:00Z"));
  ok("Frühjahr: 28.03. 02:30 (Stunde fehlt am 29.03.) landet in der Umstellungsstunde, nicht im Vor- oder Folgetag", (() => { const a = fr.abbilden(z("2026-03-28T01:30:00Z")); return a >= z("2026-03-29T00:00:00Z") && a <= z("2026-03-29T01:30:00Z"); })());
  const he = ff({ zeitraum: "tag", von: "2026-10-25" }, spaeter, "vortag");
  gleich("Herbst: 24.10. 12:00 Sommerzeit liegt auf 25.10. 12:00 Winterzeit (25 h)", he.abbilden(z("2026-10-24T10:00:00Z")), z("2026-10-25T11:00:00Z"));
  gleich("Herbst: 24.10. 01:00 liegt auf 25.10. 01:00 (vor der Umstellung, 24 h)", he.abbilden(z("2026-10-23T23:00:00Z")), z("2026-10-24T23:00:00Z"));
  const nachHe = ff({ zeitraum: "tag", von: "2026-10-26" }, spaeter, "vortag");
  gleich("Tag nach der Herbstumstellung: 25.10. 23:00 Winterzeit liegt auf 26.10. 23:00", nachHe.abbilden(z("2026-10-25T22:00:00Z")), z("2026-10-26T22:00:00Z"));
  const wo = ff({ zeitraum: "woche", von: "2026-03-30" }, spaeter, "vorwoche");
  gleich("Vorwoche über die Frühjahrsumstellung: Mi 25.03. 12:00 Winterzeit liegt auf Mi 01.04. 12:00 Sommerzeit", wo.abbilden(z("2026-03-25T11:00:00Z")), z("2026-04-01T10:00:00Z"));
  // Andere Zeitzone der Installation
  setzeFensterZeitzone("America/New_York");
  const ny = ff({ zeitraum: "tag", von: "2026-11-01" }, spaeter, "vortag");
  gleich("New York (Umstellung 01.11.2026): 31.10. 12:00 EDT liegt auf 01.11. 12:00 EST", ny.abbilden(z("2026-10-31T16:00:00Z")), z("2026-11-01T17:00:00Z"));
  setzeFensterZeitzone("Europe/Berlin");
}

console.log("\nPassender Vergleich zum Zeitbereich (mindestens so lang wie der Zeitraum)");
ok("1, 6, 24 Std und Tag: ab Vortag", ["1h", "6h", "24h", "tag"].every((x) => mindestVergleich({ zeitraum: x }) === "vortag"));
ok("7 Tage und Woche: ab Vorwoche", mindestVergleich({ zeitraum: "7d" }) === "vorwoche" && mindestVergleich({ zeitraum: "woche" }) === "vorwoche");
ok("30 Tage und Monat: ab Vormonat", mindestVergleich({ zeitraum: "30d" }) === "vormonat" && mindestVergleich({ zeitraum: "monat" }) === "vormonat");
ok("365 Tage und Jahr: nur Vorjahr", mindestVergleich({ zeitraum: "365d" }) === "vorjahr" && passendeVergleiche({ zeitraum: "jahr" }).join() === "vorjahr");
ok("Monat bietet Vormonat und Vorjahr an", passendeVergleiche({ zeitraum: "monat" }).join() === "vormonat,vorjahr");
ok("Tag bietet alle vier an", passendeVergleiche({ zeitraum: "tag" }).length === 4);
ok("frei nach Tagen: 1 Tag Vortag, 5 Tage Vorwoche, 20 Tage Vormonat, 60 Tage Vorjahr",
  mindestVergleich({ zeitraum: "frei", von: "2026-11-05", bis: "2026-11-05" }) === "vortag" && mindestVergleich({ zeitraum: "frei", von: "2026-11-01", bis: "2026-11-05" }) === "vorwoche"
  && mindestVergleich({ zeitraum: "frei", von: "2026-11-01", bis: "2026-11-20" }) === "vormonat" && mindestVergleich({ zeitraum: "frei", von: "2026-09-01", bis: "2026-10-30" }) === "vorjahr");
ok("frei über die Zeitumstellung: 7 Tage bleiben Vorwoche", mindestVergleich({ zeitraum: "frei", von: "2026-10-22", bis: "2026-10-28" }) === "vorwoche");
ok("Monat mit Vortag gewählt: wirksam Vormonat, als angehoben markiert", (() => { const f = ff({ zeitraum: "monat" }, j, "vortag"); return f.vergleich === "vormonat" && f.angehoben && f.vergleichGewaehlt === "vortag"; })());
ok("24 Std mit Vorwoche: bleibt Vorwoche, nicht angehoben", (() => { const f = ff({ zeitraum: "24h" }, j, "vorwoche"); return f.vergleich === "vorwoche" && !f.angehoben; })());
ok("passenderVergleich hebt nie ab", passenderVergleich({ zeitraum: "tag" }, "vorjahr") === "vorjahr" && passenderVergleich({ zeitraum: "woche" }, "vortag") === "vorwoche");

console.log("\nVergleich in derselben Auflösung, Rohwerte älter als die Aufbewahrung: Stundenkennzahlen");
ok("Tag gegen Vortag: Rohwerte", vergleichEbene("roh", j - 2 * 86400e3, j) === "roh");
ok("Tag gegen Vorjahr: Rohwerte gibt es nicht mehr, Stundenkennzahlen", vergleichEbene("roh", j - 366 * 86400e3, j) === "stunde");
ok("Kennzahlen bleiben in ihrer Auflösung", vergleichEbene("tag", j - 800 * 86400e3, j) === "tag" && vergleichEbene("stunde", j - 400 * 86400e3, j) === "stunde");

console.log("\nPfeile vor/zurück");
ok("Monat zurück: November", blaettern({ zeitraum: "monat" }, j, -1) === "2026-11-01");
ok("Monat vor in der laufenden Periode: nicht möglich", blaettern({ zeitraum: "monat" }, j, 1) === null);
ok("November vor: wieder laufender Monat (leer)", blaettern({ zeitraum: "monat", von: "2026-11-01" }, j, 1) === "");
ok("Woche zurück: Montag der Vorwoche", blaettern({ zeitraum: "woche" }, j, -1) === "2026-11-23");
ok("Jahr zurück zweimal: 2024", blaettern({ zeitraum: "jahr", von: blaettern({ zeitraum: "jahr" }, j, -1) }, j, -1) === "2024-01-01");
ok("Tag zurück: gestern", blaettern({ zeitraum: "tag" }, j, -1) === "2026-11-30");
ok("Gleitende Zeiträume haben keine Pfeile", blaettern({ zeitraum: "30d" }, j, -1) === null);
ok("Datum als Text in Berliner Zeit (23:30 UTC ist schon der nächste Tag)", datumText(z("2026-11-30T23:30:00Z")) === "2026-12-01");

console.log("\nBalken: Raster passend zum Zeitraum, Abschnitte in Berliner Zeit");
{
  const jetzt = z("2026-12-01T10:00:00Z"), sp = (w) => { const f = ff(w, jetzt); return (f.kalender ? verschiebe(f.von, f.kalender, 1) : f.achsenBis) - f.von; };
  ok("Raster automatisch: 24 Std und Tag je Stunde, Woche und Monat je Tag, Jahr und 365 Tage je Monat",
    rasterFuer(sp({ zeitraum: "24h" })) === "stunde" && rasterFuer(sp({ zeitraum: "tag" })) === "stunde" && rasterFuer(sp({ zeitraum: "woche" })) === "tag"
    && rasterFuer(sp({ zeitraum: "monat" })) === "tag" && rasterFuer(sp({ zeitraum: "30d" })) === "tag" && rasterFuer(sp({ zeitraum: "jahr" })) === "monat"
    && rasterFuer(sp({ zeitraum: "365d" })) === "monat" && rasterFuer(3 * 365 * 86400e3) === "jahr");
  const herbstTag = tagesanfang(z("2026-10-25T12:00:00Z"));
  ok("Raster Tag: Abschnitt am Herbst-Umstellungstag hat 25 Stunden, Balken in der Mitte", rasterEnde(herbstTag, "tag") - herbstTag === 25 * 3600e3 && rasterMitte(herbstTag, "tag") === herbstTag + 12.5 * 3600e3);
  gleich("Raster Woche: beginnt Montag 0:00 Berlin", rasterAnfang(z("2026-12-03T12:00:00Z"), "woche"), z("2026-11-29T23:00:00Z"));
  gleich("Raster Monat: Dezember endet am 1. Januar 0:00 Berlin", rasterEnde(rasterAnfang(z("2026-12-15T12:00:00Z"), "monat"), "monat"), z("2026-12-31T23:00:00Z"));
  gleich("Raster Jahr: beginnt 1. Januar 0:00 Berlin", rasterAnfang(z("2026-06-15T12:00:00Z"), "jahr"), z("2025-12-31T23:00:00Z"));
  gleich("Raster Stunde: volle Stunde", rasterAnfang(z("2026-12-01T10:42:13Z"), "stunde"), z("2026-12-01T10:00:00Z"));
  // Vergleich Vormonat: Tagesbalken des Vormonats liegen über demselben Tag im Monat (gleiche Kalenderlage)
  const fm = ff({ zeitraum: "monat" }, jetzt, "vormonat"), nov5 = ausDatum("2026-11-05");
  ok("Vormonat: Balken vom 5. November liegt beim 5. Dezember", rasterMitte(fm.abbilden(nov5), "tag") === rasterMitte(ausDatum("2026-12-05"), "tag"));
  const fj = ff({ zeitraum: "jahr" }, jetzt, "vorjahr");
  ok("Vorjahr: Monatsbalken März 2025 liegt bei März 2026", rasterMitte(fj.abbilden(ausDatum("2025-03-01")), "monat") === rasterMitte(ausDatum("2026-03-01"), "monat"));
}

console.log("\nZeitzone der Installation (METR_TIMEZONE aus /api/info)");
setzeFensterZeitzone("America/New_York");
gleich("New York: Tag beginnt 0:00 Ortszeit = 05:00 UTC (Winterzeit)", tagesanfang(z("2026-12-01T12:00:00Z")), z("2026-12-01T05:00:00Z"));
gleich("New York: 03:00 UTC gehört noch zum Vortag", tagesanfang(z("2026-12-01T03:00:00Z")), z("2026-11-30T05:00:00Z"));
setzeFensterZeitzone("Keine/Zone");
gleich("ungültige Zeitzone: bisherige bleibt", tagesanfang(z("2026-12-01T12:00:00Z")), z("2026-12-01T05:00:00Z"));
setzeFensterZeitzone("Europe/Berlin");
gleich("zurück auf Berlin", tagesanfang(z("2026-12-01T11:00:00Z")), z("2026-11-30T23:00:00Z"));

console.log(`\n${n - fehl} bestanden, ${fehl} fehlgeschlagen`);
process.exit(fehl ? 1 : 0);
