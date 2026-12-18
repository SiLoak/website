from decimal import Decimal

from rest_framework import serializers

from .models import CollectionPoint, Submission, SubmissionItem, WasteType


MAX_ITEMS = 6


class WasteTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = WasteType
        fields = ["id", "name", "category", "rate_per_kg", "is_active"]


class CollectionPointSerializer(serializers.ModelSerializer):
    class Meta:
        model = CollectionPoint
        fields = [
            "id",
            "name",
            "address",
            "operating_hours",
            "latitude",
            "longitude",
        ]


class SubmissionItemSerializer(serializers.ModelSerializer):
    waste_type = WasteTypeSerializer(read_only=True)
    waste_type_id = serializers.IntegerField(read_only=True)
    estimated_subtotal = serializers.DecimalField(
        max_digits=20, decimal_places=2, read_only=True
    )
    actual_subtotal = serializers.DecimalField(
        max_digits=20, decimal_places=2, read_only=True
    )

    class Meta:
        model = SubmissionItem
        fields = [
            "id",
            "waste_type",
            "waste_type_id",
            "estimated_weight",
            "actual_weight",
            "unit_rate_snapshot",
            "estimated_subtotal",
            "actual_subtotal",
        ]
        read_only_fields = fields


class SubmissionSerializer(serializers.ModelSerializer):
    collection_point = CollectionPointSerializer(read_only=True)
    collection_point_id = serializers.IntegerField(read_only=True)
    items = SubmissionItemSerializer(many=True, read_only=True)
    estimated_weight = serializers.DecimalField(
        max_digits=20, decimal_places=2, read_only=True
    )
    actual_weight = serializers.DecimalField(
        max_digits=20, decimal_places=2, read_only=True
    )
    estimated_reward = serializers.DecimalField(
        max_digits=20, decimal_places=2, read_only=True
    )
    actual_reward = serializers.DecimalField(
        max_digits=20, decimal_places=2, read_only=True
    )

    class Meta:
        model = Submission
        fields = [
            "id",
            "status",
            "incentive_allocation",
            "collection_point",
            "collection_point_id",
            "created_at",
            "updated_at",
            "estimated_weight",
            "actual_weight",
            "estimated_reward",
            "actual_reward",
            "items",
        ]
        read_only_fields = fields


class SubmissionItemWriteSerializer(serializers.Serializer):
    waste_type = serializers.IntegerField()
    estimated_weight = serializers.DecimalField(
        max_digits=8,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )

    def validate_waste_type(self, value):
        try:
            return WasteType.objects.get(pk=value)
        except WasteType.DoesNotExist:
            raise serializers.ValidationError("Jenis sampah tidak ditemukan.")


class SubmissionWriteSerializer(serializers.Serializer):
    collection_point = serializers.IntegerField()
    incentive_allocation = serializers.ChoiceField(
        choices=Submission.IncentiveAllocation.choices,
        required=False,
        default=Submission.IncentiveAllocation.WALLET,
    )
    items = SubmissionItemWriteSerializer(many=True, allow_empty=False)

    def validate_collection_point(self, value):
        try:
            point = CollectionPoint.objects.get(pk=value)
        except CollectionPoint.DoesNotExist:
            raise serializers.ValidationError(
                "Titik pengumpulan tidak ditemukan."
            )
        instance = self.context.get("instance")
        unchanged = instance is not None and instance.collection_point_id == point.pk
        if not point.is_active and not unchanged:
            raise serializers.ValidationError(
                "Titik pengumpulan tidak tersedia."
            )
        return point

    def validate_items(self, value):
        if len(value) > MAX_ITEMS:
            raise serializers.ValidationError(
                f"Maksimal {MAX_ITEMS} jenis sampah per pengajuan."
            )

        instance = self.context.get("instance")
        kept = set()
        if instance is not None:
            kept = set(
                instance.items.values_list("waste_type_id", flat=True)
            )

        seen = set()
        for item in value:
            waste_type = item["waste_type"]
            if waste_type.pk in seen:
                raise serializers.ValidationError(
                    "Pilih setiap jenis sampah hanya satu kali."
                )
            seen.add(waste_type.pk)
            if not waste_type.is_active and waste_type.pk not in kept:
                raise serializers.ValidationError(
                    "Jenis sampah tidak tersedia."
                )
        return value
