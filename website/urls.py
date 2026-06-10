from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from . import admin as website_admin

urlpatterns = [
    path('',           include('index.urls')),
    path('users/',     include('users.urls')),
    path('booking/',   include('booking.urls')),
    path('appointment/', include('appointment.urls')),
    path('payment/',    include('payment.urls')),
    path('staff/queue/', include('booking_queue.urls')),
    path('inquiry/',    include('inquiry.urls')),
    path('admin/',     admin.site.urls),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
