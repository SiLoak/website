from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Wallet, WalletTransaction, WithdrawalRequest, Donation


@transaction.atomic
def credit_wallet(user, amount, description, reference=""):
    # Panggil setelah setoran atau pickup diverifikasi dan insentif siap diproses.
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValidationError("Insentif harus lebih besar dari nol.")

    wallet=Wallet.objects.select_for_update().get_or_create(user=user)[0]

    if reference and WalletTransaction.objects.filter(wallet=wallet,transaction_type="earning",reference=reference).exists():
        return wallet, None

    wallet.balance += amount
    wallet.total_earned += amount
    wallet.save(update_fields=["balance","total_earned","updated_at"])

    tx = WalletTransaction.objects.create(wallet=wallet,transaction_type="earning",status="success",amount=amount,description=description,reference=reference)
    return wallet,tx


@transaction.atomic
def record_donation(user, amount, description, reference=""):
    amount = Decimal(str(amount))

    if amount <= 0:
        raise ValidationError("Nominal donasi harus lebih besar dari nol.")

    wallet = Wallet.objects.select_for_update().get_or_create(user=user)[0]

    if reference:
        existing = WalletTransaction.objects.filter(
            wallet=wallet,
            transaction_type="donation",
            reference=reference,
        ).first()

        if existing:
            return wallet, existing

    tx = WalletTransaction.objects.create(
        wallet=wallet,
        transaction_type="donation",
        status="success",
        amount=amount,
        description=description,
        reference=reference,
    )

    Donation.objects.create(
        wallet=wallet,
        transaction=tx,
        amount=amount,
        message=description,
    )

    wallet.total_donated += amount
    wallet.save(update_fields=["total_donated", "updated_at"])

    return wallet, tx


SERVICE_FEE_RATE = Decimal("0.02")

EWALLET_TRANSFER_FEES = {
    "GoPay": Decimal("1000.00"),
    "OVO": Decimal("1000.00"),
    "DANA": Decimal("500.00"),
    "ShopeePay": Decimal("1000.00"),
}

BANK_TRANSFER_FEES = {
    "BCA": Decimal("2500.00"),
    "BNI": Decimal("0.00"),
    "BRI": Decimal("2500.00"),
    "Mandiri": Decimal("2500.00"),
    "BSI": Decimal("2500.00"),
    "SeaBank": Decimal("2500.00"),
}

MIN_WITHDRAWAL = Decimal("10000")
MIN_DONATION = Decimal("1000")


def transfer_fees(destination_type):
    if destination_type == "ewallet":
        return EWALLET_TRANSFER_FEES
    return BANK_TRANSFER_FEES


def calculate_withdrawal_fees(destination_type, destination_name, amount):
    if destination_type == "ewallet":
        transfer_fee = EWALLET_TRANSFER_FEES[destination_name]
    else:
        transfer_fee = BANK_TRANSFER_FEES[destination_name]

    service_fee = (amount * SERVICE_FEE_RATE).quantize(
        Decimal("1"),
        rounding=ROUND_HALF_UP,
    )
    total_deduction = amount + transfer_fee + service_fee

    return transfer_fee, service_fee, total_deduction


@transaction.atomic
def request_withdrawal(
    user,
    *,
    destination_type,
    destination_name,
    account_number,
    account_holder,
    amount,
):
    wallet = Wallet.objects.select_for_update().get(user=user)

    transfer_fee, service_fee, total_deduction = calculate_withdrawal_fees(
        destination_type, destination_name, amount
    )

    if total_deduction > wallet.balance:
        raise ValidationError(
            "Saldo tidak cukup untuk nominal penarikan beserta "
            "biaya transfer dan biaya layanan."
        )

    wallet.balance -= total_deduction
    wallet.total_withdrawn += amount
    wallet.save(update_fields=["balance", "total_withdrawn", "updated_at"])

    tx = WalletTransaction.objects.create(
        wallet=wallet,
        transaction_type=WalletTransaction.Type.WITHDRAWAL,
        status=WalletTransaction.Status.PENDING,
        amount=amount,
        description="Penarikan saldo",
        destination=f"{destination_name} ••••{account_number[-4:]}",
    )

    return WithdrawalRequest.objects.create(
        wallet=wallet,
        transaction=tx,
        destination_type=destination_type,
        destination_name=destination_name,
        account_number=account_number,
        account_holder=account_holder,
        amount=amount,
        transfer_fee=transfer_fee,
        service_fee=service_fee,
        total_deduction=total_deduction,
    )


@transaction.atomic
def donate_from_balance(user, *, amount, message=""):
    wallet = Wallet.objects.select_for_update().get(user=user)

    if amount > wallet.balance:
        raise ValidationError("Saldo berubah. Periksa kembali nominal.")

    wallet.balance -= amount
    wallet.total_donated += amount
    wallet.save(update_fields=["balance", "total_donated", "updated_at"])

    tx = WalletTransaction.objects.create(
        wallet=wallet,
        transaction_type="donation",
        status="success",
        amount=amount,
        description="Donasi saldo",
    )

    return Donation.objects.create(
        wallet=wallet,
        transaction=tx,
        amount=amount,
        message=message,
    )
