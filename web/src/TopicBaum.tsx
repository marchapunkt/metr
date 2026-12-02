import { useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, MoreHorizontal } from "lucide-react";
import type { Reihe, TopicEintrag } from "./types";
import { aufzeichenbar, musterFuer, useBaum, useStore } from "./store";
import { useMenue, type MenuEintrag } from "./menue";
import { zeit } from "./zeit";
import { gehe } from "./router";
import { AliasDialog } from "./AliasDialog";
import { ohneAlias, standardName } from "./alias";
import { T } from "./texte";
import { zahlFrei } from "./zeit";

interface Knoten { name: string; pfad: string; kinder: Map<string, Knoten>; eintrag?: TopicEintrag; feld?: string }

const fmtWert = (t: string) => {
  const n = Number(t.trim().replace(",", "."));
  return t.trim() !== "" && Number.isFinite(n) && /^[+-]?[\d.,]+([eE][+-]?\d+)?$/.test(t.trim()) ? zahlFrei(n, 3) : t;
};
/** Natürliche Sortierung: „2“ steht vor „19“. */
const sortiere = new Intl.Collator("de", { numeric: true, sensitivity: "base" }).compare;

/** Ebenen ohne eigenes Topic und mit nur einem Kind werden zu einem Pfad zusammengefasst („18/total“). */
function verdichte(k: Knoten, wurzel: boolean): Knoten {
  let n = k;
  while (!wurzel && !n.eintrag && n.kinder.size === 1) {
    const c = [...n.kinder.values()][0];
    n = { name: n.name + "/" + c.name, pfad: c.pfad, kinder: c.kinder, eintrag: c.eintrag, feld: c.feld };
  }
  const kinder = [...n.kinder.values()].map((c) => verdichte(c, false)).sort((a, b) => sortiere(a.name, b.name));
  return { ...n, kinder: new Map(kinder.map((c) => [c.pfad + (c.feld ? "\u0000" : ""), c])) };
}

function baue(topics: TopicEintrag[], passt?: (t: TopicEintrag) => boolean): Knoten {
  const w: Knoten = { name: "", pfad: "", kinder: new Map() };
  for (const t of topics) {
    if (passt && !passt(t)) continue;
    let k = w, pfad = "";
    for (const teil of (t.pfad ?? t.topic).split("/")) {
      pfad = pfad ? pfad + "/" + teil : teil;
      if (!k.kinder.has(teil)) k.kinder.set(teil, { name: teil, pfad, kinder: new Map() });
      k = k.kinder.get(teil)!;
    }
    k.eintrag = t;
    for (const f of t.felder ?? []) k.kinder.set("\u0000" + f.name, { name: f.name, pfad: t.topic + "#" + f.name, kinder: new Map(), eintrag: t, feld: f.name });
  }
  return verdichte(w, true);
}

const istBlattK = (k: Knoten) => !!k.eintrag && (!!k.feld || k.eintrag.typ !== "json");
function blaetter(k: Knoten, vor: string[], aus: { k: Knoten; krume: string }[]) {
  for (const c of k.kinder.values()) {
    const weg = [...vor, c.name];
    if (istBlattK(c)) aus.push({ k: c, krume: weg.join("/") });
    blaetter(c, weg, aus);
  }
}

/** Telefon: eine Liste statt eines tief eingerückten Baums. */
function useSchmal() {
  const q = "(max-width: 640px)";
  const [s, setS] = useState(() => matchMedia(q).matches);
  useEffect(() => { const m = matchMedia(q); const f = () => setS(m.matches); m.addEventListener("change", f); return () => m.removeEventListener("change", f); }, []);
  return s;
}

interface P {
  kompakt?: boolean;
  passt?: (t: TopicEintrag) => boolean;
  /** Filter aktiv: alle Äste stehen offen; wechselt der Schlüssel, werden manuell zugeklappte Äste vergessen. */
  autoAuf?: boolean; filterSchluessel?: string;
  offeneMuster?: (m: string) => void;
  quelleWaehlen?: (name: string) => void;
}
export function TopicBaum({ kompakt, passt, autoAuf, filterSchluessel = "", offeneMuster, quelleWaehlen }: P) {
  const { s, zeichneAuf, beenden, pausiere, melde, setzeAlias } = useStore();
  const [aliasZiel, setAliasZiel] = useState<null | { topic: string; feld?: string; broker: string; reiheId?: string; start: string }>(null);
  useBaum();
  const menue = useMenue();
  const schmal = useSchmal() && !kompakt;
  const baum = useMemo(() => baue(s.topics, passt), [s.topics, passt]);
  const [zu, setZu] = useState<Set<string>>(new Set());     // vom Nutzer zugeklappt (Baum)
  const [auf, setAuf] = useState<Set<string>>(new Set());    // vom Nutzer aufgeklappt (Telefon-Liste)
  const [voll, setVoll] = useState<Set<string>>(new Set());  // Pfad ungekürzt gezeigt (Telefon)
  useEffect(() => { setZu(new Set()); setAuf(new Set()); }, [filterSchluessel]);
  const reiheVon = (t: TopicEintrag, feld?: string): Reihe | undefined => s.reihen.find((r) => r.broker === t.broker && r.topic === t.topic && r.feld === feld && !r.beendet);
  const kippe = (set: Set<string>, p: string) => { const n = new Set(set); if (n.has(p)) n.delete(p); else n.add(p); return n; };
  const umschalten = (p: string) => (schmal ? setAuf((z) => kippe(z, p)) : setZu((z) => kippe(z, p)));

  const eintraegeFuer = (k: Knoten, tiefe: number, istOffen: boolean): MenuEintrag[] => {
    const t = k.eintrag; const r = t ? reiheVon(t, k.feld) : undefined;
    const a: MenuEintrag[] = [];
    if (t && (k.feld || t.typ !== "json")) {
      if (t.typ === "text" && !k.feld) a.push({ label: T.baum.reinerTextMenue, onClick: () => melde(T.store.reinerText) });
      else if (r) a.push({ label: T.baum.beenden, gefahr: true, onClick: () => void beenden(r.id) });
      else {
        a.push({ label: T.baum.aufzeichnen, onClick: () => void zeichneAuf(t.topic, k.feld, t.broker) });
        // Zähler (steigender Gesamtwert, Tageszähler mit Rücksetzung wird erkannt): Verbrauch aus den Zuwächsen, Balken, Kosten
        a.push({ label: T.zaehler.alsZaehler, onClick: () => void zeichneAuf(t.topic, k.feld, t.broker, "zaehler") });
        if (t.typ !== "json" || k.feld) a.push({ label: T.aliasMitAufzeichnen, onClick: () => setAliasZiel({ topic: t.topic, feld: k.feld, broker: t.broker, start: "" }) });
      }
      if (r) a.push({ label: T.aliasAendern, onClick: () => setAliasZiel({ topic: t.topic, feld: k.feld, broker: t.broker, reiheId: r.id, start: ohneAlias(r) ? "" : r.name }) });
      if (r) a.push({ label: T.baum.metadaten, onClick: () => { localStorage.setItem("mqttstat.metaReihe", r.id); gehe("settings/metadaten"); } });
      a.push({ art: "trenner" });
      a.push({ label: T.baum.alsMuster, onClick: () => offeneMuster?.(t.topic) });
      a.push({ label: T.baum.kopieren, onClick: () => { navigator.clipboard?.writeText(t.topic).catch(() => {}); melde(T.baum.kopiert); } });
    } else {
      a.push({ label: T.baum.allesDarunter, onClick: () => offeneMuster?.(k.pfad + "/#") });
      a.push({ label: istOffen ? T.baum.zuklappen : T.baum.aufklappen, onClick: () => umschalten(k.pfad) });
    }
    if (tiefe === 0 && quelleWaehlen) a.push({ label: T.baum.nurQuelle, onClick: () => quelleWaehlen(k.pfad.split("/")[0]) });
    return a;
  };

  /** Anzeigewerte und Schalter eines Blatts: im Baum und in der Telefon-Liste gleich. */
  const blattTeile = (k: Knoten, schmalAnzeige: boolean) => {
    const t = k.eintrag!;
    const r = reiheVon(t, k.feld);
    let wert = "", feldWert = "";
    if (k.feld) { feldWert = t.felder?.find((x) => x.name === k.feld)?.wert ?? ""; wert = fmtWert(feldWert); }
    else if (t.typ === "json") wert = T.baum.jsonFelder(t.felder?.length ?? 0);
    else wert = fmtWert(t.letzter);
    if (schmalAnzeige && r?.einheit) wert += " " + r.einheit;
    const muster = !r ? musterFuer(s.auswahl, t.broker, t.topic, k.feld) : undefined;
    const speicherbar = k.feld ? aufzeichenbar(feldWert) : t.typ === "zahl" || t.typ === "zustand";
    return { t, r, wert, muster, speicherbar, zeitText: zeit(t.zeit) };
  };
  const schalterFuer = (k: Knoten, b: ReturnType<typeof blattTeile>) => {
    const { t, r, muster, speicherbar } = b;
    return !speicherbar
      ? <span className="marke marke-neutral">{T.baum.nurAnzeige}</span>
      : <button type="button" role="switch" aria-checked={(!!r && !r.pausiert) || !!muster} aria-label={T.baum.aufzeichnenLabel(`${t.topic}${k.feld ? " " + k.feld : ""}`)} className="schalter"
          title={r?.pausiert ? T.baum.pausiert : muster ? T.baum.gehoertZu(muster.muster) : undefined}
          onClick={() => {
            if (r?.pausiert) void pausiere(r.id);
            else if (r) void beenden(r.id);
            else if (muster) melde(T.baum.gehoertZuMeldung(muster.muster));
            else void zeichneAuf(t.topic, k.feld, t.broker);
          }}><span className="schalter-knopf" /><span className="sr-only">{(r && !r.pausiert) || muster ? T.a.an : T.a.aus}</span></button>;
  };
  const dragStart = (k: Knoten) => (e: React.DragEvent) => { const t = k.eintrag; if (!t) return; e.dataTransfer.setData("application/x-reihe", JSON.stringify({ topic: t.topic, feld: k.feld, broker: t.broker })); e.dataTransfer.effectAllowed = "copy"; };

  // ---------- Telefon: Liste ----------
  const listenZeile = (k: Knoten, krume: string): React.ReactNode => {
    const b = blattTeile(k, true);
    const id = k.pfad, ganz = voll.has(id);
    return (
      <li key={id} className="liste-eintrag">
        <div className="baum-zeile baum-zeile-liste" data-topic={b.t.topic} data-feld={k.feld} data-blatt="ja" data-aufgezeichnet={b.r ? "ja" : "nein"}
          onContextMenu={(e) => menue.zeige(e, T.baum.topic(k.name), eintraegeFuer(k, 1, true))}>
          <button type="button" className="krume" data-voll={ganz ? "ja" : "nein"} title={b.t.topic} aria-label={T.baum.pfad(`${b.t.topic}${k.feld ? " " + k.feld : ""}`)} onClick={() => setVoll((z) => kippe(z, id))}>
            <bdi>{(ganz ? "" : "…/") + krume}</bdi>
          </button>
          {b.r && !ohneAlias(b.r) && <span className="alias-marke" data-alias="ja" title={standardName(b.t.topic, k.feld)}>{b.r.name}</span>}
          <span className="baum-aktion">
            {schalterFuer(k, b)}
            <button type="button" className="knopf knopf-icon" aria-label={T.a.menue(k.name)} onClick={(e) => menue.zeigeBei(e.currentTarget, T.baum.topic(k.name), eintraegeFuer(k, 1, true))}><MoreHorizontal size={16} aria-hidden="true" /></button>
          </span>
          <span className="baum-wert zahl" title={b.t.letzter}>{b.wert}</span>
          <span className="baum-zeit zahl">{b.zeitText}</span>
        </div>
      </li>
    );
  };
  const gruppe = (g: Knoten): React.ReactNode => {
    if (istBlattK(g) && g.kinder.size === 0) return listenZeile(g, g.name);
    const liste: { k: Knoten; krume: string }[] = [];
    blaetter(g, [], liste);
    const offen = !!autoAuf || auf.has(g.pfad);
    return (
      <li key={g.pfad} role="treeitem" aria-expanded={offen} aria-level={1} className="liste-gruppe">
        <div className="baum-zeile baum-zeile-gruppe" data-blatt="nein" onContextMenu={(e) => menue.zeige(e, T.baum.topic(g.name), eintraegeFuer(g, 0, offen))}>
          <button type="button" className="gruppe-kopf" aria-label={(offen ? T.baum.zuklappen : T.baum.aufklappen) + " " + g.name} onClick={() => setAuf((z) => kippe(z, g.pfad))}>
            {offen ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}
            <span className="baum-text" title={g.pfad}>{g.name}</span><span className="klein zahl">{liste.length}</span>
          </button>
          <button type="button" className="knopf knopf-icon" aria-label={T.a.menue(g.name)} onClick={(e) => menue.zeigeBei(e.currentTarget, T.baum.topic(g.name), eintraegeFuer(g, 0, offen))}><MoreHorizontal size={16} aria-hidden="true" /></button>
        </div>
        {offen && <ul role="group" className="baum-liste">{liste.map((x) => listenZeile(x.k, x.krume))}</ul>}
      </li>
    );
  };

  // ---------- Desktop: Baum ----------
  const zeile = (k: Knoten, tiefe: number): React.ReactNode => {
    const t = k.eintrag, istBlatt = istBlattK(k);
    const kinder = [...k.kinder.values()];
    const hatKinder = kinder.length > 0, offen = !zu.has(k.pfad);
    const b = t ? blattTeile(k, false) : undefined;
    return (
      <li key={k.pfad + (k.feld ? "#" : "")} role="treeitem" aria-expanded={hatKinder ? offen : undefined} aria-level={tiefe + 1}>
        <div className="baum-zeile" data-topic={t?.topic} data-feld={k.feld} data-blatt={istBlatt ? "ja" : "nein"} data-aufgezeichnet={b?.r ? "ja" : "nein"}
          draggable={istBlatt && !!b?.speicherbar} onDragStart={dragStart(k)}
          onContextMenu={(e) => menue.zeige(e, T.baum.topic(k.name), eintraegeFuer(k, tiefe, offen))}>
          <span className="baum-name" style={{ paddingLeft: `calc(${tiefe} * var(--space-4))` }}>
            {hatKinder ? (
              <button type="button" className="baum-auf" aria-label={(offen ? T.baum.zuklappen : T.baum.aufklappen) + " " + k.name} onClick={() => umschalten(k.pfad)}>
                {offen ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}
              </button>
            ) : <span className="baum-platz" />}
            <span className="baum-text" title={t?.name ? `${t.name} (${t.topic.replace("/", ".")})` : k.pfad}>{k.name}</span>
            {t?.name && !k.feld && !(b?.r && !ohneAlias(b.r)) && <span className="klein ha-name" data-ha-name="ja">{t.name}</span>}
            {b?.r && !ohneAlias(b.r) && <span className="alias-marke" data-alias="ja" title={standardName(b.t.topic, k.feld)}>{b.r.name}</span>}
          </span>
          {!kompakt && <span className="baum-wert zahl" title={t?.letzter}>{b?.wert}</span>}
          {!kompakt && <span className="baum-zeit zahl">{b?.zeitText}</span>}
          <span className="baum-aktion">
            {istBlatt && b && schalterFuer(k, b)}
            <button type="button" className="knopf knopf-icon" aria-label={T.a.menue(k.name)} onClick={(e) => menue.zeigeBei(e.currentTarget, T.baum.topic(k.name), eintraegeFuer(k, tiefe, offen))}><MoreHorizontal size={16} aria-hidden="true" /></button>
          </span>
        </div>
        {hatKinder && offen && <ul role="group" className="baum-liste">{kinder.map((c) => zeile(c, tiefe + 1))}</ul>}
      </li>
    );
  };
  const wurzeln = [...baum.kinder.values()];
  const dialog = aliasZiel && (
    <AliasDialog titel={aliasZiel.reiheId ? T.aliasDialogTitel : T.aliasDialogTitelNeu} knopf={aliasZiel.reiheId ? T.aliasSpeichern : T.aliasAufzeichnenKnopf} start={aliasZiel.start} topic={standardName(aliasZiel.topic, aliasZiel.feld)} zu={() => setAliasZiel(null)}
      ok={async (alias) => {
        const z = aliasZiel;
        if (z.reiheId) { await setzeAlias(z.reiheId, alias); return; }
        const neu = await zeichneAuf(z.topic, z.feld, z.broker);
        if (neu && alias) await setzeAlias(neu.id, alias, neu);
      }} />
  );
  return (
    <>
    <ul role="tree" className="baum" aria-label={T.baum.baum} data-kompakt={kompakt ? "ja" : "nein"} data-liste={schmal ? "ja" : "nein"}>
      {wurzeln.length ? wurzeln.map((k) => (schmal ? gruppe(k) : zeile(k, 0))) : <li className="baum-leer">{T.baum.keinTreffer}</li>}
    </ul>
    {dialog}
    </>
  );
}
