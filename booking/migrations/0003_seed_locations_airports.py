from django.db import migrations


# Pulled from the original PostgreSQL DB (booking_location / booking_airport)
# before the MySQL/MariaDB migration — these tables were never re-seeded then.
LOCATIONS = [
    (1, 'New Brunswick', 'Fredericton', 'NB'),
    (2, 'New Brunswick', 'Saint John', 'NB'),
    (3, 'New Brunswick', 'Moncton', 'NB'),
]

# (id, airports_code, airports_name, province_code_id) — province_code_id
# references the Location id of the matching city above.
AIRPORTS = [
    (2, 'YFC', 'Fredericton International Airport', 1),
    (3, 'YSJ', 'Saint John Airport', 2),
    (5, 'YQM', 'Greater Moncton Romeo LeBlanc International Airport', 3),
]


def seed(apps, schema_editor):
    Location = apps.get_model('booking', 'Location')
    Airport = apps.get_model('booking', 'Airport')

    for loc_id, province, city, province_code in LOCATIONS:
        Location.objects.update_or_create(
            id=loc_id,
            defaults={'province': province, 'city': city, 'province_code': province_code},
        )

    for air_id, code, name, loc_id in AIRPORTS:
        Airport.objects.update_or_create(
            id=air_id,
            defaults={'airports_code': code, 'airports_name': name, 'province_code_id': loc_id},
        )


def unseed(apps, schema_editor):
    Location = apps.get_model('booking', 'Location')
    Airport = apps.get_model('booking', 'Airport')
    Airport.objects.filter(id__in=[a[0] for a in AIRPORTS]).delete()
    Location.objects.filter(id__in=[l[0] for l in LOCATIONS]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0002_seed_data'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
