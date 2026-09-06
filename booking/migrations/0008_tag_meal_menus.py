from django.db import migrations

NIGERIAN = ['Jollof Rice', 'White Rice & Stew', 'Egusi Soup']
CANADIAN = [
    "McDonald's Big Mac Meal",
    'KFC Original Recipe Chicken',
    'Tim Hortons Double Double & Apple Fritter',
]


def tag_menus(apps, schema_editor):
    Service = apps.get_model('booking', 'Service')
    Service.objects.filter(category='meal', name__in=NIGERIAN).update(menu_tag='Nigerian Menu')
    Service.objects.filter(category='meal', name__in=CANADIAN).update(menu_tag='Canadian Menu')


def untag_menus(apps, schema_editor):
    Service = apps.get_model('booking', 'Service')
    Service.objects.filter(category='meal', name__in=NIGERIAN + CANADIAN).update(menu_tag='')


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0007_service_menu_tag'),
    ]

    operations = [
        migrations.RunPython(tag_menus, untag_menus),
    ]
