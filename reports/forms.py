from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .constants import DEPARTMENTS, STATES
from .models import Profile, Report, supported_language_choices


class ReportForm(forms.ModelForm):
    other_issue = forms.CharField(
        required=False,
        max_length=1200,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Describe your issue",
    )

    description = forms.CharField(
        required=False,
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 5}),
    )

    state = forms.ChoiceField(choices=[("", "Select a state"), *list(STATES)])

    class Meta:
        model = Report
        fields = [
            "title",
            "description",
            "category",
            "priority",
            "image",
            "latitude",
            "longitude",
            "address",
            "state",
        ]
        widgets = {
            "latitude": forms.HiddenInput(),
            "longitude": forms.HiddenInput(),
            "title": forms.TextInput(
                attrs={"placeholder": "e.g. Deep pothole outside the school gate", "maxlength": 160}
            ),
            "address": forms.TextInput(attrs={"placeholder": "Nearest landmark or street"}),
        }

    def clean_title(self):
        title = (self.cleaned_data.get("title") or "").strip()
        if len(title) < 4:
            raise forms.ValidationError("Give the issue a short, specific title.")
        return title

    def clean(self):
        cleaned_data = super().clean()
        category = cleaned_data.get("category")
        other_issue = (cleaned_data.get("other_issue") or "").strip()
        description = (cleaned_data.get("description") or "").strip()
        latitude = cleaned_data.get("latitude")
        longitude = cleaned_data.get("longitude")

        if category == "other" and not description and not other_issue:
            self.add_error("description", "Describe the issue so the right team can act on it.")

        if (latitude is None) != (longitude is None):
            self.add_error("latitude", "Choose a location on the map or leave both coordinates empty.")
        if latitude is not None and not (-90 <= float(latitude) <= 90):
            self.add_error("latitude", "Latitude is out of range.")
        if longitude is not None and not (-180 <= float(longitude) <= 180):
            self.add_error("longitude", "Longitude is out of range.")

        cleaned_data["description"] = description
        cleaned_data["other_issue"] = other_issue
        return cleaned_data


class SignupForm(UserCreationForm):
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ["username", "email", "password1", "password2"]

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        return user


class CreateAdminForm(UserCreationForm):
    email = forms.EmailField(required=True)
    role = forms.ChoiceField(
        choices=[("officer", "Field Officer"), ("admin", "State Admin"), ("superadmin", "Super Admin")]
    )
    state = forms.ChoiceField(choices=[("", "Select a state"), *list(STATES)], required=False)
    department = forms.ChoiceField(choices=DEPARTMENTS, required=False)
    phone = forms.CharField(max_length=20, required=False)
    sms_opt_in = forms.BooleanField(required=False)

    class Meta:
        model = User
        fields = ["username", "email", "password1", "password2"]

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def clean(self):
        cleaned_data = super().clean()
        role = cleaned_data.get("role")
        state = cleaned_data.get("state")
        department = (cleaned_data.get("department") or "").strip()
        if role in ("admin", "officer") and not state:
            self.add_error("state", "Select a state for this role.")
        if role == "officer" and not department:
            self.add_error("department", "Field officers need a department so assignments stay in scope.")
        if role == "superadmin":
            cleaned_data["state"] = ""
            cleaned_data["department"] = ""
        cleaned_data["department"] = department
        cleaned_data["phone"] = (cleaned_data.get("phone") or "").strip()
        if cleaned_data.get("sms_opt_in") and not cleaned_data["phone"]:
            self.add_error("phone", "Add a phone number before opting in to SMS alerts.")
        return cleaned_data


class ProfileForm(forms.ModelForm):
    """Let a signed-in user choose the language used for translation."""

    preferred_language = forms.ChoiceField(label="Preferred language")

    class Meta:
        model = Profile
        fields = ["preferred_language"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["preferred_language"].choices = supported_language_choices()


class EditAdminForm(forms.Form):
    """Edit an existing staff member's role and scope, without passwords."""

    role = forms.ChoiceField(
        choices=[("officer", "Field Officer"), ("admin", "State Admin"), ("superadmin", "Super Admin")]
    )
    state = forms.ChoiceField(choices=[("", "Select a state"), *list(STATES)], required=False)
    department = forms.ChoiceField(choices=DEPARTMENTS, required=False)
    phone = forms.CharField(max_length=20, required=False)
    sms_opt_in = forms.BooleanField(required=False)

    def clean(self):
        cleaned_data = super().clean()
        role = cleaned_data.get("role")
        state = cleaned_data.get("state")
        department = (cleaned_data.get("department") or "").strip()
        if role in ("admin", "officer") and not state:
            self.add_error("state", "Select a state for this role.")
        if role == "officer" and not department:
            self.add_error("department", "Field officers need a department so assignments stay in scope.")
        if role == "superadmin":
            cleaned_data["state"] = ""
            cleaned_data["department"] = ""
        cleaned_data["department"] = department
        cleaned_data["phone"] = (cleaned_data.get("phone") or "").strip()
        if cleaned_data.get("sms_opt_in") and not cleaned_data["phone"]:
            self.add_error("phone", "Add a phone number before opting in to SMS alerts.")
        return cleaned_data
