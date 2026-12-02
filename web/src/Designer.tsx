import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { holen, senden } from "./api";
import { STILE, WIRKUNGEN, setzeWirkung, eigenesCss, eigenesTheme, istFest, setzeEigene, setzeInstallationsStandard, setzeStil, setzeTheme, themeWiederherstellen, useDarstellung, zeigeVorschau, type EigenesTheme } from "./darstellung";
import { ALLE_PALETTEN, EBENEN, GRUPPEN, exportText, farbfelder, importText, neueId, normHex, pruefe, tausche, verteilungen, type Ebene, type Farben, type Palette } from "./designer";
import { gehe } from "./router";
import { useStore } from "./store";
import { T, TEXTE } from "./texte";
import { Dialog } from "./ui";
import { zahl } from "./zeit";

const t = TEXTE.designer;
export interface DarstellungApi { standard: string; stil: string; wirkung?: string; eigene: EigenesTheme[] }
const METR = GRUPPEN[0].paletten;

/** Startfarben: das bearbeitete eigene Theme, sonst das gerade aktive Theme (feste aus der Gruppe METR) */
function startFarben(id: string | undefined, aktiv: string): Farben {
  const e = (id && eigenesTheme(id)) || (!istFest(aktiv) ? eigenesTheme(aktiv) : undefined);
  if (e) return { grund: e.grund, karte: e.karte, akzent: e.akzent };
  const p = METR.find((x) => x.id === aktiv) ?? METR[0];
  return { grund: p.farben[0], karte: p.farben[1], akzent: p.farben[2] };
}

export function DesignerSeite({ id }: { id?: string }) {
  const { melde, fehler } = useStore();
  const { aktiv, stil, wirkung, eigene } = useDarstellung();
  const [bearbeitet, setBearbeitet] = useState<string | null>(id && eigenesTheme(id) ? id : null);
  const [farben, setFarben] = useState<Farben>(() => startFarben(id, aktiv));
  const [name, setName] = useState(() => (id && eigenesTheme(id)?.name) || t.nameStandard(eigene.length + 1));
  const [gespeichert, setGespeichert] = useState(() => (id && eigenesTheme(id) ? JSON.stringify({ name: eigenesTheme(id)!.name, ...startFarben(id, aktiv) }) : ""));
  const [offen, setOffen] = useState<Ebene | null>(null);
  const [gruppe, setGruppe] = useState("metr");
  const [palette, setPalette] = useState<Palette | null>(null);
  const [laeuft, setLaeuft] = useState(false);
  const [dialog, setDialog] = useState<null | "export" | "import">(null);
  const [importWert, setImportWert] = useState("");
  const [importFehler, setImportFehler] = useState(false);

  // Liste frisch vom Server; ein bearbeitetes Theme, das erst jetzt bekannt ist, in den Designer laden
  useEffect(() => {
    holen<DarstellungApi>("/api/darstellung").then((d) => {
      setzeEigene(d.eigene); setzeInstallationsStandard(d.standard);
      const e = id ? d.eigene.find((x) => x.id === id) : undefined;
      if (e && !bearbeitet) { setBearbeitet(e.id); setName(e.name); const f = { grund: e.grund, karte: e.karte, akzent: e.akzent }; setFarben(f); setGespeichert(JSON.stringify({ name: e.name, ...f })); }
    }).catch(() => { /* eingebettete Liste gilt */ });
  }, [id]);  // eslint-disable-line react-hooks/exhaustive-deps
  // Live-Vorschau auf der ganzen Oberfläche; beim Verlassen gilt wieder die Wahl des Browsers oder der Standard
  useEffect(() => { zeigeVorschau(farben); }, [farben]);
  useEffect(() => () => themeWiederherstellen(), []);

  const { pruefungen, erg } = useMemo(() => pruefe(farben), [farben]);
  const geaendert = JSON.stringify({ name: name.trim(), ...farben }) !== gespeichert;
  const setze = (e: Ebene, f: string) => setFarben((x) => ({ ...x, [e]: f.toUpperCase() }));
  const alternativen = useMemo(() => (palette ? verteilungen(palette) : []), [palette]);

  const speichern = async () => {
    const n = name.replace(/\s+/g, " ").trim();
    if (!n) { fehler(new Error(t.nameLaenge)); return; }
    setLaeuft(true);
    try {
      const tid = bearbeitet ?? neueId(), css = eigenesCss(tid, farben);
      if (bearbeitet) await senden("PATCH", `/api/darstellung/eigene/${tid}`, { name: n, ...farben, css });
      else await senden("POST", "/api/darstellung/eigene", { id: tid, name: n, ...farben, css });
      const d = await holen<DarstellungApi>("/api/darstellung");
      setzeEigene(d.eigene); setzeTheme(tid); zeigeVorschau(farben);
      setBearbeitet(tid); setName(n); setGespeichert(JSON.stringify({ name: n, ...farben }));
      history.replaceState(null, "", "#/settings/darstellung/designer/" + tid);
      melde(t.gespeichert(n));
    } catch (e) { fehler(e); } finally { setLaeuft(false); }
  };
  const alsStandard = async () => {
    if (!bearbeitet) return;
    setLaeuft(true);
    try { const d = await senden<DarstellungApi>("PUT", "/api/darstellung", { standard: bearbeitet }); setzeInstallationsStandard(d.standard); melde(t.standardGesetzt(name.trim())); }
    catch (e) { fehler(e); } finally { setLaeuft(false); }
  };
  const importieren = () => {
    const r = importText(importWert);
    if (!r) { setImportFehler(true); return; }
    setFarben(r.farben); setName(r.name || t.nameStandard(eigene.length + 1)); setBearbeitet(null); setGespeichert(""); setPalette(null);
    history.replaceState(null, "", "#/settings/darstellung/designer");
    setDialog(null); setImportWert(""); setImportFehler(false); melde(t.importOk(r.name || t.titel));
  };

  return (
    <section className="panel designer" aria-labelledby="designer-titel">
      <div className="panel-kopf">
        <div>
          <p className="klein krume"><a href="#/settings/darstellung">{t.krume}</a> › {t.titel}</p>
          <h2 id="designer-titel">{t.titel}</h2>
        </div>
        <button type="button" className="knopf" onClick={() => gehe("settings/darstellung")}>{t.zurueck}</button>
      </div>
      <p className="klein">{t.erklaerung}</p>
      <p className="klein" data-designer-stand>{bearbeitet ? t.bearbeitet(name) : t.neu}</p>
      <div className="designer-raster">
        <div className="designer-spalte">
          <label className="feld"><span>{t.name}</span><input value={name} maxLength={40} onChange={(e) => setName(e.target.value)} data-designer-name /></label>
          <h3>{t.ebenenTitel}</h3>
          <div className="ebenen">
            {EBENEN.map((e) => <EbenenWahl key={e} ebene={e} wert={farben[e]} setze={(f) => setze(e, f)} offen={offen === e} umschalten={() => setOffen((o) => (o === e ? null : e))} gruppe={gruppe} setGruppe={setGruppe} />)}
          </div>
          <h3 id="palette-titel">{t.paletteTitel}</h3>
          <p className="klein">{t.paletteErklaerung}</p>
          <label className="feld feld-gruppe"><span>{t.gruppe}</span>
            <select value={gruppe} onChange={(e) => setGruppe(e.target.value)} data-palette-gruppe>
              <option value="">{t.alleGruppen}</option>
              {GRUPPEN.map((g) => <option key={g.id} value={g.id}>{t.gruppen[g.id] ?? g.id}</option>)}
            </select>
          </label>
          <ul className="paletten-liste" aria-labelledby="palette-titel">
            {GRUPPEN.filter((g) => !gruppe || g.id === gruppe).flatMap((g) => g.paletten).map((p) => (
              <li key={p.id}>
                <button type="button" className="paletten-knopf" data-palette={p.id} aria-pressed={palette?.id === p.id} aria-label={t.palette(TEXTE.paletten[p.id] ?? p.name)}
                  onClick={() => { setPalette(p); setFarben(verteilungen(p)[0]); }}>
                  <span className="paletten-muster" aria-hidden="true">{p.farben.map((f, i) => <i key={i} style={{ background: f }} />)}</span>
                  <span className="paletten-name">{TEXTE.paletten[p.id] ?? p.name}</span>
                </button>
              </li>
            ))}
          </ul>
          {palette && (
            <div className="alternativen" role="group" aria-labelledby="alt-titel">
              <h4 id="alt-titel">{t.alternativen}</h4>
              <div className="alternativen-liste">
                {alternativen.map((v, i) => {
                  const an = v.grund === farben.grund && v.karte === farben.karte && v.akzent === farben.akzent;
                  return (
                    <button key={i} type="button" className="alternative" data-alternative={i} aria-pressed={an} aria-label={t.alternative(v.grund, v.karte, v.akzent)} onClick={() => setFarben(v)}>
                      <span className="theme-muster" aria-hidden="true"><i style={{ background: v.grund }} /><i style={{ background: v.karte }} /><i style={{ background: v.akzent }} /></span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
          <div><button type="button" className="knopf" data-tauschen onClick={() => setFarben(tausche)}>{t.tauschen}</button></div>
        </div>

        <div className="designer-spalte">
          <h3 id="dstil-titel">{t.stilTitel}</h3>
          <div className="segment" role="radiogroup" aria-labelledby="dstil-titel">
            {STILE.map((s) => <button key={s} type="button" role="radio" className="segment-knopf" aria-checked={stil === s} data-designer-stil={s} onClick={() => setzeStil(s)}>{TEXTE.darstellung.stile[s].name}</button>)}
          </div>
          <h3 id="dwirkung-titel">{t.wirkungTitel}</h3>
          <div className="segment" role="radiogroup" aria-labelledby="dwirkung-titel">
            {WIRKUNGEN.map((w) => <button key={w} type="button" role="radio" className="segment-knopf" aria-checked={wirkung === w} data-designer-wirkung={w} onClick={() => setzeWirkung(w)}>{TEXTE.darstellung.wirkungen[w].name}</button>)}
          </div>
          <Vorschau />
          <h3>{t.lesbarTitel}</h3>
          <ul className="ampel-liste" data-lesbarkeit>
            {pruefungen.map((p) => {
              const tx = t.pruefungen[p.id], erkl = p.id === "text" ? t.erklaerungText : p.id === "akzentText" ? t.erklaerungAkzent : t.erklaerungRand;
              return (
                <li key={p.id} className="ampel-zeile" data-pruefung={p.id} data-ampel={p.ampel}>
                  <span className="ampel-punkt" data-ampel={p.ampel} aria-hidden="true" />
                  <span className="ampel-text"><strong>{tx.name}</strong> <span className="klein">{tx.was}</span><br />
                    <span className="klein">{t.ampel[p.ampel]} · {t.kontrast(zahl(p.k), zahl(p.ziel))}</span>
                    {p.ampel !== "gut" && <><br /><span className="klein">{erkl(zahl(p.ziel))}</span></>}
                    {p.ampel !== "gut" && !p.vorschlag && <><br /><span className="klein">{t.nichtErreichbar}</span></>}
                  </span>
                  {p.ampel !== "gut" && p.vorschlag && (
                    <button type="button" className="knopf" data-lesbar={p.id} onClick={() => { setze(p.ebene, p.vorschlag!); melde(t.lesbarGemacht(t.ebenen[p.ebene].name, p.vorschlag!)); }}>{t.lesbarMachen}</button>
                  )}
                </li>
              );
            })}
          </ul>
          {pruefungen.every((p) => p.ampel === "gut") && <p className="klein" data-lesbar-alles>{t.lesbarAlles}</p>}
          {erg.fehler.length > 0 && <p className="klein">{t.offen(erg.fehler.join(", "))}</p>}
          <div className="theme-aktion">
            <button type="button" className="knopf knopf-primaer" disabled={laeuft || !geaendert} data-designer-speichern onClick={() => void speichern()}>{t.speichern}</button>
            <button type="button" className="knopf" disabled={laeuft || !bearbeitet || geaendert} title={!bearbeitet || geaendert ? t.erstSpeichern : undefined} data-designer-standard onClick={() => void alsStandard()}>{t.alsStandard}</button>
            <button type="button" className="knopf" onClick={() => setDialog("export")}>{t.exportieren}</button>
            <button type="button" className="knopf" onClick={() => { setImportFehler(false); setDialog("import"); }}>{t.importieren}</button>
          </div>
        </div>
      </div>
      <Dialog titel={t.exportTitel} offen={dialog === "export"} zu={() => setDialog(null)}
        aktionen={<><button type="button" className="knopf" onClick={() => setDialog(null)}>{TEXTE.darstellung.abbrechen}</button>
          <button type="button" className="knopf knopf-primaer" onClick={() => { void navigator.clipboard?.writeText(exportText(name.trim(), farben)).then(() => melde(T.kopiert), () => { /* ohne Zwischenablage: Text markieren */ }); }}>{T.kopieren}</button></>}>
        <p className="klein">{t.exportHinweis}</p>
        <textarea readOnly rows={4} value={exportText(name.trim(), farben)} aria-label={t.exportTitel} data-export-text onFocus={(e) => e.currentTarget.select()} />
      </Dialog>
      <Dialog titel={t.importTitel} offen={dialog === "import"} zu={() => setDialog(null)}
        aktionen={<><button type="button" className="knopf" onClick={() => setDialog(null)}>{TEXTE.darstellung.abbrechen}</button>
          <button type="button" className="knopf knopf-primaer" data-import-ok onClick={importieren}>{t.uebernehmen}</button></>}>
        <label className="feld"><span>{t.importText}</span>
          <textarea rows={4} value={importWert} aria-invalid={importFehler} aria-describedby="import-hinweis" onChange={(e) => { setImportWert(e.target.value); setImportFehler(false); }} data-import-text />
        </label>
        <p id="import-hinweis" className={importFehler ? "fehlertext" : "klein"}>{importFehler ? t.importFalsch : t.importHinweis}</p>
      </Dialog>
    </section>
  );
}

/** Farbwähler einer Ebene: aktuelle Farbe, Hex-Eingabe und aufklappbare Farbfelder aus den Paletten (Gruppe filterbar). */
function EbenenWahl({ ebene, wert, setze, offen, umschalten, gruppe, setGruppe }: { ebene: Ebene; wert: string; setze: (f: string) => void; offen: boolean; umschalten: () => void; gruppe: string; setGruppe: (g: string) => void }) {
  const e = t.ebenen[ebene];
  // The field text is derived from the state (`wert`) in the same render. Only text the user is typing is kept as a draft,
  // bound to the value it was typed against; as soon as `wert` changes from outside (palette, swap, swatch, colour picker)
  // the draft no longer applies. No effect copies the state into the field, so the field cannot lag behind
  // or overwrite a newer value with an older one. While the field has focus the draft always stays (typing is not disturbed).
  const [entwurf, setEntwurf] = useState<{ text: string; fuer: string } | null>(null);
  const [fokus, setFokus] = useState(false);
  const roh = entwurf && (fokus || entwurf.fuer === wert) ? entwurf.text : wert;
  const falsch = roh.trim() !== "" && normHex(roh) === null;
  const eigen = !ALLE_PALETTEN.some((p) => p.farben.some((f) => f.toUpperCase() === wert.toUpperCase()));
  const hexId = `ebene-${ebene}-hex`, hexInfo = `ebene-${ebene}-hex-info`;
  const uebernehmen = () => { const n = normHex(roh); if (n) { setze(n); setEntwurf(null); } };
  const feldId = `ebene-${ebene}-felder`;
  return (
    <div className="ebene" data-ebene={ebene}>
      <div className="ebene-kopf">
        <span className="ebene-muster" style={{ background: wert }} aria-hidden="true" />
        <span className="ebene-name"><strong>{e.name}</strong> <span className="klein">{e.anteil}</span><br /><span className="klein">{e.hinweis}</span></span>
      </div>
      <div className="ebene-steuer">
        <label className="feld feld-hex" htmlFor={hexId}><span>{t.hexBeschriftung}</span>
          <input id={hexId} value={roh} onFocus={() => setFokus(true)} placeholder={t.hexPlatzhalter} spellCheck={false} autoComplete="off" autoCapitalize="off" autoCorrect="off" inputMode="text" aria-label={t.hex(e.name)}
            aria-invalid={falsch} aria-describedby={hexInfo} data-hex={ebene}
            onChange={(x) => { const text = x.target.value; let fuer = wert; if (/^\s*#?[0-9A-Fa-f]{6}\s*$/.test(text)) { const n = normHex(text); if (n) { setze(n); fuer = n; } } setEntwurf({ text, fuer }); }}
            onKeyDown={(x) => { if (x.key === "Enter") { x.preventDefault(); uebernehmen(); } }}
            onBlur={() => { setFokus(false); const n = normHex(roh); if (n) { setze(n); setEntwurf(null); } }} />
        </label>
        <label className="feld feld-waehler"><span>{t.farbwaehlerBeschriftung}</span>
          <input type="color" value={wert.toLowerCase()} aria-label={t.farbwaehler(e.name)} data-farbwaehler={ebene} onChange={(x) => setze(x.target.value.toUpperCase())} />
        </label>
        <button type="button" className="knopf" aria-expanded={offen} aria-controls={feldId} data-farbe-waehlen={ebene} onClick={umschalten}>{t.farbeWaehlen}</button>
      </div>
      <p id={hexInfo} className={falsch ? "fehlertext klein" : "klein"} role={falsch ? "alert" : undefined} data-hex-meldung={falsch ? "fehler" : "hinweis"}>{falsch ? t.hexFalsch(roh) : t.hexHinweis}</p>
      {eigen && <p className="klein eigene-farbe" data-eigene-farbe={ebene}>{t.eigeneFarbe}</p>}
      {offen && (
        <div id={feldId} className="ebene-felder">
          <label className="feld feld-gruppe"><span>{t.gruppe}</span>
            <select value={gruppe} onChange={(x) => setGruppe(x.target.value)}>
              <option value="">{t.alleGruppen}</option>
              {GRUPPEN.map((g) => <option key={g.id} value={g.id}>{t.gruppen[g.id] ?? g.id}</option>)}
            </select>
          </label>
          <Farbfelder farben={farbfelder(gruppe)} wert={wert} setze={setze} name={t.farbfelder(e.name)} />
        </div>
      )}
    </div>
  );
}

/** Farbfelder als Radiogruppe mit wanderndem Tabstopp: Pfeiltasten bewegen, Leertaste oder Enter wählt. */
function Farbfelder({ farben, wert, setze, name }: { farben: string[]; wert: string; setze: (f: string) => void; name: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const aktivIdx = Math.max(0, farben.indexOf(wert.toUpperCase()));
  const taste = (ev: KeyboardEvent) => {
    const el = ref.current; if (!el) return;
    const items = [...el.querySelectorAll<HTMLButtonElement>("button")], i = items.indexOf(document.activeElement as HTMLButtonElement);
    if (i < 0) return;
    const proZeile = items.filter((x) => x.offsetTop === items[0].offsetTop).length || 1;
    const ziel = { ArrowRight: i + 1, ArrowLeft: i - 1, ArrowDown: i + proZeile, ArrowUp: i - proZeile, Home: 0, End: items.length - 1 }[ev.key];
    if (ziel === undefined) return;
    ev.preventDefault();
    const z = Math.max(0, Math.min(items.length - 1, ziel));
    items.forEach((x, j) => { x.tabIndex = j === z ? 0 : -1; });
    items[z].focus();
  };
  return (
    <div ref={ref} className="farbfelder" role="radiogroup" aria-label={name} onKeyDown={taste}>
      {farben.map((f, i) => (
        <button key={f} type="button" role="radio" aria-checked={f === wert.toUpperCase()} tabIndex={i === aktivIdx ? 0 : -1} className="farbfeld" style={{ background: f }} aria-label={f} title={f} data-farbfeld={f} onClick={() => setze(f)} />
      ))}
    </div>
  );
}

/** Kompakte Vorschau mit Knopf, Chip, Diagrammlinie und Tabellenzeile in den aktuellen Farben */
function Vorschau() {
  return (
    <div className="panel vorschau-karte" data-vorschau>
      <h3>{t.vorschauTitel}</h3>
      <div className="theme-aktion">
        <button type="button" className="knopf knopf-primaer" tabIndex={-1}>{t.vorschauKnopf}</button>
        <button type="button" className="knopf" tabIndex={-1}>{t.vorschauKnopf2}</button>
        <span className="chip"><span className="chip-farbe" style={{ background: "var(--akzent)" }} />{t.vorschauChip}</span>
      </div>
      <svg className="vorschau-diagramm" viewBox="0 0 200 60" preserveAspectRatio="none" role="img" aria-label={t.vorschauDiagramm}>
        {[15, 30, 45].map((y) => <line key={y} x1="0" x2="200" y1={y} y2={y} stroke="var(--rand-2)" strokeWidth="0.5" vectorEffect="non-scaling-stroke" />)}
        <polyline points="0,48 25,40 50,44 75,28 100,32 125,18 150,24 175,12 200,16" fill="none" stroke="var(--akzent)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
        <polyline points="0,52 25,50 50,46 75,47 100,40 125,42 150,36 175,38 200,30" fill="none" stroke="var(--schrift-2)" strokeWidth="1.5" strokeDasharray="4 3" vectorEffect="non-scaling-stroke" />
      </svg>
      <div className="tabelle-rahmen">
        <table>
          <thead><tr>{t.vorschauTabelle.map((x) => <th key={x} scope="col">{x}</th>)}</tr></thead>
          <tbody><tr>{t.vorschauZeile.map((x, i) => <td key={i} className={i === 1 ? "zahl" : undefined}>{x}</td>)}</tr></tbody>
        </table>
      </div>
      <p className="klein"><a href="#/settings/darstellung" onClick={(e) => e.preventDefault()} tabIndex={-1} style={{ color: "var(--akzent-schrift)" }}>{t.vorschauAkzent}</a> · <span style={{ color: "var(--schrift-2)" }}>{t.vorschauSekundaer}</span> · <span style={{ color: "var(--schrift-3)" }}>{t.vorschauGedaempft}</span></p>
    </div>
  );
}
