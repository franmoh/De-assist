from django.db import migrations


def backfill(apps, schema_editor):
    Payment = apps.get_model('payment', 'Payment')
    for p in Payment.objects.filter(invoice_number__isnull=True).only('pk', 'date_time'):
        Payment.objects.filter(pk=p.pk).update(invoice_number=f"INV-{p.date_time.year}-{p.pk:05d}")


class Migration(migrations.Migration):

    dependencies = [
        ('payment', '0003_payment_invoice_number'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
