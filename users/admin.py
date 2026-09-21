from django.contrib import admin
from .models import Profile, Agent, LoginAttempt

# Register your models here.
admin.site.register(Profile)
admin.site.register(Agent)
admin.site.register(LoginAttempt)  # delete a row to unlock an account early
