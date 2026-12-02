from django import template

register = template.Library()


@register.filter
def who(user, default="—"):
    """How a person is shown everywhere: full name, else email, else username."""
    if not user:
        return default
    return (user.get_full_name() or "").strip() or user.email or user.username or default
