from django import forms

from apps.restaurants.models import Restaurant


class RestaurantForm(forms.ModelForm):
    class Meta:
        model = Restaurant
        fields = ["name", "address", "city", "region", "postal_code", "phone", "website", "cuisine"]
        labels = {"name": "Restaurant name", "region": "State / region", "postal_code": "Postal code"}


class SettingsForm(forms.Form):
    display_name = forms.CharField(label="Your name", max_length=160, required=False)


class ManualRestaurantForm(forms.Form):
    """For restaurants that can't be found on Google Maps."""

    name = forms.CharField(label="Restaurant name", max_length=200)
    address = forms.CharField(label="Street address", max_length=300, required=False)
    city = forms.CharField(label="City", max_length=120, required=False)
    region = forms.CharField(label="State / region", max_length=120, required=False)

    def clean_name(self):
        return self.cleaned_data["name"].strip()
