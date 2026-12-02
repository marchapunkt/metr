import { useCallback, useEffect, useState, type ReactNode } from "react";
import { holen, senden, ApiFehler } from "./api";
import { setzeZeitzone } from "./zeit";
import { setzeInstallationsStandard, setzeInstallationsStil, setzeInstallationsWirkung } from "./darstellung";
import { PRODUKT, T, setzeInstallationsSprache } from "./texte";
import { Logo } from "./Logo";

export interface Anmeldung { login: boolean; angemeldet: boolean; benutzer: string | null; muss_wechseln: boolean; /** angemeldet über Home-Assistant-Ingress */ ingress?: boolean }
export const PW_MIN = 10;

/** Tor vor der Anwendung: Anmeldung (METR_LOGIN=on), erzwungener Passwortwechsel, dann Zeitzone laden und die App zeigen. */
export function Zugang({ children }: { children: (a: Anmeldung, neu: () => void) => ReactNode }) {
  const [a, setA] = useState<Anmeldung | null>(null);
  const [bereit, setBereit] = useState(false);
  const [fehler, setFehler] = useState("");
  const laden = useCallback(async () => {
    try {
      const z = await holen<Anmeldung>("/api/anmeldung");
      setA(z); setFehler("");
      if (z.angemeldet && !z.muss_wechseln) {
        try { const i = await holen<{ zeitzone: string; theme_standard?: string; stil_standard?: string; wirkung_standard?: string; sprache?: string }>("/api/info"); setzeInstallationsSprache(i.sprache); setzeZeitzone(i.zeitzone); setzeInstallationsStandard(i.theme_standard); setzeInstallationsStil(i.stil_standard); setzeInstallationsWirkung(i.wirkung_standard); } catch { /* Standard */ }
        setBereit(true);
      } else setBereit(false);
    } catch (e) { setFehler(e instanceof Error ? e.message : T.serverWeg); }
  }, []);
  useEffect(() => { void laden(); }, [laden]);
  useEffect(() => { const f = () => void laden(); addEventListener("anmeldung-noetig", f); return () => removeEventListener("anmeldung-noetig", f); }, [laden]);
  if (fehler && !a) return <Huelle titel={PRODUKT.anzeige}><p className="fehlertext" role="alert">{fehler}</p></Huelle>;
  if (!a) return <Huelle titel={PRODUKT.anzeige}><p className="klein" role="status">{T.laden}</p></Huelle>;
  if (a.login && !a.angemeldet) return <Anmelden fertig={laden} />;
  if (a.login && a.muss_wechseln) return <Huelle titel={T.wechselTitel}><p className="klein">{T.wechselZwang}</p><PasswortForm fertig={laden} /></Huelle>;
  if (!bereit) return <Huelle titel={PRODUKT.anzeige}><p className="klein" role="status">{T.laden}</p></Huelle>;
  return <>{children(a, laden)}</>;
}

function Huelle({ titel, children }: { titel: string; children: ReactNode }) {
  return (
    <main className="zugang">
      <section className="panel zugang-panel" aria-labelledby="zugang-titel">
        <div className="marke-kopf"><Logo /></div>
        <h1 id="zugang-titel">{titel}</h1>
        {children}
      </section>
    </main>
  );
}

function Anmelden({ fertig }: { fertig: () => void }) {
  const [name, setName] = useState("");
  const [pw, setPw] = useState("");
  const [fehler, setFehler] = useState("");
  const [laeuft, setLaeuft] = useState(false);
  const los = async () => {
    setLaeuft(true); setFehler("");
    try { await senden("POST", "/api/anmeldung", { name: name.trim(), passwort: pw }); setPw(""); fertig(); }
    catch (e) { setFehler(e instanceof ApiFehler ? e.message : T.serverWeg); }
    finally { setLaeuft(false); }
  };
  return (
    <Huelle titel={T.anmeldenTitel}>
      <p className="klein">{T.anmeldenText}</p>
      <form className="formular" onSubmit={(e) => { e.preventDefault(); if (name && pw) void los(); }}>
        <label className="feld"><span>{T.benutzer}</span><input name="benutzer" value={name} onChange={(e) => setName(e.target.value)} autoComplete="username" autoFocus spellCheck={false} /></label>
        <label className="feld"><span>{T.passwort}</span><input name="passwort" type="password" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="current-password" /></label>
        {fehler && <p className="fehlertext" role="alert">{fehler}</p>}
        <div className="formular-aktion"><button type="submit" className="knopf knopf-primaer" disabled={!name || !pw || laeuft}>{T.anmelden}</button></div>
      </form>
    </Huelle>
  );
}

/** Passwort ändern (erzwungen nach der ersten Anmeldung und in Settings › System). */
export function PasswortForm({ fertig }: { fertig: () => void }) {
  const [f, setF] = useState({ alt: "", neu: "", neu2: "" });
  const [fehler, setFehler] = useState("");
  const ungleich = !!f.neu2 && f.neu !== f.neu2;
  const ok = f.alt && f.neu.length >= PW_MIN && f.neu === f.neu2;
  const los = async () => {
    setFehler("");
    try { await senden("POST", "/api/anmeldung/passwort", { alt: f.alt, neu: f.neu }); setF({ alt: "", neu: "", neu2: "" }); fertig(); }
    catch (e) { setFehler(e instanceof ApiFehler ? e.message : T.serverWeg); }
  };
  const t = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF((x) => ({ ...x, [k]: e.target.value }));
  return (
    <form className="formular" onSubmit={(e) => { e.preventDefault(); if (ok) void los(); }}>
      <input type="text" name="username" autoComplete="username" hidden readOnly />
      <label className="feld"><span>{T.pwAlt}</span><input name="alt" type="password" value={f.alt} onChange={t("alt")} autoComplete="current-password" /></label>
      <label className="feld"><span>{T.pwNeu}</span><input name="neu" type="password" value={f.neu} onChange={t("neu")} autoComplete="new-password" aria-describedby="pw-regel" /><small id="pw-regel">{T.pwRegel(PW_MIN)}</small></label>
      <label className="feld"><span>{T.pwNeu2}</span><input name="neu2" type="password" value={f.neu2} onChange={t("neu2")} autoComplete="new-password" aria-invalid={ungleich} />{ungleich && <small role="alert">{T.pwUngleich}</small>}</label>
      {fehler && <p className="fehlertext" role="alert">{fehler}</p>}
      <div className="formular-aktion"><button type="submit" className="knopf knopf-primaer" disabled={!ok}>{T.pwSpeichern}</button></div>
    </form>
  );
}
