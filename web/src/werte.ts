import { useEffect, useMemo, useState } from "react";
import { ladeKennzahlWerte, ladeVerbrauch, ladeWerte, type BalkenZeile, type Band, type Punkte } from "./api";
import { T } from "./texte";
import { ebeneFuer, fensterFuer, vergleichEbene, type Ebene, type Raster, type Vergleich, type Wahl } from "./fenster";

const TAKT = 10_000;          // Rohwerte holen die Diagramme höchstens alle 10 Sekunden neu
const TAKT_KENNZAHL = 60_000; // Stunden- und Tageskennzahlen ändern sich langsam: einmal je Minute

/** Werte der Reihen im Fenster der Wahl; mit `vergleich` zusätzlich das Vergleichsfenster (gleiche Kalenderlage einen Tag, eine Woche,
 *  einen Monat oder ein Jahr früher). Auflösung nach der sichtbaren Spanne (ab dem ersten vorhandenen Wert, damit eine junge Reihe fein bleibt):
 *  bis 2 Tage Rohwerte, bis 62 Tage Stundenkennzahlen, darüber Tageskennzahlen. Kennzahlen liefern zusätzlich das Band Minimum bis Maximum. */
export function useReihenWerte(ids: string[], zustaende: string[], jetzt: number, wahl: Wahl, vergleich: Vergleich | null) {
  // fuer: Ansicht, zu der die Werte gehören (der Hinweis „keine Vergleichsdaten“ erscheint erst, wenn der Vergleich wirklich geladen ist)
  const [stand, setStand] = useState<{ daten: Record<string, Punkte>; baender: Record<string, Band>; vergleich: Record<string, Punkte>; ebene: Ebene; vergleichEbene: Ebene | null; fuer: string; fehler: string }>({ daten: {}, baender: {}, vergleich: {}, ebene: "roh", vergleichEbene: null, fuer: "", fehler: "" });
  const schluessel = ids.join(","), zust = zustaende.join(",");
  const wahlText = `${wahl.zeitraum}|${wahl.von ?? ""}|${wahl.bis ?? ""}`;
  // Erster vorhandener Wert je Ansicht: verfeinert die Auflösung, wenn die Reihen jünger sind als der Zeitraum.
  const [erster, setErster] = useState<{ k: string; t: number }>({ k: "", t: Infinity });
  const ansicht = `${schluessel}|${wahlText}|${vergleich ?? ""}`;
  const ersterWert = erster.k === ansicht ? erster.t : Infinity;
  const grob = fensterFuer(wahl, jetzt, vergleich);
  const ebene = ebeneFuer(grob.achsenBis - Math.max(grob.von, Number.isFinite(ersterWert) ? ersterWert : grob.von));
  const takt = grob.laufend || grob.bis >= jetzt - 1000 ? Math.floor(jetzt / (ebene === "roh" ? TAKT : TAKT_KENNZAHL)) : 0;   // vergangene Perioden: kein Nachladen
  const liste = useMemo(() => (schluessel ? schluessel.split(",") : []), [schluessel]);
  useEffect(() => {
    let weg = false;
    const f = fensterFuer(wahl, jetzt, vergleich);   // jetzt: Stand beim Auslösen (Takt, Wahl oder Reihen geändert)
    const zustand = new Set(zust.split(","));
    (async () => {
      let fehler = "";
      const merke = (e: unknown) => { fehler ||= e instanceof Error ? e.message : T.a.werteNichtLadbar; };
      // Rohwerte je Reihe einzeln (eine Reihe, die nicht lädt, nimmt den anderen nicht die Daten); Kennzahlen in einer Abfrage.
      const hole = async (v: number, b: number, ebene: Ebene): Promise<{ daten: Record<string, Punkte>; baender: Record<string, Band> }> => {
        if (ebene === "roh") {
          const paare = await Promise.all(liste.map(async (id) => { try { return [id, await ladeWerte(id, v, b)] as const; } catch (e) { merke(e); return [id, []] as const; } }));
          return { daten: Object.fromEntries(paare), baender: {} };
        }
        try {
          const k = await ladeKennzahlWerte(liste, v, b, ebene);
          return { daten: Object.fromEntries(liste.map((id) => [id, k[id]?.punkte ?? []])), baender: Object.fromEntries(liste.filter((id) => !zustand.has(id)).map((id) => [id, k[id]?.band ?? []])) };
        } catch (e) { merke(e); return { daten: {}, baender: {} }; }
      };
      // Vergleich in derselben Auflösung, nur wenn er eingeschaltet ist (sonst keine zweite Abfrage); beide Abfragen laufen gleichzeitig
      const ge = vergleich ? vergleichEbene(ebene, f.gVon, jetzt) : null;
      const [a, g] = await Promise.all([hole(f.von, f.bis, ebene), ge ? hole(f.gVon, f.gBis, ge) : Promise.resolve({ daten: {}, baender: {} })]);
      if (weg) return;
      setStand({ daten: a.daten, baender: a.baender, vergleich: g.daten, ebene, vergleichEbene: ge, fuer: ansicht, fehler });
      let m = Infinity;
      for (const p of Object.values(a.daten)) if (p.length && p[0][0] < m) m = p[0][0];
      if (Number.isFinite(m)) setErster((x) => (x.k === ansicht && x.t === m ? x : { k: ansicht, t: m }));
    })();
    return () => { weg = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liste, zust, takt, wahlText, vergleich, ebene, ansicht]);
  return { ...stand, geladen: stand.fuer === ansicht };
}

/** Balken (Verbrauch, Kosten oder Mittel je Rasterabschnitt) der Reihen im Fenster der Wahl; mit `vergleich` auch das Vergleichsfenster.
 *  Laufende Perioden laden einmal je Minute neu, vergangene nicht. */
export function useBalken(ids: string[], jetzt: number, wahl: Wahl, vergleich: Vergleich | null, raster: Raster) {
  const [stand, setStand] = useState<{ daten: Record<string, BalkenZeile[]>; vergleich: Record<string, BalkenZeile[]>; schluessel: string; fehler: string }>({ daten: {}, vergleich: {}, schluessel: "", fehler: "" });
  const schluessel = ids.join(","), wahlText = `${wahl.zeitraum}|${wahl.von ?? ""}|${wahl.bis ?? ""}`;
  const grob = fensterFuer(wahl, jetzt, vergleich);
  const takt = grob.laufend || grob.bis >= jetzt - 1000 ? Math.floor(jetzt / TAKT_KENNZAHL) : 0;
  const ansicht = `${schluessel}|${wahlText}|${vergleich ?? ""}|${raster}`;
  useEffect(() => {
    if (!schluessel) { setStand({ daten: {}, vergleich: {}, schluessel: ansicht, fehler: "" }); return; }
    let weg = false;
    const f = fensterFuer(wahl, jetzt, vergleich), liste = schluessel.split(",");
    (async () => {
      let fehler = "";
      const hole = async (v: number, b: number) => {
        try { const d = await ladeVerbrauch(liste, v, b, raster); return Object.fromEntries(liste.map((id) => [id, d[id]?.zeilen ?? []])); }
        catch (e) { fehler ||= e instanceof Error ? e.message : T.a.werteNichtLadbar; return {}; }
      };
      // Vergleich: ganze Vergleichsperiode (auch über das heutige Ende hinaus), damit der Balken des Vorzeitraums vollständig ist
      const [a, g] = await Promise.all([hole(f.von, f.bis), vergleich ? hole(f.gVon, Math.max(f.gBis, f.gVon + 1000)) : Promise.resolve({})]);
      if (!weg) setStand({ daten: a, vergleich: g, schluessel: ansicht, fehler });
    })();
    return () => { weg = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [schluessel, takt, wahlText, vergleich, raster]);
  return { ...stand, geladen: stand.schluessel === ansicht };
}
