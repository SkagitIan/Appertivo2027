"""One place to report a failure we deliberately do not let break the request or job.
Logs it, and sends it to Sentry when Sentry is on. Never raises."""
import logging

logger = logging.getLogger("appertivo.errors")


def report_error(error, where, **context):
    """Record a swallowed exception. `where` names the step (for example "price_check.start_matching"); context values are short, non-sensitive ids."""
    try:
        logger.exception("%s failed: %s", where, error)
        import sentry_sdk

        with sentry_sdk.new_scope() as scope:
            scope.set_tag("step", where)
            for key, value in context.items():
                scope.set_tag(key, str(value)[:100])
            sentry_sdk.capture_exception(error)
    except Exception:  # reporting must never be the thing that fails
        pass
