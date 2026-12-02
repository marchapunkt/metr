import { useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { T } from "./texte";

export function Dialog({ titel, offen, zu, children, aktionen }: { titel: string; offen: boolean; zu: () => void; children: ReactNode; aktionen: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { const d = ref.current; if (!d) return; if (offen && !d.open) d.showModal(); if (!offen && d.open) d.close(); }, [offen]);
  return (
    <dialog ref={ref} className="dialog" aria-label={titel} onClose={zu} onClick={(e) => { if (e.target === ref.current) zu(); }}>
      {offen && (
        <div className="dialog-innen">
          <header className="dialog-kopf"><h2>{titel}</h2><button type="button" className="knopf knopf-icon" aria-label={T.schliessen} onClick={zu}><X size={16} aria-hidden="true" /></button></header>
          <div className="dialog-koerper">{children}</div>
          <footer className="dialog-fuss">{aktionen}</footer>
        </div>
      )}
    </dialog>
  );
}

export const Status = ({ art, text }: { art: "ok" | "warn" | "fehler" | "info" | "neutral"; text: string }) => <span className={"marke marke-" + art}>{text}</span>;

export function Leer({ titel, text, aktion }: { titel: string; text: string; aktion?: ReactNode }) {
  return <div className="leer"><h3>{titel}</h3><p>{text}</p>{aktion}</div>;
}

export function Spark({ werte }: { werte: number[] }) {
  if (werte.length < 2) return <span className="klein">–</span>;
  const mn = Math.min(...werte), mx = Math.max(...werte), d = mx - mn || 1;
  const pts = werte.map((v, i) => `${(i / (werte.length - 1)) * 100},${22 - ((v - mn) / d) * 20}`).join(" ");
  return <svg className="spark" viewBox="0 0 100 24" preserveAspectRatio="none" aria-hidden="true"><polyline points={pts} fill="none" stroke="currentColor" strokeWidth="1.5" vectorEffect="non-scaling-stroke" /></svg>;
}
