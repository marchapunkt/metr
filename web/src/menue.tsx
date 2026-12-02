import { createContext, useCallback, useContext, useEffect, useRef, useState, type MouseEvent as RME, type ReactNode } from "react";

export type MenuEintrag =
  | { art?: "aktion"; label: string; onClick: () => void; gefahr?: boolean; haken?: boolean }
  | { art: "trenner" };
interface Offen { x: number; y: number; eintraege: MenuEintrag[]; ziel: HTMLElement | null; name: string }
interface Api { zeige: (e: RME | { clientX: number; clientY: number; preventDefault: () => void }, name: string, eintraege: MenuEintrag[]) => void; zeigeBei: (el: HTMLElement, name: string, eintraege: MenuEintrag[]) => void }
const Ctx = createContext<Api | null>(null);
export const useMenue = () => { const c = useContext(Ctx); if (!c) throw new Error("Menü fehlt"); return c; };

export function MenueProvider({ children }: { children: ReactNode }) {
  const [offen, setOffen] = useState<Offen | null>(null);
  const zu = useCallback(() => setOffen((o) => { o?.ziel?.focus?.({ preventScroll: true }); return null; }), []);
  const api: Api = {
    zeige: (e, name, eintraege) => { e.preventDefault(); setOffen({ x: e.clientX, y: e.clientY, eintraege, ziel: (e as RME).currentTarget as HTMLElement | null, name }); },
    zeigeBei: (el, name, eintraege) => { const r = el.getBoundingClientRect(); setOffen({ x: r.left, y: r.bottom + 4, eintraege, ziel: el, name }); },
  };
  return <Ctx.Provider value={api}>{children}{offen && <Menue o={offen} zu={zu} />}</Ctx.Provider>;
}

function Menue({ o, zu }: { o: Offen; zu: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ x: o.x, y: o.y });
  useEffect(() => {
    const el = ref.current; if (!el) return;
    const r = el.getBoundingClientRect();
    setPos({ x: Math.max(8, Math.min(o.x, innerWidth - r.width - 8)), y: Math.max(8, Math.min(o.y, innerHeight - r.height - 8)) });
    el.querySelector<HTMLElement>("[role=menuitem]")?.focus({ preventScroll: true });
    const aus = (e: PointerEvent) => { if (!el.contains(e.target as Node)) zu(); };
    // Ein Scroll-Ereignis, das das Öffnen selbst ausgelöst hat (Bildlauf zum Ziel), erreicht uns verzögert: die ersten 200 ms zählen nicht.
    const t0 = performance.now();
    const rolle = (e: Event) => { if (performance.now() - t0 > 200 && !el.contains(e.target as Node)) zu(); };
    addEventListener("pointerdown", aus, true); addEventListener("scroll", rolle, true); addEventListener("resize", zu);
    return () => { removeEventListener("pointerdown", aus, true); removeEventListener("scroll", rolle, true); removeEventListener("resize", zu); };
  }, [o, zu]);
  const taste = (e: React.KeyboardEvent) => {
    const items = [...(ref.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])];
    const i = items.indexOf(document.activeElement as HTMLElement);
    if (e.key === "Escape") { e.preventDefault(); zu(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length]?.focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); items[(i - 1 + items.length) % items.length]?.focus(); }
    else if (e.key === "Tab") { e.preventDefault(); zu(); }
  };
  return (
    <div ref={ref} className="menue" role="menu" aria-label={o.name} style={{ left: pos.x, top: pos.y }} onKeyDown={taste}>
      {o.eintraege.map((e, i) => {
        if (e.art === "trenner") return <div key={i} className="menue-trenner" role="separator" />;
        return (
          <button key={i} type="button" role="menuitem" className={"menue-eintrag" + (e.gefahr ? " gefahr" : "")} onClick={() => { e.onClick(); zu(); }}>
            <span>{e.label}</span>{e.haken && <span aria-hidden="true">✓</span>}
          </button>
        );
      })}
    </div>
  );
}
