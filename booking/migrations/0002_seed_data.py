from django.db import migrations


SERVICES = [
    # Always included — main
    ('Airport Pickup / Drop-off',              'main',          'Primary airport transfer service.', 0),
    ('Transportation / Logistics',             'main',          'Local transport and logistics support.', 1),
    ('Accommodation (Short-term)',             'accommodation', 'Short-term housing assistance.', 2),
    ('Accommodation (Long-term)',              'accommodation', 'Long-term housing. Requires arrival date at least 2 months ahead.', 3),

    # Free services (always included)
    ('Intro to Government Programs',           'free',          'Overview of key government programs available to newcomers.', 10),
    ('Info on Food Banks',                     'free',          'Information on local food bank locations and access.', 11),

    # Complementary services (Driving Test lives here — it counts toward
    # "all complementary services" on the Executive tier)
    ('Settlement Assistance',                  'complementary', 'Help with settlement paperwork and processes.', 20),
    ('SIN Registration / Service Canada',      'complementary', 'Assistance with Social Insurance Number registration.', 21),
    ('Medicare / Service NB',                  'complementary', 'Help enrolling in provincial health coverage.', 22),
    ('SIM Card Registration',                  'complementary', 'Assistance setting up a local SIM card.', 23),
    ('Bank Account Opening',                   'complementary', 'Guidance on opening a Canadian bank account.', 24),
    ('Info on Bus Routes',                     'complementary', 'Local transit routes and schedules overview.', 25),
    ('Info on Insurance Requirements',         'complementary', 'Overview of mandatory and optional insurance.', 26),
    ('Community Networking (WhatsApp Groups)', 'complementary', 'Connect with local community groups.', 27),
    ('CooP Prep',                              'complementary', 'Co-op placement preparation support.', 28),
    ('Driving Test Info & Booking',            'complementary', 'Information and booking assistance for driving tests.', 29),

    # TBD services
    ('Job Search Info',                        'tbd', 'Resources and guidance for finding employment.', 40),
    ('Resume Review',                          'tbd', 'Professional review of your resume.', 41),
    ('Job Search Optimization',                'tbd', 'Strategies to improve your job search.', 42),
    ('Job Fair Info & Coaching',               'tbd', 'Guidance on job fairs and how to prepare.', 43),
    ('Career Path Tailoring & Coaching',       'tbd', 'Personalised career coaching sessions.', 44),
    ('Investment Guide',                       'tbd', 'Introduction to investment options in Canada.', 45),
    ('Property Ownership Info',                'tbd', 'Overview of buying property in Canada.', 46),
    ('Intro to Financial Advisors',            'tbd', 'Connecting with licensed financial advisors.', 47),
    ('School Guide',                           'tbd', 'Information on schools and enrolment.', 48),
    ('Timely Course Registration',             'tbd', 'Assistance with course registration deadlines.', 49),
    ('Coaching Slide on Prep / Presentation',  'tbd', 'Presentation and preparation coaching.', 50),

    # Meal
    ('Nigerian Meal Menu', 'meal', 'Traditional Nigerian meal selection.', 60),
    ('Breakfast / Dinner', 'meal', 'Standard breakfast or dinner service.', 61),

    # City tour
    ('City Tour / Sight-seeing',  'city_tour', 'Guided tour of the city and key attractions.', 70),
    ('Grocery Mart Visit',        'city_tour', 'Guided visit to local grocery stores.', 71),
    ('Worship Centres',           'city_tour', 'Tour of local places of worship.', 72),
    ('Tourist Sites',             'city_tour', 'Visit to popular tourist attractions.', 73),
    ('Educational Institutions',  'city_tour', 'Tour of colleges, universities, and schools.', 74),
    ('Thrift Stores',             'city_tour', 'Visit to thrift and second-hand stores.', 75),
    ('Fun Sites',                 'city_tour', 'Entertainment and leisure destinations.', 76),
]

# tier -> (name, badge_label, starts_from, description, comp_limit, includes_meal, includes_city_tour, features)
# features: [(text, emphasis), ...] — first 3 render as "always visible", rest are expandable.
PACKAGES = {
    'essential': (
        'Essential', 'Starter', 20,
        'Airport pickup + free services + 2 complementary services of your choice. Add a meal or accommodation.',
        2, False, False,
        [
            ('Accommodation (short or long-term)', ''),
            ('Airport pickup & drop-off', ''),
            ('Info on Food Banks', ''),
            ('Intro to Government Programs', ''),
            ('Meal add-on available', ''),
            ('2 complementary services of your choice', 'comp'),
        ],
    ),
    'luxury': (
        'Luxury', 'Most Popular', 60,
        'Everything in Essential plus 4 complementary services and 1 complimentary meal.',
        4, True, False,
        [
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
        ],
    ),
    'premium': (
        'Executive', 'All-Inclusive', 100,
        'Everything in Luxury plus all complementary services and 1 city tour/sight-seeing.',
        None, True, True,
        [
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
        ],
    ),
}


def seed(apps, schema_editor):
    Package = apps.get_model('booking', 'Package')
    Service = apps.get_model('booking', 'Service')
    PackageFeature = apps.get_model('booking', 'PackageFeature')

    for name, category, description, order in SERVICES:
        Service.objects.create(name=name, category=category, description=description, order=order)

    for tier, (name, badge, starts_from, description, comp_limit, includes_meal, includes_tour, features) in PACKAGES.items():
        pkg = Package.objects.create(
            name=name, tier=tier, description=description,
            comp_limit=comp_limit, includes_meal=includes_meal, includes_city_tour=includes_tour,
            badge_label=badge, starts_from=starts_from,
        )
        for i, (text, emphasis) in enumerate(features):
            PackageFeature.objects.create(package=pkg, text=text, emphasis=emphasis, order=i)


def unseed(apps, schema_editor):
    Package = apps.get_model('booking', 'Package')
    Service = apps.get_model('booking', 'Service')
    Package.objects.all().delete()
    Service.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
