"""Pin funnel priors, mature sample versions and deployable cohort coverage."""
from math import sqrt

from domain import labels,schedule
from domain.fields import found,integer,one_of,require,stamp,text


def load(conn,model):
    return found(conn.execute("SELECT * FROM repair_models WHERE model=?",(model,)).fetchone(),"Unknown forecast model")


def active(conn,region):
    return conn.execute(
        "SELECT * FROM repair_models WHERE region=? AND state='active'",
        (region,),
    ).fetchone()


def fit(conn,body,role):
    sample=labels.selected(conn,integer(body,"sample",minimum=1))
    now=stamp(body)
    require(now>=sample["as_of"],"Fit cannot use a future sample cut",code="sample_from_future")
    floor=integer(body,"minimum",minimum=2,maximum=250,default=3)
    parameters=(
        integer(body,"prior_ctr",minimum=1,maximum=99,default=20),
        integer(body,"prior_cvr",minimum=1,maximum=99,default=30),
        integer(body,"weight",minimum=2,maximum=100,default=10),
    )
    draft=conn.execute(
        """INSERT INTO repair_models(sample,region,built,prior_ctr,prior_cvr,weight,minimum,state)
        VALUES (?,?,?,?,?,?,?,'draft')""",
        (sample["sample"],sample["region"],now,*parameters,floor),
    ).lastrowid
    conn.execute(
        """INSERT INTO cohort_coefficients
        SELECT ?,skill,channel,count(*),sum(clicked),sum(booked)
        FROM cut_outcomes WHERE sample=? GROUP BY skill,channel""",
        (draft,sample["sample"]),
    )
    return report(conn,{"model":draft},role)


def interval(positive,count,percent,weight):
    success=positive+percent/100*weight
    total=count+weight
    mean=success/total
    spread=1.645*sqrt(mean*(1-mean)/(total+1))
    return {
        "mean":round(mean,6),
        "low":round(max(0,mean-spread),6),
        "high":round(min(1,mean+spread),6),
        "observations":count,
    }


def metrics(row,model):
    ctr=interval(row["clicks"],row["views"],model["prior_ctr"],model["weight"])
    cvr=interval(row["conversions"],row["clicks"],model["prior_cvr"],model["weight"])
    support=row["views"]>=model["minimum"] and row["clicks"]>0
    return {**dict(row),"ctr":ctr,"cvr":cvr,"supported":support,
            "expected_per_view":round(ctr["mean"]*cvr["mean"],6)}


def predict(conn,region,skill,channel):
    model=active(conn,region)
    if model is None:
        return None,None
    row=conn.execute(
        "SELECT * FROM cohort_coefficients WHERE model=? AND skill=? AND channel=?",
        (model["model"],skill,channel),
    ).fetchone()
    return model,metrics(row,model) if row else None


def report(conn,body,role):
    model=load(conn,integer(body,"model",minimum=1))
    data=conn.execute("SELECT * FROM cohort_coefficients WHERE model=? ORDER BY skill,channel",(model["model"],))
    evaluations=[metrics(row,model) for row in data]
    return {**dict(model),"cohorts":evaluations,"supported":sum(item["supported"] for item in evaluations)}


def publish(conn,body,role):
    model=load(conn,integer(body,"model",minimum=1))
    clock=stamp(body)
    require(model["state"]=="draft","Only a draft model can deploy",code="frozen_model")
    require(clock>=model["built"],"Publish time predates model fitting",code="publish_clock")
    evaluation=report(conn,body,role)
    require(evaluation["supported"]>0,"No sufficiently observed cohorts in this cut",code="immature_model")
    previous=active(conn,model["region"])
    if previous:
        old_sample=labels.selected(conn,previous["sample"])
        fresh_sample=labels.selected(conn,model["sample"])
        require(fresh_sample["as_of"]>=old_sample["as_of"],"Cannot replace a model with older traffic",code="sample_regression")
        conn.execute("UPDATE repair_models SET state='retired' WHERE model=?",(previous["model"],))
    conn.execute("UPDATE repair_models SET state='active',signed=? WHERE model=?",(clock,model["model"]))
    return report(conn,body,role)


def forecast(conn,body,role):
    region=text(body,"region")
    skill=text(body,"skill")
    channel=one_of(body,"channel",schedule.CHANNELS)
    model,estimate=predict(conn,region,skill,channel)
    state="ready" if estimate and estimate["supported"] else "insufficient_data"
    return {
        "state":state,"region":region,"skill":skill,"channel":channel,
        "model":model["model"] if model else None,"sample":model["sample"] if model else None,
        "estimate":estimate,
    }



def deployed(conn,body,role):
    region=text(body,"region")
    model=active(conn,region)
    if model is None:
        return {"region":region,"active":None,"sample":None}
    sample=labels.selected(conn,model["sample"])
    return {
        "region":region,"active":model["model"],"sample":model["sample"],
        "signed":model["signed"],"observed_as_of":sample["as_of"],
        "window":sample["window"],"membership":sample["digest"],
    }


def compare(conn,body,role):
    first=report(conn,{"model":integer(body,"from_model",minimum=1)},role)
    second=report(conn,{"model":integer(body,"to_model",minimum=1)},role)
    require(first["region"]==second["region"],"Model regions differ",code="model_region")
    old={(row["skill"],row["channel"]):row for row in first["cohorts"]}
    new={(row["skill"],row["channel"]):row for row in second["cohorts"]}
    changes=[]
    for skill,channel in sorted(old.keys() & new.keys()):
        one,two=old[skill,channel],new[skill,channel]
        changes.append({
            "skill":skill,"channel":channel,"prior_views":one["views"],"next_views":two["views"],
            "ctr_shift":round(two["ctr"]["mean"]-one["ctr"]["mean"],6),
            "cvr_shift":round(two["cvr"]["mean"]-one["cvr"]["mean"],6),
            "previous_support":one["supported"],"current_support":two["supported"],
        })
    return {"region":first["region"],"from":first["model"],"to":second["model"],"cohorts":changes}
