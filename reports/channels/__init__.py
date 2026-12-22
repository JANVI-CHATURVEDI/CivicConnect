"""Telegram channel adapter for CivicConnect.

Provides a Telegram-specific adapter implementing the ChannelAdapter interface
defined in reports.channels.base. This module is the only place that imports
Telegram code; core.py deliberately never imports Telegram code so that
a WhatsApp adapter can be added later sharing the same core logic.
"""

from .base import ChannelAdapter

__all__ = ["ChannelAdapter"]
