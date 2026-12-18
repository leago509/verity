import os

from celery import Celery

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

celery_app = Celery("verity", broker=REDIS_URL, include=["app.tasks"])
celery_app.conf.update(
    task_acks_late=True,  # a job is only removed from the queue once it finished
    worker_prefetch_multiplier=1,  # long AI jobs: take one at a time
    task_track_started=True,
    # Redis hands a job out again if it is not finished within this time, which would process a
    # long meeting twice. The default is 1 hour. The cost: after a hard crash (power cut), the
    # interrupted job is only retried once this time has passed.
    broker_transport_options={"visibility_timeout": int(os.environ.get("JOB_TIMEOUT_SECONDS", "14400"))},
)

# Google Meet: poll for missed recordings and keep push subscriptions alive.
celery_app.conf.beat_schedule = {
    "reconcile-google-meet": {"task": "reconcile_google_meet", "schedule": 600.0},
    "renew-google-subscriptions": {"task": "renew_google_subscriptions", "schedule": 3600.0},
}
