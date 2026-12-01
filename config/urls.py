from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from accounts import views as account_views
from booking import views as booking_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/", include("accounts.urls")),
    path("api/", include("booking.urls")),
    # pages
    path("", booking_views.event_list, name="event_list"),
    path("events/<int:event_id>/", booking_views.event_detail, name="event_detail"),
    path("me/", booking_views.my_bookings, name="my_bookings"),
    path("signup/", account_views.signup, name="signup"),
    path("login/", auth_views.LoginView.as_view(template_name="accounts/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
]
