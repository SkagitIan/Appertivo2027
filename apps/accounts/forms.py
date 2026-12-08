from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.utils.crypto import get_random_string
from django.utils.text import slugify

from apps.restaurants.models import Restaurant

from .models import Organization, OrganizationMembership

User = get_user_model()


class LoginForm(AuthenticationForm):
    """Owners log in with the email they signed up with (stored as the username)."""

    username = forms.CharField(
        label="Email address",
        widget=forms.TextInput(attrs={"autofocus": True, "autocomplete": "username", "placeholder": "you@yourrestaurant.com", "id": "auth-email"}),
    )
    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "placeholder": "Your password", "id": "auth-password"}),
    )
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "That email and password do not match. Please try again.",
    }

    def clean_username(self):
        value = self.cleaned_data["username"].strip()
        return value.lower() if "@" in value else value


class SignupForm(forms.Form):
    name = forms.CharField(label="Your name", max_length=160, widget=forms.TextInput(attrs={"autofocus": True, "autocomplete": "name", "placeholder": "Your name", "id": "auth-name"}))
    restaurant_name = forms.CharField(label="Restaurant name", max_length=200, widget=forms.TextInput(attrs={"placeholder": "Your restaurant", "id": "auth-restaurant"}))
    email = forms.EmailField(label="Email address", max_length=150, widget=forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "you@yourrestaurant.com", "id": "auth-email"}))
    password = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "placeholder": "At least 8 characters", "id": "auth-password"}))

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean_restaurant_name(self):
        return self.cleaned_data["restaurant_name"].strip()

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(username__iexact=email).exists() or User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists. Try logging in instead.")
        return email

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("password")
        if password:
            candidate = User(username=cleaned.get("email", ""), email=cleaned.get("email", ""), display_name=cleaned.get("name", ""))
            try:
                validate_password(password, user=candidate)
            except forms.ValidationError as error:
                self.add_error("password", error)
        return cleaned

    @transaction.atomic
    def save(self):
        data = self.cleaned_data
        user = User.objects.create_user(username=data["email"], email=data["email"], password=data["password"], display_name=data["name"])
        organization = Organization.objects.create(name=data["restaurant_name"], slug=self._unique_slug(data["restaurant_name"]), created_by=user)
        OrganizationMembership.objects.create(organization=organization, user=user, role=OrganizationMembership.Role.OWNER)
        Restaurant.objects.create(organization=organization, name=data["restaurant_name"], created_by=user)
        return user

    @staticmethod
    def _unique_slug(name):
        base = slugify(name)[:40] or "restaurant"
        slug = base
        while Organization.objects.filter(slug=slug).exists():
            slug = f"{base}-{get_random_string(6, 'abcdefghijklmnopqrstuvwxyz0123456789')}"
        return slug
