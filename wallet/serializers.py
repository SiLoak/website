from django.core.validators import RegexValidator
from rest_framework import serializers

from .models import Wallet, WalletTransaction, WithdrawalRequest
from .services import MIN_DONATION, MIN_WITHDRAWAL, transfer_fees


class WalletTransactionSerializer(serializers.ModelSerializer):
    type = serializers.CharField(source="transaction_type", read_only=True)

    class Meta:
        model = WalletTransaction
        fields = [
            "id",
            "type",
            "status",
            "amount",
            "description",
            "reference",
            "destination",
            "created_at",
        ]


class WithdrawalRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = WithdrawalRequest
        fields = [
            "id",
            "amount",
            "transfer_fee",
            "service_fee",
            "total_deduction",
            "destination_type",
            "destination_name",
            "account_number",
            "account_holder",
            "status",
            "created_at",
        ]


class WalletSerializer(serializers.Serializer):
    balance = serializers.DecimalField(max_digits=14, decimal_places=2)
    total_earned = serializers.DecimalField(max_digits=14, decimal_places=2)
    total_withdrawn = serializers.DecimalField(max_digits=14, decimal_places=2)
    total_donated = serializers.DecimalField(max_digits=14, decimal_places=2)
    default_incentive = serializers.CharField()
    transactions = WalletTransactionSerializer(many=True)
    last_withdrawal = WithdrawalRequestSerializer(allow_null=True)


class WalletPreferenceSerializer(serializers.Serializer):
    default_incentive = serializers.ChoiceField(
        choices=Wallet._meta.get_field("default_incentive").choices
    )


ACCOUNT_NUMBER_RE = RegexValidator(
    r"^\d{8,20}$", "Nomor tujuan harus 8–20 digit."
)


class WithdrawalCreateSerializer(serializers.Serializer):
    destination_type = serializers.ChoiceField(
        choices=[("bank", "Rekening bank"), ("ewallet", "E-wallet")]
    )
    destination_name = serializers.CharField()
    account_number = serializers.CharField(
        min_length=8, max_length=20, validators=[ACCOUNT_NUMBER_RE]
    )
    account_holder = serializers.CharField(min_length=2, max_length=100)
    amount = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=MIN_WITHDRAWAL
    )

    def validate_destination_name(self, value):
        fees = transfer_fees(
            self.initial_data.get("destination_type", "bank")
        )
        if value not in fees:
            raise serializers.ValidationError(
                "Bank atau e-wallet tujuan tidak tersedia."
            )
        return value


class DonationCreateSerializer(serializers.Serializer):
    amount = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=MIN_DONATION
    )
    message = serializers.CharField(
        required=False, allow_blank=True, max_length=180
    )
