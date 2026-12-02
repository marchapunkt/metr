import { useEffect, useState, type MouseEvent } from "react";
import { MoreHorizontal } from "lucide-react";
import { STILE, THEMES, WIRKUNGEN, browserWahlLoeschen, eigenesTheme, istFest, setzeEigene, setzeInstallationsStandard, setzeInstallationsStil, setzeInstallationsWirkung, setzeStil, setzeTheme, setzeWirkung, useDarstellung, type EigenesTheme, type StilId, type ThemeId, type WirkungId } from "./darstellung";
import { exportText } from "./designer";
import type { DarstellungApi } from "./Designer";
import { holen, senden } from "./api";
import { useMenue } from "./menue";
import { gehe } from "./router";
import { useStore } from "./store";
import { SPRACHEN, T, TEXTE, eigeneSprache, setzeSprache, standardSprache, useSprache, type Sprache } from "./texte";
import { DEZIMAL, TRENNER, csvStandard, csvWahl, setzeCsvWahl, type Dezimal, type Trenner } from "./csv";
import { Dialog } from "./ui";

/** Anzeigename eines festen oder eigenen Themes */
export const themeName = (id: ThemeId): string => (istFest(id) ? TEXTE.darstellung.themes[id].name : eigenesTheme(id)?.name ?? id);

/** Sprache dieses Browsers (eigene Wahl vor Installation vor Browser-Sprache) und das Format des CSV-Exports. Wirkt sofort, ohne Neuladen. */
function SpracheWahl() {
  const { melde } = useStore();
  const aktiv = useSprache(), eigen = eigeneSprache(), t = T.sprache;
  const [csv, setCsv] = useState(csvWahl);
  const waehle = (s: Sprache | null) => { setzeSprache(s); melde(T.sprache.gewechselt); };
  const csvSetzen = (teil: Partial<{ trenner: Trenner | null; dezimal: Dezimal | null }>) => { const neu = { ...csv, ...teil }; setzeCsvWahl(neu); setCsv(neu); };
  const std = csvStandard(aktiv);
  return (
    <section className="panel" aria-labelledby="sprache-titel" data-sprache={aktiv}>
      <h2 id="sprache-titel">{t.titel}</h2>
      <p className="klein">{t.erklaerung}</p>
      <div className="segment" role="radiogroup" aria-labelledby="sprache-titel">
        <button type="button" role="radio" className="segment-knopf" aria-checked={!eigen} data-sprache-wahl="" onClick={() => waehle(null)}>{t.systemLang(t.namen[standardSprache()])}</button>
        {SPRACHEN.map((s) => <button key={s} type="button" role="radio" className="segment-knopf" lang={s} aria-checked={eigen === s} data-sprache-wahl={s} onClick={() => waehle(s)}>{t.namen[s]}</button>)}
      </div>
      <h3 id="csv-titel">{t.csvTitel}</h3>
      <p className="klein">{t.csvErklaerung}</p>
      <div className="formular csv-format">
        <label className="feld"><span>{t.trenner}</span>
          <select value={csv.trenner ?? ""} data-csv-trenner onChange={(e) => csvSetzen({ trenner: (e.target.value || null) as Trenner | null })}>
            <option value="">{t.standardNachSprache(t.trennerNamen[std.trenner])}</option>
            {TRENNER.map((x) => <option key={x} value={x}>{t.trennerNamen[x]}</option>)}
          </select></label>
        <label className="feld"><span>{t.dezimal}</span>
          <select value={csv.dezimal ?? ""} data-csv-dezimal onChange={(e) => csvSetzen({ dezimal: (e.target.value || null) as Dezimal | null })}>
            <option value="">{t.standardNachSprache(t.dezimalNamen[std.dezimal])}</option>
            {DEZIMAL.map((x) => <option key={x} value={x}>{t.dezimalNamen[x]}</option>)}
          </select></label>
      </div>
    </section>
  );
}

export function DarstellungSeite() {
  const t = TEXTE.darstellung, { aktiv, standard, eigen, stil, stilStandard, stilEigen, wirkung, wirkungStandard, wirkungEigen, eigene } = useDarstellung();
  const { melde, fehler } = useStore();
  const menue = useMenue();
  const [laeuft, setLaeuft] = useState(false);
  const [umbenennen, setUmbenennen] = useState<{ e: EigenesTheme; name: string } | null>(null);
  const [loeschen, setLoeschen] = useState<EigenesTheme | null>(null);
  const [exportE, setExportE] = useState<EigenesTheme | null>(null);
  const neuLaden = async () => { const d = await holen<DarstellungApi>("/api/darstellung"); setzeEigene(d.eigene); setzeInstallationsStandard(d.standard); setzeInstallationsStil(d.stil); setzeInstallationsWirkung(d.wirkung); };
  // Standard und eigene Themes frisch vom Server (falls index.html ohne Einbettung kam, etwa im Entwicklungsserver)
  useEffect(() => { neuLaden().catch(() => { /* eingebettete Werte gelten */ }); }, []);
  const alsStandard = async (th: ThemeId = aktiv) => {
    setLaeuft(true);
    try { const d = await senden<{ standard: ThemeId; stil: StilId; wirkung: WirkungId }>("PUT", "/api/darstellung", { standard: th, stil, wirkung }); setzeInstallationsStandard(d.standard); setzeInstallationsStil(d.stil); setzeInstallationsWirkung(d.wirkung); melde(t.standardGesetzt(themeName(d.standard))); }
    catch (e) { fehler(e); } finally { setLaeuft(false); }
  };
  const umbenennenOk = async () => {
    if (!umbenennen) return;
    try { await senden("PATCH", `/api/darstellung/eigene/${umbenennen.e.id}`, { name: umbenennen.name }); await neuLaden(); setUmbenennen(null); melde(t.umbenannt); } catch (e) { fehler(e); }
  };
  const loeschenOk = async () => {
    if (!loeschen) return;
    try { await senden("DELETE", `/api/darstellung/eigene/${loeschen.id}`); await neuLaden(); melde(t.geloescht(loeschen.name)); setLoeschen(null); } catch (e) { fehler(e); }
  };
  const eintraege = (e: EigenesTheme) => [
    { label: t.bearbeiten, onClick: () => gehe("settings/darstellung/designer/" + e.id) },
    { label: t.umbenennen, onClick: () => setUmbenennen({ e, name: e.name }) },
    { label: t.alsStandardEinzeln, onClick: () => void alsStandard(e.id), haken: standard === e.id },
    { label: t.exportieren, onClick: () => setExportE(e) },
    { art: "trenner" as const },
    { label: t.loeschen, gefahr: true, onClick: () => setLoeschen(e) },
  ];
  const zeigeMenue = (ev: MouseEvent, e: EigenesTheme) => menue.zeige(ev, t.menue(e.name), eintraege(e));
  return (
    <>
    <SpracheWahl />
    <section className="panel" aria-labelledby="d-titel">
      <h2 id="d-titel">{t.titel}</h2>
      <p className="klein">{t.erklaerung}</p>
      <div className="theme-wahl" role="radiogroup" aria-label={t.gruppe}>
        {THEMES.map((id) => (
          <button key={id} type="button" role="radio" aria-checked={aktiv === id} className="theme-karte" data-theme-wahl={id} onClick={() => setzeTheme(id)}>
            <span className="theme-muster" data-muster={id} aria-hidden="true"><i /><i /><i /></span>
            <span className="theme-name">{t.themes[id].name}{id === standard ? <span className="klein"> ({t.standard})</span> : null}</span>
            <span className="klein">{t.themes[id].beschreibung}</span>
          </button>
        ))}
        {eigene.map((e) => (
          <div key={e.id} className="theme-eigen">
            <button type="button" role="radio" aria-checked={aktiv === e.id} className="theme-karte" data-theme-wahl={e.id} onClick={() => setzeTheme(e.id)} onContextMenu={(ev) => zeigeMenue(ev, e)}>
              <span className="theme-muster" aria-hidden="true"><i style={{ background: e.grund }} /><i style={{ background: e.karte }} /><i style={{ background: e.akzent }} /></span>
              <span className="theme-name">{e.name}{e.id === standard ? <span className="klein"> ({t.standard})</span> : null}</span>
              <span className="klein">{t.eigenBeschreibung(e.grund, e.karte, e.akzent)}</span>
            </button>
            <button type="button" className="knopf knopf-icon theme-menue" aria-label={t.menue(e.name)} onClick={(ev) => menue.zeigeBei(ev.currentTarget, t.menue(e.name), eintraege(e))}><MoreHorizontal size={16} aria-hidden="true" /></button>
          </div>
        ))}
      </div>
      <h3>{t.eigeneTitel}</h3>
      {eigene.length === 0 && <p className="klein">{t.eigeneLeer}</p>}
      <div><button type="button" className="knopf" data-designer-oeffnen onClick={() => gehe("settings/darstellung/designer")}>{t.designerOeffnen}</button></div>
      <h3 id="s-titel">{t.stilTitel}</h3>
      <p className="klein">{t.stilErklaerung}</p>
      <div className="theme-wahl" role="radiogroup" aria-labelledby="s-titel">
        {STILE.map((id) => (
          <button key={id} type="button" role="radio" aria-checked={stil === id} className="theme-karte" data-stil-wahl={id} onClick={() => setzeStil(id)}>
            <span className="theme-name">{t.stile[id].name}{id === stilStandard ? <span className="klein"> ({t.standard})</span> : null}</span>
            <span className="klein">{t.stile[id].beschreibung}</span>
          </button>
        ))}
      </div>
      <h3 id="w-titel">{t.wirkungTitel}</h3>
      <p className="klein">{t.wirkungErklaerung}</p>
      <div className="theme-wahl" role="radiogroup" aria-labelledby="w-titel">
        {WIRKUNGEN.map((id) => (
          <button key={id} type="button" role="radio" aria-checked={wirkung === id} className="theme-karte" data-wirkung-wahl={id} onClick={() => setzeWirkung(id)}>
            <span className="theme-name">{t.wirkungen[id].name}{id === wirkungStandard ? <span className="klein"> ({t.standard})</span> : null}</span>
            <span className="klein">{t.wirkungen[id].beschreibung}</span>
          </button>
        ))}
      </div>
      <p className="klein" data-darstellung-stand>{eigen ? t.eigeneWahl(themeName(eigen), themeName(standard)) : t.ohneWahl(themeName(standard))}</p>
      <div className="theme-aktion">
        <button type="button" className="knopf" disabled={laeuft || (aktiv === standard && stil === stilStandard && wirkung === wirkungStandard)} onClick={() => void alsStandard()}>{t.alsStandard}</button>
        {eigen || stilEigen || wirkungEigen ? <button type="button" className="knopf" onClick={browserWahlLoeschen}>{t.wahlEntfernen}</button> : null}
      </div>
      <Dialog titel={t.umbenennenTitel} offen={!!umbenennen} zu={() => setUmbenennen(null)}
        aktionen={<><button type="button" className="knopf" onClick={() => setUmbenennen(null)}>{t.abbrechen}</button><button type="button" className="knopf knopf-primaer" disabled={!umbenennen?.name.trim()} onClick={() => void umbenennenOk()}>{t.umbenennen}</button></>}>
        <label className="feld"><span>{TEXTE.designer.name}</span>
          <input value={umbenennen?.name ?? ""} maxLength={40} autoFocus onChange={(ev) => setUmbenennen((u) => (u ? { ...u, name: ev.target.value } : u))} onKeyDown={(ev) => { if (ev.key === "Enter") void umbenennenOk(); }} />
        </label>
      </Dialog>
      <Dialog titel={t.loeschenTitel} offen={!!loeschen} zu={() => setLoeschen(null)}
        aktionen={<><button type="button" className="knopf" onClick={() => setLoeschen(null)}>{t.abbrechen}</button><button type="button" className="knopf knopf-gefahr" onClick={() => void loeschenOk()}>{t.loeschen}</button></>}>
        <p>{loeschen ? t.loeschenFrage(loeschen.name) : ""}</p>
      </Dialog>
      <Dialog titel={TEXTE.designer.exportTitel} offen={!!exportE} zu={() => setExportE(null)}
        aktionen={<><button type="button" className="knopf" onClick={() => setExportE(null)}>{T.schliessen}</button>
          <button type="button" className="knopf knopf-primaer" onClick={() => { if (exportE) void navigator.clipboard?.writeText(exportText(exportE.name, exportE)).then(() => melde(T.kopiert), () => { /* Text markieren */ }); }}>{T.kopieren}</button></>}>
        <p className="klein">{TEXTE.designer.exportHinweis}</p>
        <textarea readOnly rows={4} value={exportE ? exportText(exportE.name, exportE) : ""} aria-label={TEXTE.designer.exportTitel} data-export-text onFocus={(ev) => ev.currentTarget.select()} />
      </Dialog>
    </section>
    </>
  );
}
