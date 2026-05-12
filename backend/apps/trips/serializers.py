from rest_framework import serializers


class TripPlanRequestSerializer(serializers.Serializer):
    current_location    = serializers.CharField(max_length=200)
    pickup_location     = serializers.CharField(max_length=200)
    dropoff_location    = serializers.CharField(max_length=200)
    # Must be between 0 and 70 — values outside this range indicate
    # either a fresh cycle start or an illegal schedule.
    current_cycle_used  = serializers.FloatField(min_value=0.0, max_value=70.0)
