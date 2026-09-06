from django.db import migrations

# Real accommodation options, card-style like the meal menu, segmented by term
# (Short-Term / Long-Term). The client's pick still drives Booking.accommodation_type
# (short/long/none) for the existing long-term-date business rule — see booking.html.
# Names are just the unit type (no term prefix) since the group header already
# shows the term; short vs. long term is distinguished by menu_tag, not name.
UNIT_TYPES = [
    ('Studio Apartment (Condo)',       'A compact, self-contained unit — kitchen, bathroom, and living space in one.'),
    ('Single Room with Shared Space',  'Your own private room, sharing the kitchen and common areas with others.'),
    ('2 or 3 Bedroom Apartment',       'A larger apartment suited to families or those sharing with roommates.'),
]

ACCOMMODATIONS = [
    (name, 'Short-term stay. ' + desc, 'Short-Term')
    for name, desc in UNIT_TYPES
] + [
    (name, 'Long-term lease. ' + desc, 'Long-Term')
    for name, desc in UNIT_TYPES
]

# These two were seeded in 0002 as generic placeholders — never actually
# selectable in the booking form (accommodation was a plain short/long
# dropdown until now), so they're orphaned data. Replaced by the real options.
OLD_GENERIC_NAMES = ['Accommodation (Short-term)', 'Accommodation (Long-term)']


def seed(apps, schema_editor):
    Service = apps.get_model('booking', 'Service')
    Service.objects.filter(category='accommodation', name__in=OLD_GENERIC_NAMES).delete()
    base_order = 80
    for i, (name, description, menu_tag) in enumerate(ACCOMMODATIONS):
        Service.objects.update_or_create(
            name=name, category='accommodation', menu_tag=menu_tag,
            defaults={'description': description, 'order': base_order + i},
        )


def unseed(apps, schema_editor):
    Service = apps.get_model('booking', 'Service')
    Service.objects.filter(category='accommodation', menu_tag__in=['Short-Term', 'Long-Term']).delete()
    for i, name in enumerate(OLD_GENERIC_NAMES):
        Service.objects.get_or_create(
            name=name, category='accommodation',
            defaults={'description': 'Housing assistance.', 'order': 2 + i},
        )


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0008_tag_meal_menus'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
