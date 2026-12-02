"""Value types: number, switch state, JSON fields. Plain text is discarded."""
import json
import math
import re

STATE = {"on": 1.0, "off": 0.0, "true": 1.0, "false": 0.0, "ein": 1.0, "aus": 0.0, "an": 1.0}
_NUMBER = re.compile(r"^[+-]?(\d+([.,]\d+)?|[.,]\d+)([eE][+-]?\d+)?$")


def scalar(text: str, type: str = "auto"):
    """-> (type, value) or None (discarded). type: auto|number|state."""
    t = text.strip()
    if not t:
        return None
    low = t.lower()
    if low in STATE:
        return None if type == "number" else ("state", STATE[low])
    if _NUMBER.match(t):
        w = float(t.replace(",", "."))
        if not math.isfinite(w):
            return None
        if type == "state":
            return ("state", w) if w in (0.0, 1.0) else None
        return ("number", w) if type != "state" else None
    return None


def leaf(v, type: str = "auto"):
    """Evaluate one JSON leaf (bool, number, text)."""
    if isinstance(v, bool):
        return None if type == "number" else ("state", 1.0 if v else 0.0)
    if isinstance(v, (int, float)):
        return scalar(repr(v), type)
    if isinstance(v, str):
        return scalar(v, type)
    return None


def json_fields(payload: str, limit: int = 80) -> dict | None:
    """All leaves of a JSON message as {pfad: value} (nested with dotted path, e.g. a.b.0), at most
    grenze leaves; None if it is not a JSON object/array."""
    p = payload.lstrip()
    if not p or p[0] not in "{[":
        return None
    try:
        data = json.loads(p)
    except ValueError:
        return None
    result: dict = {}

    def walk(x, path):
        if len(result) >= limit:
            return
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, f"{path}.{k}" if path else str(k))
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, f"{path}.{i}" if path else str(i))
        else:
            result[path] = x

    walk(data, "")
    return result


def counter_step(state: dict, time, value: float, max_jump: float | None = None) -> tuple[list[tuple], int]:
    """Plausibility check of a counter. state: {"prev": last accepted value, "suspicion": (time, value) | None},
    updated in place. Returns ([(zeit, wert, delta), ...] to store, number of discarded values).

    A backward step (value lower than before) or a jump larger than max_jump is not accepted immediately but held
    back until the next value. If the next value is closer to the suspect value than to the old one, it was a
    real reset (daily counter at midnight, meter swap) or a real jump: the suspect value is stored with its
    own timestamp. If the counter returns to the old level, it was an outlier: discarded.
    Delta of a reset: a restart near zero (suspect value at most half the previous one) counts the value
    itself as consumption; a level shift downward counts nothing (never phantom consumption)."""
    out, discarded = [], 0
    prev = state.get("prev")
    suspicion = state.get("suspicion")
    if suspicion is not None and prev is not None:
        state["suspicion"] = None
        vz, vw = suspicion
        if abs(value - vw) < abs(value - prev):          # stays at the suspect value: accept
            if vw < prev:
                d = vw if vw <= abs(prev) / 2 else 0.0
            else:
                d = vw - prev
            out.append((vz, vw, d))
            prev = state["prev"] = vw
        else:                                          # back at the old level: outlier
            discarded += 1
    if prev is None:
        state["prev"] = value
        out.append((time, value, None))
        return out, discarded
    if value < prev or (max_jump is not None and max_jump > 0 and value - prev > max_jump):
        state["suspicion"] = (time, value)
        return out, discarded
    out.append((time, value, value - prev))
    state["prev"] = value
    return out, discarded


def evaluate(payload: str, field: str, type: str = "auto"):
    """-> (type, value) or None. Empty field = the whole message is the value."""
    if not field:
        return scalar(payload, type)
    fields = json_fields(payload, limit=10_000)
    if fields is None or field not in fields:
        return None
    return leaf(fields[field], type)


def matches(pattern: str, topic: str) -> bool:
    """MQTT pattern with + (one level) and # (rest, only at the end)."""
    m, t = pattern.split("/"), topic.split("/")
    if t[0].startswith("$") and m[0] in ("#", "+"):
        return False
    for i, part in enumerate(m):
        if part == "#":
            return i == len(m) - 1
        if i >= len(t):
            return False
        if part != "+" and part != t[i]:
            return False
    return len(m) == len(t)


def is_pattern(pattern: str) -> bool:
    return "+" in pattern or "#" in pattern
