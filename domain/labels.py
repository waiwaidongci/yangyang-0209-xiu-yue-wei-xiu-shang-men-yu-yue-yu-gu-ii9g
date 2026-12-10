"""Freeze point-in-time funnel labels with mature windows and last-click booking attribution."""
from collections import Counter
from hashlib import sha256

from domain.fields import found,integer,stamp,text


def settled_actions(conn,exposure,at,window):
    return conn.execute(
        """SELECT * FROM touch_actions WHERE touch=? AND received<=?
        AND occurred>=? AND occurred<=? ORDER BY occurred,event""",
        (exposure["touch"],at,exposure["occurred"],exposure["occurred"]+window),
    ).fetchall()


def classify(exposure,actions,clock,window):
    clicks=[row["occurred"] for row in actions if row["kind"]=="click"]
    bookings=[]
    for action in actions:
        if action["kind"]!="booking":
            continue
        viable=[at for at in clicks if at<=action["occurred"]]
        if not viable:
            continue
        cancellations=[row for row in actions if row["kind"]=="cancel"
                       and row["booking_ref"]==action["booking_ref"] and row["occurred"]>=action["occurred"]]
        if not cancellations:
            bookings.append((action["booking_ref"],max(viable),action["occurred"],exposure["touch"]))
    state="clicked_only" if clicks else "no_click"
    return int(bool(clicks)),bookings,state


def gather(conn,region,clock,window,lookback):
    source=conn.execute(
        """SELECT * FROM slot_impressions WHERE region=? AND occurred>?
        AND occurred<=? AND received<=? ORDER BY occurred,touch""",
        (region,clock-lookback,clock,clock),
    )
    winners={}
    cancellations={}
    rows=[]
    immature=0
    for exposure in source:
        if exposure["occurred"]+window>clock:
            immature+=1
            continue
        event_rows=settled_actions(conn,exposure,clock,window)
        clicked,claimed,status=classify(exposure,event_rows,clock,window)
        for action in event_rows:
            if action["kind"]=="cancel":
                booking=action["booking_ref"]
                cancellations[booking]=max(action["occurred"],cancellations.get(booking,-1))
        rows.append((exposure["touch"],exposure["skill"],exposure["channel"],clicked,status))
        for key,click,book,touch in claimed:
            candidate=(click,book,touch)
            if candidate>winners.get(key,(-1,-1,"")):
                winners[key]=candidate
    converted={
        candidate[2] for reference,candidate in winners.items()
        if cancellations.get(reference,-1)<candidate[1]
    }
    return [
        (touch,skill,channel,clicked,int(touch in converted),"credited" if touch in converted else status)
        for touch,skill,channel,clicked,status in rows
    ],immature


def freeze(conn,body,role):
    region=text(body,"region")
    clock=stamp(body)
    window=integer(body,"window",minimum=60,maximum=86400,default=3600)
    lookback=integer(body,"days",minimum=1,maximum=30,default=7)*86400
    outcomes,immature=gather(conn,region,clock,window,lookback)
    digest=sha256(repr((outcomes,immature)).encode()).hexdigest()
    values=(region,clock,lookback,window,digest)
    existing=conn.execute(
        "SELECT sample FROM attribution_cuts WHERE region=? AND as_of=? AND lookback=? AND window=? AND digest=?",
        values,
    ).fetchone()
    if existing:
        sample=existing["sample"]
    else:
        created=conn.execute(
            "INSERT INTO attribution_cuts(region,as_of,lookback,window,digest,mature,immature) VALUES (?,?,?,?,?,?,?)",
            (*values,len(outcomes),immature),
        )
        sample=created.lastrowid
        conn.executemany("INSERT INTO cut_outcomes VALUES (?,?,?,?,?,?,?)",((sample,*result) for result in outcomes))
    return inspect(conn,{"sample":sample},role)


def selected(conn,sample):
    return found(conn.execute("SELECT * FROM attribution_cuts WHERE sample=?",(sample,)).fetchone(),"Unknown attribution cut")


def inspect(conn,body,role):
    sample=integer(body,"sample",minimum=1)
    head=selected(conn,sample)
    rows=conn.execute(
        """SELECT touch,skill,channel,clicked,booked,reason FROM cut_outcomes
        WHERE sample=? ORDER BY touch""",
        (sample,),
    ).fetchall()
    return {**dict(head),"clicked":sum(row["clicked"] for row in rows),
            "booked":sum(row["booked"] for row in rows),"by_reason":dict(Counter(row["reason"] for row in rows))}


def compare(conn,body,role):
    before=integer(body,"from_sample",minimum=1)
    after=integer(body,"to_sample",minimum=1)
    old=selected(conn,before)
    new=selected(conn,after)
    from domain.fields import require
    require((old["region"],old["window"],old["lookback"])==(new["region"],new["window"],new["lookback"]),
            "Cuts must represent the same cohort definition",code="cut_definition")
    snapshots=[]
    for sample in (before,after):
        rows=conn.execute("SELECT touch,clicked,booked FROM cut_outcomes WHERE sample=? ORDER BY touch",(sample,))
        snapshots.append({row["touch"]:[row["clicked"],row["booked"]] for row in rows})
    first,second=snapshots
    return {
        "from":before,"to":after,
        "new_mature":sorted(second.keys()-first.keys()),
        "aged_out":sorted(first.keys()-second.keys()),
        "relabelled":[{"touch":key,"before":first[key],"after":second[key]}
                      for key in sorted(first.keys() & second.keys()) if first[key]!=second[key]],
    }
