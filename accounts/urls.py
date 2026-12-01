from django.urls import path

from . import api

urlpatterns = [
    path("signup", api.signup),
    path("login", api.login),
]
