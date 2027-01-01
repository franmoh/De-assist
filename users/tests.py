from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from core import ratelimit
from users.models import Profile, RateHit

HX = {'HTTP_HX_REQUEST': 'true'}
LIMITED = b'Please wait 10 minutes'


@override_settings(RECAPTCHA_SITE_KEY='', RECAPTCHA_SECRET_KEY='', CLIENT_IP_HEADER='HTTP_X_REAL_IP',
                   SECURE_SSL_REDIRECT=False)
class RateLimitTests(TestCase):
    def setUp(self):
        patcher = mock.patch('core.emails.send_password_reset_email')
        self.reset_mail = patcher.start()
        self.addCleanup(patcher.stop)
        for i in range(12):
            u = User.objects.create_user(f'u{i}@example.com', f'u{i}@example.com', 'Right-Pass1!')
            Profile.objects.create(user=u)

    def forgot(self, email, ip):
        return self.client.post('/forgot-password/', {'email': email}, HTTP_X_REAL_IP=ip, **HX)

    def test_rotating_proxies_cannot_flood_one_email(self):
        for i in range(10):
            self.forgot('u0@example.com', f'10.0.0.{i}')
        self.assertEqual(self.reset_mail.call_count, 3)

    def test_one_ip_cannot_walk_many_emails(self):
        for i in range(10):
            self.forgot(f'u{i}@example.com', '10.0.0.1')
        self.assertEqual(self.reset_mail.call_count, 5)

    def test_limit_clears_after_ten_minutes(self):
        for _ in range(4):
            self.forgot('u0@example.com', '10.0.0.1')
        RateHit.objects.update(created_at=timezone.now() - timedelta(minutes=11))
        self.forgot('u0@example.com', '10.0.0.1')
        self.assertEqual(self.reset_mail.call_count, 4)

    def test_password_spraying_from_one_ip_is_stopped(self):
        replies = [self.client.post('/login/', {'email': f'u{i}@example.com', 'password': 'Guess-123!'},
                                    HTTP_X_REAL_IP='10.0.0.9', **HX).content for i in range(12)]
        self.assertEqual([LIMITED in r for r in replies], [False] * 10 + [True] * 2)
        # even a correct password is refused from that address, but others can still sign in
        blocked = self.client.post('/login/', {'email': 'u11@example.com', 'password': 'Right-Pass1!'},
                                   HTTP_X_REAL_IP='10.0.0.9', **HX)
        self.assertIn(LIMITED, blocked.content)
        ok = self.client.post('/login/', {'email': 'u11@example.com', 'password': 'Right-Pass1!'},
                              HTTP_X_REAL_IP='10.0.0.10', **HX)
        self.assertIn('HX-Redirect', ok)

    def test_signup_is_limited_per_ip(self):
        with mock.patch('core.emails.send_welcome_email'):
            for i in range(6):
                self.client.post('/signup/', {'first_name': 'A', 'last_name': 'B', 'email': f'new{i}@example.com',
                                              'password': 'Right-Pass1!', 'password2': 'Right-Pass1!'},
                                 HTTP_X_REAL_IP='10.0.0.2', **HX)
        self.assertEqual(User.objects.filter(email__startswith='new').count(), 3)

    def test_resend_needs_post_and_is_limited(self):
        self.client.force_login(User.objects.get(email='u1@example.com'))
        with mock.patch('core.emails.send_verification_email') as send:
            self.client.get('/resend-verification/')
            self.assertEqual(send.call_count, 0)
            for _ in range(5):
                self.client.post('/resend-verification/')
        self.assertEqual(send.call_count, 2)

    def test_email_step_is_limited_per_email(self):
        replies = [self.client.post('/login/email/', {'email': 'u2@example.com'}, HTTP_X_REAL_IP=f'10.1.0.{i}', **HX).content
                   for i in range(7)]
        self.assertEqual([LIMITED in r for r in replies], [False] * 5 + [True] * 2)

    def test_keys_are_hashed(self):
        self.forgot('u0@example.com', '10.0.0.1')
        self.assertTrue(all(len(h.key) == 64 and '@' not in h.key for h in RateHit.objects.all()))

    @override_settings(CLIENT_IP_HEADER='')
    def test_without_a_proxy_a_forged_header_is_ignored(self):
        request = type('R', (), {'META': {'HTTP_X_REAL_IP': '6.6.6.6', 'HTTP_X_FORWARDED_FOR': '7.7.7.7',
                                          'REMOTE_ADDR': '1.2.3.4'}})()
        with mock.patch.dict('os.environ', {}, clear=True):
            self.assertEqual(ratelimit.client_ip(request), '1.2.3.4')
        with mock.patch.dict('os.environ', {'PYTHONANYWHERE_DOMAIN': 'pythonanywhere.com'}):
            self.assertEqual(ratelimit.client_ip(request), '6.6.6.6')
