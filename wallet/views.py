from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import render, redirect, get_object_or_404

from .forms import WithdrawalForm, DonationForm, IncentivePreferenceForm
from .models import Wallet, WalletTransaction, WithdrawalRequest, Donation
from .services import (
    BANK_TRANSFER_FEES,
    EWALLET_TRANSFER_FEES,
    donate_from_balance,
    request_withdrawal,
)


def get_wallet(user):
    return Wallet.objects.get_or_create(user=user)[0]


@login_required(login_url="auth_page")
def wallet_index(request):
    wallet = get_wallet(request.user)

    if request.method == "POST" and request.POST.get("action") == "preference":
        form = IncentivePreferenceForm(request.POST)

        if form.is_valid():
            wallet.default_incentive = form.cleaned_data["default_incentive"]
            wallet.save(update_fields=["default_incentive", "updated_at"])
            messages.success(request, "Pilihan insentif berhasil disimpan.")
            return redirect("wallet:index")
    else:
        form = IncentivePreferenceForm(
            initial={"default_incentive": wallet.default_incentive}
        )

    transactions = wallet.transactions.order_by("-created_at", "-pk")[:20]
    last_withdrawal = wallet.withdrawals.select_related(
        "transaction"
    ).order_by("-created_at", "-pk").first()

    return render(request, "wallet/wallet.html", {
        "active_item": "wallet",
        "wallet": wallet,
        "transactions": transactions,
        "last_withdrawal": last_withdrawal,
        "preference_form": form,
        "preview_mode": False,
    })

@login_required(login_url="auth_page")
def transaction_detail(request, pk):
    wallet = get_wallet(request.user)
    tx = get_object_or_404(WalletTransaction, pk=pk, wallet=wallet)
    withdrawal = None

    try:
        withdrawal = tx.withdrawal_request
    except WithdrawalRequest.DoesNotExist:
        pass

    total_deduction = tx.amount

    if (withdrawal and withdrawal.total_deduction is not None and withdrawal.total_deduction > 0):
        total_deduction = withdrawal.total_deduction

    type_labels = {
        WalletTransaction.Type.EARNING: "Insentif setoran",
        WalletTransaction.Type.WITHDRAWAL: "Penarikan saldo",
        WalletTransaction.Type.DONATION: "Donasi insentif",
        WalletTransaction.Type.REFUND: "Pengembalian dana",
    }

    return render(request, "wallet/transaction_detail.html", {
        "active_item": "wallet",
        "wallet": wallet,
        "tx": tx,
        "withdrawal": withdrawal,
        "type_label": type_labels.get(
            tx.transaction_type,
            tx.get_transaction_type_display()
            if hasattr(tx, "get_transaction_type_display")
            else tx.transaction_type,
        ),
        "total_deduction": total_deduction,
    })


@login_required(login_url="auth_page")
def withdraw_view(request):
    wallet = get_wallet(request.user)

    form = WithdrawalForm(
        request.POST or None,
        available_balance=wallet.balance,
    )

    if request.method == "POST" and form.is_valid():
        try:
            request_withdrawal(
                request.user,
                destination_type=form.cleaned_data["destination_type"],
                destination_name=form.cleaned_data["destination_name"],
                account_number=form.cleaned_data["account_number"],
                account_holder=form.cleaned_data["account_holder"],
                amount=form.cleaned_data["amount"],
            )
        except ValidationError as error:
            form.add_error("amount", error.messages[0])
        else:
            messages.success(
                request,
                "Permintaan penarikan berhasil diajukan "
                "dan sedang diproses.",
            )
            return redirect("wallet:index")

    return render(request, "wallet/withdraw.html", {
        "active_item": "wallet",
        "wallet": wallet,
        "form": form,
        "preview_mode": False,
        "bank_transfer_fees": {
            key: int(value)
            for key, value in BANK_TRANSFER_FEES.items()
        },
        "ewallet_transfer_fees": {
            key: int(value)
            for key, value in EWALLET_TRANSFER_FEES.items()
        },
        "service_fee_rate": 2,
    })

@login_required(login_url="auth_page")
def donation_view(request):
    wallet = get_wallet(request.user)

    form = DonationForm(
        request.POST or None,
        available_balance=wallet.balance,
    )

    if request.method == "POST" and form.is_valid():
        try:
            donate_from_balance(
                request.user,
                amount=form.cleaned_data["amount"],
                message=form.cleaned_data.get("message", ""),
            )
        except ValidationError as error:
            form.add_error("amount", error.messages[0])
        else:
            messages.success(
                request,
                "Terima kasih! Donasi berhasil dicatat."
            )
            return redirect("wallet:index")

    return render(request, "wallet/donate.html", {
        "active_item": "wallet",
        "wallet": wallet,
        "form": form,
        "preview_mode": False,
    })
