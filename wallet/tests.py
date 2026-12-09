import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import TestCase, RequestFactory
from django.urls import reverse

from auth.models import AuthToken

from wallet.models import (
    Wallet,
    WalletTransaction,
    WithdrawalRequest,
    Donation,
)
from wallet.services import (
    calculate_withdrawal_fees,
    credit_wallet,
    record_donation,
)
from wallet.views import (
    withdraw_view,
    donation_view,
    wallet_index,
)

from wallet.admin import (
    mark_withdrawals_success,
    mark_withdrawals_failed,
)

from waste.models import (
    CollectionPoint,
    Submission,
    SubmissionItem,
    WasteType,
)
from waste.admin import verify_submissions

User = get_user_model()

class WalletBaseTestCase(TestCase):
    """Setup dasar yang digunakan oleh seluruh pengujian Wallet."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser",
            email="test@example.com",
            password="testpassword123",
        )

        self.wallet = Wallet.objects.create(
            user=self.user,
            balance=Decimal("50000.00"),
        )

        self.factory = RequestFactory()

    def create_request(self, method="get", path="/wallet/", data=None):
        if method.lower() == "post":
            request = self.factory.post(path, data or {})
        else:
            request = self.factory.get(path)

        request.user = self.user
        return request

    def create_admin_context(self):
        request = self.factory.post("/admin/")
        request.user = self.user

        modeladmin = SimpleNamespace(
            message_user=Mock()
        )

        return modeladmin, request

# WALLET SERVICES
class WalletServiceTests(WalletBaseTestCase):

    def test_credit_wallet_success(self):
        """Insentif menambah saldo dan total earned."""

        wallet, tx = credit_wallet(
            user=self.user,
            amount=Decimal("25000.00"),
            description="Insentif setoran #1",
            reference="waste_submission:1",
        )

        wallet.refresh_from_db()

        self.assertEqual(wallet.balance, Decimal("75000.00"))
        self.assertEqual(wallet.total_earned, Decimal("25000.00"))

        self.assertIsNotNone(tx)
        self.assertEqual(
            tx.transaction_type,
            WalletTransaction.Type.EARNING,
        )
        self.assertEqual(
            tx.status,
            WalletTransaction.Status.SUCCESS,
        )
        self.assertEqual(tx.amount, Decimal("25000.00"))

    def test_credit_wallet_duplicate_reference(self):
        """Insentif tidak boleh tercatat dua kali."""

        credit_wallet(
            self.user,
            Decimal("25000.00"),
            "Insentif setoran #1",
            "waste_submission:1",
        )

        wallet, tx = credit_wallet(
            self.user,
            Decimal("25000.00"),
            "Insentif setoran #1",
            "waste_submission:1",
        )

        wallet.refresh_from_db()

        self.assertEqual(wallet.balance, Decimal("75000.00"))
        self.assertEqual(wallet.total_earned, Decimal("25000.00"))
        self.assertIsNone(tx)

        self.assertEqual(
            WalletTransaction.objects.filter(
                reference="waste_submission:1"
            ).count(),
            1,
        )

    def test_credit_wallet_reject_zero_amount(self):
        """Insentif nol harus ditolak."""

        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            credit_wallet(
                self.user,
                Decimal("0"),
                "Insentif",
            )

    def test_record_donation_success(self):
        """Donasi langsung tidak menambah saldo Wallet."""

        wallet, tx = record_donation(
            user=self.user,
            amount=Decimal("10000.00"),
            description="Donasi insentif setoran #1",
            reference="waste_submission_donation:1",
        )

        wallet.refresh_from_db()

        self.assertEqual(wallet.balance, Decimal("50000.00"))
        self.assertEqual(wallet.total_earned, Decimal("0.00"))
        self.assertEqual(wallet.total_donated, Decimal("10000.00"))

        self.assertEqual(
            tx.transaction_type,
            WalletTransaction.Type.DONATION,
        )
        self.assertEqual(
            tx.status,
            WalletTransaction.Status.SUCCESS,
        )

        self.assertTrue(
            Donation.objects.filter(
                transaction=tx,
                amount=Decimal("10000.00"),
            ).exists()
        )

    def test_record_donation_duplicate_reference(self):
        """Donasi submission tidak boleh tercatat dua kali."""

        record_donation(
            self.user,
            Decimal("10000.00"),
            "Donasi insentif setoran #1",
            "waste_submission_donation:1",
        )

        wallet, tx = record_donation(
            self.user,
            Decimal("10000.00"),
            "Donasi insentif setoran #1",
            "waste_submission_donation:1",
        )

        wallet.refresh_from_db()

        self.assertEqual(wallet.total_donated, Decimal("10000.00"))
        self.assertEqual(
            WalletTransaction.objects.filter(
                reference="waste_submission_donation:1"
            ).count(),
            1,
        )
        self.assertEqual(Donation.objects.count(), 1)
        self.assertIsNotNone(tx)

    def test_record_donation_reject_zero_amount(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            record_donation(
                self.user,
                Decimal("0"),
                "Donasi",
            )

# SUBMISSION VERIFICATION INTEGRATION
class SubmissionWalletIntegrationTests(WalletBaseTestCase):

    def setUp(self):
        super().setUp()

        self.collection_point = CollectionPoint.objects.create(
            name="Drop-off Point UI",
            address="Depok",
        )

        self.waste_type = WasteType.objects.create(
            name="Botol Plastik",
            category="Plastik",
            rate_per_kg=Decimal("5000.00"),
        )

    def create_submission(self, allocation="wallet"):
        submission = Submission.objects.create(
            user=self.user,
            collection_point=self.collection_point,
            incentive_allocation=allocation,
        )

        SubmissionItem.objects.create(
            submission=submission,
            waste_type=self.waste_type,
            estimated_weight=Decimal("2.00"),
            actual_weight=Decimal("3.00"),
        )

        return submission

    def verify(self, submission):
        modeladmin, request = self.create_admin_context()

        verify_submissions(
            modeladmin,
            request,
            Submission.objects.filter(pk=submission.pk),
        )

        return modeladmin

    def test_verified_submission_credits_wallet(self):
        """Submission terverifikasi dengan alokasi Wallet."""

        submission = self.create_submission(
            Submission.IncentiveAllocation.WALLET
        )

        self.verify(submission)

        self.wallet.refresh_from_db()
        submission.refresh_from_db()

        self.assertEqual(
            submission.status,
            Submission.Status.VERIFIED,
        )

        # 3 kg x Rp5.000
        self.assertEqual(self.wallet.balance, Decimal("65000.00"))
        self.assertEqual(
            self.wallet.total_earned,
            Decimal("15000.00"),
        )
        self.assertEqual(
            self.wallet.total_donated,
            Decimal("0.00"),
        )

        self.assertTrue(
            WalletTransaction.objects.filter(
                reference=f"waste_submission:{submission.pk}",
                transaction_type=WalletTransaction.Type.EARNING,
                amount=Decimal("15000.00"),
            ).exists()
        )

    def test_verified_submission_donates_incentive(self):
        """Submission dengan alokasi Donation tidak menambah saldo."""

        submission = self.create_submission(
            Submission.IncentiveAllocation.DONATION
        )

        self.verify(submission)

        self.wallet.refresh_from_db()
        submission.refresh_from_db()

        self.assertEqual(
            submission.status,
            Submission.Status.VERIFIED,
        )

        self.assertEqual(
            self.wallet.balance,
            Decimal("50000.00"),
        )
        self.assertEqual(
            self.wallet.total_earned,
            Decimal("0.00"),
        )
        self.assertEqual(
            self.wallet.total_donated,
            Decimal("15000.00"),
        )

        tx = WalletTransaction.objects.get(
            reference=f"waste_submission_donation:{submission.pk}"
        )

        self.assertEqual(
            tx.transaction_type,
            WalletTransaction.Type.DONATION,
        )
        self.assertEqual(tx.amount, Decimal("15000.00"))

        self.assertTrue(
            Donation.objects.filter(
                transaction=tx,
                amount=Decimal("15000.00"),
            ).exists()
        )

    def test_verified_submission_does_not_duplicate_reward(self):
        """Submission yang sudah diverifikasi tidak diproses ulang."""

        submission = self.create_submission(
            Submission.IncentiveAllocation.WALLET
        )

        self.verify(submission)
        self.verify(submission)

        self.wallet.refresh_from_db()

        self.assertEqual(
            self.wallet.balance,
            Decimal("65000.00"),
        )
        self.assertEqual(
            self.wallet.total_earned,
            Decimal("15000.00"),
        )

        self.assertEqual(
            WalletTransaction.objects.filter(
                reference=f"waste_submission:{submission.pk}"
            ).count(),
            1,
        )

    def test_submission_without_actual_weight_is_not_verified(self):
        """Submission tanpa berat aktual tidak boleh diverifikasi."""

        submission = self.create_submission()

        item = submission.items.first()
        item.actual_weight = None
        item.save()

        self.verify(submission)

        submission.refresh_from_db()
        self.wallet.refresh_from_db()

        self.assertEqual(
            submission.status,
            Submission.Status.PENDING,
        )
        self.assertEqual(self.wallet.balance, Decimal("50000.00"))
        self.assertEqual(WalletTransaction.objects.count(), 0)

# WITHDRAWAL FEE CALCULATION
class WithdrawalFeeTests(TestCase):

    def test_bank_transfer_fee(self):
        transfer_fee, service_fee, total = calculate_withdrawal_fees(
            "bank",
            "BCA",
            Decimal("10000.00"),
        )

        self.assertEqual(transfer_fee, Decimal("2500.00"))
        self.assertEqual(service_fee, Decimal("200"))
        self.assertEqual(total, Decimal("12700.00"))

    def test_bni_has_zero_transfer_fee(self):
        transfer_fee, service_fee, total = calculate_withdrawal_fees(
            "bank",
            "BNI",
            Decimal("10000.00"),
        )

        self.assertEqual(transfer_fee, Decimal("0.00"))
        self.assertEqual(service_fee, Decimal("200"))
        self.assertEqual(total, Decimal("10200.00"))

    def test_ewallet_transfer_fee(self):
        transfer_fee, service_fee, total = calculate_withdrawal_fees(
            "ewallet",
            "DANA",
            Decimal("10000.00"),
        )

        self.assertEqual(transfer_fee, Decimal("500.00"))
        self.assertEqual(service_fee, Decimal("200"))
        self.assertEqual(total, Decimal("10700.00"))

    def test_service_fee_rounding(self):
        _, service_fee, _ = calculate_withdrawal_fees(
            "bank",
            "BNI",
            Decimal("12525.00"),
        )

        # 2% x 12.525 = 250.5, dibulatkan HALF_UP
        self.assertEqual(service_fee, Decimal("251"))

# WITHDRAWAL VIEW
class WithdrawalViewTests(WalletBaseTestCase):

    @patch("wallet.views.messages.success")
    @patch("wallet.views.redirect", return_value=HttpResponse())
    @patch("wallet.views.render", return_value=HttpResponse())
    def test_withdrawal_deducts_amount_and_fees(
        self,
        mock_render,
        mock_redirect,
        mock_message,
    ):
        """Pengajuan withdrawal memotong nominal dan seluruh fee."""

        request = self.create_request(
            method="post",
            path="/wallet/withdraw/",
            data={
                "destination_type": "bank",
                "destination_name": "BNI",
                "account_number": "1234567890",
                "account_holder": "Test User",
                "amount": "10000",
            },
        )

        withdraw_view(request)

        self.wallet.refresh_from_db()

        self.assertEqual(
            self.wallet.balance,
            Decimal("39800.00"),
        )
        self.assertEqual(
            self.wallet.total_withdrawn,
            Decimal("10000.00"),
        )

        withdrawal = WithdrawalRequest.objects.get(
            wallet=self.wallet
        )

        self.assertEqual(
            withdrawal.amount,
            Decimal("10000.00"),
        )
        self.assertEqual(
            withdrawal.transfer_fee,
            Decimal("0.00"),
        )
        self.assertEqual(
            withdrawal.service_fee,
            Decimal("200"),
        )
        self.assertEqual(
            withdrawal.total_deduction,
            Decimal("10200.00"),
        )

        self.assertEqual(
            withdrawal.transaction.status,
            WalletTransaction.Status.PENDING,
        )

    @patch("wallet.views.messages.success")
    @patch("wallet.views.redirect", return_value=HttpResponse())
    @patch("wallet.views.render", return_value=HttpResponse())
    def test_withdrawal_rejected_when_balance_cannot_cover_fees(
        self,
        mock_render,
        mock_redirect,
        mock_message,
    ):
        """Saldo harus cukup untuk nominal dan seluruh biaya."""

        self.wallet.balance = Decimal("10100.00")
        self.wallet.save()

        request = self.create_request(
            method="post",
            path="/wallet/withdraw/",
            data={
                "destination_type": "bank",
                "destination_name": "BNI",
                "account_number": "1234567890",
                "account_holder": "Test User",
                "amount": "10000",
            },
        )

        withdraw_view(request)

        self.wallet.refresh_from_db()

        self.assertEqual(
            self.wallet.balance,
            Decimal("10100.00"),
        )
        self.assertEqual(
            self.wallet.total_withdrawn,
            Decimal("0.00"),
        )
        self.assertEqual(WithdrawalRequest.objects.count(), 0)
        self.assertEqual(WalletTransaction.objects.count(), 0)

# WITHDRAWAL ADMIN ACTIONS
class WithdrawalAdminActionTests(WalletBaseTestCase):

    def create_withdrawal(self):
        tx = WalletTransaction.objects.create(
            wallet=self.wallet,
            transaction_type=WalletTransaction.Type.WITHDRAWAL,
            status=WalletTransaction.Status.PENDING,
            amount=Decimal("10000.00"),
            description="Penarikan saldo",
            destination="BNI ••••7890",
        )

        withdrawal = WithdrawalRequest.objects.create(
            wallet=self.wallet,
            transaction=tx,
            destination_type="bank",
            destination_name="BNI",
            account_number="1234567890",
            account_holder="Test User",
            amount=Decimal("10000.00"),
            transfer_fee=Decimal("0.00"),
            service_fee=Decimal("200.00"),
            total_deduction=Decimal("10200.00"),
        )

        self.wallet.balance = Decimal("39800.00")
        self.wallet.total_withdrawn = Decimal("10000.00")
        self.wallet.save()

        return withdrawal

    def test_mark_withdrawal_success(self):
        """Admin berhasil mengubah status penarikan."""

        withdrawal = self.create_withdrawal()
        modeladmin, request = self.create_admin_context()

        mark_withdrawals_success(
            modeladmin,
            request,
            WithdrawalRequest.objects.filter(pk=withdrawal.pk),
        )

        withdrawal.refresh_from_db()
        withdrawal.transaction.refresh_from_db()

        self.assertEqual(withdrawal.status, "success")
        self.assertEqual(
            withdrawal.transaction.status,
            WalletTransaction.Status.SUCCESS,
        )

        self.wallet.refresh_from_db()

        # Saldo tidak berubah lagi saat status menjadi success.
        self.assertEqual(
            self.wallet.balance,
            Decimal("39800.00"),
        )

    def test_mark_withdrawal_failed_refunds_balance(self):
        """Admin gagal memproses penarikan dan mengembalikan saldo."""

        withdrawal = self.create_withdrawal()
        modeladmin, request = self.create_admin_context()

        mark_withdrawals_failed(
            modeladmin,
            request,
            WithdrawalRequest.objects.filter(pk=withdrawal.pk),
        )

        withdrawal.refresh_from_db()
        withdrawal.transaction.refresh_from_db()
        self.wallet.refresh_from_db()

        self.assertEqual(withdrawal.status, "failed")
        self.assertEqual(
            withdrawal.transaction.status,
            WalletTransaction.Status.FAILED,
        )

        self.assertEqual(
            self.wallet.balance,
            Decimal("50000.00"),
        )
        self.assertEqual(
            self.wallet.total_withdrawn,
            Decimal("0.00"),
        )

        refund = WalletTransaction.objects.get(
            reference=f"withdrawal_refund:{withdrawal.pk}"
        )

        self.assertEqual(
            refund.transaction_type,
            WalletTransaction.Type.REFUND,
        )
        self.assertEqual(
            refund.amount,
            Decimal("10200.00"),
        )
        self.assertEqual(
            refund.status,
            WalletTransaction.Status.SUCCESS,
        )

    def test_failed_withdrawal_cannot_be_refunded_twice(self):
        """Action refund kedua tidak boleh menambah saldo lagi."""

        withdrawal = self.create_withdrawal()
        modeladmin, request = self.create_admin_context()

        queryset = WithdrawalRequest.objects.filter(pk=withdrawal.pk)

        mark_withdrawals_failed(modeladmin, request, queryset)
        mark_withdrawals_failed(modeladmin, request, queryset)

        self.wallet.refresh_from_db()

        self.assertEqual(
            self.wallet.balance,
            Decimal("50000.00"),
        )
        self.assertEqual(
            WalletTransaction.objects.filter(
                transaction_type=WalletTransaction.Type.REFUND
            ).count(),
            1,
        )

# DONATION FROM WALLET
class WalletDonationViewTests(WalletBaseTestCase):

    @patch("wallet.views.messages.success")
    @patch("wallet.views.redirect", return_value=HttpResponse())
    @patch("wallet.views.render", return_value=HttpResponse())
    def test_donation_deducts_wallet_balance(
        self,
        mock_render,
        mock_redirect,
        mock_message,
    ):
        """Donasi dari Wallet mengurangi saldo dan menambah total donasi."""

        request = self.create_request(
            method="post",
            path="/wallet/donate/",
            data={
                "amount": "5000",
                "message": "Semoga bermanfaat.",
            },
        )

        donation_view(request)

        self.wallet.refresh_from_db()

        self.assertEqual(
            self.wallet.balance,
            Decimal("45000.00"),
        )
        self.assertEqual(
            self.wallet.total_donated,
            Decimal("5000.00"),
        )
        self.assertEqual(
            self.wallet.total_earned,
            Decimal("0.00"),
        )

        tx = WalletTransaction.objects.get(
            transaction_type=WalletTransaction.Type.DONATION
        )

        self.assertEqual(tx.amount, Decimal("5000.00"))
        self.assertEqual(
            tx.status,
            WalletTransaction.Status.SUCCESS,
        )
        self.assertEqual(tx.description, "Donasi saldo")

        donation = Donation.objects.get(transaction=tx)

        self.assertEqual(donation.amount, Decimal("5000.00"))
        self.assertEqual(donation.message, "Semoga bermanfaat.")

    @patch("wallet.views.messages.success")
    @patch("wallet.views.redirect", return_value=HttpResponse())
    @patch("wallet.views.render", return_value=HttpResponse())
    def test_donation_rejected_when_balance_insufficient(
        self,
        mock_render,
        mock_redirect,
        mock_message,
    ):
        """Donasi tidak boleh melebihi saldo."""

        request = self.create_request(
            method="post",
            path="/wallet/donate/",
            data={
                "amount": "60000",
                "message": "Test",
            },
        )

        donation_view(request)

        self.wallet.refresh_from_db()

        self.assertEqual(
            self.wallet.balance,
            Decimal("50000.00"),
        )
        self.assertEqual(
            self.wallet.total_donated,
            Decimal("0.00"),
        )
        self.assertEqual(Donation.objects.count(), 0)
        self.assertEqual(WalletTransaction.objects.count(), 0)

# WALLET TRANSACTION HISTORY
class WalletTransactionHistoryTests(WalletBaseTestCase):

    @patch("wallet.views.render", return_value=HttpResponse())
    def test_wallet_index_displays_user_transactions(self, mock_render):
        """History Wallet hanya mengambil transaksi milik user."""

        WalletTransaction.objects.create(
            wallet=self.wallet,
            transaction_type=WalletTransaction.Type.EARNING,
            status=WalletTransaction.Status.SUCCESS,
            amount=Decimal("10000.00"),
            description="Insentif setoran",
        )

        request = self.create_request()
        wallet_index(request)

        context = mock_render.call_args.args[2]

        self.assertEqual(context["wallet"], self.wallet)
        self.assertEqual(context["transactions"].count(), 1)
        self.assertFalse(context["preview_mode"])

    @patch("wallet.views.render", return_value=HttpResponse())
    def test_transaction_history_contains_all_transaction_types(
        self,
        mock_render,
    ):
        """History dapat menyimpan earning, withdrawal, donation, refund."""

        transaction_types = [
            WalletTransaction.Type.EARNING,
            WalletTransaction.Type.WITHDRAWAL,
            WalletTransaction.Type.DONATION,
            WalletTransaction.Type.REFUND,
        ]

        for transaction_type in transaction_types:
            WalletTransaction.objects.create(
                wallet=self.wallet,
                transaction_type=transaction_type,
                status=WalletTransaction.Status.SUCCESS,
                amount=Decimal("1000.00"),
                description=f"Test {transaction_type}",
            )

        request = self.create_request()
        wallet_index(request)

        context = mock_render.call_args.args[2]
        transactions = list(context["transactions"])

        displayed_types = {
            tx.transaction_type for tx in transactions
        }

        self.assertEqual(
            displayed_types,
            set(transaction_types),
        )

    def test_user_cannot_access_another_users_transaction(self):
        """User tidak boleh membuka detail transaksi milik user lain."""

        from django.http import Http404
        from wallet.views import transaction_detail

        another_user = User.objects.create_user(
            username="anotheruser",
            password="testpassword123",
        )

        another_wallet = Wallet.objects.create(
            user=another_user,
        )

        tx = WalletTransaction.objects.create(
            wallet=another_wallet,
            transaction_type=WalletTransaction.Type.EARNING,
            status=WalletTransaction.Status.SUCCESS,
            amount=Decimal("10000.00"),
            description="Transaksi user lain",
        )

        request = self.create_request(
            path=f"/wallet/transactions/{tx.pk}/"
        )

        with self.assertRaises(Http404):
            transaction_detail(request, tx.pk)

class WalletApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="api-wallet",
            email="api-wallet@example.com",
            password="secret",
        )
        self.other_user = User.objects.create_user(
            username="api-wallet-other",
            email="api-wallet-other@example.com",
            password="secret",
        )
        self.wallet = Wallet.objects.create(
            user=self.user, balance=Decimal("50000.00")
        )
        self.token = AuthToken.objects.create(user=self.user, key="wallet-token")
        self.other_token = AuthToken.objects.create(
            user=self.other_user, key="wallet-other-token"
        )

    def api(self, method, url, payload=None, token=None):
        return getattr(self.client, method)(
            url,
            data=json.dumps(payload) if payload is not None else None,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token or self.token.key}",
        )

    def test_wallet_summary_matches_mobile_contract(self):
        WalletTransaction.objects.create(
            wallet=self.wallet,
            transaction_type=WalletTransaction.Type.EARNING,
            status=WalletTransaction.Status.SUCCESS,
            amount=Decimal("25000.00"),
            description="Insentif setoran",
            reference="waste_submission:1",
        )

        response = self.api("get", reverse("wallet_api:wallet_detail"))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["balance"], "50000.00")
        self.assertEqual(body["default_incentive"], "wallet")
        self.assertEqual(len(body["transactions"]), 1)
        self.assertEqual(body["transactions"][0]["type"], "earning")
        self.assertEqual(body["transactions"][0]["amount"], "25000.00")
        self.assertIsNone(body["last_withdrawal"])

    def test_last_withdrawal_is_serialized(self):
        WalletTransaction.objects.create(
            wallet=self.wallet,
            transaction_type=WalletTransaction.Type.WITHDRAWAL,
            status=WalletTransaction.Status.PENDING,
            amount=Decimal("10000.00"),
            description="Penarikan saldo",
            destination="BNI ••••7890",
        )
        WithdrawalRequest.objects.create(
            wallet=self.wallet,
            transaction=WalletTransaction.objects.get(),
            destination_type="bank",
            destination_name="BNI",
            account_number="1234567890",
            account_holder="Test User",
            amount=Decimal("10000.00"),
            transfer_fee=Decimal("0.00"),
            service_fee=Decimal("200.00"),
            total_deduction=Decimal("10200.00"),
        )

        body = self.api("get", reverse("wallet_api:wallet_detail")).json()

        self.assertEqual(body["last_withdrawal"]["destination_name"], "BNI")
        self.assertEqual(body["last_withdrawal"]["total_deduction"], "10200.00")
        self.assertEqual(body["last_withdrawal"]["account_number"], "1234567890")
        self.assertEqual(body["last_withdrawal"]["status"], "processing")

    def test_requires_authentication(self):
        response = self.client.get(reverse("wallet_api:wallet_detail"))
        self.assertEqual(response.status_code, 401)

    def test_wallets_are_scoped_to_their_owner(self):
        Wallet.objects.create(user=self.other_user, balance=Decimal("10.00"))

        body = self.api("get", reverse("wallet_api:wallet_detail")).json()
        self.assertEqual(body["balance"], "50000.00")

    def test_update_incentive_preference(self):
        response = self.api(
            "patch",
            reverse("wallet_api:wallet_detail"),
            {"default_incentive": "donation"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["default_incentive"], "donation")
        self.wallet.refresh_from_db()
        self.assertEqual(self.wallet.default_incentive, "donation")

    def test_create_withdrawal_returns_created_record(self):
        response = self.api(
            "post",
            reverse("wallet_api:withdrawal_create"),
            {
                "destination_type": "bank",
                "destination_name": "BNI",
                "account_number": "1234567890",
                "account_holder": "Test User",
                "amount": "10000.00",
            },
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["amount"], "10000.00")
        self.assertEqual(body["transfer_fee"], "0.00")
        self.assertEqual(body["service_fee"], "200.00")
        self.assertEqual(body["total_deduction"], "10200.00")
        self.assertEqual(body["status"], "processing")

        self.wallet.refresh_from_db()
        self.assertEqual(self.wallet.balance, Decimal("39800.00"))
        self.assertEqual(self.wallet.total_withdrawn, Decimal("10000.00"))

    def test_withdrawal_rejects_insufficient_balance(self):
        response = self.api(
            "post",
            reverse("wallet_api:withdrawal_create"),
            {
                "destination_type": "bank",
                "destination_name": "BCA",
                "account_number": "1234567890",
                "account_holder": "Test User",
                "amount": "50000.00",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Saldo tidak cukup", response.json()["detail"])
        self.wallet.refresh_from_db()
        self.assertEqual(self.wallet.balance, Decimal("50000.00"))
        self.assertEqual(WithdrawalRequest.objects.count(), 0)

    def test_withdrawal_rejects_bad_destination_pair(self):
        response = self.api(
            "post",
            reverse("wallet_api:withdrawal_create"),
            {
                "destination_type": "bank",
                "destination_name": "GoPay",
                "account_number": "1234567890",
                "account_holder": "Test User",
                "amount": "10000.00",
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_withdrawal_rejects_bad_account_number(self):
        for number in ["123", "123456789012345678901", "abcd1234"]:
            payload = {
                "destination_type": "bank",
                "destination_name": "BNI",
                "account_number": number,
                "account_holder": "Test User",
                "amount": "10000.00",
            }
            with self.subTest(account_number=number):
                response = self.api(
                    "post", reverse("wallet_api:withdrawal_create"), payload
                )
                self.assertEqual(response.status_code, 400)
        self.assertEqual(WithdrawalRequest.objects.count(), 0)

    def test_withdrawal_rejects_below_minimum(self):
        response = self.api(
            "post",
            reverse("wallet_api:withdrawal_create"),
            {
                "destination_type": "bank",
                "destination_name": "BNI",
                "account_number": "1234567890",
                "account_holder": "Test User",
                "amount": "9999.99",
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_create_donation_returns_created_record(self):
        response = self.api(
            "post",
            reverse("wallet_api:donation_create"),
            {"amount": "5000.00", "message": "Semoga bermanfaat."},
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["amount"], "5000.00")
        self.assertEqual(response.json()["message"], "Semoga bermanfaat.")

        self.wallet.refresh_from_db()
        self.assertEqual(self.wallet.balance, Decimal("45000.00"))
        self.assertEqual(self.wallet.total_donated, Decimal("5000.00"))
        self.assertEqual(
            Donation.objects.get().transaction.transaction_type, "donation"
        )

    def test_donation_rejects_insufficient_balance(self):
        response = self.api(
            "post",
            reverse("wallet_api:donation_create"),
            {"amount": "50000.01"},
        )

        self.assertEqual(response.status_code, 400)
        self.wallet.refresh_from_db()
        self.assertEqual(self.wallet.balance, Decimal("50000.00"))
        self.assertEqual(Donation.objects.count(), 0)

    def test_donation_rejects_below_minimum(self):
        response = self.api(
            "post", reverse("wallet_api:donation_create"), {"amount": "999.99"}
        )
        self.assertEqual(response.status_code, 400)

    def test_accepts_integer_amounts_as_sent_by_mobile(self):
        donation = self.api(
            "post",
            reverse("wallet_api:donation_create"),
            {"amount": 5000, "message": ""},
        )
        self.assertEqual(donation.status_code, 201)

        withdrawal = self.api(
            "post",
            reverse("wallet_api:withdrawal_create"),
            {
                "destination_type": "bank",
                "destination_name": "BNI",
                "account_number": "1234567890",
                "account_holder": "Test User",
                "amount": 10000,
            },
        )
        self.assertEqual(withdrawal.status_code, 201)
        self.assertEqual(withdrawal.json()["total_deduction"], "10200.00")
