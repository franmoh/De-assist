from django.contrib import admin
from django.urls import path, include
from . import admin as website_admin

urlpatterns = [
    path("", include("index.urls")),
    path("users/", include("users.urls")),
    path("booking/", include("booking.urls")),
    path("appointment/", include("appointment.urls")),
    path('admin/', admin.site.urls),
]