from django import forms

from apps.restaurants.models import Restaurant


class RestaurantForm(forms.ModelForm):
    class Meta:
        model = Restaurant
        fields = ["name", "address", "city", "region", "postal_code", "phone", "website", "cuisine"]
        labels = {"name": "Restaurant name", "region": "State / region", "postal_code": "Postal code"}


class SettingsForm(forms.Form):
    display_name = forms.CharField(label="Your name", max_length=160, required=False)
