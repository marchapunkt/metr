import logging
import os
import signal
import sys
from .. import db
from .kern import Kern, http_starten

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logging.getLogger("psycopg").setLevel(logging.WARNING)
db.warten(120)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))   # docker stop: sauber beenden, Baum sichern (kern.schleife)
http_starten(Kern_ := Kern(), int(os.environ.get("COLLECTOR_PORT", "8096")))
logging.getLogger("collector").info("Collector gestartet")
Kern_.schleife(float(os.environ.get("POLL_SEKUNDEN", "2")))
