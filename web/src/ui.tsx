import { useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { T } from "./i18n";

export function Dialog({ title, open, close, children, actions }: { title: string; open: boolean; close: () => void; children: ReactNode; actions: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { const d = ref.current; if (!d) return; if (open && !d.open) d.showModal(); if (!open && d.open) d.close(); }, [open]);
  return (
    <dialog ref={ref} className="dialog" aria-label={title} onClose={close} onClick={(e) => { if (e.target === ref.current) close(); }}>
      {open && (
        <div className="dialog-inner">
          <header className="dialog-header"><h2>{title}</h2><button type="button" className="button button-icon" aria-label={T.close} onClick={close}><X size={16} aria-hidden="true" /></button></header>
          <div className="dialog-body">{children}</div>
          <footer className="dialog-footer">{actions}</footer>
        </div>
      )}
    </dialog>
  );
}

export const Status = ({ kind, text }: { kind: "ok" | "warn" | "error" | "info" | "neutral"; text: string }) => <span className={"badge badge-" + kind}>{text}</span>;

export function Empty({ title, text, action }: { title: string; text: string; action?: ReactNode }) {
  return <div className="empty"><h3>{title}</h3><p>{text}</p>{action}</div>;
}

export function Spark({ values }: { values: number[] }) {
  if (values.length < 2) return <span className="small">–</span>;
  const mn = Math.min(...values), mx = Math.max(...values), d = mx - mn || 1;
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * 100},${22 - ((v - mn) / d) * 20}`).join(" ");
  return <svg className="spark" viewBox="0 0 100 24" preserveAspectRatio="none" aria-hidden="true"><polyline points={pts} fill="none" stroke="currentColor" strokeWidth="1.5" vectorEffect="non-scaling-stroke" /></svg>;
}
