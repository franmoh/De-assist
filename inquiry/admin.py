from django.contrib import admin
from .models import Inquiry


@admin.register(Inquiry)
class InquiryAdmin(admin.ModelAdmin):
    list_display   = ('id', 'first_name', 'last_name', 'email', 'subject', 'status', 'created_at', 'handled_by')
    list_filter    = ('status', 'subject')
    list_editable  = ('status',)
    search_fields  = ('first_name', 'last_name', 'email', 'message')
    ordering       = ('-created_at',)
    readonly_fields = ('created_at', 'updated_at')
