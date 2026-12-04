from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import User


class SignupForm(UserCreationForm):
    restaurant_name = forms.CharField(max_length=200, label="Restaurant name")

    class Meta(UserCreationForm.Meta):
        model = User
