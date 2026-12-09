import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import resolve, reverse

from auth.models import AuthToken
from pickup.models import PickupRequest
from .models import CollectionPoint, Submission, SubmissionItem, WasteType


class WasteSubmissionFlowTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username="giver", email="giver@example.com", password="secret"
        )
        self.other_user = User.objects.create_user(
            username="other", email="other@example.com", password="secret"
        )
        self.waste_type = WasteType.objects.create(
            name="Kardus Uji", rate_per_kg=Decimal("5000.00")
        )
        self.point = CollectionPoint.objects.create(
            name="Depo Pasar Minggu Uji",
            address="Jl. Raya Pasar Minggu No. 14",
            operating_hours="08.00 - 16.00 WIB",
        )

    def submission_payload(self, estimated_weight="2.50"):
        return {
            "collection_point": str(self.point.pk),
            "items-TOTAL_FORMS": "1",
            "items-INITIAL_FORMS": "0",
            "items-MIN_NUM_FORMS": "1",
            "items-MAX_NUM_FORMS": "6",
            "items-0-waste_type": str(self.waste_type.pk),
            "items-0-estimated_weight": estimated_weight,
        }

    def make_submission(self, *, status=Submission.Status.PENDING):
        submission = Submission.objects.create(
            user=self.user, collection_point=self.point, status=status
        )
        item = SubmissionItem.objects.create(
            submission=submission,
            waste_type=self.waste_type,
            estimated_weight=Decimal("2.50"),
            unit_rate_snapshot=self.waste_type.rate_per_kg,
        )
        return submission, item

    def test_migration_seeds_template_catalog_and_collection_points(self):
        self.assertTrue(
            WasteType.objects.filter(
                name="Botol plastik (PET bening)", rate_per_kg=Decimal("8000.00")
            ).exists()
        )
        self.assertTrue(
            CollectionPoint.objects.filter(name="Bank Sampah Tebet Hijau").exists()
        )

    def test_anonymous_submission_redirects_to_login_with_return_path(self):
        response = self.client.get(reverse("waste:new"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/auth/?next=/waste/new/")

        login_page = self.client.get(response.url)
        self.assertEqual(login_page.status_code, 200)
        self.assertContains(
            login_page,
            "/auth/google/login/?next=/waste/new/",
        )

    def test_signed_in_user_can_open_form_and_create_submission(self):
        self.client.force_login(self.user)

        page = self.client.get(reverse("waste:new"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Kardus Uji — Rp 5.000/kg")
        self.assertContains(page, "Depo Pasar Minggu Uji — Jl. Raya Pasar Minggu No. 14")
        selected_point_id = page.context["form"]["collection_point"].value()
        selected_point = CollectionPoint.objects.get(pk=selected_point_id)
        self.assertIn("Pasar Minggu", selected_point.name)
        self.assertEqual(
            page.context["form"]["incentive_allocation"].value(),
            Submission.IncentiveAllocation.WALLET,
        )
        self.assertRedirects(
            self.client.get(reverse("waste:dropoff")),
            reverse("waste:new"),
        )

        response = self.client.post(
            reverse("waste:new"), self.submission_payload()
        )

        self.assertEqual(response.status_code, 302)
        submission = Submission.objects.get(user=self.user)
        self.assertRedirects(
            response,
            reverse("waste:detail", kwargs={"submission_id": submission.pk}),
        )
        item = submission.items.get()
        self.assertEqual(submission.status, Submission.Status.PENDING)
        self.assertEqual(item.estimated_weight, Decimal("2.50"))
        self.assertEqual(item.unit_rate_snapshot, Decimal("5000.00"))

    def test_donation_choice_is_saved_and_pickup_is_not_submitted_by_waste_flow(self):
        self.client.force_login(self.user)
        payload = self.submission_payload()
        payload["incentive_allocation"] = Submission.IncentiveAllocation.DONATION

        response = self.client.post(reverse("waste:new"), payload)

        self.assertEqual(response.status_code, 302)
        submission = Submission.objects.get(user=self.user)
        self.assertEqual(
            submission.incentive_allocation,
            Submission.IncentiveAllocation.DONATION,
        )

        pickup_payload = self.submission_payload()
        pickup_payload["delivery_method"] = "minta_dijemput"
        rejected_pickup = self.client.post(reverse("waste:new"), pickup_payload)
        self.assertEqual(rejected_pickup.status_code, 200)
        self.assertEqual(Submission.objects.filter(user=self.user).count(), 1)

    def test_pickup_choice_creates_pickup_from_shared_submission_form(self):
        self.client.force_login(self.user)
        payload = self.submission_payload()
        payload.update(
            {
                "delivery_method": "minta_dijemput",
                "pickup_address": "Jl. Mawar No. 12, Pasar Minggu",
                "address_detail": "Jl. Mawar No. 12, gerbang hijau",
                "contact_phone": "081234567890",
                "latitude": "",
                "longitude": "",
                "time_slot": "08:00-10:00",
                "pickup_date_option": "tomorrow",
                "custom_date": "",
            }
        )

        response = self.client.post(reverse("waste:new"), payload)

        pickup = PickupRequest.objects.get(giver=self.user)
        self.assertRedirects(
            response,
            reverse("pickup:show_pickup_detail", kwargs={"pickup_id": pickup.pk}),
        )
        self.assertEqual(pickup.status, PickupRequest.Status.PENDING)
        self.assertEqual(pickup.pickup_address, "Jl. Mawar No. 12, Pasar Minggu")
        self.assertEqual(pickup.address_detail, "Jl. Mawar No. 12, gerbang hijau")
        self.assertEqual(pickup.items.get().unit_rate_snapshot, self.waste_type.rate_per_kg)
        self.assertFalse(Submission.objects.filter(user=self.user).exists())

    def test_form_rejects_nonpositive_weights_duplicate_types_and_more_than_six_items(self):
        self.client.force_login(self.user)

        invalid_weight = self.client.post(
            reverse("waste:new"), self.submission_payload("0")
        )
        self.assertEqual(invalid_weight.status_code, 200)
        self.assertFalse(Submission.objects.exists())

        duplicate_payload = self.submission_payload()
        duplicate_payload.update(
            {
                "items-TOTAL_FORMS": "2",
                "items-1-waste_type": str(self.waste_type.pk),
                "items-1-estimated_weight": "1.00",
            }
        )
        duplicate = self.client.post(reverse("waste:new"), duplicate_payload)
        self.assertEqual(duplicate.status_code, 200)
        self.assertFalse(Submission.objects.exists())

        distinct_types = [self.waste_type]
        distinct_types.extend(
            WasteType.objects.create(name=f"Material {index}")
            for index in range(6)
        )
        too_many_payload = {
            "collection_point": str(self.point.pk),
            "items-TOTAL_FORMS": "7",
            "items-INITIAL_FORMS": "0",
            "items-MIN_NUM_FORMS": "1",
            "items-MAX_NUM_FORMS": "6",
        }
        for index, waste_type in enumerate(distinct_types):
            too_many_payload[f"items-{index}-waste_type"] = str(waste_type.pk)
            too_many_payload[f"items-{index}-estimated_weight"] = "1.00"
        too_many = self.client.post(reverse("waste:new"), too_many_payload)
        self.assertEqual(too_many.status_code, 200)
        self.assertFalse(Submission.objects.exists())

    def test_form_rejects_inactive_waste_types_and_collection_points(self):
        self.client.force_login(self.user)

        self.waste_type.is_active = False
        self.waste_type.save(update_fields=["is_active"])
        inactive_type = self.client.post(
            reverse("waste:new"), self.submission_payload()
        )
        self.assertEqual(inactive_type.status_code, 200)
        self.assertFalse(Submission.objects.exists())

        self.waste_type.is_active = True
        self.waste_type.save(update_fields=["is_active"])
        self.point.is_active = False
        self.point.save(update_fields=["is_active"])
        inactive_point = self.client.post(
            reverse("waste:new"), self.submission_payload()
        )
        self.assertEqual(inactive_point.status_code, 200)
        self.assertFalse(Submission.objects.exists())

    def test_owner_can_edit_pending_submission_and_cannot_access_another_users_detail(self):
        submission, item = self.make_submission()
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("waste:edit", kwargs={"submission_id": submission.pk}),
            {
                "collection_point": str(self.point.pk),
                "items-TOTAL_FORMS": "2",
                "items-INITIAL_FORMS": "1",
                "items-MIN_NUM_FORMS": "1",
                "items-MAX_NUM_FORMS": "6",
                "items-0-id": str(item.pk),
                "items-0-waste_type": str(self.waste_type.pk),
                "items-0-estimated_weight": "3.25",
                "items-1-waste_type": "",
                "items-1-estimated_weight": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.estimated_weight, Decimal("3.25"))

        other_client = self.client_class()
        other_client.force_login(self.other_user)
        denied = other_client.get(
            reverse("waste:detail", kwargs={"submission_id": submission.pk})
        )
        self.assertEqual(denied.status_code, 404)

    def test_pending_submission_can_be_canceled_but_verified_submission_is_locked(self):
        pending, _ = self.make_submission()
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("waste:cancel", kwargs={"submission_id": pending.pk})
        )
        self.assertEqual(response.status_code, 302)
        pending.refresh_from_db()
        self.assertEqual(pending.status, Submission.Status.CANCELED)
        self.assertIsNotNone(pending.canceled_at)

        verified, _ = self.make_submission(status=Submission.Status.VERIFIED)
        response = self.client.post(
            reverse("waste:cancel", kwargs={"submission_id": verified.pk})
        )
        self.assertEqual(response.status_code, 302)
        verified.refresh_from_db()
        self.assertEqual(verified.status, Submission.Status.VERIFIED)

        response = self.client.post(
            reverse("waste:edit", kwargs={"submission_id": verified.pk}),
            self.submission_payload("9.00"),
        )
        self.assertEqual(response.status_code, 302)
        verified.refresh_from_db()
        self.assertEqual(verified.items.get().estimated_weight, Decimal("2.50"))

    def test_history_and_detail_show_only_the_signed_in_users_submissions(self):
        submission, _ = self.make_submission()
        self.client.force_login(self.user)

        history = self.client.get(reverse("history"))
        self.assertRedirects(history, reverse("waste:submissions"))

        listing = self.client.get(reverse("waste:submissions"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, f"#{submission.pk}")
        self.assertContains(listing, "Depo Pasar Minggu")
        self.assertContains(listing, submission.get_status_display())

        detail = self.client.get(
            reverse("waste:detail", kwargs={"submission_id": submission.pk})
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Perkiraan: 2,50 kg")

    def test_admin_records_actual_weight_then_verifies_only_complete_submissions(self):
        User = get_user_model()
        staff = User.objects.create_superuser(
            username="staff", email="staff@example.com", password="secret"
        )
        weighed, item = self.make_submission()
        incomplete, _ = self.make_submission()
        self.client.force_login(staff)

        change_url = reverse("admin:waste_submission_change", args=[weighed.pk])
        change_page = self.client.get(change_url)
        self.assertEqual(change_page.status_code, 200)
        self.assertContains(change_page, 'name="items-0-actual_weight"')

        response = self.client.post(
            change_url,
            {
                "_save": "Save",
                "items-TOTAL_FORMS": "1",
                "items-INITIAL_FORMS": "1",
                "items-MIN_NUM_FORMS": "0",
                "items-MAX_NUM_FORMS": "1000",
                "items-0-id": str(item.pk),
                "items-0-submission": str(weighed.pk),
                "items-0-waste_type": str(self.waste_type.pk),
                "items-0-actual_weight": "2.25",
            },
        )
        self.assertEqual(response.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.actual_weight, Decimal("2.25"))

        response = self.client.post(
            reverse("admin:waste_submission_changelist"),
            {
                "action": "verify_submissions",
                "index": "0",
                "_selected_action": [str(weighed.pk), str(incomplete.pk)],
            },
        )
        self.assertEqual(response.status_code, 302)
        weighed.refresh_from_db()
        incomplete.refresh_from_db()
        self.assertEqual(weighed.status, Submission.Status.VERIFIED)
        self.assertEqual(weighed.verified_by, staff)
        self.assertEqual(incomplete.status, Submission.Status.PENDING)

        self.client.force_login(self.user)
        detail = self.client.get(
            reverse("waste:detail", kwargs={"submission_id": weighed.pk})
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Berat aktual")
        self.assertContains(detail, "2,25 kg")


class WasteApiTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username="api-giver", email="api-giver@example.com", password="secret"
        )
        self.other_user = User.objects.create_user(
            username="api-other", email="api-other@example.com", password="secret"
        )
        collector = User.objects.create_user(
            username="api-collector",
            email="api-collector@example.com",
            password="secret",
        )
        giver_group, _ = Group.objects.get_or_create(name="Giver")
        collector_group, _ = Group.objects.get_or_create(name="Collector")
        self.user.groups.set([giver_group])
        self.other_user.groups.set([giver_group])
        collector.groups.set([collector_group])
        self.collector = collector

        self.waste_type = WasteType.objects.create(
            name="Kardus API", rate_per_kg=Decimal("5000.00"), category="Kertas"
        )
        self.point = CollectionPoint.objects.create(
            name="Depo API",
            address="Jl. Raya Pasar Minggu No. 14",
            operating_hours="08.00 - 16.00 WIB",
            latitude=Decimal("-6.284000"),
            longitude=Decimal("106.845000"),
        )
        self.token = AuthToken.objects.create(user=self.user, key="giver-token")
        self.other_token = AuthToken.objects.create(
            user=self.other_user, key="other-token"
        )
        self.collector_token = AuthToken.objects.create(
            user=self.collector, key="collector-token"
        )

    def api(self, method, url, payload=None, token=None):
        return getattr(self.client, method)(
            url,
            data=json.dumps(payload) if payload is not None else None,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token or self.token.key}",
        )

    def draft(self, weight="2.50", waste_type=None, point=None):
        return {
            "collection_point": (point or self.point).pk,
            "incentive_allocation": "wallet",
            "items": [
                {
                    "waste_type": (waste_type or self.waste_type).pk,
                    "estimated_weight": weight,
                }
            ],
        }

    def test_api_routes_resolve_without_double_slash(self):
        cases = {
            "/api/v1/waste/types/": "waste_api:waste_type_list",
            f"/api/v1/waste/types/{self.waste_type.pk}/": "waste_api:waste_type_detail",
            "/api/v1/waste/submissions/": "waste_api:submission_list",
            "/api/v1/waste/submissions/history/": "waste_api:submission_history",
            "/api/v1/waste/submissions/1/": "waste_api:submission_detail",
        }
        for path, name in cases.items():
            with self.subTest(path=path):
                self.assertEqual(resolve(path).view_name, name)

    def test_requires_bearer_token(self):
        response = self.client.get(reverse("waste_api:submission_list"))
        self.assertEqual(response.status_code, 401)

    def test_type_list_exposes_rate_per_kg(self):
        response = self.api("get", reverse("waste_api:waste_type_list"))

        self.assertEqual(response.status_code, 200)
        entry = next(
            item
            for item in response.json()
            if item["id"] == self.waste_type.pk
        )
        self.assertEqual(
            entry,
            {
                "id": self.waste_type.pk,
                "name": "Kardus API",
                "category": "Kertas",
                "rate_per_kg": "5000.00",
                "is_active": True,
            },
        )

    def test_create_returns_mobile_contract_shape(self):
        response = self.api(
            "post", reverse("waste_api:submission_list"), self.draft()
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["status"], "pending")
        self.assertEqual(body["incentive_allocation"], "wallet")
        self.assertEqual(body["collection_point"]["name"], "Depo API")
        self.assertEqual(body["collection_point_id"], self.point.pk)
        self.assertEqual(body["estimated_weight"], "2.50")
        self.assertEqual(body["estimated_reward"], "12500.00")
        self.assertIsNone(body["actual_weight"])
        self.assertIsNone(body["actual_reward"])

        item = body["items"][0]
        self.assertEqual(item["waste_type"]["id"], self.waste_type.pk)
        self.assertEqual(item["waste_type"]["rate_per_kg"], "5000.00")
        self.assertEqual(item["waste_type_id"], self.waste_type.pk)
        self.assertEqual(item["estimated_weight"], "2.50")
        self.assertEqual(item["unit_rate_snapshot"], "5000.00")
        self.assertEqual(item["estimated_subtotal"], "12500.00")

    def test_submission_list_and_detail_are_scoped_to_owner(self):
        created = self.api(
            "post", reverse("waste_api:submission_list"), self.draft()
        ).json()
        detail_url = reverse(
            "waste_api:submission_detail", kwargs={"pk": created["id"]}
        )

        self.assertEqual(
            len(self.api("get", reverse("waste_api:submission_list")).json()), 1
        )
        self.assertEqual(self.api("get", detail_url).status_code, 200)
        self.assertEqual(
            self.api(
                "get", detail_url, token=self.other_token.key
            ).status_code,
            404,
        )
        self.assertEqual(
            self.api("get", reverse("waste_api:submission_list"), token=self.other_token.key).json(),
            [],
        )

    def test_update_replaces_items_and_keeps_snapshot(self):
        created = self.api(
            "post", reverse("waste_api:submission_list"), self.draft()
        ).json()
        other_type = WasteType.objects.create(
            name="Botol API", rate_per_kg=Decimal("8000.00")
        )
        url = reverse(
            "waste_api:submission_detail", kwargs={"pk": created["id"]}
        )

        response = self.api(
            "patch",
            url,
            {
                "collection_point": self.point.pk,
                "incentive_allocation": "donation",
                "items": [
                    {"waste_type": other_type.pk, "estimated_weight": "1.25"}
                ],
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["incentive_allocation"], "donation")
        self.assertEqual(len(body["items"]), 1)
        self.assertEqual(body["items"][0]["waste_type"]["id"], other_type.pk)
        self.assertEqual(body["items"][0]["unit_rate_snapshot"], "8000.00")
        self.assertEqual(body["estimated_reward"], "10000.00")

    def test_updating_an_existing_type_keeps_its_snapshot(self):
        created = self.api(
            "post", reverse("waste_api:submission_list"), self.draft()
        ).json()
        WasteType.objects.filter(pk=self.waste_type.pk).update(
            rate_per_kg=Decimal("9000.00")
        )
        url = reverse(
            "waste_api:submission_detail", kwargs={"pk": created["id"]}
        )

        response = self.api(
            "patch", url, self.draft(weight="3.00")
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["items"][0]["unit_rate_snapshot"], "5000.00"
        )

    def test_cancel_only_applies_to_pending(self):
        created = self.api(
            "post", reverse("waste_api:submission_list"), self.draft()
        ).json()
        url = reverse(
            "waste_api:submission_detail", kwargs={"pk": created["id"]}
        )

        self.assertEqual(self.api("delete", url).status_code, 204)
        submission = Submission.objects.get(pk=created["id"])
        self.assertEqual(submission.status, Submission.Status.CANCELED)
        self.assertIsNotNone(submission.canceled_at)

        self.assertEqual(self.api("delete", url).status_code, 409)
        self.assertEqual(
            self.api("patch", url, self.draft()).status_code, 409
        )

    def test_create_rejects_duplicate_and_oversized_item_lists(self):
        duplicate = self.draft()
        duplicate["items"].append(
            {"waste_type": self.waste_type.pk, "estimated_weight": "1.00"}
        )
        response = self.api(
            "post", reverse("waste_api:submission_list"), duplicate
        )
        self.assertEqual(response.status_code, 400)

        extra = [
            WasteType.objects.create(
                name=f"Tipe {index}", rate_per_kg=Decimal("1000.00")
            )
            for index in range(7)
        ]
        oversized = self.draft()
        oversized["items"] = [
            {"waste_type": waste_type.pk, "estimated_weight": "1.00"}
            for waste_type in extra
        ]
        response = self.api(
            "post", reverse("waste_api:submission_list"), oversized
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Submission.objects.count(), 0)

    def test_create_rejects_inactive_inputs(self):
        inactive_type = WasteType.objects.create(
            name="Nonaktif", rate_per_kg=Decimal("1000.00"), is_active=False
        )
        response = self.api(
            "post",
            reverse("waste_api:submission_list"),
            self.draft(waste_type=inactive_type),
        )
        self.assertEqual(response.status_code, 400)

        inactive_point = CollectionPoint.objects.create(
            name="Depo Nonaktif", address="Jl. Tutup", is_active=False
        )
        response = self.api(
            "post",
            reverse("waste_api:submission_list"),
            self.draft(point=inactive_point),
        )
        self.assertEqual(response.status_code, 400)

    def test_collector_is_denied(self):
        response = self.api(
            "post",
            reverse("waste_api:submission_list"),
            self.draft(),
            token=self.collector_token.key,
        )
        self.assertEqual(response.status_code, 403)

    def test_history_lists_submissions(self):
        self.api("post", reverse("waste_api:submission_list"), self.draft())

        response = self.api("get", reverse("waste_api:submission_history"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)
