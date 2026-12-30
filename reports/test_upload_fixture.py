from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image


def sample_report_photo():
    content = BytesIO()
    Image.new("RGB", (128, 128), "#808080").save(content, format="JPEG")
    return SimpleUploadedFile("test-report.jpg", content.getvalue(), content_type="image/jpeg")
