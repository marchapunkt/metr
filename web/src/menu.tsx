import { createContext, useCallback, useContext, useEffect, useRef, useState, type MouseEvent as RME, type ReactNode } from "react";

export type MenuEntry =
  | { kind?: "action"; label: string; onClick: () => void; danger?: boolean; checkbox?: boolean }
  | { kind: "separator" };
interface Open { x: number; y: number; entries: MenuEntry[]; target: HTMLElement | null; name: string }
interface Api { show: (e: RME | { clientX: number; clientY: number; preventDefault: () => void }, name: string, entries: MenuEntry[]) => void; showAt: (el: HTMLElement, name: string, entries: MenuEntry[]) => void }
const Ctx = createContext<Api | null>(null);
export const useMenu = () => { const c = useContext(Ctx); if (!c) throw new Error("Menu missing"); return c; };

export function MenuProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState<Open | null>(null);
  const close = useCallback(() => setOpen((o) => { o?.target?.focus?.({ preventScroll: true }); return null; }), []);
  const api: Api = {
    show: (e, name, entries) => { e.preventDefault(); setOpen({ x: e.clientX, y: e.clientY, entries, target: (e as RME).currentTarget as HTMLElement | null, name }); },
    showAt: (el, name, entries) => { const r = el.getBoundingClientRect(); setOpen({ x: r.left, y: r.bottom + 4, entries, target: el, name }); },
  };
  return <Ctx.Provider value={api}>{children}{open && <Menu o={open} close={close} />}</Ctx.Provider>;
}

function Menu({ o, close }: { o: Open; close: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ x: o.x, y: o.y });
  useEffect(() => {
    const el = ref.current; if (!el) return;
    const r = el.getBoundingClientRect();
    setPos({ x: Math.max(8, Math.min(o.x, innerWidth - r.width - 8)), y: Math.max(8, Math.min(o.y, innerHeight - r.height - 8)) });
    el.querySelector<HTMLElement>("[role=menuitem]")?.focus({ preventScroll: true });
    const aus = (e: PointerEvent) => { if (!el.contains(e.target as Node)) close(); };
    // A scroll event caused by opening itself (scrolling to the target) arrives late: the first 200 ms do not count.
    const t0 = performance.now();
    const role = (e: Event) => { if (performance.now() - t0 > 200 && !el.contains(e.target as Node)) close(); };
    addEventListener("pointerdown", aus, true); addEventListener("scroll", role, true); addEventListener("resize", close);
    return () => { removeEventListener("pointerdown", aus, true); removeEventListener("scroll", role, true); removeEventListener("resize", close); };
  }, [o, close]);
  const taste = (e: React.KeyboardEvent) => {
    const items = [...(ref.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])];
    const i = items.indexOf(document.activeElement as HTMLElement);
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length]?.focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); items[(i - 1 + items.length) % items.length]?.focus(); }
    else if (e.key === "Tab") { e.preventDefault(); close(); }
  };
  return (
    <div ref={ref} className="menu" role="menu" aria-label={o.name} style={{ left: pos.x, top: pos.y }} onKeyDown={taste}>
      {o.entries.map((e, i) => {
        if (e.kind === "separator") return <div key={i} className="menu-separator" role="separator" />;
        return (
          <button key={i} type="button" role="menuitem" className={"menu-entry" + (e.danger ? " danger" : "")} onClick={() => { e.onClick(); close(); }}>
            <span>{e.label}</span>{e.checkbox && <span aria-hidden="true">✓</span>}
          </button>
        );
      })}
    </div>
  );
}
