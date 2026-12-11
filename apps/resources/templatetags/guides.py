from django import template

from apps.resources.content import for_tag

register = template.Library()


@register.inclusion_tag("resources/_guides.html")
def guides(tag, title="Guides", limit=3):
    """The resource-center articles carrying a tag, for a product page. Renders nothing when there are none."""
    return {"articles": for_tag(tag, limit), "title": title, "tag": tag}
