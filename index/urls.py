from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("settlement/", views.settlement, name="settlement"),
    path("seniors/", views.seniors, name="seniors"),
    path("about/", views.about, name="about"),
    path("signup/", views.signup, name="signup"),
    path("login/", views.login, name="login"),
    path("logout/",        views.logout,        name="logout"),
    path("dismiss-toast/", views.dismiss_toast, name="dismiss_toast"),
]