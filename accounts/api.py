from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response


def _credentials(request):
    data = request.data if isinstance(request.data, dict) else {}
    username, password = data.get("username"), data.get("password")
    if not isinstance(username, str) or not isinstance(password, str) or not username.strip() or not password:
        return None, None
    if "\x00" in username or "\x00" in password:  # Postgres cannot store NUL; reject instead of crashing
        return None, None
    return username.strip(), password


def _token_response(user, code):
    token, _ = Token.objects.get_or_create(user=user)
    return Response({"token": token.key, "username": user.username}, status=code)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def signup(request):
    username, password = _credentials(request)
    if username is None:
        return Response({"error": "username and password are required"}, status=400)
    if len(username) > 150:
        return Response({"error": "username is too long"}, status=400)
    if User.objects.filter(username__iexact=username).exists():
        return Response({"error": "that username is taken"}, status=400)
    try:
        validate_password(password, User(username=username))
    except ValidationError as exc:
        return Response({"error": " ".join(exc.messages)}, status=400)
    try:
        # The exists() check above is only for a friendly message. Two signups with the same name at the same
        # instant can both pass it; the database's unique constraint decides, and the loser gets a 400, not a 500.
        with transaction.atomic():
            user = User.objects.create_user(username=username, password=password)
    except IntegrityError:
        return Response({"error": "that username is taken"}, status=400)
    return _token_response(user, status.HTTP_201_CREATED)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def login(request):
    username, password = _credentials(request)
    user = authenticate(username=username, password=password) if username else None
    if user is None:
        return Response({"error": "wrong username or password"}, status=400)
    return _token_response(user, status.HTTP_200_OK)
