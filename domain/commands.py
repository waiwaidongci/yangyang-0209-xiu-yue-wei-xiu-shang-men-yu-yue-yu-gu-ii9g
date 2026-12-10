"""Expose the business operations through the CLI and authenticated JSON transport."""
from domain import schedule, touches, labels, models, offers

ALL = ("viewer", "operator", "admin")
TEAM = ("operator", "admin")
ADMIN = ("admin",)

OPERATIONS = {
    'register-slot': (schedule.create, TEAM),
    'slot-status': (schedule.status, ALL),
    'change-slot': (schedule.revise, ADMIN),
    'district-calendar': (schedule.calendar, ALL),
    'reserve-repair-time': (schedule.book, TEAM),
    'void-repair-time': (schedule.cancel, TEAM),
    'record-impression': (touches.log_view, TEAM),
    'record-touch-action': (touches.log_action, TEAM),
    'touch-history': (touches.history, TEAM),
    'late-touch-events': (touches.observability, TEAM),
    'slot-touch-activity': (touches.activity, TEAM),
    'freeze-attribution': (labels.freeze, TEAM),
    'attribution-cut': (labels.inspect, TEAM),
    'compare-attribution': (labels.compare, TEAM),
    'fit-forecast': (models.fit, TEAM),
    'publish-forecast': (models.publish, ADMIN),
    'forecast-model': (models.report, TEAM),
    'cohort-forecast': (models.forecast, ALL),
    'find-slot-traffic': (offers.compare_slots, ALL),
    'plan-slot-traffic': (offers.plan, TEAM),
    'verify-traffic-ticket': (offers.check, TEAM),
    'ack-traffic-ticket': (offers.acknowledge, TEAM),
    'move-repair-time': (schedule.transfer, TEAM),
    'callback-delay-summary': (touches.callback_summary, TEAM),
    'awaiting-appointment': (touches.pending_clicks, TEAM),
    'deployed-forecast': (models.deployed, ALL),
    'forecast-delta': (models.compare, TEAM),
    'slot-traffic-register': (offers.register, TEAM),
}

NO_REPLAY = frozenset(OPERATIONS)

worker_once = offers.expire
