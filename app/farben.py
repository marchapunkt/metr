"""Feste Palette der Linienfarben (gehört nicht zum Theme). Gleiche Liste wie web/src/farbe.ts (PALETTE).

Die ersten acht sind die ursprünglichen Serienfarben (vor den Themes, --diagramm-1 bis 8), die letzten vier dunkle
Ergänzungen für helle Kartenflächen. Gespeichert wird je Reihe der Hex-Wert (reihe.farbe); NULL heißt automatisch
nach der Reihenfolge im Diagramm.
"""
from .texte import t as T

PALETTE = {
    "blau": "#7db4ff", "orange": "#ffa45c", "gruen": "#4fe39a", "rosa": "#ff7a93",
    "violett": "#c995ff", "gelb": "#ffd35a", "tuerkis": "#4fd8e8", "oliv": "#b9c76b",
    "dunkelblau": "#1d4ed8", "dunkelrot": "#b42318", "dunkelgruen": "#13703a", "dunkelviolett": "#6d28d9",
}
_HEX = {v: k for k, v in PALETTE.items()}


def farbe_lesen(v) -> str | None:
    """Name oder Hex-Wert aus der Palette -> Hex (klein); leer oder "auto" -> None. Sonst ValueError."""
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in ("", "auto", "automatisch"):
        return None
    if s in PALETTE:
        return PALETTE[s]
    if s in _HEX:
        return s
    raise ValueError(T("farbe_palette", palette=", ".join(PALETTE)))
