"""Pre-fill metadata automatically: unit, description and (only for discovery) name.
Source A: Home Assistant discovery (homeassistant/<component>/<object>/config) or a Home Assistant source
(type 'ha', app/collector/ha.py: name, unit, description and room from HA; meta_source 'homeassistant').
Source B: derived from topic and field name, unambiguous cases only.
Only empty fields are filled. Anything the user has ever changed (meta_manual) stays untouched.
Filled fields are listed in series.meta_auto, the source in series.meta_source ('discovery' or 'derivation')."""
import json
import re

FIELDS = ("name", "unit", "description", "room")

_JF = re.compile(r"value_json\s*((?:\.\s*[A-Za-z_]\w*|\[\s*['\"][^'\"]+['\"]\s*\]|\[\s*\d+\s*\])+)")
_PART = re.compile(r"\.\s*([A-Za-z_]\w*)|\[\s*['\"]([^'\"]+)['\"]\s*\]|\[\s*(\d+)\s*\]")


def ha_field(template) -> str | None:
    """Field path from value_template ('' = whole message, None = cannot be evaluated)."""
    if not template or "value_json" not in template:
        return ""
    m = _JF.search(template)
    if not m:
        return None
    return ".".join(a or b or c for a, b, c in _PART.findall(m.group(1)))


def ha_read(topic: str, payload: str):
    """Discovery message -> (state_topic, field, {"unit","name","description"}) or None."""
    p = topic.split("/")
    if p[0] != "homeassistant" or p[-1] != "config" or not 4 <= len(p) <= 5:
        return None
    try:
        d = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(d, dict) or not isinstance(d.get("state_topic"), str):
        return None
    field = ha_field(d.get("value_template"))
    if field is None:
        return None
    name = d.get("name") if isinstance(d.get("name"), str) else ""
    device = d.get("device") if isinstance(d.get("device"), dict) else {}
    gname = device.get("name") if isinstance(device.get("name"), str) else ""
    unit = d.get("unit_of_measurement") if isinstance(d.get("unit_of_measurement"), str) else ""
    desc = f"{name} ({gname})" if name and gname else name
    return d["state_topic"], field, {"unit": unit.strip(), "name": name.strip(), "description": desc.strip()}


# --- Source B ---
# One unit per word part (temperature also as a suffix, e.g. curflowtemp; the others only as a whole word). Unambiguous cases only; pressure, status and pump stay empty.
_UNIT = (
    (re.compile(r"(temp|temperature|temperature)$"), "°C"),
    (re.compile(r"^(humidity|moisture|humidity)$"), "%"),
    (re.compile(r"^(power|power|watt)$"), "W"),
    (re.compile(r"^(energy|energy)$"), "kWh"),
)


def _parts(s: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", s.lower()) if t]


def derive_unit(topic: str, field: str) -> str:
    key = field.split(".")[-1] if field else topic.split("/")[-1]
    hit = set()
    for t in _parts(key):
        for pattern, unit in _UNIT:
            if pattern.search(t):
                hit.add(unit)
    return hit.pop() if len(hit) == 1 else ""


def derive_description(topic: str, field: str) -> str:
    path = " / ".join(s.replace("_", " ") for s in topic.split("/") if s)
    return f"{path} · field {field.replace('.', ' › ')}" if field else path


def suggestion(topic: str, field: str, ha: dict | None) -> tuple[dict, str]:
    """-> ({feld: value}, source). Non-empty values only."""
    ha = ha or {}
    erg = {k: v for k, v in ha.items() if k in FIELDS and v}
    source = (ha.get("source") or "discovery") if erg else "derivation"
    if "unit" not in erg:
        e = derive_unit(topic, field)
        if e:
            erg["unit"] = e
    if "description" not in erg:
        erg["description"] = derive_description(topic, field)
    return erg, source


def default_name(topic: str, field: str) -> str:
    return f"{topic} · {field}" if field else topic


def backfill(c, ha: dict | None = None) -> int:
    """Fills empty fields of all series; idempotent. ha: {(broker_id, state_topic, feld): meta}.
    Returns the number of changed series."""
    ha = ha or {}
    rows = c.execute(
        "SELECT id, broker_id, topic, field, name, unit, description, meta_auto, meta_manual, meta_source, room FROM series "
        "WHERE unit='' OR description='' OR name = topic OR name = topic || ' · ' || field "
        "OR (room='' AND broker_id IN (SELECT id FROM broker WHERE type='ha'))").fetchall()
    n = 0
    for rid, bid, topic, field, name, unit, desc, auto, manual, source, room in rows:
        current = {"name": name, "unit": unit, "description": desc, "room": room}
        v, q = suggestion(topic, field, ha.get((bid, topic, field)))
        new_value = {}
        for k, value in v.items():
            if k in manual:
                continue
            empty = (current[k] == default_name(topic, field)) if k == "name" else not current[k]
            if empty and value != current[k]:
                new_value[k] = value
        if not new_value:
            continue
        auto2 = sorted(set(auto) | set(new_value))
        source2 = q if q != "derivation" and any(ha.get((bid, topic, field), {}).get(k) == w for k, w in new_value.items()) else (source or "derivation")
        # Only if the row is still as read above: a user change that was saved in between (it sets meta_manual) must not be
        # overwritten with a suggestion; the next pass looks at the row again.
        done = c.execute(f"UPDATE series SET {', '.join(k + '=%s' for k in new_value)}, meta_auto=%s, meta_source=%s "
                         f"WHERE id=%s AND meta_manual=%s::text[] AND meta_auto=%s::text[] AND "
                         + " AND ".join(f"{k}=%s" for k in new_value),
                         (*new_value.values(), auto2, source2, rid, manual, auto, *(current[k] for k in new_value)))
        n += done.rowcount
    return n
