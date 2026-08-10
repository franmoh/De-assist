from django.db import migrations


# tier -> (badge_label, starts_from, [(text, emphasis), ...])
# First 3 lines render as "always visible"; the rest are inside the expandable section.
PACKAGE_DATA = {
    'essential': ('Starter', 20, [
        ('Accommodation (short or long-term)', ''),
        ('Airport pickup & drop-off', ''),
        ('Info on Food Banks', ''),
        ('Intro to Government Programs', ''),
        ('Meal add-on available', ''),
        ('2 complementary services of your choice', 'comp'),
    ]),
    'luxury': ('Most Popular', 60, [
        ('Accommodation (short or long-term)', ''),
        ('Airport pickup & drop-off', ''),
        ('Bank Account Opening', ''),
        ('Community Networking (WhatsApp)', ''),
        ('Info on Bus Routes', ''),
        ('Info on Food Banks', ''),
        ('Info on Insurance Requirements', ''),
        ('Intro to Government Programs', ''),
        ('Medicare / Service NB', ''),
        ('Settlement Assistance', ''),
        ('SIM Card Registration', ''),
        ('SIN Registration / Service Canada', ''),
        ('1 complimentary meal', 'meal'),
        ('4 complementary services of your choice', 'comp'),
    ]),
    'premium': ('All-Inclusive', 100, [
        ('Accommodation (short or long-term)', ''),
        ('Airport pickup & drop-off', ''),
        ('All complementary services', 'comp'),
        ('Bank Account Opening', ''),
        ('Community Networking (WhatsApp)', ''),
        ('CooP Prep', ''),
        ('Driving Test Info & Booking', ''),
        ('Info on Bus Routes', ''),
        ('Info on Food Banks', ''),
        ('Info on Insurance Requirements', ''),
        ('Intro to Government Programs', ''),
        ('Medicare / Service NB', ''),
        ('Settlement Assistance', ''),
        ('SIM Card Registration', ''),
        ('SIN Registration / Service Canada', ''),
        ('1 complimentary meal', 'meal'),
        ('1-hour city tour & sight-seeing', 'tour'),
    ]),
}


def seed_features(apps, schema_editor):
    Package = apps.get_model('booking', 'Package')
    PackageFeature = apps.get_model('booking', 'PackageFeature')

    for tier, (badge, starts_from, lines) in PACKAGE_DATA.items():
        try:
            pkg = Package.objects.get(tier=tier)
        except Package.DoesNotExist:
            continue
        pkg.badge_label = badge
        pkg.starts_from = starts_from
        pkg.save(update_fields=['badge_label', 'starts_from'])

        pkg.features.all().delete()
        for i, (text, emphasis) in enumerate(lines):
            PackageFeature.objects.create(
                package=pkg, text=text, emphasis=emphasis, order=i,
            )


def unseed_features(apps, schema_editor):
    PackageFeature = apps.get_model('booking', 'PackageFeature')
    PackageFeature.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0020_package_badge_label_package_starts_from_and_more'),
    ]

    operations = [
        migrations.RunPython(seed_features, unseed_features),
    ]
