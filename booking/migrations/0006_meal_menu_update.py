from django.db import migrations

# Replaces the 0005 placeholder menu with the requested split:
#   - Nigerian menu: exactly 3 dishes the client picks from
#   - Canadian menu: the #1 item from each of McDonald's, KFC, and Tim Hortons
#     (McDonald's Big Mac and KFC Original Recipe are each chain's best-selling
#     item; Tim Hortons doesn't have one single "meal" item, so its two 2025
#     Canada-wide top sellers — Double Double coffee and Apple Fritter — are
#     paired into one combo entry).
OLD_NAMES = [
    'Jollof Rice & Chicken', 'Pounded Yam & Egusi Soup', 'Suya Platter',
    'Moin Moin & Fried Plantain', 'Continental Breakfast', 'Home-style Dinner Plate',
]

MEALS = [
    ('Jollof Rice',                       'Classic Nigerian jollof rice.', 10.00, 60),
    ('White Rice & Stew',                 'White rice served with rich Nigerian tomato stew.', 10.00, 61),
    ('Egusi Soup',                        'Traditional melon-seed (egusi) soup, served with a swallow.', 12.00, 62),
    ("McDonald's Big Mac Meal",           "McDonald's all-time Canadian favourite — Big Mac with fries and a drink.", 10.99, 63),
    ('KFC Original Recipe Chicken',       "KFC's signature fried chicken, made with their blend of 11 herbs and spices.", 11.99, 64),
    ('Tim Hortons Double Double & Apple Fritter', "Canada's top coffee order paired with 2025's favourite donut.", 6.49, 65),
]


def seed_menu(apps, schema_editor):
    Service = apps.get_model('booking', 'Service')
    Service.objects.filter(category='meal', name__in=OLD_NAMES).delete()
    for name, description, price, order in MEALS:
        Service.objects.update_or_create(
            name=name, category='meal',
            defaults={'description': description, 'price': price, 'order': order},
        )


def unseed_menu(apps, schema_editor):
    Service = apps.get_model('booking', 'Service')
    Service.objects.filter(category='meal', name__in=[m[0] for m in MEALS]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0005_meal_menu'),
    ]

    operations = [
        migrations.RunPython(seed_menu, unseed_menu),
    ]
