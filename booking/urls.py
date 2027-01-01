from django.urls import path
from . import quote, views

urlpatterns = [
    path('', views.booking, name='booking'),
    path('cancel/<int:booking_id>/', views.cancel_booking, name='cancel_booking'),
    path('distance/', views.distance_check, name='distance_check'),
    path('address-suggest/', views.address_suggest, name='address_suggest'),
    path('quote/', quote.quote, name='quote'),
    path('quote-suggest/', quote.suggest, name='quote_suggest'),
]
