"""Fixed palette of line colors (not part of the theme). Same list as web/src/color.ts (PALETTE).

The first eight are the original series colors (from before the themes, --chart-1 to 8), the last four are dark
additions for light card surfaces. The hex value is stored per series (series.color); NULL means automatic,
following the order in the chart.
"""
from .i18n import t as T

PALETTE = {
    "blue": "#7db4ff", "orange": "#ffa45c", "green": "#4fe39a", "pink": "#ff7a93",
    "violet": "#c995ff", "yellow": "#ffd35a", "turquoise": "#4fd8e8", "olive": "#b9c76b",
    "darkblue": "#1d4ed8", "darkred": "#b42318", "darkgreen": "#13703a", "darkviolet": "#6d28d9",
}
_HEX = {v: k for k, v in PALETTE.items()}


def read_color(v) -> str | None:
    """Name or hex value from the palette -> hex (lowercase); empty or "auto" -> None. Otherwise ValueError."""
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in ("", "auto", "automatic"):
        return None
    if s in PALETTE:
        return PALETTE[s]
    if s in _HEX:
        return s
    raise ValueError(T("color_palette", palette=", ".join(PALETTE)))
