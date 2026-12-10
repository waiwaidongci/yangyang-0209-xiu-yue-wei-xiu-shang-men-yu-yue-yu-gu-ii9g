"""Repair dispatch training traffic and upcoming on-call calendar."""
from pathlib import Path
import json

from domain import labels,models,offers,schedule,touches


def read(name):
    return json.loads((Path(__file__).parents[1]/"fixtures"/name).read_text(encoding="utf-8"))


def seed(conn):
    calendar=read("technician-shifts.json")["calendar"]
    traffic=read("work-order-touch-log.json")
    conn.executemany("INSERT OR IGNORE INTO technician_slots VALUES (?,?,?,?,?,?,?,?,?,?,?)",calendar)
    conn.executemany("INSERT OR IGNORE INTO slot_impressions VALUES (?,?,?,?,?,?,?,?)",traffic["impressions"])
    conn.executemany("INSERT OR IGNORE INTO touch_actions VALUES (?,?,?,?,?,?)",traffic["actions"])
    return {"slots":len(calendar),"impressions":len(traffic["impressions"]),"actions":len(traffic["actions"])}



def demo(conn):
    now=1_800_000_000
    scope={"region":"river","at":now}
    before=labels.freeze(conn,scope,"operator")
    callback=touches.log_action(conn,{
        "event":"from-work-order","touch":"I-4","kind":"booking","booking_ref":"CALL-FOUR",
        "occurred":1_799_997_002,"received":now+1,
    },"operator")
    recent=labels.freeze(conn,{**scope,"at":now+1},"operator")
    delta=labels.compare(conn,{"from_sample":before["sample"],"to_sample":recent["sample"]},"operator")
    draft=models.fit(conn,{"sample":recent["sample"],"at":now+2},"operator")
    signed=models.publish(conn,{"model":draft["model"],"at":now+3},"admin")
    decision=offers.plan(conn,{"slot":"VAN-18","at":now+4,"budget":60},"operator")
    schedule.revise(conn,{"slot":"VAN-18","expected":1,"state":"closed","at":now+5},"admin")
    degraded=offers.check(conn,{"ticket":decision["ticket"],"at":now+6},"operator")
    return {"initial":before,"late_callback":callback,"relabel":delta,"published":signed,"decision":decision,"recheck":degraded}
