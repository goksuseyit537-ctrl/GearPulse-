"""Run GearPulse (from sys.argv[1]) with fake devices listed in devices.json."""
import json, sys, os
sys.path.insert(0, sys.argv[1])
import gearpulse
gearpulse.REFRESH_SECONDS = 1
here = os.path.dirname(os.path.abspath(__file__))
def fake(include_nearby=False):
    with open(os.path.join(here, "devices.json"), encoding="utf-8") as f:
        return {k: tuple(v) for k, v in json.load(f).items()}
gearpulse.read_batteries = fake
gearpulse.main()
