"""Channel adapter interface for CivicConnect.

A tiny protocol that any messaging channel (currently Telegram, with WhatsApp
to follow) must satisfy.  The core conversation logic lives in
``reports.channels.core`` and only depends on this interface — it never
imports Telegram- or WhatsApp-specific code.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ChannelSendTextInput:
    """Input for :meth:`send_text`."""

    external_id: str
    text: str
    callback_data: str | None = None


@dataclass
class ChannelSendButtonsInput:
    """Input for :meth:`send_buttons`."""

    external_id: str
    text: str
    buttons: list[str]  # label|payload pairs, e.g. ["Confirm|yes", "Cancel|no"]


@dataclass
class ChannelDownloadPhotoInput:
    """Input for :meth:`download_photo`."""

    file_id: str
    file_size: int


class ChannelAdapter:
    """Minimal interface that every messaging adapter must implement."""

    #: Human-readable name of the channel (used for logging / metrics).
    name: str = "unknown"

    def send_text(self, inp: ChannelSendTextInput) -> None:
        """Send a plain text message to the channel."""
        raise NotImplementedError

    def send_buttons(self, inp: ChannelSendButtonsInput) -> None:
        """Send a text message with reply buttons."""
        raise NotImplementedError

    def download_photo(self, inp: ChannelDownloadPhotoInput) -> bytes:
        """Download a photo given its Telegram file_id.

        Returns the raw image bytes.  The caller is responsible for
        validating size / format before passing the bytes to the standard
        upload validation.
        """
        raise NotImplementedError
