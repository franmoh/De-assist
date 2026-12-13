import random
import string

from django.db import migrations


def _new_code(Appointment):
    # Same format as appointment.models.generate_secret_code(): 4 digits + 2 letters, shuffled.
    while True:
        chars = random.choices(string.digits, k=4) + random.choices(string.ascii_uppercase, k=2)
        random.shuffle(chars)
        code = ''.join(chars)
        if not Appointment.objects.filter(secret_code=code).exists():
            return code


def backfill(apps, schema_editor):
    """Give every active (Confirmed) appointment that has no pickup code one.
    'Requested' appointments are skipped on purpose — they get a code when staff
    approve them — and Completed/Cancelled ones no longer need it."""
    Appointment = apps.get_model('appointment', 'Appointment')
    for appt in Appointment.objects.filter(appointment_status='Confirmed', secret_code=''):
        Appointment.objects.filter(pk=appt.pk).update(secret_code=_new_code(Appointment))


class Migration(migrations.Migration):

    dependencies = [
        ('appointment', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
