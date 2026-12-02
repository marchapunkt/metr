import { useCallback, useState } from "react";
import { Dialog } from "./ui";
import { LINIEN, kartenFlaechen, kontrast } from "./farbe";
import { useTheme } from "./darstellung";
import { T } from "./texte";
import { zahl } from "./zeit";

/** Farbwähler einer Reihe: feste Palette, „Automatisch“ setzt zurück. Farben unter 3:1 auf der aktuellen Kartenfläche
 *  sind gekennzeichnet, aber wählbar. */
export function FarbDialog({ aktuell, name, ok, zu }: { aktuell: string | null; name: string; ok: (farbe: string | null) => void; zu: () => void }) {
  const theme = useTheme();
  const [flaeche, setFlaeche] = useState<string[]>([]);
  // Callback-Ref: liest die Mischfarben, sobald das Feld im Dialog steht (auch bei Theme-Wechsel), nie zu früh
  const ref = useCallback((el: HTMLDivElement | null) => { if (el) setFlaeche(kartenFlaechen(el)); }, [theme]);  // eslint-disable-line react-hooks/exhaustive-deps
  const waehle = (f: string | null) => { ok(f); zu(); };
  return (
    <Dialog titel={T.farbeTitel} offen zu={zu} aktionen={<><button type="button" className="knopf" onClick={zu}>{T.abbrechen}</button><button type="button" className="knopf" data-farbe-auto onClick={() => waehle(null)} aria-pressed={!aktuell}>{T.farbeAuto}</button></>}>
      <p className="klein">{T.farbeHinweis(name)}</p>
      <div ref={ref} className="farb-wahl" role="radiogroup" aria-label={T.farbeTitel}>
        {LINIEN.map((f) => {
          const k = flaeche.length ? Math.min(...flaeche.map((x) => kontrast(f.hex, x))) : 99, schwach = k < 3, name = T.farben[f.id] ?? f.name;
          return (
            <button key={f.id} type="button" role="radio" aria-checked={aktuell === f.hex} className="farb-feld" data-farbe={f.id} data-schwach={schwach ? "ja" : "nein"}
              aria-label={`${name}${schwach ? `, ${T.farbeSchwachLang}` : ""}`} title={`${T.farbeKontrast(name, zahl(k, 1))}${schwach ? `, ${T.farbeSchwachLang}` : ""}`} onClick={() => waehle(f.hex)}>
              <span className="farb-muster" style={{ background: f.hex }} aria-hidden="true" />
              <span className="farb-name">{name}</span>
              {schwach && <span className="farb-schwach klein">{T.farbeSchwach}</span>}
            </button>
          );
        })}
      </div>
    </Dialog>
  );
}
