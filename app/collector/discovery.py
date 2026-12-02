"""One-time read-only probe: subscribes to '#' and counts topics. Publishes nothing, stores nothing.
Usage: python -m app.collector.entdecken --broker host:port --sekunden 30 [--username U]
Password only via the environment variable METR_DISCOVERY_PASSWORD."""
import argparse
import os
import sys
import threading
import time

import paho.mqtt.client as mqtt


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--broker", required=True, help="host:port")
    p.add_argument("--seconds", type=int, default=30)
    p.add_argument("--username", default="")
    a = p.parse_args(argv)
    host, _, port = a.broker.partition(":")
    topics: set[str] = set()
    state = {"rc": None}
    finished = threading.Event()

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"mqtt-statistics-probe-{os.getpid()}")
    if a.username:
        c.username_pw_set(a.username, os.environ.get("METR_DISCOVERY_PASSWORD"))

    def on_connect(cl, ud, fl, rc, pr=None):
        state["rc"] = rc
        if rc == 0:
            cl.subscribe("#")
        else:
            finished.set()

    c.on_connect = on_connect
    c.on_message = lambda cl, ud, m: topics.add(m.topic)
    try:
        c.connect(host, int(port or 1883), keepalive=30)
    except OSError as e:
        print(f"Broker unreachable: {type(e).__name__}")
        return 1
    c.loop_start()
    finished.wait(a.seconds)
    c.loop_stop()
    c.disconnect()
    rc = state["rc"]
    if rc is None:
        print("No response from the broker")
        return 1
    if rc != 0:
        print("Login required" if rc.value in (134, 135) else f"Rejected: {rc}")
        return 3
    print(f"{len(topics)} Topics in {a.seconds} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
