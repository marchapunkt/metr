import { useCallback, useState } from "react";
import { Dialog } from "./ui";
import { LINES, cardSurfaces, contrast } from "./color";
import { useTheme } from "./appearance";
import { T } from "./i18n";
import { number } from "./time";

/** Color picker of a series: fixed palette, "Automatic" resets. Colors below 3:1 on the current card surface
 *  are flagged but selectable. */
export function ColorDialog({ current, name, ok, close }: { current: string | null; name: string; ok: (color: string | null) => void; close: () => void }) {
  const theme = useTheme();
  const [surface, setSurface] = useState<string[]>([]);
  // Callback ref: reads the blend colors as soon as the field is in the dialog (also on theme change), never too early
  const ref = useCallback((el: HTMLDivElement | null) => { if (el) setSurface(cardSurfaces(el)); }, [theme]);  // eslint-disable-line react-hooks/exhaustive-deps
  const choose = (f: string | null) => { ok(f); close(); };
  return (
    <Dialog title={T.colorTitle} open close={close} actions={<><button type="button" className="button" onClick={close}>{T.cancel}</button><button type="button" className="button" data-color-auto onClick={() => choose(null)} aria-pressed={!current}>{T.colorAuto}</button></>}>
      <p className="small">{T.colorHint(name)}</p>
      <div ref={ref} className="color-choice" role="radiogroup" aria-label={T.colorTitle}>
        {LINES.map((f) => {
          const k = surface.length ? Math.min(...surface.map((x) => contrast(f.hex, x))) : 99, weak = k < 3, name = T.colors[f.id] ?? f.name;
          return (
            <button key={f.id} type="button" role="radio" aria-checked={current === f.hex} className="color-field" data-color={f.id} data-weak={weak ? "yes" : "no"}
              aria-label={`${name}${weak ? `, ${T.colorWeakLong}` : ""}`} title={`${T.colorContrast(name, number(k, 1))}${weak ? `, ${T.colorWeakLong}` : ""}`} onClick={() => choose(f.hex)}>
              <span className="color-pattern" style={{ background: f.hex }} aria-hidden="true" />
              <span className="color-name">{name}</span>
              {weak && <span className="color-weak small">{T.colorWeak}</span>}
            </button>
          );
        })}
      </div>
    </Dialog>
  );
}
