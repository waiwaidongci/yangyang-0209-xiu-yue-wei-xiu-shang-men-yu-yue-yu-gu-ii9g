"""Generate recommendations subject to current service slots and a signed online model."""
from hashlib import sha256
from math import floor

from domain import models,schedule
from domain.fields import found,integer,require,stamp,text


def estimate(conn,row,clock,budget,minimum):
    availability=schedule.reason(row,clock)
    info={
        "slot":row["slot"],"slot_revision":row["revision"],"available":row["capacity"]-row["reserved"],
        "status":"degraded","reason":availability,"as_of":clock,"model":None,"sample":None,
    }
    if availability!="open":
        return info
    model,score=models.predict(conn,row["district"],row["skill"],row["contact_channel"])
    if not model or not score or not score["supported"]:
        return {**info,"reason":"insufficient_data"}
    if model["signed"]>clock:
        return {**info,"reason":"model_not_effective"}
    rates=score["expected_per_view"]
    common={**info,"model":model["model"],"sample":model["sample"],"estimate":score}
    if rates*10_000 < minimum:
        return {**common,"reason":"below_marketing_floor"}
    high=score["ctr"]["high"]*score["cvr"]["high"]
    view_limit=min(budget,floor(info["available"]/max(high,1e-6)))
    if view_limit<1:
        return {**common,"reason":"forecast_capacity"}
    return {
        **common,"status":"recommended","reason":"fit_and_open",
        "views":view_limit,"expected_bookings":round(view_limit*rates,4),
        "model_signed":model["signed"],
    }


def compare_slots(conn,body,role):
    clock=stamp(body)
    budget=integer(body,"budget",minimum=1,maximum=10_000,default=80)
    minimum=integer(body,"minimum_bps",minimum=0,maximum=10_000,default=100)
    calendar=schedule.calendar(conn,{**body,"at":clock},role)
    described=[estimate(conn,row,clock,budget,minimum) for row in calendar["slots"]]
    best=[row for row in described if row["status"]=="recommended"]
    best.sort(key=lambda row:(-row["expected_bookings"],row["slot"]))
    return {"as_of":clock,"recommended":best,"gated":[row for row in described if row["status"]!="recommended"]}


def plan(conn,body,role):
    row=schedule.load(conn,text(body,"slot"))
    clock=stamp(body)
    budget=integer(body,"budget",minimum=1,maximum=10_000,default=80)
    minimum=integer(body,"minimum_bps",minimum=0,maximum=10_000,default=100)
    decision=estimate(conn,row,clock,budget,minimum)
    if decision["status"]!="recommended":
        return decision
    life=min(row["starts"],clock+900)
    fingerprint=repr((row["slot"],row["revision"],decision["model"],decision["views"],budget,clock))
    ticket=sha256(fingerprint.encode()).hexdigest()[:24]
    conn.execute(
        """INSERT INTO traffic_recommendations VALUES (?,?,?,?,?,?,?,?,'ready',NULL)
        ON CONFLICT(ticket) DO NOTHING""",
        (ticket,row["slot"],decision["model"],row["revision"],decision["views"],budget,clock,life),
    )
    return {**decision,"ticket":ticket,"expires":life}


def ticket_row(conn,key):
    return found(conn.execute("SELECT * FROM traffic_recommendations WHERE ticket=?",(key,)).fetchone(),"Unknown suggestion")


def decision_health(conn,entry,clock):
    if entry["outcome"]=="expired" or clock>=entry["expires"]:
        return "expired"
    if clock<entry["prepared"]:
        return "future_ticket"
    slot=schedule.load(conn,entry["slot"])
    status=schedule.reason(slot,clock)
    if status!="open":
        return status
    if slot["revision"]!=entry["slot_revision"]:
        return "schedule_changed"
    current=models.active(conn,slot["district"])
    if current is None or current["model"]!=entry["model"]:
        return "model_changed"
    return "valid"


def check(conn,body,role):
    entry=ticket_row(conn,text(body,"ticket"))
    clock=stamp(body)
    state=decision_health(conn,entry,clock)
    return {**dict(entry),"valid":state=="valid","reason":state,"as_of":clock}


def acknowledge(conn,body,role):
    result=check(conn,body,role)
    require(result["valid"],"Recommendation must be reissued",code=result["reason"])
    conn.execute(
        """UPDATE traffic_recommendations SET outcome='acknowledged',noted=coalesce(noted,?)
        WHERE ticket=?""",
        (result["as_of"],result["ticket"]),
    )
    return check(conn,body,role)


def expire(conn):
    conn.execute(
        "UPDATE traffic_recommendations SET outcome='expired' WHERE outcome='ready' AND expires<=?",
        (stamp({}),),
    )



def register(conn,body,role):
    clock=stamp(body)
    slot=text(body,"slot")
    schedule.load(conn,slot)
    limit=integer(body,"limit",minimum=1,maximum=50,default=10)
    rows=conn.execute(
        """SELECT * FROM traffic_recommendations WHERE slot=? AND prepared<=?
        ORDER BY prepared DESC,ticket LIMIT ?""",
        (slot,clock,limit),
    )
    decisions=[]
    for row in rows:
        current=decision_health(conn,row,clock)
        decisions.append({
            "ticket":row["ticket"],"stage":row["outcome"],"model":row["model"],
            "prepared":row["prepared"],"views":row["views"],"currently":current,
        })
    return {
        "slot":slot,"as_of":clock,
        "commitments":sum(item["views"] for item in decisions if item["stage"]=="acknowledged" and item["currently"]=="valid"),
        "items":decisions,
    }
