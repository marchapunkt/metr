import { useEffect, useState } from "react";
import { LayoutDashboard, ListTree, PanelLeftClose, PanelLeftOpen, Settings as Gear } from "lucide-react";
import { StoreProvider, useStore } from "./store";
import { Logo } from "./Logo";
import { MenuProvider } from "./menu";
import { useLocation } from "./router";
import { Dashboard } from "./Dashboard";
import { Topics } from "./Topics";
import { Settings } from "./Settings";
import { Access } from "./Access";
import { PRODUCT, T, useLanguage } from "./i18n";

const NAV = [
  { id: "dashboard", icon: LayoutDashboard },
  { id: "topics", icon: ListTree },
  { id: "settings", icon: Gear },
] as const;
const navLabel = (id: string) => T.nav.pages[id] ?? id;

function Frame() {
  const location = useLocation();
  const { notices } = useStore();
  const [close, setZu] = useState(() => { try { return localStorage.getItem("shell.nav.collapsed") === "1"; } catch { return false; } });
  useEffect(() => { try { localStorage.setItem("shell.nav.collapsed", close ? "1" : "0"); } catch { /* ok */ } }, [close]);
  const language = useLanguage();
  useEffect(() => { document.title = `${navLabel(location.page)} – ${PRODUCT.display}`; }, [location.page, language]);
  return (
    <div className="app" data-menu={close ? "close" : "open"}>
      <aside className="sidebar" aria-label={T.nav.mainmenu}>
        <div className="badge-header"><Logo /></div>
        <nav>
          <ul>{NAV.map((n) => (
            <li key={n.id}>
              <a href={"#/" + n.id} aria-current={location.page === n.id ? "page" : undefined} title={navLabel(n.id)}>
                <n.icon size={18} aria-hidden="true" /><span className="nav-text">{navLabel(n.id)}</span>
              </a>
            </li>
          ))}</ul>
        </nav>
        <button type="button" className="nav-close" aria-pressed={close} aria-label={close ? T.nav.expand : T.nav.collapseLong} onClick={() => setZu((z) => !z)}>
          {close ? <PanelLeftOpen size={18} aria-hidden="true" /> : <PanelLeftClose size={18} aria-hidden="true" />}<span className="nav-text">{T.nav.collapse}</span>
        </button>
      </aside>
      <main className="app-main" id="content">
        {location.page === "dashboard" && <Dashboard />}
        {location.page === "topics" && <Topics />}
        {location.page === "settings" && <Settings sub={location.sub} part={location.part} />}
      </main>
      <div className="notices" role="status" aria-live="polite">{notices.map((m) => <div key={m.id} className="notice">{m.text}</div>)}</div>
    </div>
  );
}
/** `useLanguage`: a language change re-renders the whole UI (no reload, state is kept). */
export function App() { useLanguage(); return <Access>{() => <StoreProvider><MenuProvider><Frame /></MenuProvider></StoreProvider>}</Access>; }
