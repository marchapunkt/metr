import { useCallback, useMemo, useState } from "react";
import { X } from "lucide-react";
import { useStore, aufzeichenbar, musterFuer } from "./store";
import { TopicBaum } from "./TopicBaum";
import { mqttPasst, musterGueltig } from "./muster";
import { Dialog, Leer, Status } from "./ui";
import { gehe } from "./router";
import { AKTIV_STUFEN, LEERER_FILTER, aufgezeichnetSet, filterAktiv, topicPasst, type TopicFilter } from "./topicFilter";
import type { TopicEintrag } from "./types";
import { T } from "./texte";

/** Höchstens so viele Reihen legt „Alle sichtbaren aufzeichnen“ mit einer Aktion an. */
export const MAX_AUF_EINMAL = 200;

export function Topics() {
  const { s, set, zeichneMusterAuf, zeichneListeAuf, entferneAuswahl, melde } = useStore();
  const [muster, setMuster] = useState("");
  const [bestaetigen, setBestaetigen] = useState(false);
  const [laeuft, setLaeuft] = useState(false);
  const f = s.topicFilter;
  const setzeFilter = (teil: Partial<TopicFilter>) => set((z) => ({ ...z, topicFilter: { ...z.topicFilter, ...teil } }));
  const gueltig = musterGueltig(muster);
  const treffer = useMemo(() => (gueltig ? s.topics.filter((t) => mqttPasst(muster, t.topic)) : []), [muster, gueltig, s.topics]);
  const speicherbar = treffer.filter((t) => t.typ === "zahl" || t.typ === "zustand");
  const uebersprungen = treffer.length - speicherbar.length;

  // ---------- Filter ----------
  const aufgezeichnet = useMemo(() => aufgezeichnetSet(s.reihen, s.auswahl, s.topics), [s.reihen, s.auswahl, s.topics]);
  const jetztMs = useMemo(() => Date.now(), [s.topics, f.aktivMs]);   // eslint-disable-line react-hooks/exhaustive-deps
  const passt = useCallback((t: TopicEintrag) => topicPasst(t, f, aufgezeichnet.has(t.broker + "\u0000" + t.topic), jetztMs), [f, aufgezeichnet, jetztMs]);
  const sichtbar = useMemo(() => s.topics.filter(passt), [s.topics, passt]);
  const quellen = useMemo(() => [...new Set(s.topics.map((t) => (t.pfad ?? t.topic).split("/")[0]))].sort(new Intl.Collator("de", { numeric: true }).compare), [s.topics]);
  const aktiv = filterAktiv(f);

  // Reihen, die „alle sichtbaren aufzeichnen“ neu anlegen würde: Zahlen und Zustände, auch Felder von JSON, noch nicht erfasst
  const kandidaten = useMemo(() => {
    const aus: { topic: string; feld?: string; broker: string }[] = [];
    for (const t of sichtbar) {
      const belegt = (feld?: string) => s.reihen.some((r) => r.broker === t.broker && r.topic === t.topic && (r.feld ?? "") === (feld ?? "") && !r.beendet) || (!feld && !!musterFuer(s.auswahl, t.broker, t.topic));
      if (t.typ === "zahl" || t.typ === "zustand") { if (!belegt()) aus.push({ topic: t.topic, broker: t.broker }); }
      else if (t.typ === "json") for (const x of t.felder ?? []) if (aufzeichenbar(x.wert) && !belegt(x.name)) aus.push({ topic: t.topic, feld: x.name, broker: t.broker });
    }
    return aus;
  }, [sichtbar, s.reihen, s.auswahl]);
  const zuViele = kandidaten.length > MAX_AUF_EINMAL;
  const alleAufzeichnen = async () => {
    setLaeuft(true);
    try { await zeichneListeAuf(kandidaten); } finally { setLaeuft(false); setBestaetigen(false); }
  };

  const brokerId = s.baumBroker;
  const muster_liste = s.auswahl.filter((a) => a.broker === brokerId && /[+#]/.test(a.muster));
  const aufzeichnen = async () => {
    if (!(await zeichneMusterAuf(muster, brokerId))) return;
    melde(T.topics.musterGespeichert(speicherbar.length, uebersprungen));
    setMuster("");
  };
  const quelle = s.brokers.find((b) => b.id === brokerId);
  const verbunden = quelle?.status === "verbunden" || quelle?.status === "bereit";
  const filterSchluessel = JSON.stringify(f);

  return (
    <>
      <div className="seitenkopf">
        <h1>{T.topics.titel}</h1>
        <div className="status-zeile">
          <Status art={verbunden ? "ok" : "warn"} text={quelle?.typ === "http" ? (verbunden ? T.topics.httpBereit : T.topics.httpAus) : verbunden ? T.topics.entdecken : T.topics.keinBroker} />
          {s.brokers.length > 1 && (
            <label className="feld feld-inline"><span className="klein">{T.topics.quelle}</span>
              <select value={brokerId} onChange={(e) => set((z) => ({ ...z, baumBroker: e.target.value, topics: [] }))} aria-label={T.topics.brokerFuerBaum}>
                {s.brokers.map((b) => <option key={b.id} value={b.id}>{b.typ === "http" ? `${b.name} (HTTP)` : b.typ === "ha" ? `${b.name} (${T.ha.titel})` : b.name}</option>)}
              </select>
            </label>
          )}
          <span className="klein hinweis-baum">{quelle?.typ === "ha" ? T.ha.baumHinweis : quelle?.typ === "http" ? T.topics.hinweisHttp : T.topics.hinweisMqtt}</span>
        </div>
      </div>
      {s.brokers.length === 0 ? (
        <Leer titel={T.topics.nochKeinBroker} text={T.topics.nochKeinBrokerText} aktion={<button className="knopf knopf-primaer" onClick={() => gehe("settings/broker")}>{T.topics.brokerEinrichten}</button>} />
      ) : (
        <div className="topics-raster">
          <section className="panel" aria-labelledby="baum-titel">
            <div className="panel-kopf">
              <h2 id="baum-titel">{T.baum.baum}</h2>
              <span className="klein zahl" data-testid="filter-zahl" aria-live="polite">{T.a.xVonY(sichtbar.length, s.topics.length)}</span>
            </div>
            <div className="filterleiste" role="search" aria-label={T.topics.filter}>
              <div className="filter-oben">
                <input type="search" placeholder={T.topics.suchen} value={f.text} onChange={(e) => setzeFilter({ text: e.target.value })} aria-label={T.topics.filtern} spellCheck={false} />
                <button type="button" className="knopf" disabled={!aktiv} onClick={() => setzeFilter(LEERER_FILTER)}>{T.topics.zuruecksetzen}</button>
              </div>
              <div className="chips filter-chips" role="group" aria-label={T.topics.schnellfilter}>
                <button type="button" className="chip" aria-pressed={f.nurWerte} onClick={() => setzeFilter({ nurWerte: !f.nurWerte })}>{T.topics.nurWerte}</button>
                <button type="button" className="chip" aria-pressed={f.aufz === "ja"} onClick={() => setzeFilter({ aufz: f.aufz === "ja" ? "alle" : "ja" })}>{T.topics.nurAufgezeichnet}</button>
                <button type="button" className="chip" aria-pressed={f.aufz === "nein"} onClick={() => setzeFilter({ aufz: f.aufz === "nein" ? "alle" : "nein" })}>{T.topics.nurNicht}</button>
                <span className="klein filter-etikett" id="aktiv-etikett">{T.topics.aktivIn}</span>
                {AKTIV_STUFEN.map((a) => (
                  <button key={a.ms} type="button" className="chip" aria-pressed={f.aktivMs === a.ms} aria-describedby="aktiv-etikett" onClick={() => setzeFilter({ aktivMs: f.aktivMs === a.ms ? 0 : a.ms })}>{a.label}</button>
                ))}
              </div>
              <div className="filter-unten">
                <label className="feld feld-inline feld-quelle"><span className="klein">{T.topics.quelle}</span>
                  <select value={f.quelle} onChange={(e) => setzeFilter({ quelle: e.target.value })} aria-label={T.topics.quelleErste}>
                    <option value="">{T.topics.alleQuellen}</option>
                    {f.quelle && !quellen.includes(f.quelle) && <option value={f.quelle}>{f.quelle}</option>}
                    {quellen.map((q) => <option key={q} value={q}>{q}</option>)}
                  </select>
                </label>
                <button type="button" className="knopf" disabled={!aktiv || kandidaten.length === 0} onClick={() => setBestaetigen(true)}
                  title={zuViele ? T.topics.zuViele(MAX_AUF_EINMAL) : undefined}>{T.topics.alleSichtbaren}</button>
              </div>
            </div>
            <div className="baum-kopf" aria-hidden="true"><span>{T.topics.spalten.topic}</span><span>{T.topics.spalten.wert}</span><span>{T.topics.spalten.zeit}</span><span>{T.topics.spalten.aufzeichnen}</span></div>
            <TopicBaum passt={passt} autoAuf={aktiv} filterSchluessel={filterSchluessel} offeneMuster={(m) => setMuster(m)} quelleWaehlen={(q) => setzeFilter({ quelle: q })} />
          </section>
          <section className="panel muster" aria-labelledby="muster-titel">
            <h2 id="muster-titel">{T.topics.musterTitel}</h2>
            <p className="klein">{T.topics.musterErklaerung("+", "#")}</p>
            <label className="feld"><span>{T.topics.muster}</span>
              <input value={muster} onChange={(e) => setMuster(e.target.value.trim())} placeholder={T.topics.musterPlatzhalter} spellCheck={false} aria-describedby="muster-hinweis" aria-invalid={muster !== "" && !gueltig} />
            </label>
            <p id="muster-hinweis" className="klein" aria-live="polite" data-testid="muster-treffer">
              {muster === "" ? T.topics.musterLeer : !gueltig ? T.topics.musterUngueltig : T.topics.musterTreffer(treffer.length, speicherbar.length)}
            </p>
            {gueltig && treffer.length > 0 && <ul className="treffer">{treffer.slice(0, 6).map((t) => <li key={t.topic} title={t.topic}>{t.topic}</li>)}</ul>}
            <button type="button" className="knopf knopf-primaer" disabled={!gueltig || speicherbar.length === 0} onClick={() => void aufzeichnen()}>{T.topics.musterTitel}</button>
            <h3>{T.topics.gespeicherteMuster}</h3>
            {muster_liste.length === 0 ? <p className="klein">{T.topics.keineMuster}</p> : (
              <ul className="muster-liste">{muster_liste.map((a) => (
                <li key={a.id}><code>{a.muster}</code><button type="button" className="knopf knopf-icon" aria-label={T.topics.musterEntfernen(a.muster)} onClick={() => void entferneAuswahl(a.id)}><X size={16} aria-hidden="true" /></button></li>
              ))}</ul>
            )}
          </section>
        </div>
      )}
      <Dialog titel={T.topics.alleSichtbaren} offen={bestaetigen} zu={() => setBestaetigen(false)} aktionen={
        <>
          <button type="button" className="knopf" onClick={() => setBestaetigen(false)}>{T.abbrechen}</button>
          <button type="button" className="knopf knopf-primaer" disabled={zuViele || laeuft || kandidaten.length === 0} onClick={() => void alleAufzeichnen()}>{laeuft ? T.topics.legtAn : T.topics.anlegen(kandidaten.length)}</button>
        </>
      }>
        <p data-testid="aufz-dialog-text">{T.topics.dialogText(kandidaten.length)}</p>
        {zuViele && <p className="klein" role="alert">{T.topics.dialogZuViele(MAX_AUF_EINMAL)}</p>}
      </Dialog>
    </>
  );
}
