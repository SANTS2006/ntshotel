from rest_framework.views import exception_handler


def api_exception_handler(exc, context):
    """Consistent error envelope: {"error": {"code", "detail"}}."""
    response = exception_handler(exc, context)
    if response is None:
        return None
    detail = response.data
    code = getattr(exc, "default_code", "error")
    response.data = {"error": {"code": code, "detail": detail}}
    return response
