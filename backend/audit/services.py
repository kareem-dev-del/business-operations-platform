from .models import AuditEvent


def record_event(*, action, entity_type, entity_id, summary, actor=None, metadata=None):
    """Append a business event; callers should use this inside their transaction."""
    return AuditEvent.objects.create(
        actor=actor,
        actor_username=actor.get_username() if actor else "system",
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        summary=summary,
        metadata=metadata or {},
    )
