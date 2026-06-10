from django.urls import path
from . import views

urlpatterns = [
    path('submit-proof/<int:payment_id>/', views.submit_proof, name='submit_proof'),
]
