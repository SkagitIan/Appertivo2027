from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views
from .forms import ResetRequestForm, ResetSetPasswordForm

urlpatterns = [
    path("login/", views.AppLoginView.as_view(), name="login"),
    path("signup/", views.signup, name="signup"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password-reset/", auth_views.PasswordResetView.as_view(
        template_name="auth/password_reset.html", form_class=ResetRequestForm,
        success_url=reverse_lazy("password-reset-sent")), name="password-reset"),
    path("password-reset/sent/", views.password_reset_sent, name="password-reset-sent"),
    path("password-reset/<uidb64>/<token>/", auth_views.PasswordResetConfirmView.as_view(
        template_name="auth/password_reset_confirm.html", form_class=ResetSetPasswordForm,
        success_url=reverse_lazy("password-reset-done")), name="password-reset-confirm"),
    path("password-reset/done/", views.password_reset_done, name="password-reset-done"),
]
