import json
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from .services import RouteError, plan_route

def health(request):
    return JsonResponse({"status": "ok"})

@csrf_exempt
def route_view(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST JSON: {\"start\": \"Chicago, IL\", \"finish\": \"Dallas, TX\"}"}, status=405)
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Body must be JSON."}, status=400)
    start, finish = body.get("start"), body.get("finish")
    if not start or not finish:
        return JsonResponse({"error": "Both 'start' and 'finish' are required (US place or 'lat,lng')."}, status=400)
    try:
        return JsonResponse(plan_route(start, finish))
    except RouteError as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    except Exception:
        return JsonResponse({"error": "Routing service unavailable, please retry."}, status=502)
