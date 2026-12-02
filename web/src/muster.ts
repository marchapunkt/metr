/** MQTT-Muster: `+` ersetzt genau eine Ebene, `#` alles darunter und steht nur am Ende. */
export function mqttPasst(muster: string, topic: string): boolean {
  const m = muster.split("/"), t = topic.split("/");
  for (let i = 0; i < m.length; i++) {
    if (m[i] === "#") return i === m.length - 1;
    if (i >= t.length) return false;
    if (m[i] !== "+" && m[i] !== t[i]) return false;
  }
  return m.length === t.length;
}
export const musterGueltig = (m: string) => m.length > 0 && !m.startsWith("/") && !m.startsWith("$") && m.split("/").every((p, i, a) => (p === "#" ? i === a.length - 1 : !p.includes("#") && (p === "+" || !p.includes("+"))));
