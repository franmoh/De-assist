from django.urls import path
from . import views

urlpatterns = [
    path('',                          views.queue_view,     name='queue'),
    path('confirm/<int:booking_id>/', views.confirm_payment, name='confirm_payment'),
    path('assign/<int:booking_id>/',  views.assign_agent,   name='assign_agent'),
    path('create-agent/',             views.create_agent,      name='create_agent'),
    path('complete/<int:appt_id>/',   views.complete_appointment, name='complete_appointment'),
]
