// For tests only: send one message (QoS 0, anonymous) to the test broker without a third-party package. The application itself never publishes.
import net from "node:net";

const length = (n) => { const b = []; do { let d = n % 128; n = Math.floor(n / 128); if (n > 0) d |= 128; b.push(d); } while (n > 0); return Buffer.from(b); };
const text = (t) => { const b = Buffer.from(t, "utf8"); return Buffer.concat([Buffer.from([b.length >> 8, b.length & 255]), b]); };

export function send(hostPort, topic, payload) {
  const [host, port] = hostPort.split(":");
  return new Promise((ok, error) => {
    const s = net.connect(+port, host);
    const connect = Buffer.concat([text("MQTT"), Buffer.from([4, 2, 0, 60]), text("test-" + Math.random().toString(16).slice(2, 10))]);
    s.on("error", error);
    s.on("connect", () => s.write(Buffer.concat([Buffer.from([0x10]), length(connect.length), connect])));
    s.once("data", () => {   // CONNACK
      const p = Buffer.concat([text(topic), Buffer.from(payload, "utf8")]);
      s.write(Buffer.concat([Buffer.from([0x30]), length(p.length), p, Buffer.from([0xe0, 0])]));
      s.end(); ok();
    });
  });
}
