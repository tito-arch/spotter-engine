from django.conf import settings
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from .serializers import TripPlanRequestSerializer
from .hos_engine.calculator import HOSCalculator
from .hos_engine.route import RouteService, RouteServiceError


class TripPlanView(APIView):
    """
    POST /api/trips/plan/

    Accepts trip parameters, fetches real route data from OpenRouteService,
    and returns a full HOS-compliant schedule.
    """

    def post(self, request):
        serializer = TripPlanRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data

        # --- Fetch route from ORS ----------------------------------------
        try:
            route_service = RouteService(api_key=settings.OPENROUTESERVICE_API_KEY)
            route_data = route_service.get_full_route(
                current=data["current_location"],
                pickup=data["pickup_location"],
                dropoff=data["dropoff_location"],
            )
        except RouteServiceError as exc:
            return Response(
                {"error": str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except Exception as exc:
            return Response(
                {"error": f"Unexpected routing error: {exc}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # --- Run HOS simulation ------------------------------------------
        calculator = HOSCalculator()
        schedule = calculator.calculate(
            input_data=data,
            route_data=route_data,
        )

        return Response(schedule, status=status.HTTP_200_OK)
