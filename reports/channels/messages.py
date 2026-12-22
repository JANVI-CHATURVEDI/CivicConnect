"""All user-facing Telegram bot copy in one place.

Each situation has a named constant or function here; ``core.py`` and
``notifications.py`` must not carry inline bot text of their own.
"""

from __future__ import annotations


class BotText(str):
    """A reply string that can carry inline keyboard metadata."""

    keyboard: list[list[tuple[str, str]]] | None = None
    edit_placeholder: bool = False

    def __new__(cls, text: str, keyboard=None, edit_placeholder: bool = False):
        obj = super().__new__(cls, text)
        obj.keyboard = keyboard
        obj.edit_placeholder = edit_placeholder
        return obj


def reply(text: str, keyboard=None, edit_placeholder: bool = False) -> BotText:
    return BotText(text, keyboard=keyboard, edit_placeholder=edit_placeholder)


def exif_offer(address: str) -> str:
    return "\n".join(
        [
            f"Your photo includes GPS coordinates near: {address}",
            "Should I use this photo location?",
            "  Yes, use this - Use the photo location",
            "  No, send location - Send a pin or type the address",
        ]
    )


def exif_invalid() -> str:
    return "That photo location is not valid. Please send your location pin or type the full address."


def exif_declined() -> str:
    return (
        "Okay, I won't use the photo location. Please send your location pin, or "
        "type the full address and I will verify it."
    )


def ask_location() -> str:
    return "Please send your location pin, or type the full address and I will verify it."


def stored_photo_damaged_resend() -> str:
    return "The stored photo is damaged. Please send the photo again."


def stored_photo_damaged_start_over() -> str:
    return "The stored photo is damaged. Type /new to start again."


def photo_mismatch(failed: int) -> str:
    return (
        f"Photo {failed} does not show a public infrastructure problem. Please send another photo.\n"
        "Please send another photo. Your draft was kept."
    )


def photo_unclear(failed: int) -> str:
    return (
        f"Photo {failed} is unclear. Please send a clearer photo of the issue.\n"
        "Please send another photo. Your draft was kept."
    )


def photo_error_retry() -> str:
    return (
        "AI could not check the photo right now. Your draft and photo were kept. Please try again.\n"
        "Reply 'retry' to check the photo again, or send another photo."
    )


def rate_limited() -> str:
    return "You're sending messages too quickly. Please wait a moment before sending another."


def cancelled_state() -> str:
    return "Your request has been cancelled. Type /new to start over."


def photo_received_ask_location() -> str:
    return "Photo received.\nNow send your location pin, or type the full address and I will verify it."


def location_invalid(exc: str) -> str:
    return f"{exc}\n{ask_location()}"


def location_retry_before() -> str:
    return "Please send your location pin, or type the full address and I will verify it, before retrying."


def location_skip() -> str:
    return (
        "A location is required before a report can be submitted. "
        "Please send your exact location pin, or type the full address."
    )


def address_not_found() -> str:
    return (
        "I could not find that address. Please send a more specific address or "
        "landmark, or send your location pin."
    )


def address_verify_failed() -> str:
    return "I could not verify that address right now. Please try again, or send your location pin."


def state_prompt() -> str:
    return (
        "Which state is this issue in? Reply with a state name or code, for example UP or Uttar Pradesh.\n"
        "Type /cancel to stop."
    )


def welcome(linked: bool) -> str:
    lines = [
        "Welcome to CivicConnect Telegram bot!",
        "I can help you report local infrastructure issues and check your report status.",
        "Main menu:",
        "/new - Create a new report",
        "/status <id> - Check a report's status",
        "/myreports - List your reports",
        "/help - Show this help message",
    ]
    if not linked:
        lines.append(
            "To create or follow reports, link your account first: "
            "open your profile page on the website and press 'Connect Telegram'."
        )
    return "\n".join(lines)


def link_code_invalid() -> str:
    return (
        "That link code is invalid or has expired.\nGenerate a new one from your profile page on the website."
    )


def link_success(username: str) -> str:
    return (
        f"Your Telegram chat is now linked to {username}. ✅\n"
        "Use /new to create a report, or /myreports to see your reports."
    )


def new_report() -> str:
    return (
        "OK, let's create a new report. 📝\n"
        "Please send a photo of the issue (you can also add a caption).\n"
        "Or type /cancel to stop."
    )


def status_missing_id() -> str:
    return "Please provide a report ID: /status <report_id>"


def status_invalid_id() -> str:
    return "Please provide a numeric report ID: /status <report_id>"


def link_first_status() -> str:
    return (
        "Please link your account on the website first. "
        "Use the 'Connect Telegram' button on your profile page."
    )


def report_not_found() -> str:
    return "Report not found."


def status_report(report_id: int, status_label: str, title: str, time_info: str) -> str:
    return "\n".join(
        [
            f"Report #{report_id}",
            f"Status: {status_label}",
            f"{title}",
            f"{time_info}",
            "",
            "Use /myreports to see all your reports, or /new to create another.",
        ]
    )


def myreports_empty() -> str:
    return "You haven't created any reports yet. Use /new to create one."


def myreports_list(entries: list[tuple[int, str, str, int]], total: int) -> str:
    lines = ["Your recent reports (most recent first):"]
    for report_id, title, status_label, days in entries:
        age_str = f" {days} day(s) ago" if days > 0 else " just now"
        lines.append(f"Report #{report_id}: {title} — {status_label}{age_str}")
    if total > 10:
        lines.append(f"... and {total - 10} more")
    lines.append("Use /new to create a new report, or /status <id> to check a specific report.")
    return "\n".join(lines)


def cancel() -> str:
    return (
        "Your report creation has been cancelled. 🛑\n"
        "Type /new to start over, or /myreports to see your existing reports."
    )


def help_text() -> str:
    return "\n".join(
        [
            "CivicConnect Telegram bot help:",
            "",
            "/start — Welcome message and main menu",
            "/new — Start creating a new report",
            "/status <id> — Check a report's status",
            "/myreports — List your reports",
            "/cancel — Cancel current report creation",
            "",
            "To create a report:",
            "1. Send a photo (optionally with a caption describing the issue)",
            "2. Send an exact location pin using Telegram's location attachment",
            "3. Review the auto-generated summary",
            "4. Confirm to submit the report,",
            "   or use 'Change category' to modify",
        ]
    )


def photo_received_ask_location_caption(caption: str | None = None) -> str:
    lines = ["Great! I received your photo. 📸"]
    if caption:
        lines.append(f"Caption noted: {caption}")
    lines.append(
        "Where is the issue? Send your exact location pin, or type the full address and I will verify it."
    )
    return "\n".join(lines)


def photo_checked_ask_location() -> str:
    return "The photo was checked. Now send your location pin, or type the full address and I will verify it."


def waiting_for_photo() -> str:
    return "I'm waiting for your photo. 📸\nPlease send a photo of the issue, or type /cancel to stop."


def summary_replies(draft: dict) -> str:
    return "\n".join(
        [
            "Here's a summary of your report for review: 📋",
            format_summary(draft),
            "Please confirm the details are correct:",
            "  Confirm - Submit this report",
            "  Change category - Modify the category",
            "  Cancel - Stop and discard",
        ]
    )


def change_category_prompt(categories) -> str:
    lines = ["Choose a category by replying with its code:"]
    lines.extend(f"  {code} - {label}" for code, label in categories)
    return "\n".join(lines)


def unknown_category(codes) -> str:
    return "Unknown category. Reply with one of: " + ", ".join(codes)


def not_linked_confirm() -> str:
    return (
        "Please link your account first: open your profile page on the website and press 'Connect Telegram'."
    )


def daily_limit() -> str:
    return "You have reached the limit of 5 reports per day. Please try again tomorrow."


def no_photo_stored() -> str:
    return "No photo stored for this report. Type /new to start again."


def photo_unusable(detail: str) -> str:
    return f"That photo could not be used: {detail}\nType /new to try again."


def confirm_location_missing(exc: str) -> str:
    return (
        f"{exc} A report cannot be submitted without a valid location.\n"
        "Please send your location pin using Telegram's location attachment."
    )


def confirm_state_missing() -> str:
    return (
        "I couldn't determine the state from the location.\n"
        "Which state is this issue in? Reply with a state name or code, for example UP or Uttar Pradesh."
    )


def confirm_mismatch() -> str:
    return (
        "That photo does not show a public infrastructure problem. Please send another photo.\n"
        "Please send another photo. Your draft was kept."
    )


def report_submitted(report_id: int, status_label: str, site_url: str) -> str:
    lines = [
        f"Your report was submitted. ✅ Ticket #{report_id}",
        f"Status: {status_label}",
    ]
    if site_url:
        lines.append(f"Track it here: {site_url}/reports/{report_id}/")
    lines.append("Type /new to create another report.")
    return "\n".join(lines)


def format_summary(draft: dict) -> str:
    title = draft.get("title", "")[:80]
    description = draft.get("description", "")[:200]
    category = draft.get("category", "other")
    hazards = draft.get("hazards", [])
    hazards_str = ", ".join(hazards[:3]) if hazards else "—"
    state = draft.get("state") or "not set"
    language = draft.get("language", "en")
    confidence = draft.get("confidence", 0.0)
    lines = [
        f"Title: {title}",
        f"Description: {description}",
        f"Category: {category}",
        f"State: {state}",
        f"Hazards: {hazards_str}",
        f"Language: {language}",
        f"Confidence: {confidence:.2f}",
    ]
    return "\n".join(lines)


def status_notification(report_id: int, status_label: str, site_url: str) -> str:
    message = f"Report #{report_id} is now {status_label}"
    if site_url:
        message = f"{message}\nView it at {site_url}/reports/{report_id}/"
    return message


LOCATION_PLACEHOLDER = "Location provided"
DEFAULT_TITLE = "Issue report"
DEFAULT_DESCRIPTION = "No description provided"
EXIF_ADDRESS_FALLBACK = "the photo location"
EXIF_BUTTON_YES_LABEL = "Yes, use this"
EXIF_BUTTON_NO_LABEL = "No, send location"


def status_time_info(days: int, hours: int) -> str:
    if days > 0 or hours > 0:
        return f" (created {days}d {hours}h ago)"
    return " (just now)"
