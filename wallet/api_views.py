from django.core.exceptions import ValidationError
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from auth.authentication import BearerTokenAuthentication

from .models import Wallet
from .serializers import (
    DonationCreateSerializer,
    WalletPreferenceSerializer,
    WalletSerializer,
    WithdrawalCreateSerializer,
    WithdrawalRequestSerializer,
)
from .services import donate_from_balance, request_withdrawal


API_AUTHENTICATION = [BearerTokenAuthentication, SessionAuthentication]
API_PERMISSIONS = [IsAuthenticated]

RECENT_TRANSACTION_LIMIT = 20


def _wallet_payload(wallet):
    return {
        "balance": wallet.balance,
        "total_earned": wallet.total_earned,
        "total_withdrawn": wallet.total_withdrawn,
        "total_donated": wallet.total_donated,
        "default_incentive": wallet.default_incentive,
        "transactions": wallet.transactions.order_by(
            "-created_at", "-pk"
        )[:RECENT_TRANSACTION_LIMIT],
        "last_withdrawal": wallet.withdrawals.select_related(
            "transaction"
        ).order_by("-created_at", "-pk").first(),
    }


@api_view(["GET", "PATCH"])
@authentication_classes(API_AUTHENTICATION)
@permission_classes(API_PERMISSIONS)
def wallet_detail(request):
    wallet = Wallet.objects.get_or_create(user=request.user)[0]

    if request.method == "PATCH":
        serializer = WalletPreferenceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        wallet.default_incentive = serializer.validated_data["default_incentive"]
        wallet.save(update_fields=["default_incentive", "updated_at"])

    return Response(WalletSerializer(_wallet_payload(wallet)).data)


@api_view(["POST"])
@authentication_classes(API_AUTHENTICATION)
@permission_classes(API_PERMISSIONS)
def withdrawal_create(request):
    serializer = WithdrawalCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    try:
        withdrawal = request_withdrawal(
            request.user, **serializer.validated_data
        )
    except ValidationError as error:
        return Response(
            {"detail": error.messages[0]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    return Response(
        WithdrawalRequestSerializer(withdrawal).data,
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@authentication_classes(API_AUTHENTICATION)
@permission_classes(API_PERMISSIONS)
def donation_create(request):
    serializer = DonationCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    try:
        donation = donate_from_balance(
            request.user,
            amount=serializer.validated_data["amount"],
            message=serializer.validated_data.get("message", ""),
        )
    except ValidationError as error:
        return Response(
            {"detail": error.messages[0]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    return Response(
        {
            "id": donation.pk,
            "amount": str(donation.amount),
            "message": donation.message,
            "created_at": donation.created_at.isoformat(),
        },
        status=status.HTTP_201_CREATED,
    )
