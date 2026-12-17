from django import forms
from django.contrib.auth import get_user_model
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, SetPasswordForm
from django.urls import reverse
from django.contrib.auth.password_validation import validate_password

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
    """Account only. The restaurant is found and confirmed in the next step (onboarding)."""

    name = forms.CharField(label="Your name", max_length=160, widget=forms.TextInput(attrs={"autofocus": True, "autocomplete": "name", "placeholder": "Your name", "id": "auth-name"}))
    email = forms.EmailField(label="Email address", max_length=150, widget=forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "you@yourrestaurant.com", "id": "auth-email"}))
    password = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "placeholder": "At least 8 characters", "id": "auth-password"}))
    agree_to_terms = forms.BooleanField(required=True, label="I agree to the Terms and Privacy Policy")

    def clean_name(self):
        return self.cleaned_data["name"].strip()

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

    def save(self):
        data = self.cleaned_data
        return User.objects.create_user(username=data["email"], email=data["email"], password=data["password"], display_name=data["name"])


class ResetRequestForm(PasswordResetForm):
    """Sends our branded reset email. The link uses SITE_URL, never the request's Host header."""

    email = forms.EmailField(label="Email address", max_length=150, widget=forms.EmailInput(attrs={"autofocus": True, "autocomplete": "email", "placeholder": "you@yourrestaurant.com", "id": "auth-email"}))

    def send_mail(self, subject_template_name, email_template_name, context, from_email, to_email, html_email_template_name=None):
        from .emails import send_templated_email

        path = reverse("password-reset-confirm", kwargs={"uidb64": context["uid"], "token": context["token"]})
        send_templated_email(to_email, "Reset your Appertivo password", "password_reset", {"reset_url": f"{settings.SITE_URL}{path}"})


class ResetSetPasswordForm(SetPasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_password1"].widget.attrs.update({"id": "auth-password", "placeholder": "At least 8 characters", "autofocus": True})
        self.fields["new_password2"].widget.attrs.update({"id": "auth-password2", "placeholder": "Repeat the password"})


class ContactForm(forms.Form):
    """Public contact form. `website` is a honeypot: real visitors never see or fill it."""

    name = forms.CharField(label="Your name", max_length=100, widget=forms.TextInput(attrs={"autocomplete": "name"}))
    email = forms.EmailField(label="Your email", widget=forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "you@yourrestaurant.com"}))
    topic = forms.ChoiceField(label="What is this about?", choices=[])
    message = forms.CharField(label="Message", max_length=3000, widget=forms.Textarea(attrs={"rows": 6, "placeholder": "Tell us the restaurant, the dish and what you expected, or just ask."}))
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .models import ContactMessage

        self.fields["topic"].choices = ContactMessage.Topic.choices
