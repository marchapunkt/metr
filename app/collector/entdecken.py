"""Einmalige lesende Probe: abonniert '#' und zählt Topics. Veröffentlicht nichts, speichert nichts.
Aufruf: python -m app.collector.entdecken --broker host:port --sekunden 30 [--benutzer U]
Passwort nur über die Umgebungsvariable METR_DISCOVERY_PASSWORD."""
import argparse
import os
import sys
import threading
import time

import paho.mqtt.client as mqtt


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--broker", required=True, help="host:port")
    p.add_argument("--sekunden", type=int, default=30)
    p.add_argument("--benutzer", default="")
    a = p.parse_args(argv)
    host, _, port = a.broker.partition(":")
    topics: set[str] = set()
    zustand = {"rc": None}
    fertig = threading.Event()

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"mqtt-statistik-probe-{os.getpid()}")
    if a.benutzer:
        c.username_pw_set(a.benutzer, os.environ.get("METR_DISCOVERY_PASSWORD"))

    def on_connect(cl, ud, fl, rc, pr=None):
        zustand["rc"] = rc
        if rc == 0:
            cl.subscribe("#")
        else:
            fertig.set()

    c.on_connect = on_connect
    c.on_message = lambda cl, ud, m: topics.add(m.topic)
    try:
        c.connect(host, int(port or 1883), keepalive=30)
    except OSError as e:
        print(f"Broker nicht erreichbar: {type(e).__name__}")
        return 1
    c.loop_start()
    fertig.wait(a.sekunden)
    c.loop_stop()
    c.disconnect()
    rc = zustand["rc"]
    if rc is None:
        print("Keine Antwort des Brokers")
        return 1
    if rc != 0:
        print("Anmeldung nötig" if rc.value in (134, 135) else f"Abgelehnt: {rc}")
        return 3
    print(f"{len(topics)} Topics in {a.sekunden} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
