import mimetypes
from urllib.parse import quote

import requests
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import Storage


class PrivateSupabaseStorage(Storage):
    def __init__(self, project_url=None, bucket=None, secret_key=None):
        self.project_url = (project_url or settings.SUPABASE_STORAGE_URL).rstrip("/")
        self.bucket = bucket or settings.SUPABASE_STORAGE_BUCKET
        self.secret_key = secret_key or settings.SUPABASE_STORAGE_SECRET_KEY

    def _object_url(self, name, *, authenticated=False):
        access = "object/authenticated" if authenticated else "object"
        path = quote(name, safe="/")
        return f"{self.project_url}/storage/v1/{access}/{self.bucket}/{path}"

    def _headers(self):
        return {"apikey": self.secret_key}

    def _open(self, name, mode="rb"):
        if mode not in ("r", "rb"):
            raise ValueError("Supabase Storage files are read-only when opened.")
        response = requests.get(
            self._object_url(name, authenticated=True),
            headers=self._headers(),
            timeout=30,
        )
        if response.status_code in (400, 404):
            raise FileNotFoundError(name)
        response.raise_for_status()
        return ContentFile(response.content, name=name)

    def _save(self, name, content):
        content.seek(0)
        content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
        response = requests.post(
            self._object_url(name),
            headers={**self._headers(), "Content-Type": content_type},
            data=content.read(),
            timeout=30,
        )
        response.raise_for_status()
        return name

    def delete(self, name):
        if not name:
            return
        response = requests.delete(
            self._object_url(name),
            headers=self._headers(),
            timeout=30,
        )
        if response.status_code != 404:
            response.raise_for_status()

    def exists(self, name):
        response = requests.head(
            self._object_url(name, authenticated=True),
            headers=self._headers(),
            timeout=15,
        )
        if response.status_code in (400, 404):
            return False
        response.raise_for_status()
        return True

    def size(self, name):
        response = requests.head(
            self._object_url(name, authenticated=True),
            headers=self._headers(),
            timeout=15,
        )
        if response.status_code in (400, 404):
            raise FileNotFoundError(name)
        response.raise_for_status()
        return int(response.headers["Content-Length"])

    def url(self, name):
        return f"{settings.MEDIA_URL}{quote(name, safe='/')}"
