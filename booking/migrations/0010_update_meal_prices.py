from decimal import Decimal

from django.db import migrations

# name -> (new price, previous price)
PRICES = {
    'Jollof Rice':       (Decimal('15.00'), Decimal('10.00')),
    'White Rice & Stew': (Decimal('15.00'), Decimal('10.00')),
    'Egusi Soup':        (Decimal('25.00'), Decimal('12.00')),
}


def set_prices(apps, schema_editor):
    Service = apps.get_model('booking', 'Service')
    for name, (new, _old) in PRICES.items():
        Service.objects.filter(category='meal', name=name).update(price=new)


def restore_prices(apps, schema_editor):
    Service = apps.get_model('booking', 'Service')
    for name, (_new, old) in PRICES.items():
        Service.objects.filter(category='meal', name=name).update(price=old)


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0009_accommodation_menu'),
    ]

    operations = [
        migrations.RunPython(set_prices, restore_prices),
    ]
