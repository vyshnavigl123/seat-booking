from django.contrib.auth import login
from django.contrib.auth.forms import UserCreationForm
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render


def signup(request):
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():  # same race as the API: the unique constraint decides
                user = form.save()
        except IntegrityError:
            form.add_error("username", "A user with that username already exists.")
        else:
            login(request, user)
            return redirect("event_list")
    return render(request, "accounts/signup.html", {"form": form})
