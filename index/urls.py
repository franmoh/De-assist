from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("settlement/", views.settlement, name="settlement"),
    # Seniors page disabled (2026) — it was just a "coming soon" placeholder.
    # Re-enable by uncommenting this line and the matching links in
    # templates/includes/navbar.html and templates/includes/footer.html.
    # path("seniors/", views.seniors, name="seniors"),
    path("about/", views.about, name="about"),
    path("signup/details/", views.signup_details, name="signup_details"),
    path("signup/", views.signup, name="signup"),
    path("login/email/", views.login_email, name="login_email"),
    path("login/", views.login, name="login"),
    path("forgot-password/", views.forgot_password, name="forgot_password"),
    path("reset-password/<str:uidb64>/<str:token>/", views.reset_password_confirm, name="reset_password_confirm"),
    path("logout/",        views.logout,        name="logout"),
    path("dismiss-toast/", views.dismiss_toast, name="dismiss_toast"),
    path("verify-email/<str:uidb64>/<str:token>/", views.verify_email, name="verify_email"),
    path("resend-verification/", views.resend_verification, name="resend_verification"),
]