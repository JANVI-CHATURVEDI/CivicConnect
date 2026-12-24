from decimal import Decimal

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .constants import DEPARTMENTS, STATES
from .models import Profile, Report, supported_language_choices
from .uploads import extract_gps_hint
from .validation import LocationRequired, parse_coordinates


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

    def __init__(self, *args, uploads=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Location is enforced in clean() so editing can keep existing
        # coordinates or reuse EXIF data from a new photo.
        self.fields["latitude"].required = False
        self.fields["longitude"].required = False
        self.extra_uploads = list(uploads or [])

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
        image = cleaned_data.get("image")

        if category == "other" and not description and not other_issue:
            self.add_error("description", "Describe the issue so the right team can act on it.")

        # Editing a report that already has real coordinates keeps them unless
        # the resident picks a new point. A report without valid coordinates
        # can never be saved.
        if (
            latitude is None
            and longitude is None
            and self.instance is not None
            and self.instance.pk
            and "latitude" not in self.errors
            and "longitude" not in self.errors
        ):
            try:
                existing = parse_coordinates(self.instance.latitude, self.instance.longitude)
            except LocationRequired:
                existing = None
            if existing:
                latitude = Decimal(str(round(existing[0], 7)))
                longitude = Decimal(str(round(existing[1], 7)))
                cleaned_data["latitude"] = latitude
                cleaned_data["longitude"] = longitude

        # A photo's own EXIF coordinates are a real location supplied by the
        # resident, never a guess. Otherwise the resident must pick the point.
        if (
            latitude is None
            and longitude is None
            and "latitude" not in self.errors
            and "longitude" not in self.errors
        ):
            candidates = [image] + [
                upload for upload in self.extra_uploads if upload is not image and upload not in (None, "")
            ]
            for upload in candidates:
                if not upload:
                    continue
                gps_hint = extract_gps_hint(upload)
                if gps_hint:
                    latitude = Decimal(str(round(gps_hint[0], 7)))
                    longitude = Decimal(str(round(gps_hint[1], 7)))
                    cleaned_data["latitude"] = latitude
                    cleaned_data["longitude"] = longitude
                    break

        if latitude is None:
            self.add_error(
                "latitude", "Location is required. Choose the exact spot on the map before submitting."
            )
        if longitude is None:
            self.add_error(
                "longitude", "Location is required. Choose the exact spot on the map before submitting."
            )
        if latitude is not None and longitude is not None:
            try:
                parse_coordinates(latitude, longitude)
            except LocationRequired as exc:
                self.add_error("latitude", str(exc))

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
