"""Start the ERP web server.

    python run.py            # http://127.0.0.1:5000
    python run.py --port 8000 --host 0.0.0.0
"""
import argparse

from uwa_erp import create_app
from uwa_erp.db import connect
from uwa_erp.seed import seed

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--no-demo", action="store_true", help="do not load demo data into an empty database")
    args = ap.parse_args()

    app = create_app({"START_SCHEDULER": True})
    if not args.no_demo:
        conn = connect(app.config["DATABASE"])
        if seed(conn):
            print("Empty database – demo data loaded. Log in as hod / hod123, mehta / faculty123, club / club123.")
        conn.close()
    app.run(host=args.host, port=args.port, debug=False)
