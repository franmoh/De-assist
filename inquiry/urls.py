from django.urls import path
from . import views

urlpatterns = [
    path('submit/',              views.submit_inquiry,  name='submit_inquiry'),
    path('staff/',               views.inquiry_queue,   name='inquiry_queue'),
    path('staff/update/<int:inquiry_id>/', views.update_inquiry, name='update_inquiry'),
]
