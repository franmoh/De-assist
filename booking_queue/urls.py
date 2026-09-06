from django.urls import path
from . import views

urlpatterns = [
    path('',                          views.queue_view,       name='queue'),
    path('search/',                   views.queue_search,     name='queue_search'),
    path('agent/<int:agent_id>/',     views.agent_card,       name='agent_card'),
    path('client/<int:user_id>/',     views.client_profile_card, name='client_profile_card'),
    path('agent/<int:agent_id>/client/', views.client_agent_card, name='client_agent_card'),
    path('confirm/<int:booking_id>/', views.confirm_payment, name='confirm_payment'),
    path('dispute/<int:booking_id>/', views.dispute_payment, name='dispute_payment'),
    path('assign/<int:booking_id>/',  views.assign_agent,   name='assign_agent'),
    path('manage-users/',             views.create_user,        name='create_user'),
    path('booking-log/<int:booking_id>/', views.booking_change_log, name='booking_change_log'),
    path('manage-users/toggle/<int:user_id>/',         views.toggle_user_active,  name='toggle_user_active'),
    path('manage-users/toggle-confirm/<int:user_id>/', views.toggle_user_confirm, name='toggle_user_confirm'),
    path('manage-users/promote-staff/<int:user_id>/',        views.promote_to_staff,         name='promote_to_staff'),
    path('manage-users/promote-staff-confirm/<int:user_id>/', views.promote_to_staff_confirm, name='promote_to_staff_confirm'),
    path('manage-users/promote-agent/<int:user_id>/',        views.promote_to_agent,         name='promote_to_agent'),
    path('manage-users/promote-agent-confirm/<int:user_id>/', views.promote_to_agent_confirm, name='promote_to_agent_confirm'),
    path('manage-users/search/',                       views.manage_users_search, name='manage_users_search'),
    path('self-assign/<int:booking_id>/',     views.self_assign,          name='self_assign'),
    path('approve-request/<int:appt_id>/',   views.approve_request,      name='approve_request'),
    path('confirm-assignment/<int:appt_id>/', views.confirm_assignment,   name='confirm_assignment'),
    path('complete/<int:appt_id>/',          views.complete_appointment, name='complete_appointment'),
    path('earnings/',                        views.earnings_view,        name='earnings'),
]
