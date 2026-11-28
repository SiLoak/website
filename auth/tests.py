from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import AuthToken, GoogleIdentity, UserProfile
from .views import OAUTH_SESSION_KEY

User = get_user_model()

OAUTH_SETTINGS = dict(
    GOOGLE_OAUTH_CLIENT_ID="test-client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="test-client-secret",
    GOOGLE_OAUTH_REDIRECT_URI="http://testserver/auth/google/callback/",
)


def _make_user(email="user@example.com", phone="", active=True):
    user = User.objects.create_user(
        username=email.split("@")[0],
        email=email,
        password=None,
    )
    user.is_active = active
    user.set_unusable_password()
    user.save()
    UserProfile.objects.update_or_create(user=user, defaults={"phone_number": phone})
    return user


@override_settings(**OAUTH_SETTINGS)
class GoogleLoginViewTests(TestCase):
    def test_redirects_to_google_authorization_endpoint(self):
        response = self.client.get(reverse("google_login"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("accounts.google.com", response.url)

    def test_safe_next_is_stored_in_session(self):
        self.client.get(reverse("google_login"), {"next": "/waste/new/"})
        pending = self.client.session[OAUTH_SESSION_KEY]
        self.assertEqual(next(iter(pending.values()))["next"], "/waste/new/")

    def test_unsafe_next_is_dropped_from_session(self):
        self.client.get(reverse("google_login"), {"next": "https://attacker.example/"})
        pending = self.client.session[OAUTH_SESSION_KEY]
        self.assertEqual(next(iter(pending.values()))["next"], "")

    def test_authenticated_user_with_phone_is_redirected_to_dashboard(self):
        user = _make_user(phone="+628123456789")
        self.client.force_login(user)
        response = self.client.get(reverse("google_login"))
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)

    def test_authenticated_user_without_phone_is_redirected_to_complete_profile(self):
        user = _make_user()
        self.client.force_login(user)
        response = self.client.get(reverse("google_login"))
        self.assertRedirects(response, reverse("complete_profile"), fetch_redirect_response=False)

    def test_post_method_not_allowed(self):
        response = self.client.post(reverse("google_login"))
        self.assertEqual(response.status_code, 405)

    @override_settings(GOOGLE_OAUTH_CLIENT_ID="", GOOGLE_OAUTH_CLIENT_SECRET="", GOOGLE_OAUTH_REDIRECT_URI="")
    def test_missing_oauth_config_redirects_to_auth_page(self):
        response = self.client.get(reverse("google_login"))
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_pending_states_capped_at_max(self):
        from auth.views import MAX_PENDING_STATES
        for _ in range(MAX_PENDING_STATES + 3):
            self.client.get(reverse("google_login"))
        pending = self.client.session[OAUTH_SESSION_KEY]
        self.assertLessEqual(len(pending), MAX_PENDING_STATES)


@override_settings(**OAUTH_SETTINGS)
class GoogleCallbackViewTests(TestCase):
    def _set_session_state(self, state, nonce, next_url="", verifier="test-verifier"):
        session = self.client.session
        session[OAUTH_SESSION_KEY] = {
            state: {"nonce": nonce, "verifier": verifier, "next": next_url}
        }
        session.save()

    def _do_callback(self, state="s", nonce="n", next_url="", claims_override=None, error_param=None, no_code=False):
        self._set_session_state(state, nonce, next_url)
        claims = {
            "sub": "google-subject-123",
            "email": "oauth-user@example.com",
            "email_verified": True,
            "name": "OAuth User",
            "nonce": nonce,
        }
        if claims_override:
            claims.update(claims_override)

        token_response = Mock()
        token_response.json.return_value = {"id_token": "verified-test-token"}

        params = {"state": state}
        if error_param:
            params["error"] = error_param
        elif not no_code:
            params["code"] = "test-code"

        with (
            patch("auth.views.requests.post", return_value=token_response),
            patch("auth.views.id_token.verify_oauth2_token", return_value=claims),
            patch("auth.views.GoogleRequest"),
        ):
            return self.client.get(reverse("google_callback"), params)

    def test_new_user_without_phone_redirects_to_complete_profile(self):
        response = self._do_callback(next_url="/waste/new/")
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("complete_profile"), response.url)
        self.assertTrue(self.client.session.get("_auth_user_id"))

    def test_new_user_complete_profile_url_preserves_safe_next(self):
        response = self._do_callback(next_url="/waste/new/")
        self.assertIn("next=%2Fwaste%2Fnew%2F", response.url)

    def test_new_user_complete_profile_url_with_unsafe_next_still_goes_to_complete_profile(self):
        response = self._do_callback(next_url="https://attacker.example/")
        self.assertIn(reverse("complete_profile"), response.url)
        self.assertTrue(self.client.session.get("_auth_user_id"))

    def test_existing_user_with_phone_redirects_to_safe_next(self):
        user = _make_user(email="oauth-user@example.com", phone="+628123456789")
        GoogleIdentity.objects.create(user=user, subject="google-subject-123")
        response = self._do_callback(next_url="/waste/new/")
        self.assertRedirects(response, "/waste/new/", fetch_redirect_response=False)

    def test_existing_user_with_phone_and_unsafe_next_redirects_to_dashboard(self):
        user = _make_user(email="oauth-user@example.com", phone="+628123456789")
        GoogleIdentity.objects.create(user=user, subject="google-subject-123")
        response = self._do_callback(next_url="https://attacker.example/")
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)

    def test_missing_state_redirects_to_auth_page(self):
        response = self.client.get(reverse("google_callback"), {"code": "test-code"})
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_unknown_state_redirects_to_auth_page(self):
        self._set_session_state("real-state", "n")
        response = self.client.get(reverse("google_callback"), {"state": "wrong-state", "code": "x"})
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_error_param_redirects_to_auth_page(self):
        response = self._do_callback(error_param="access_denied")
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_missing_code_redirects_to_auth_page(self):
        response = self._do_callback(no_code=True)
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_nonce_mismatch_redirects_to_auth_page(self):
        self._set_session_state("s", "correct-nonce")
        claims = {
            "sub": "google-subject-123",
            "email": "oauth-user@example.com",
            "email_verified": True,
            "name": "OAuth User",
            "nonce": "wrong-nonce",
        }
        token_response = Mock()
        token_response.json.return_value = {"id_token": "t"}
        with (
            patch("auth.views.requests.post", return_value=token_response),
            patch("auth.views.id_token.verify_oauth2_token", return_value=claims),
            patch("auth.views.GoogleRequest"),
        ):
            response = self.client.get(reverse("google_callback"), {"state": "s", "code": "c"})
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_unverified_email_redirects_to_auth_page(self):
        response = self._do_callback(claims_override={"email_verified": False})
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_missing_email_redirects_to_auth_page(self):
        response = self._do_callback(claims_override={"email": ""})
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_missing_sub_redirects_to_auth_page(self):
        response = self._do_callback(claims_override={"sub": ""})
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_token_exchange_failure_redirects_to_auth_page(self):
        import requests as req
        self._set_session_state("s", "n")
        with patch("auth.views.requests.post", side_effect=req.RequestException("timeout")):
            response = self.client.get(reverse("google_callback"), {"state": "s", "code": "c"})
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_inactive_user_is_rejected(self):
        user = _make_user(email="oauth-user@example.com", active=False)
        GoogleIdentity.objects.create(user=user, subject="google-subject-123")
        response = self._do_callback()
        self.assertFalse(self.client.session.get("_auth_user_id"))
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_duplicate_email_value_error_redirects_to_auth_page(self):
        with patch("auth.views._get_or_create_user", side_effect=ValueError):
            response = self._do_callback()
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_integrity_error_with_recoverable_identity_logs_in(self):
        user = _make_user(email="oauth-user@example.com", phone="+628123456789")
        identity = GoogleIdentity.objects.create(user=user, subject="google-subject-123")
        with patch("auth.views._get_or_create_user", side_effect=IntegrityError):
            response = self._do_callback()
        self.assertTrue(self.client.session.get("_auth_user_id"))
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)

    def test_integrity_error_without_identity_redirects_to_auth_page(self):
        with patch("auth.views._get_or_create_user", side_effect=IntegrityError):
            response = self._do_callback()
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_authenticated_user_is_redirected_to_dashboard(self):
        user = _make_user(phone="+628123456789")
        self.client.force_login(user)
        response = self.client.get(reverse("google_callback"), {"state": "s", "code": "c"})
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)

    def test_state_is_consumed_from_session_after_use(self):
        self._do_callback(state="consume-me", nonce="n")
        pending = self.client.session.get(OAUTH_SESSION_KEY, {})
        self.assertNotIn("consume-me", pending)

    @override_settings(GOOGLE_OAUTH_CLIENT_ID="", GOOGLE_OAUTH_CLIENT_SECRET="", GOOGLE_OAUTH_REDIRECT_URI="")
    def test_missing_oauth_config_redirects_to_auth_page(self):
        response = self.client.get(reverse("google_callback"), {"state": "s", "code": "c"})
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_picture_url_updated_on_returning_user(self):
        user = _make_user(email="oauth-user@example.com", phone="+628123456789")
        identity = GoogleIdentity.objects.create(user=user, subject="google-subject-123", picture_url="http://old.example/pic.jpg")
        self._do_callback(claims_override={"picture": "http://new.example/pic.jpg"})
        identity.refresh_from_db()
        self.assertEqual(identity.picture_url, "http://new.example/pic.jpg")

    def test_post_method_not_allowed(self):
        response = self.client.post(reverse("google_callback"))
        self.assertEqual(response.status_code, 405)


class AuthPageViewTests(TestCase):
    def test_anonymous_user_sees_login_page(self):
        response = self.client.get(reverse("auth_page"))
        self.assertEqual(response.status_code, 200)

    def test_safe_next_is_passed_to_template(self):
        response = self.client.get(reverse("auth_page"), {"next": "/waste/new/"})
        self.assertEqual(response.context["next_url"], "/waste/new/")

    def test_unsafe_next_is_dropped_from_template(self):
        response = self.client.get(reverse("auth_page"), {"next": "https://attacker.example/"})
        self.assertEqual(response.context["next_url"], "")

    def test_authenticated_user_with_phone_redirected_to_dashboard(self):
        user = _make_user(phone="+628123456789")
        self.client.force_login(user)
        response = self.client.get(reverse("auth_page"))
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)

    def test_authenticated_user_without_phone_redirected_to_complete_profile(self):
        user = _make_user()
        self.client.force_login(user)
        response = self.client.get(reverse("auth_page"))
        self.assertRedirects(response, reverse("complete_profile"), fetch_redirect_response=False)


class CompleteProfileViewTests(TestCase):
    def test_unauthenticated_redirects_to_auth_page(self):
        response = self.client.get(reverse("complete_profile"))
        self.assertRedirects(response, reverse("auth_page"), fetch_redirect_response=False)

    def test_user_with_phone_redirected_to_dashboard(self):
        user = _make_user(phone="+628123456789")
        self.client.force_login(user)
        response = self.client.get(reverse("complete_profile"))
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)

    def test_get_renders_form(self):
        user = _make_user()
        self.client.force_login(user)
        response = self.client.get(reverse("complete_profile"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("form", response.context)

    def test_valid_post_saves_phone_and_redirects(self):
        user = _make_user()
        self.client.force_login(user)
        response = self.client.post(reverse("complete_profile"), {"phone_number": "+628123456789", "next": ""})
        self.assertEqual(response.status_code, 302)
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.phone_number, "+628123456789")

    def test_valid_post_with_safe_next_redirects_there(self):
        user = _make_user()
        self.client.force_login(user)
        response = self.client.post(reverse("complete_profile"), {"phone_number": "+628123456789", "next": "/waste/new/"})
        self.assertRedirects(response, "/waste/new/", fetch_redirect_response=False)

    def test_valid_post_with_unsafe_next_redirects_to_dashboard(self):
        user = _make_user()
        self.client.force_login(user)
        response = self.client.post(reverse("complete_profile"), {"phone_number": "+628123456789", "next": "https://attacker.example/"})
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)

    def test_invalid_phone_rerenders_form(self):
        user = _make_user()
        self.client.force_login(user)
        response = self.client.post(reverse("complete_profile"), {"phone_number": "abc", "next": ""})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)


class LogoutViewTests(TestCase):
    def test_post_logs_out_and_redirects(self):
        user = _make_user(phone="+628123456789")
        self.client.force_login(user)
        self.assertTrue(self.client.session.get("_auth_user_id"))
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("landing_page"), fetch_redirect_response=False)
        self.assertFalse(self.client.session.get("_auth_user_id"))

    def test_get_does_not_log_out(self):
        user = _make_user(phone="+628123456789")
        self.client.force_login(user)
        response = self.client.get(reverse("logout"))
        self.assertRedirects(response, reverse("landing_page"), fetch_redirect_response=False)
        self.assertTrue(self.client.session.get("_auth_user_id"))


class PhoneOnboardingFormTests(TestCase):
    def _get_form(self, phone):
        from .forms import PhoneOnboardingForm
        return PhoneOnboardingForm(data={"phone_number": phone})

    def test_valid_international_phone(self):
        self.assertTrue(self._get_form("+628123456789").is_valid())

    def test_valid_local_phone(self):
        self.assertTrue(self._get_form("08123456789").is_valid())

    def test_invalid_too_short(self):
        self.assertFalse(self._get_form("1234567").is_valid())

    def test_invalid_letters(self):
        self.assertFalse(self._get_form("abcdefghij").is_valid())

    def test_invalid_too_long(self):
        self.assertFalse(self._get_form("+62" + "1" * 16).is_valid())


class ApiMeTests(TestCase):
    def test_anonymous_returns_401(self):
        response = self.client.get(reverse("api_me"))
        self.assertEqual(response.status_code, 401)
        self.assertIn("detail", response.json())

    def test_authenticated_giver_without_phone(self):
        user = _make_user(email="giver@example.com")
        user.first_name = "Budi"
        user.save(update_fields=["first_name"])
        self.client.force_login(user)
        response = self.client.get(reverse("api_me"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["id"], user.id)
        self.assertEqual(data["email"], "giver@example.com")
        self.assertEqual(data["first_name"], "Budi")
        self.assertEqual(data["role"], "giver")
        self.assertTrue(data["needs_phone"])
        self.assertEqual(data["phone_number"], "")

    def test_collector_role(self):
        user = _make_user(email="collector@example.com")
        collector_group, _ = Group.objects.get_or_create(name="Collector")
        user.groups.add(collector_group)
        self.client.force_login(user)
        response = self.client.get(reverse("api_me"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["role"], "collector")

    def test_user_with_phone_does_not_need_phone(self):
        user = _make_user(email="phone@example.com", phone="+628123")
        self.client.force_login(user)
        response = self.client.get(reverse("api_me"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["needs_phone"])
        self.assertEqual(data["phone_number"], "+628123")


@override_settings(**OAUTH_SETTINGS)
class ApiTokenTests(TestCase):
    def _post_token(self, claims_override=None, side_effect=None):
        claims = {
            "sub": "google-mobile-sub-1",
            "email": "mobile@example.com",
            "email_verified": True,
            "given_name": "Siti",
            "family_name": "Rahma",
            "picture": "https://example.com/pic.jpg",
        }
        if claims_override:
            claims.update(claims_override)

        verify_kwargs = {"side_effect": side_effect} if side_effect else {"return_value": claims}
        with (
            patch("auth.views.id_token.verify_oauth2_token", **verify_kwargs),
            patch("auth.views.GoogleRequest"),
        ):
            return self.client.post(
                reverse("api_token"),
                data={"id_token": "valid-google-id-token"},
                content_type="application/json",
            )

    def test_valid_id_token_returns_token_and_user(self):
        response = self._post_token()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        token = data["token"]
        self.assertEqual(len(token), 64)
        self.assertRegex(token, r"^[0-9a-f]{64}$")
        self.assertTrue(AuthToken.objects.filter(key=token).exists())
        user_data = data["user"]
        self.assertEqual(user_data["email"], "mobile@example.com")
        self.assertEqual(user_data["first_name"], "Siti")
        self.assertEqual(user_data["last_name"], "Rahma")
        self.assertEqual(user_data["picture_url"], "https://example.com/pic.jpg")
        self.assertEqual(user_data["role"], "giver")
        self.assertTrue(user_data["needs_phone"])

    def test_invalid_id_token_returns_400(self):
        response = self._post_token(side_effect=ValueError("invalid token"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("detail", response.json())

    def test_unverified_email_returns_400(self):
        response = self._post_token(claims_override={"email_verified": False})
        self.assertEqual(response.status_code, 400)
        self.assertIn("detail", response.json())

    def test_malformed_json_returns_400(self):
        response = self.client.post(
            reverse("api_token"),
            data="{not-json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("detail", response.json())

    def test_get_method_not_allowed(self):
        response = self.client.get(reverse("api_token"))
        self.assertEqual(response.status_code, 405)


class ApiMeBearerTests(TestCase):
    def test_valid_bearer_returns_200_and_user_payload(self):
        user = _make_user(email="bearer@example.com", phone="+628123456789")
        user.first_name = "Andi"
        user.save(update_fields=["first_name"])
        token = AuthToken.objects.create(user=user, key="a" * 64)
        response = self.client.get(
            reverse("api_me"),
            HTTP_AUTHORIZATION=f"Bearer {token.key}",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["id"], user.id)
        self.assertEqual(data["email"], "bearer@example.com")
        self.assertEqual(data["first_name"], "Andi")
        self.assertEqual(data["phone_number"], "+628123456789")
        self.assertFalse(data["needs_phone"])
        self.assertEqual(data["role"], "giver")

    def test_invalid_bearer_returns_401(self):
        user = _make_user(email="session@example.com")
        self.client.force_login(user)
        response = self.client.get(
            reverse("api_me"),
            HTTP_AUTHORIZATION="Bearer invalid-token",
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("detail", response.json())


class ApiPhoneTests(TestCase):
    def test_valid_phone_persists_and_returns_needs_phone_false(self):
        user = _make_user(email="onboard@example.com")
        token = AuthToken.objects.create(user=user, key="b" * 64)
        response = self.client.post(
            reverse("api_phone"),
            data={"phone_number": "+628123456789"},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token.key}",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["needs_phone"])
        self.assertEqual(data["phone_number"], "+628123456789")
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.phone_number, "+628123456789")

    def test_invalid_phone_returns_400(self):
        user = _make_user(email="badphone@example.com")
        token = AuthToken.objects.create(user=user, key="c" * 64)
        response = self.client.post(
            reverse("api_phone"),
            data={"phone_number": "abc"},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token.key}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("errors", response.json())

    def test_missing_bearer_returns_401(self):
        response = self.client.post(
            reverse("api_phone"),
            data={"phone_number": "+628123456789"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("detail", response.json())


class ApiLogoutTests(TestCase):
    def test_logout_deletes_token_and_subsequent_me_returns_401(self):
        user = _make_user(email="logout@example.com")
        token = AuthToken.objects.create(user=user, key="d" * 64)
        response = self.client.post(
            reverse("api_logout"),
            HTTP_AUTHORIZATION=f"Bearer {token.key}",
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.assertFalse(AuthToken.objects.filter(key=token.key).exists())

        me_response = self.client.get(
            reverse("api_me"),
            HTTP_AUTHORIZATION=f"Bearer {token.key}",
        )
        self.assertEqual(me_response.status_code, 401)


class ApiProfileTests(TestCase):
    def test_valid_profile_updates_user_and_phone(self):
        user = _make_user(email="profile@example.com")
        token = AuthToken.objects.create(user=user, key="e" * 64)
        response = self.client.post(
            reverse("api_profile"),
            data={
                "first_name": "Budi",
                "last_name": "Santoso",
                "phone_number": "+628123456789",
            },
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token.key}",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["first_name"], "Budi")
        self.assertEqual(data["last_name"], "Santoso")
        self.assertEqual(data["phone_number"], "+628123456789")
        self.assertFalse(data["needs_phone"])
        user.refresh_from_db()
        user.profile.refresh_from_db()
        self.assertEqual(user.first_name, "Budi")
        self.assertEqual(user.last_name, "Santoso")
        self.assertEqual(user.profile.phone_number, "+628123456789")

    def test_invalid_profile_returns_400(self):
        user = _make_user(email="badprofile@example.com")
        token = AuthToken.objects.create(user=user, key="f" * 64)
        response = self.client.post(
            reverse("api_profile"),
            data={
                "first_name": "",
                "last_name": "Santoso",
                "phone_number": "abc",
            },
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token.key}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("errors", response.json())

    def test_missing_bearer_returns_401(self):
        response = self.client.post(
            reverse("api_profile"),
            data={
                "first_name": "Budi",
                "last_name": "Santoso",
                "phone_number": "+628123456789",
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("detail", response.json())
