from django import template

from apps.workspace import data_check
from apps.workspace.services import primary_restaurant

register = template.Library()


@register.inclusion_tag("workspace/_data_check_tool.html", takes_context=True)
def tool_data_check(context, tool_key):
    """The same data check as on the overview tile, at the top of a tool page: what this tool reads and what is still missing."""
    request = context.get("request")
    restaurant = primary_restaurant(request.user) if request is not None and request.user.is_authenticated and not context.get("no_thumbs") else None
    if restaurant is None:
        return {"check": None}
    return {"check": data_check.for_tool(data_check.checks(restaurant), tool_key)}
