"""Append observed funnel events even when providers deliver them out of order."""
from domain import schedule
from domain.fields import found,integer,one_of,require,stamp,text


def clock_pair(body):
    occurred=stamp(body,"occurred")
    received=stamp(body,"received")
    require(occurred<=received,"Observation cannot precede the event",code="event_clock")
    require(received-occurred<=30*86400,"Callback is beyond the attribution retention",code="observation_age")
    return occurred,received


def impression(conn,key):
    return found(conn.execute("SELECT * FROM slot_impressions WHERE touch=?",(key,)).fetchone(),"Unknown impression")


def log_view(conn,body,role):
    clock=clock_pair(body)
    key=text(body,"touch")
    slot=schedule.load(conn,text(body,"slot"))
    user=text(body,"user_key")
    fields=(key,slot["slot"],slot["district"],slot["skill"],slot["contact_channel"],user,*clock)
    previous=conn.execute("SELECT * FROM slot_impressions WHERE touch=?",(key,)).fetchone()
    if previous:
        require(tuple(previous)==fields,"Impression has a different payload",code="touch_collision")
    else:
        require(clock[0]<slot["starts"],"Cannot start a funnel after the slot began",code="impression_after_slot")
        conn.execute("INSERT INTO slot_impressions VALUES (?,?,?,?,?,?,?,?)",fields)
    return dict(impression(conn,key))


def log_action(conn,body,role):
    key=text(body,"event")
    base=impression(conn,text(body,"touch"))
    event=one_of(body,"kind",("click","booking","cancel"))
    ref=text(body,"booking_ref") if event!="click" else None
    times=clock_pair(body)
    fields=(key,base["touch"],event,ref,*times)
    previous=conn.execute("SELECT * FROM touch_actions WHERE event=?",(key,)).fetchone()
    if previous:
        require(tuple(previous)==fields,"Action event ID was already used",code="action_collision")
        return dict(previous)
    # A callback may be late without being invalid. Funnel resolution handles order.
    require(times[0]>=base["occurred"],"Action occurred before impression",code="action_before_impression")
    conn.execute("INSERT INTO touch_actions VALUES (?,?,?,?,?,?)",fields)
    return dict(conn.execute("SELECT * FROM touch_actions WHERE event=?",(key,)).fetchone())


def history(conn,body,role):
    key=text(body,"touch")
    current=impression(conn,key)
    clock=stamp(body)
    require(current["received"]<=clock,"Impression was not observed at this time",code="not_observed")
    log=conn.execute(
        """SELECT event,kind,booking_ref,occurred,received FROM touch_actions
        WHERE touch=? AND received<=? ORDER BY occurred,event""",
        (key,clock),
    )
    return {**dict(current),"at":clock,"actions":[dict(item) for item in log]}


def observability(conn,body,role):
    clock=stamp(body)
    region=text(body,"region")
    limit=integer(body,"limit",minimum=1,maximum=100,default=20)
    lag=integer(body,"minimum_lag",minimum=1,maximum=30*86400,default=600)
    rows=conn.execute(
        """SELECT a.touch,event,kind,a.occurred,a.received FROM touch_actions a
        JOIN slot_impressions i ON a.touch=i.touch WHERE i.region=? AND a.received<=?
        AND a.received-a.occurred>=? ORDER BY a.received DESC,event LIMIT ?""",
        (region,clock,lag,limit),
    )
    return {"region":region,"as_of":clock,"late":[{**dict(row),"delay":row["received"]-row["occurred"]} for row in rows]}


def activity(conn,body,role):
    clock=stamp(body)
    slot=text(body,"slot")
    schedule.load(conn,slot)
    rows=conn.execute(
        """SELECT kind,count(*) AS events,min(a.occurred) AS first,max(a.occurred) AS last
        FROM touch_actions a JOIN slot_impressions i ON a.touch=i.touch
        WHERE i.slot=? AND i.received<=? AND a.received<=?
        GROUP BY kind ORDER BY kind""",
        (slot,clock,clock),
    )
    seen=conn.execute("SELECT count(*) FROM slot_impressions WHERE slot=? AND received<=?",(slot,clock)).fetchone()[0]
    return {"slot":slot,"as_of":clock,"impressions":seen,"event_totals":[dict(row) for row in rows]}



def callback_summary(conn,body,role):
    clock=stamp(body)
    window=integer(body,"hours",minimum=1,maximum=72,default=24)*3600
    region=text(body,"region")
    rows=conn.execute(
        """SELECT i.channel,a.kind,count(*) AS observed,
        avg(a.received-a.occurred) AS average_delay,max(a.received-a.occurred) AS max_delay
        FROM touch_actions a JOIN slot_impressions i ON a.touch=i.touch
        WHERE i.region=? AND i.received<=? AND a.received>? AND a.received<=?
        GROUP BY i.channel,a.kind ORDER BY i.channel,a.kind""",
        (region,clock,clock-window,clock),
    )
    return {
        "region":region,
        "as_of":clock,
        "from":clock-window,
        "observed":[{**dict(row),"average_delay":round(row["average_delay"],2)} for row in rows],
    }


def pending_clicks(conn,body,role):
    clock=stamp(body)
    slot=text(body,"slot")
    schedule.load(conn,slot)
    rows=conn.execute(
        """SELECT i.touch,i.occurred,min(a.occurred) AS clicked
        FROM slot_impressions i JOIN touch_actions a ON a.touch=i.touch
        WHERE i.slot=? AND i.received<=? AND a.kind='click' AND a.received<=?
        AND NOT EXISTS (SELECT 1 FROM touch_actions d WHERE d.touch=i.touch
        AND d.kind='booking' AND d.received<=? AND d.occurred>=a.occurred)
        GROUP BY i.touch,i.occurred ORDER BY clicked,i.touch LIMIT 100""",
        (slot,clock,clock,clock),
    )
    return {"slot":slot,"as_of":clock,"awaiting":[dict(row) for row in rows]}
