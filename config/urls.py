from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path
from apps.accounts.views import home, signup
from apps.competitive_analysis import product_views
from apps.competitive_analysis.views import menu_profit_preview
from apps.activity.views import track_event

urlpatterns = [
    path("signup/", signup, name="product-signup"),
    path("login/", auth_views.LoginView.as_view(template_name="product/login.html", next_page="product-workspace"), name="product-login"),
    path("logout/", auth_views.LogoutView.as_view(next_page="home"), name="product-logout"),
    path("app/", product_views.workspace, name="product-workspace"),
    path("app/example/", product_views.example, name="product-example"),

    path("staff/research/", include("apps.competitive_analysis.urls")),
    path("tools/restaurant-competitive-analysis/", product_views.example, name="product-demo"),
    path("tools/menu-profit/", menu_profit_preview, name="menu-profit-preview"),
    path("", home, name="home"),
    path("events/track/", track_event, name="track-event"),
    path("admin/", admin.site.urls),
]
