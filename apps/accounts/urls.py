from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views
from .ratelimit import rate_limit
from .forms import ResetRequestForm, ResetSetPasswordForm

urlpatterns = [
    path("login/", rate_limit("login", 15, 600)(views.AppLoginView.as_view()), name="login"),
    path("signup/", rate_limit("signup", 8, 3600)(views.signup), name="signup"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password-reset/", rate_limit("reset", 6, 3600)(auth_views.PasswordResetView.as_view(
        template_name="auth/password_reset.html", form_class=ResetRequestForm,
        success_url=reverse_lazy("password-reset-sent"))), name="password-reset"),
    path("password-reset/sent/", views.password_reset_sent, name="password-reset-sent"),
    path("password-reset/<uidb64>/<token>/", auth_views.PasswordResetConfirmView.as_view(
        template_name="auth/password_reset_confirm.html", form_class=ResetSetPasswordForm,
        success_url=reverse_lazy("password-reset-done")), name="password-reset-confirm"),
    path("password-reset/done/", views.password_reset_done, name="password-reset-done"),
]
