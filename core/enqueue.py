import logging

logger = logging.getLogger(__name__)


def safe_enqueue(task, *args) -> bool:
    """Queue a Celery task without letting a broker outage fail the request.

    The database row is already committed; if the broker is down we log it and the sweeper
    re-enqueues the work later, so the API stays available and nothing is lost."""
    try:
        task.delay(*args)
        return True
    except Exception:
        logger.exception(
            "enqueue failed; sweeper will retry", extra={"ctx": {"task": task.name, "args": list(args)}}
        )
        return False
