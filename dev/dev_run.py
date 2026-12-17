"""DEV ONLY: run Fit locally on 127.0.0.1:8771 against the synthetic demo DB, no WHOOP sync."""
import os
import runpy
import subprocess
import sys

here = os.path.dirname(os.path.abspath(__file__))
db = os.path.join(here, "demo.db")
subprocess.run([sys.executable, os.path.join(here, "seed_demo.py"), db], check=True)  # fresh data, ending today
os.environ.update({"FIT_DB": db, "FIT_NO_SYNC": "1",
                   "FIT_PORT": "8771", "FIT_ALLOW": "127.0.0.1"})
sys.path.insert(0, os.path.dirname(here))
print("Fit demo: http://127.0.0.1:8771/")
runpy.run_path(os.path.join(os.path.dirname(here), "app.py"), run_name="__main__")
