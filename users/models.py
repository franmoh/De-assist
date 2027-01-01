from django.db import models
from django.contrib.auth.models import User

class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    profile_picture = models.ImageField(upload_to='profile_pictures/', blank=True, null=True)
    date_of_birth = models.DateField(blank=True, null=True)
    phone_number = models.CharField(max_length=20, blank=True, null=True)
    whatsapp_number = models.CharField(max_length=20, blank=True, null=True)
    country = models.CharField(max_length=100, blank=True, null=True)
    email_verified = models.BooleanField(default=False)

    def __str__(self):
        return f"Profile for {self.user.first_name} {self.user.last_name}"
    
class Agent(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    agent_id = models.CharField(max_length=30, unique=True)
    agent_photo = models.ImageField(upload_to='agent_photos/', blank=True, null=True)
    agent_address = models.CharField(max_length=100)
    license_number = models.CharField(max_length=30, unique=True)
    license_type = models.CharField(max_length=30)
    license_issuing_authority = models.CharField(max_length=50)
    license_issuing_date = models.DateField()
    license_expiry_date = models.DateField()
    license_status = models.CharField(max_length=20)
    license_document = models.FileField(upload_to='license_documents/', blank=True, null=True)
    contact_number = models.CharField(max_length=15)
    emergency_contact_person = models.CharField(max_length=15)

    def __str__(self):
        return f"Agent {self.agent_id} - {self.user.first_name} {self.user.last_name}"


class ShortLink(models.Model):
    """Self-hosted URL shortener — used as a fallback when a long link (e.g. the
    email-verification link) doesn't render well as a clickable button in some
    email clients, so a short, easy-to-retype URL can be shown alongside it."""
    code = models.CharField(max_length=12, unique=True, db_index=True)
    target_url = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.code} -> {self.target_url[:60]}"


class LoginAttempt(models.Model):
    """Failed-sign-in counter per email address. After too many wrong passwords the
    address is locked out for a while (see core.login_throttle). Keyed by the typed
    email, not the User, so unknown addresses behave exactly like real ones."""
    email = models.CharField(max_length=254, unique=True)
    failed_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.email}: {self.failed_count} failed" + (" (locked)" if self.locked_until else "")


class RateHit(models.Model):
    """One counted request against a rate limit (see core.ratelimit). The key is a hash of
    the action and the IP / email / user; rows older than the window are deleted."""
    key = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['key', 'created_at'])]
