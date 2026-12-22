"""Staff-only prospect workspace previews.

The middleware validates the session selection against the narrow preview
allowlist before attaching it to the request user. Existing owner pages can
then keep using ``primary_restaurant`` while every write is blocked by the
owner/staff access decorators during preview mode.
"""

from .services import preview_restaurant_for_user


class StaffPreviewMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and user.is_staff:
            restaurant_id = request.session.get("staff_preview_restaurant_id")
            if restaurant_id:
                restaurant = preview_restaurant_for_user(user, restaurant_id)
                if restaurant is None:
                    request.session.pop("staff_preview_restaurant_id", None)
                else:
                    user._staff_preview_restaurant = restaurant
        return self.get_response(request)
