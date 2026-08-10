from django.db import migrations


def rename_forward(apps, schema_editor):
    Package = apps.get_model('booking', 'Package')
    Package.objects.filter(tier='premium').update(name='Executive')


def rename_backward(apps, schema_editor):
    Package = apps.get_model('booking', 'Package')
    Package.objects.filter(tier='premium').update(name='Premium')


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0022_alter_package_tier'),
    ]

    operations = [
        migrations.RunPython(rename_forward, rename_backward),
    ]
