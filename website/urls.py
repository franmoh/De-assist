# from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from users.views import short_redirect
# from . import admin as website_admin

urlpatterns = [
    path('',           include('index.urls')),
    path('s/<str:code>/', short_redirect, name='short_redirect'),
    path('users/',     include('users.urls')),
    path('booking/',   include('booking.urls')),
    path('appointment/', include('appointment.urls')),
    path('payment/',    include('payment.urls')),
    path('staff/queue/', include('booking_queue.urls')),
    path('inquiry/',    include('inquiry.urls')),
    # Django admin disabled (2026-08) — re-enable by uncommenting this line and the
    # imports above. Manage Users (booking_queue) now handles staff/agent creation.
    # path('admin/',     admin.site.urls),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
