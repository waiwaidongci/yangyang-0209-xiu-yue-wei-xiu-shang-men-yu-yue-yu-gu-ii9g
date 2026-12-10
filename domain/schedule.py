"""Repair time is bookable only while its calendar assignment remains open."""
from domain.fields import found,integer,one_of,require,stamp,text


CHANNELS=("push","sms","web")


def load(conn,slot):
    return found(
        conn.execute("SELECT * FROM technician_slots WHERE slot=?",(slot,)).fetchone(),
        "Unknown technician slot",
    )


def create(conn,body,role):
    slot=text(body,"slot")
    clock=stamp(body)
    starts,ends=stamp(body,"starts"),stamp(body,"ends")
    require(clock<=starts<ends and ends-starts<=12*3600,"Service duration must fit a future shift",code="shift_window")
    conn.execute(
        "INSERT INTO technician_slots VALUES (?,?,?,?,?,?,?,0,'open',1,?)",
        (slot,text(body,"district"),text(body,"skill"),one_of(body,"channel",CHANNELS),
         starts,ends,integer(body,"capacity",minimum=1,maximum=50),clock),
    )
    return status(conn,body,role)


def reason(row,clock):
    if row["state"]=="closed":
        return "closed"
    if row["starts"]<=clock:
        return "started"
    if row["reserved"]>=row["capacity"]:
        return "full"
    return "open"


def status(conn,body,role):
    slot=text(body,"slot")
    clock=stamp(body)
    row=load(conn,slot)
    return {**dict(row),"availability":reason(row,clock),"remaining":row["capacity"]-row["reserved"],"as_of":clock}


def revise(conn,body,role):
    row=load(conn,text(body,"slot"))
    clock=stamp(body)
    revision=integer(body,"expected",minimum=1)
    require(row["revision"]==revision,"Schedule changed",code="slot_revision")
    require(clock>=row["edited"],"Revision precedes latest calendar edit",code="slot_clock")
    capacity=integer(body,"capacity",minimum=1,maximum=50,default=row["capacity"])
    state=one_of(body,"state",("open","closed"),default=row["state"])
    require(capacity>=row["reserved"],"Cannot drop capacity under existing reservations",code="bookings_exist")
    if (capacity,state)!=(row["capacity"],row["state"]):
        conn.execute(
            "UPDATE technician_slots SET capacity=?,state=?,revision=revision+1,edited=? WHERE slot=?",
            (capacity,state,clock,row["slot"]),
        )
    return status(conn,body,role)


def calendar(conn,body,role):
    district=text(body,"district")
    skill=text(body,"skill")
    clock=stamp(body)
    span=integer(body,"hours",minimum=1,maximum=168,default=48)*3600
    rows=conn.execute(
        """SELECT * FROM technician_slots WHERE district=? AND skill=? AND starts>?
        AND starts<=? ORDER BY starts,slot LIMIT 100""",
        (district,skill,clock,clock+span),
    )
    return {"district":district,"skill":skill,"as_of":clock,"slots":[
        {**dict(row),"availability":reason(row,clock),"remaining":row["capacity"]-row["reserved"]} for row in rows
    ]}


def validate_booking(conn,slot,booking,at):
    old=conn.execute("SELECT * FROM slot_reservations WHERE booking=?",(booking,)).fetchone()
    if old:
        move=conn.execute(
            "SELECT origin FROM slot_moves WHERE booking=? ORDER BY movement LIMIT 1",
            (booking,),
        ).fetchone()
        origin=move["origin"] if move else old["slot"]
        require(origin==slot["slot"] and old["booked"]==at,"Booking reference belongs to another reservation",code="booking_collision")
        return old
    availability=reason(slot,at)
    require(availability=="open","The technician slot is unavailable",code=availability)
    return None


def book(conn,body,role):
    row=load(conn,text(body,"slot"))
    key=text(body,"booking")
    clock=stamp(body)
    previous=validate_booking(conn,row,key,clock)
    if previous is None:
        conn.execute("INSERT INTO slot_reservations VALUES (?,?,?,'booked',NULL)",(key,row["slot"],clock))
        conn.execute("UPDATE technician_slots SET reserved=reserved+1,revision=revision+1 WHERE slot=?",(row["slot"],))
    return status(conn,{**body,"slot":previous["slot"] if previous else row["slot"]},role)


def cancel(conn,body,role):
    key=text(body,"booking")
    clock=stamp(body)
    row=found(conn.execute("SELECT * FROM slot_reservations WHERE booking=?",(key,)).fetchone(),"Unknown booking")
    require(clock>=row["booked"],"Cancellation predates the appointment",code="booking_clock")
    if row["stage"]=="booked":
        conn.execute("UPDATE slot_reservations SET stage='void',voided=? WHERE booking=?",(clock,key))
        conn.execute("UPDATE technician_slots SET reserved=reserved-1,revision=revision+1 WHERE slot=?",(row["slot"],))
    return status(conn,{"slot":row["slot"],"at":clock},role)



def transfer(conn,body,role):
    clock=stamp(body)
    key=text(body,"booking")
    booking=found(conn.execute("SELECT * FROM slot_reservations WHERE booking=?",(key,)).fetchone(),"Unknown booking")
    original=load(conn,booking["slot"])
    target=load(conn,text(body,"destination"))
    require(booking["stage"]=="booked","Only confirmed bookings may be transferred",code="void_booking")
    require(clock>=booking["booked"] and clock<original["starts"],"Cannot move a booking once its shift has started",code="booking_clock")
    require(original["slot"]!=target["slot"],"Destination is already assigned",code="same_slot")
    require((original["district"],original["skill"])==(target["district"],target["skill"]),
            "Destination must cover the same service district and trade",code="wrong_technician")
    allowed=reason(target,clock)
    require(allowed=="open","Destination has no available visits",code=allowed)
    conn.execute(
        "UPDATE technician_slots SET reserved=reserved-1,revision=revision+1 WHERE slot=?",
        (original["slot"],),
    )
    conn.execute(
        "UPDATE technician_slots SET reserved=reserved+1,revision=revision+1 WHERE slot=?",
        (target["slot"],),
    )
    conn.execute("UPDATE slot_reservations SET slot=? WHERE booking=?",(target["slot"],key))
    conn.execute(
        "INSERT INTO slot_moves(booking,origin,destination,moved) VALUES (?,?,?,?)",
        (key,original["slot"],target["slot"],clock),
    )
    return {
        "booking":key,
        "origin":status(conn,{"slot":original["slot"],"at":clock},role),
        "destination":status(conn,{"slot":target["slot"],"at":clock},role),
    }
