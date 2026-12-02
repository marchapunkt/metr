import { PRODUKT } from "./texte";

/** Wortmarke METR: das letzte R ist gespiegelt (Transform, kein anderes Zeichen). Farben kommen aus --logo und --logo-grund, in allen Themes gleich. */
export function Logo() {
  return (
    <svg className="logo" viewBox="0 0 56 32" role="img" aria-label={PRODUKT.anzeige} focusable="false">
      <rect x="0.5" y="0.5" width="55" height="31" rx="6" className="logo-platte" />
      <g className="logo-schrift" textAnchor="middle" fontSize="17" fontWeight="700">
        <text x="10" y="22">M</text><text x="22" y="22">E</text><text x="34" y="22">T</text>
        <text x="0" y="22" transform="translate(46 0) scale(-1 1)">R</text>
      </g>
    </svg>
  );
}
