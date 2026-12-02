import { useEffect, useState } from "react";
import { LayoutDashboard, ListTree, PanelLeftClose, PanelLeftOpen, Settings as Zahnrad } from "lucide-react";
import { StoreProvider, useStore } from "./store";
import { Logo } from "./Logo";
import { MenueProvider } from "./menue";
import { useOrt } from "./router";
import { Dashboard } from "./Dashboard";
import { Topics } from "./Topics";
import { Settings } from "./Settings";
import { Zugang } from "./Zugang";
import { PRODUKT, T, useSprache } from "./texte";

const NAV = [
  { id: "dashboard", icon: LayoutDashboard },
  { id: "topics", icon: ListTree },
  { id: "settings", icon: Zahnrad },
] as const;
const navLabel = (id: string) => T.nav.seiten[id] ?? id;

function Rahmen() {
  const ort = useOrt();
  const { meldungen } = useStore();
  const [zu, setZu] = useState(() => { try { return localStorage.getItem("shell.nav.eingeklappt") === "1"; } catch { return false; } });
  useEffect(() => { try { localStorage.setItem("shell.nav.eingeklappt", zu ? "1" : "0"); } catch { /* ok */ } }, [zu]);
  const sprache = useSprache();
  useEffect(() => { document.title = `${navLabel(ort.seite)} – ${PRODUKT.anzeige}`; }, [ort.seite, sprache]);
  return (
    <div className="app" data-menue={zu ? "zu" : "offen"}>
      <aside className="seitenleiste" aria-label={T.nav.hauptmenue}>
        <div className="marke-kopf"><Logo /></div>
        <nav>
          <ul>{NAV.map((n) => (
            <li key={n.id}>
              <a href={"#/" + n.id} aria-current={ort.seite === n.id ? "page" : undefined} title={navLabel(n.id)}>
                <n.icon size={18} aria-hidden="true" /><span className="nav-text">{navLabel(n.id)}</span>
              </a>
            </li>
          ))}</ul>
        </nav>
        <button type="button" className="nav-zu" aria-pressed={zu} aria-label={zu ? T.nav.ausklappen : T.nav.einklappenLang} onClick={() => setZu((z) => !z)}>
          {zu ? <PanelLeftOpen size={18} aria-hidden="true" /> : <PanelLeftClose size={18} aria-hidden="true" />}<span className="nav-text">{T.nav.einklappen}</span>
        </button>
      </aside>
      <main className="app-haupt" id="inhalt">
        {ort.seite === "dashboard" && <Dashboard />}
        {ort.seite === "topics" && <Topics />}
        {ort.seite === "settings" && <Settings unter={ort.unter} teil={ort.teil} />}
      </main>
      <div className="meldungen" role="status" aria-live="polite">{meldungen.map((m) => <div key={m.id} className="meldung">{m.text}</div>)}</div>
    </div>
  );
}
/** useSprache: ein Sprachwechsel rendert die ganze Oberfläche neu (ohne Neuladen, Zustand bleibt). */
export function App() { useSprache(); return <Zugang>{() => <StoreProvider><MenueProvider><Rahmen /></MenueProvider></StoreProvider>}</Zugang>; }
