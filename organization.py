"""Cooperative roles in one trusted local workspace, not user authentication."""

ROLES = ("personal", "research", "engineering")


def require(role, *allowed):
    if role not in allowed:
        raise ValueError("requires --role " + " or ".join(allowed))


def authorize(role, action, owner, managed):
    # Original standalone cards can still be used without a role.
    if not managed and role is None:
        return
    if action in {"start", "submit"}:
        require(role, owner)
    elif action in {"block", "note"}:
        require(role, "personal", owner)
    else:
        require(role, "personal")
