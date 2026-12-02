/** MQTT pattern: `+` replaces exactly one level, `#` everything below and only at the end. */
export function mqttMatches(pattern: string, topic: string): boolean {
  const m = pattern.split("/"), t = topic.split("/");
  for (let i = 0; i < m.length; i++) {
    if (m[i] === "#") return i === m.length - 1;
    if (i >= t.length) return false;
    if (m[i] !== "+" && m[i] !== t[i]) return false;
  }
  return m.length === t.length;
}
export const patternValid = (m: string) => m.length > 0 && !m.startsWith("/") && !m.startsWith("$") && m.split("/").every((p, i, a) => (p === "#" ? i === a.length - 1 : !p.includes("#") && (p === "+" || !p.includes("+"))));
