"""Staff-only prospect workspace previews."""

from .services import can_preview_prospects, preview_restaurant_for_user


class StaffPreviewMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and can_preview_prospects(user):
            restaurant_id = request.session.get("staff_preview_restaurant_id")
            if restaurant_id:
                restaurant = preview_restaurant_for_user(
                    user,
                    restaurant_id,
                    include_customer=bool(request.session.get("staff_preview_include_customer")),
                )
                if restaurant is None:
                    request.session.pop("staff_preview_restaurant_id", None)
                    request.session.pop("staff_preview_include_customer", None)
                else:
                    user._staff_preview_restaurant = restaurant
        return self.get_response(request)
