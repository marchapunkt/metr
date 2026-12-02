import logging
import os
import signal
import sys
from .. import db
from .core import Core, start_http

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logging.getLogger("psycopg").setLevel(logging.WARNING)
db.wait(None)   # wait as long as needed; logs the reason (no crash loop with a wrong setting)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))   # docker stop: exit cleanly, save the tree (kern.schleife)
start_http(Core_ := Core(), int(os.environ.get("METR_COLLECTOR_PORT", "8096")))
logging.getLogger("collector").info("Collector started")
Core_.loop(float(os.environ.get("METR_POLL_SECONDS", "2")))
