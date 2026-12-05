"""The refresh token travels only in an HttpOnly cookie, so scripts on the page cannot read it.

The cookie is SameSite=Strict and limited to the sign-in addresses. The two endpoints that act on it also require a
custom header, which another site cannot send without a CORS preflight that it would fail.
"""
from django.conf import settings

NAME = "hh_refresh"
PATH = "/api/v1/auth/"
HEADER = "X-Requested-With"


def put(response, token):
    # no max-age: the browser drops it when it closes; the token also expires on the server
    response.set_cookie(NAME, str(token), path=PATH, httponly=True, secure=settings.AUTH_COOKIE_SECURE,
                        samesite=settings.AUTH_COOKIE_SAMESITE)
    return response


def drop(response):
    response.delete_cookie(NAME, path=PATH, samesite=settings.AUTH_COOKIE_SAMESITE)
    return response


def read(request):
    return request.COOKIES.get(NAME, "")


def from_our_page(request):
    return bool(request.headers.get(HEADER))
