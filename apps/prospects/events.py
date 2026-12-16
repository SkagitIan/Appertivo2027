"""First-party funnel events for prospects.

Keep this module deliberately boring. It gives the staff console a useful
activity trail without collecting visitor identity or arbitrary browser data.
"""

from .models import ProspectEvent


def record(prospect, event_type, *, source="", metadata=None):
    return ProspectEvent.objects.create(
        prospect=prospect,
        event_type=event_type,
        source=(source or "")[:32],
        metadata=metadata or {},
    )
