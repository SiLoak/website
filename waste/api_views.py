from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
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
from pickup.permissions import IsGiver

from .models import CollectionPoint, Submission, SubmissionItem, WasteType
from .serializers import (
    CollectionPointSerializer,
    SubmissionSerializer,
    SubmissionWriteSerializer,
    WasteTypeSerializer,
)


API_AUTHENTICATION = [BearerTokenAuthentication, SessionAuthentication]
API_PERMISSIONS = [IsAuthenticated, IsGiver]


def _submission_queryset(user):
    return (
        Submission.objects.filter(user=user)
        .select_related("collection_point")
        .prefetch_related("items__waste_type")
    )


def _apply_items(submission, entries):
    existing = {
        item.waste_type_id: item for item in submission.items.all()
    }
    keep_ids = []

    for entry in entries:
        waste_type = entry["waste_type"]
        weight = entry["estimated_weight"]
        item = existing.get(waste_type.pk)
        if item is None:
            SubmissionItem.objects.create(
                submission=submission,
                waste_type=waste_type,
                estimated_weight=weight,
                unit_rate_snapshot=waste_type.rate_per_kg,
            )
        else:
            item.estimated_weight = weight
            item.save(update_fields=["estimated_weight"])
        keep_ids.append(waste_type.pk)

    submission.items.exclude(waste_type_id__in=keep_ids).delete()


@api_view(["GET"])
@authentication_classes(API_AUTHENTICATION)
@permission_classes(API_PERMISSIONS)
def waste_type_list(request):
    types = WasteType.objects.filter(is_active=True).order_by("name")
    return Response(WasteTypeSerializer(types, many=True).data)


@api_view(["GET"])
@authentication_classes(API_AUTHENTICATION)
@permission_classes(API_PERMISSIONS)
def waste_type_detail(request, pk):
    waste_type = get_object_or_404(WasteType, pk=pk, is_active=True)
    return Response(WasteTypeSerializer(waste_type).data)


@api_view(["GET"])
@authentication_classes(API_AUTHENTICATION)
@permission_classes(API_PERMISSIONS)
def collection_point_list(request):
    points = CollectionPoint.objects.filter(is_active=True).order_by("name")
    return Response(CollectionPointSerializer(points, many=True).data)


@api_view(["GET", "POST"])
@authentication_classes(API_AUTHENTICATION)
@permission_classes(API_PERMISSIONS)
def submission_list(request):
    if request.method == "GET":
        submissions = _submission_queryset(request.user).order_by(
            "-created_at", "-pk"
        )
        return Response(SubmissionSerializer(submissions, many=True).data)

    serializer = SubmissionWriteSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    with transaction.atomic():
        submission = Submission.objects.create(
            user=request.user,
            collection_point=data["collection_point"],
            incentive_allocation=data["incentive_allocation"],
        )
        _apply_items(submission, data["items"])

    submission = _submission_queryset(request.user).get(pk=submission.pk)
    return Response(
        SubmissionSerializer(submission).data,
        status=status.HTTP_201_CREATED,
    )


@api_view(["GET"])
@authentication_classes(API_AUTHENTICATION)
@permission_classes(API_PERMISSIONS)
def submission_history(request):
    submissions = _submission_queryset(request.user).order_by(
        "-created_at", "-pk"
    )
    return Response(SubmissionSerializer(submissions, many=True).data)


@api_view(["GET", "PATCH", "DELETE"])
@authentication_classes(API_AUTHENTICATION)
@permission_classes(API_PERMISSIONS)
def submission_detail(request, pk):
    submission = get_object_or_404(
        _submission_queryset(request.user), pk=pk
    )

    if request.method == "GET":
        return Response(SubmissionSerializer(submission).data)

    if submission.status != Submission.Status.PENDING:
        return Response(
            {"detail": "Pengajuan ini sudah tidak dapat diubah."},
            status=status.HTTP_409_CONFLICT,
        )

    if request.method == "DELETE":
        submission.status = Submission.Status.CANCELED
        submission.canceled_at = timezone.now()
        submission.save(update_fields=["status", "canceled_at", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)

    serializer = SubmissionWriteSerializer(
        data=request.data, context={"instance": submission}
    )
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    with transaction.atomic():
        submission.collection_point = data["collection_point"]
        submission.incentive_allocation = data["incentive_allocation"]
        submission.save(
            update_fields=[
                "collection_point",
                "incentive_allocation",
                "updated_at",
            ]
        )
        _apply_items(submission, data["items"])

    submission = _submission_queryset(request.user).get(pk=submission.pk)
    return Response(SubmissionSerializer(submission).data)
