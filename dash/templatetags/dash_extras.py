import json
from functools import lru_cache
from pathlib import Path

from django import template
from django.conf import settings
from django.templatetags.static import static
from django.utils.html import format_html

register = template.Library()


@register.filter
def who(user, default="—"):
    """How a person is shown everywhere: full name, else email, else username."""
    if not user:
        return default
    return (user.get_full_name() or "").strip() or user.email or user.username or default


@lru_cache(maxsize=1)
def icon_names():
    return set(json.loads((Path(__file__).resolve().parent.parent / "static" / "dash" / "icon-names.json").read_text()))


@register.simple_tag
def icon(name, label="", cls=""):
    """Lucide line icon from the sprite: {% icon "play" %}, or {% icon "refresh-cw" label="Refresh" %} when
    the icon is the only thing that says what a control does."""
    if name not in icon_names():
        if settings.DEBUG:
            raise template.TemplateSyntaxError(f"Unknown icon {name!r}: add it to dash/static/dash/icons.svg")
        return ""
    href = f"{static('dash/icons.svg')}#i-{name}"
    if label:
        return format_html('<svg class="ic {}" role="img" aria-label="{}" focusable="false"><use href="{}"></use></svg>',
                           cls, label, href)
    return format_html('<svg class="ic {}" aria-hidden="true" focusable="false"><use href="{}"></use></svg>', cls, href)
