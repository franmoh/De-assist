from django.urls import path
from . import views

urlpatterns = [
    path('profile/', views.Profile_view, name='Profile'),
    path('profile/upload-photo/', views.upload_photo, name='upload_photo'),
]
