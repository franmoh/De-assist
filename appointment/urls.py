from django.urls import path

from . import views

urlpatterns = [
    path("", views.appointment, name="appointment"),
    path("dashboard/", views.agent_dashboard, name="agent_dashboard"),
]