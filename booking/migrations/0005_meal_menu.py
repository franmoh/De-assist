from django.db import migrations

# Replaces the two generic placeholder meal entries with a real menu: named
# dishes, a description, and an informational price (meals aren't billed
# separately — pricing is purely distance-based — this is just shown on the
# menu card so clients know roughly what they're picking).
OLD_MEAL_NAMES = ['Nigerian Meal Menu', 'Breakfast / Dinner']

MEALS = [
    ('Jollof Rice & Chicken',        'Smoky, spiced jollof rice served with grilled or fried chicken.', 12.00, 60),
    ('Pounded Yam & Egusi Soup',     'Pounded yam served with a rich melon-seed (egusi) soup.', 14.00, 61),
    ('Suya Platter',                 'Spicy grilled skewered beef — a popular Nigerian street food.', 10.00, 62),
    ('Moin Moin & Fried Plantain',   'Steamed bean pudding paired with sweet fried plantain.', 8.00, 63),
    ('Continental Breakfast',        'Coffee, pastries, fresh fruit, and eggs to start the day.', 8.00, 64),
    ('Home-style Dinner Plate',      'A hearty dinner with your choice of protein, starch, and vegetables.', 12.00, 65),
]


def seed_menu(apps, schema_editor):
    Service = apps.get_model('booking', 'Service')
    Service.objects.filter(category='meal', name__in=OLD_MEAL_NAMES).delete()
    for name, description, price, order in MEALS:
        Service.objects.update_or_create(
            name=name, category='meal',
            defaults={'description': description, 'price': price, 'order': order},
        )


def unseed_menu(apps, schema_editor):
    Service = apps.get_model('booking', 'Service')
    Service.objects.filter(category='meal', name__in=[m[0] for m in MEALS]).delete()
    for i, name in enumerate(OLD_MEAL_NAMES):
        Service.objects.get_or_create(
            name=name, category='meal',
            defaults={'description': 'Meal service.', 'order': 60 + i},
        )


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0004_service_price'),
    ]

    operations = [
        migrations.RunPython(seed_menu, unseed_menu),
    ]
