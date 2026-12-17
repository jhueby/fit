"""DEV ONLY: fill a local demo DB with synthetic WHOOP-shaped records (runs them through the real
store parsers). Includes a 3-day 'coming down with something' episode at the end so the body-signal
panel has something to show. Never deployed."""
import math
import os
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from store import Store  # noqa: E402

path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "demo.db")
if os.path.exists(path):
    os.remove(path)
s = Store(path)
rnd = random.Random(7)
TZ = "-07:00"
days = 420
today = datetime.now(timezone.utc).replace(hour=13, minute=0, second=0, microsecond=0)  # 06:00 at -07:00
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.000Z")
sports = ["Running", "Cycling", "Weightlifting", "Walking", "Functional Fitness", "Hiking/Rucking"]
for i in range(days, -1, -1):
    sick = i <= 2
    wake = today - timedelta(days=i) + timedelta(minutes=rnd.randint(-40, 50))
    asleep_min = rnd.gauss(420, 35) - (60 if sick else 0)
    onset = wake - timedelta(minutes=asleep_min + rnd.randint(20, 50))
    cyc_id = 100000 + days - i
    trend = math.sin((days - i) / 40) * 6
    hrv = max(20, rnd.gauss(62 + trend, 7) - (22 if sick else 0))
    rhr = rnd.gauss(52 - trend / 3, 2) + (7 if sick else 0)
    rec = max(1, min(99, 55 + (hrv - 62) * 1.6 - (rhr - 52) * 2.5 + rnd.gauss(0, 6)))
    resp = rnd.gauss(14.6, 0.3) + (1.4 if sick else 0)
    skin = rnd.gauss(33.6, 0.25) + (0.9 if sick else 0)
    end = None if i == 0 else iso(onset + timedelta(days=1))
    strain = max(2, min(21, rnd.gauss(11, 3.5) - (5 if sick else 0)))
    s.save_cycle({"id": cyc_id, "start": iso(onset), "end": end, "timezone_offset": TZ, "score_state": "SCORED",
                  "updated_at": iso(wake), "score": {"strain": strain, "kilojoule": 8000 + strain * 300,
                                                       "average_heart_rate": int(rhr + 18), "max_heart_rate": int(140 + strain * 3)}})
    sid = str(uuid.UUID(int=rnd.getrandbits(128)))
    tot = asleep_min * 60000
    deep, rem = tot * rnd.uniform(.17, .24), tot * rnd.uniform(.2, .27)
    awake = rnd.uniform(20, 45) * 60000 + (40 * 60000 if sick else 0)
    s.save_sleep({"id": sid, "cycle_id": cyc_id, "start": iso(onset), "end": iso(wake), "timezone_offset": TZ,
                  "nap": False, "score_state": "SCORED", "updated_at": iso(wake), "score": {
                      "stage_summary": {"total_in_bed_time_milli": int(tot + awake), "total_awake_time_milli": int(awake),
                                        "total_no_data_time_milli": 0, "total_light_sleep_time_milli": int(tot - deep - rem),
                                        "total_slow_wave_sleep_time_milli": int(deep), "total_rem_sleep_time_milli": int(rem),
                                        "sleep_cycle_count": 4, "disturbance_count": rnd.randint(6, 16)},
                      "sleep_needed": {"baseline_milli": 27000000, "need_from_sleep_debt_milli": 1800000,
                                       "need_from_recent_strain_milli": 900000, "need_from_recent_nap_milli": 0},
                      "respiratory_rate": resp, "sleep_performance_percentage": min(100, tot / 297000),
                      "sleep_consistency_percentage": rnd.uniform(60, 90), "sleep_efficiency_percentage": rnd.uniform(85, 96)}})
    if i > 0 or True:
        s.save_recovery({"cycle_id": cyc_id, "sleep_id": sid, "score_state": "SCORED", "updated_at": iso(wake),
                         "score": {"user_calibrating": False, "recovery_score": rec, "resting_heart_rate": rhr,
                                   "hrv_rmssd_milli": hrv, "spo2_percentage": rnd.gauss(96.5, 0.6), "skin_temp_celsius": skin}})
    if not sick and rnd.random() < 0.6:
        st = wake + timedelta(hours=rnd.uniform(2, 10))
        mins = rnd.randint(25, 95)
        zs = [rnd.randint(1, 8) for _ in range(6)]
        zt = sum(zs)
        s.save_workout({"id": str(uuid.UUID(int=rnd.getrandbits(128))), "start": iso(st), "end": iso(st + timedelta(minutes=mins)),
                        "timezone_offset": TZ, "sport_name": rnd.choice(sports), "score_state": "SCORED", "updated_at": iso(st),
                        "score": {"strain": rnd.uniform(6, 16), "average_heart_rate": rnd.randint(110, 150), "max_heart_rate": rnd.randint(150, 185),
                                  "kilojoule": rnd.uniform(800, 3000), "percent_recorded": 100, "distance_meter": rnd.choice([None, rnd.uniform(2000, 12000)]),
                                  "zone_durations": {"zone_%s_milli" % n: int(mins * 60000 * z / zt) for n, z in zip(["zero", "one", "two", "three", "four", "five"], zs)}}})
s.commit()
s.put("token", {"access_token": "demo", "refresh_token": "demo", "expires_at": 4102444800})
s.put("profile", {"first_name": "Demo"})
s.put("last_sync", datetime.now(timezone.utc).isoformat())
print("demo db:", path, s.counts())
