"""All user-facing Telegram bot copy and inline keyboards in one place.

Each situation has a named constant or function here; ``core.py``,
``webhook.py``, ``jobs.py`` and ``notifications.py`` must not carry inline
bot text of their own.
"""

from __future__ import annotations

import re

# ── Callback payloads ────────────────────────────────────────────────
CB_REPORT = "menu_report"
CB_MYREPORTS = "menu_myreports"
CB_HELP = "menu_help"
CB_MENU = "menu_home"
CB_RETRY = "retry"
CB_CANCEL = "cancel"
CB_SUBMIT = "confirm"
CB_EDIT_CATEGORY = "change_category"
CB_VIEW_STATUS = "view_status"
CB_ADD_PHOTO = "add_photo"
CB_NEW_REPORT = "new_report"
CB_EXIF_YES = "exif_confirm_yes"
CB_EXIF_NO = "exif_confirm_no"
CB_CATEGORY_PREFIX = "category:"
CB_VIEW_STATUS_PREFIX = "view_status:"
CB_ADD_PHOTO_PREFIX = "add_photo:"
CB_ADDRESS_PICK_PREFIX = "address_pick:"
CB_ADDRESS_NONE = "address_none"
CB_SHARE_LOCATION = "share_location"
CB_RESOLUTION_YES_PREFIX = "resolution_yes:"
CB_RESOLUTION_NO_PREFIX = "resolution_no:"

# ── Button labels ────────────────────────────────────────────────────
BTN_RETRY = "Retry"
BTN_CANCEL = "Cancel"
BTN_SUBMIT = "Submit"
BTN_EDIT_CATEGORY = "Edit category"
BTN_YES_USE_THIS = "Yes use this"
BTN_NO_SEND_LOCATION = "No send location"
BTN_REPORT = "Report a problem"
BTN_MYREPORTS = "My reports"
BTN_HELP = "Help"
BTN_VIEW_STATUS = "View status"
BTN_ADD_PHOTO = "Add another photo"
BTN_NEW_REPORT = "New report"
BTN_YES_FIXED = "Yes, fixed"
BTN_NO_STILL_BROKEN = "No, still broken"
BTN_TRY_AGAIN = "Try again"
BTN_SHARE_LOCATION = "Share my location"
BTN_ADDRESS_NONE = "None of these"

# ── Exact base wording required by the product brief ─────────────────
PHOTO_RECEIVED_TEXT = "Got your photo. Checking it now..."
NOT_CIVIC_PROBLEM_TEXT = (
    "This photo doesn't seem to show a civic problem, like a pothole, garbage, "
    "a broken streetlight, or a water leak. Please send a clear photo of the issue."
)
PHOTO_CHECK_FAILED_TEXT = (
    "I couldn't check your photo just now. Nothing is lost. Tap Retry, or send another photo."
)
ASK_LOCATION_TEXT = (
    "Where is this? Tap the paperclip, choose Location, and send a pin. Or type the street address."
)
LOCATION_NOT_FOUND_TEXT = (
    "I couldn't find that address. Please send a location pin, or type the street, area, and city."
)
NOT_LINKED_TEXT = (
    "To report a problem, link your account first: open the website, go to Profile, and tap Connect Telegram."
)
GENERIC_ERROR_TEXT = "Something went wrong on my side. Nothing was lost. Please try again in a moment."
WATCHDOG_TEXT = "This is taking longer than usual. I'm still working on it."

# ── Internal data defaults ───────────────────────────────────────────
LOCATION_PLACEHOLDER = "Location provided"
DEFAULT_TITLE = "Issue report"
DEFAULT_DESCRIPTION = "No description provided"
EXIF_ADDRESS_FALLBACK = "the photo location"
MAX_REPORT_PHOTOS = 6

# ── Commands registered with setMyCommands ───────────────────────────
COMMANDS = [
    ("start", "Start the bot"),
    ("new", "Report a problem"),
    ("status", "Check a report"),
    ("myreports", "Your reports"),
    ("help", "Get help"),
    ("cancel", "Cancel"),
]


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


# ── Keyboards ────────────────────────────────────────────────────────
# Each situation uses exactly one of these sets, never a mix.
def main_menu_keyboard():
    return [
        [(BTN_REPORT, CB_REPORT), (BTN_MYREPORTS, CB_MYREPORTS)],
        [(BTN_HELP, CB_HELP)],
    ]


def cancel_keyboard():
    return [[(BTN_CANCEL, CB_CANCEL)]]


def location_keyboard():
    return [[(BTN_SHARE_LOCATION, CB_SHARE_LOCATION), (BTN_CANCEL, CB_CANCEL)]]


def retry_cancel_keyboard():
    return [[(BTN_RETRY, CB_RETRY), (BTN_CANCEL, CB_CANCEL)]]


def confirm_location_keyboard():
    return [
        [(BTN_YES_USE_THIS, CB_EXIF_YES), (BTN_SHARE_LOCATION, CB_SHARE_LOCATION)],
        [(BTN_CANCEL, CB_CANCEL)],
    ]


def summary_keyboard():
    return [
        [(BTN_SUBMIT, CB_SUBMIT), (BTN_EDIT_CATEGORY, CB_EDIT_CATEGORY)],
        [(BTN_CANCEL, CB_CANCEL)],
    ]


def post_submit_keyboard(report_id: int):
    return [
        [
            (BTN_VIEW_STATUS, f"{CB_VIEW_STATUS_PREFIX}{report_id}"),
            (BTN_ADD_PHOTO, f"{CB_ADD_PHOTO_PREFIX}{report_id}"),
        ],
        [(BTN_NEW_REPORT, CB_NEW_REPORT)],
    ]


def after_cancel_keyboard():
    return [[(BTN_REPORT, CB_REPORT)]]


def address_suggestions_keyboard(labels):
    rows = [[(str(label)[:60], f"{CB_ADDRESS_PICK_PREFIX}{index}")] for index, label in enumerate(labels)]
    rows.append([(BTN_ADDRESS_NONE, CB_ADDRESS_NONE), (BTN_CANCEL, CB_CANCEL)])
    return rows


def category_keyboard(categories):
    rows = []
    row = []
    for code, label in categories:
        row.append((label, f"{CB_CATEGORY_PREFIX}{code}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([(BTN_CANCEL, CB_CANCEL)])
    return rows


def resolution_keyboard(report_id: int):
    return [
        [
            (BTN_YES_FIXED, f"{CB_RESOLUTION_YES_PREFIX}{report_id}"),
            (BTN_NO_STILL_BROKEN, f"{CB_RESOLUTION_NO_PREFIX}{report_id}"),
        ]
    ]


# ── Conversation messages ────────────────────────────────────────────
def welcome(linked: bool) -> BotText:
    text = (
        "Hi! I'm the CivicConnect helper. I can help you report a local problem "
        "and check what's happening with your reports. "
        "Tap Report a problem to start, or use /new, /status, /myreports, or /help."
    )
    if not linked:
        text = f"{text} {NOT_LINKED_TEXT}"
    return reply(text, main_menu_keyboard())


def menu() -> BotText:
    return reply(
        "What would you like to do? Tap a button below, or type /new, /status, /myreports, or /help.",
        main_menu_keyboard(),
    )


def help_text() -> BotText:
    text = (
        "Here's how I can help:\n"
        "/new - report a problem\n"
        "/status N - check a report\n"
        "/myreports - see your reports\n"
        "/menu - show the buttons\n"
        "/cancel - stop what you're doing\n"
        "To report a problem, tap Report a problem and send a clear photo. "
        "I'll ask where it is, then show the details so you can submit them."
    )
    return reply(text, main_menu_keyboard())


def cancel() -> BotText:
    return reply(
        "Okay, I've cancelled this. Tap Report a problem or type /new whenever you want to start again.",
        after_cancel_keyboard(),
    )


def cancelled_state() -> BotText:
    return cancel()


def new_report() -> BotText:
    return reply(
        "Let's report a problem. Send a photo of the issue, and add a caption if "
        "you like. Tap Cancel to stop at any time.",
        cancel_keyboard(),
    )


def waiting_for_photo() -> BotText:
    return reply(
        "I'm waiting for a photo of the problem. Please send a clear photo, or tap Cancel to stop.",
        cancel_keyboard(),
    )


def photo_received_ask_location_caption(caption: str | None = None) -> BotText:
    return ask_location()


def photo_checking() -> BotText:
    return reply(PHOTO_RECEIVED_TEXT)


def unexpected_location() -> BotText:
    return reply(
        "I can only use a location while reporting a problem. Tap Report a problem and send a photo first.",
        main_menu_keyboard(),
    )


def unexpected_photo() -> BotText:
    return reply(
        "To report a problem, tap Report a problem first, then send the photo.",
        main_menu_keyboard(),
    )


def photo_checked_ask_location() -> BotText:
    return ask_location()


def ask_location() -> BotText:
    return reply(ASK_LOCATION_TEXT, location_keyboard())


def photo_received_ask_location() -> BotText:
    return ask_location()


def exif_offer(address: str) -> BotText:
    return reply(
        f"Your photo has a location near {address}. Tap Yes use this to use it, or send a pin.",
        confirm_location_keyboard(),
    )


def location_confirm_offer(address: str, source: str = "coords") -> BotText:
    kind = "Google Maps link" if source == "link" else "coordinates"
    return reply(
        f"I found this location near {address}. Tap Yes use this to use the {kind}, or tap Cancel.",
        confirm_location_keyboard(),
    )


def location_declined(source: str = "") -> BotText:
    kind = "that Google Maps link" if source == "link" else "those coordinates"
    return reply(
        f"Okay, I won't use {kind}. Please send a pin, or type the street, area, and city.",
        location_keyboard(),
    )


def exif_invalid() -> BotText:
    return reply(
        "That photo location didn't work. Please send a pin, or type the street, area, and city.",
        location_keyboard(),
    )


def exif_declined() -> BotText:
    return reply(
        "Okay, I won't use the photo location. Please send a pin, or type the street, area, and city.",
        location_keyboard(),
    )


def photo_mismatch(failed: int = 1) -> BotText:
    return reply(NOT_CIVIC_PROBLEM_TEXT, cancel_keyboard())


def photo_unclear(failed: int = 1) -> BotText:
    return reply(
        "I couldn't see the problem clearly in that photo. Please send a closer, "
        "brighter photo of the issue.",
        cancel_keyboard(),
    )


def photo_error_retry() -> BotText:
    return reply(PHOTO_CHECK_FAILED_TEXT, retry_cancel_keyboard())


def stored_photo_damaged_resend() -> BotText:
    return reply(
        "I couldn't read the photo saved with this report. Please send it again.",
        cancel_keyboard(),
    )


def stored_photo_damaged_start_over() -> BotText:
    return reply(
        "I couldn't read the photo saved with this report. Tap Report a problem to start again.",
        main_menu_keyboard(),
    )


def photo_too_large() -> BotText:
    return reply(
        "That photo is too large. Please send a smaller photo under 5 MB.",
        cancel_keyboard(),
    )


def photo_invalid() -> BotText:
    return reply(
        "I couldn't use that photo. Please send a clear JPG or PNG photo of the issue.",
        cancel_keyboard(),
    )


def too_many_photos() -> BotText:
    return reply(
        "You can add up to 6 photos for one report. Please send a new report for any extra photos.",
        cancel_keyboard(),
    )


def rate_limited() -> BotText:
    return reply(
        "You're sending messages too quickly. Please wait a moment, then try again.",
        retry_cancel_keyboard(),
    )


def location_invalid(exc: str = "") -> BotText:
    return reply(
        "That location didn't look right. Please send a pin, or type the street, area, and city.",
        location_keyboard(),
    )


def location_retry_before() -> BotText:
    return reply(
        "Please send the location first. Tap the paperclip, choose Location, and "
        "send a pin, or type the street address.",
        location_keyboard(),
    )


def location_skip() -> BotText:
    return reply(
        "A location is needed before I can submit the report. Please send a pin, "
        "or type the street, area, and city.",
        location_keyboard(),
    )


def address_not_found() -> BotText:
    return reply(LOCATION_NOT_FOUND_TEXT, location_keyboard())


def address_verify_failed() -> BotText:
    return reply(
        "I couldn't check that address just now. Please send a location pin, or "
        "try typing the street, area, and city again.",
        location_keyboard(),
    )


def address_suggestions(suggestions, language: str = "en", variant: int = 0) -> BotText:
    labels = list(suggestions)[:3]
    prompt = {
        "hi": ("क्या आपका मतलब इनमें से कोई एक जगह है? सही जगह पर टैप करें, या None of these पर टैप करें।"),
        "hinglish": (
            "Kya aapka matlab inmein se koi ek jagah hai? Sahi jagah par tap karein, "
            "ya None of these par tap karein."
        ),
    }.get(language, "Did you mean one of these places? Tap the one you mean, or tap None of these.")
    return reply(prompt, address_suggestions_keyboard(labels))


_ADDRESS_QUESTIONS = {
    "en": {
        "city": ["Which city is this in?", "Which city is the problem in?"],
        "area": ["Which area or colony is it in?", "Which locality or colony is this in?"],
        "landmark": [
            "Which landmark is it near - a school, temple, market, hospital, bus stop, or railway station?",
            "What is nearby - a school, temple, market, hospital, bus stop, or railway station?",
        ],
        "general": ["Which area or landmark is it near?", "What is nearby that I can search for?"],
    },
    "hi": {
        "city": ["यह किस शहर में है?", "समस्या किस शहर में है?"],
        "area": ["यह किस क्षेत्र या कॉलोनी में है?", "यह किस मोहल्ले या कॉलोनी में है?"],
        "landmark": [
            "यह किस लैंडमार्क के पास है - स्कूल, मंदिर, बाजार, अस्पताल, बस स्टॉप या रेलवे स्टेशन?",
            "पास में क्या है - स्कूल, मंदिर, बाजार, अस्पताल, बस स्टॉप या रेलवे स्टेशन?",
        ],
        "general": ["यह किस क्षेत्र या लैंडमार्क के पास है?", "मैं किस पास की जगह को खोजूं?"],
    },
    "hinglish": {
        "city": ["Yeh kis city mein hai?", "Problem kis sheher mein hai?"],
        "area": ["Yeh kis area ya colony mein hai?", "Yeh kis mohalle ya colony mein hai?"],
        "landmark": [
            "Yeh kis landmark ke paas hai - school, temple, market, hospital, bus stop, ya railway station?",
            "Paas mein kya hai - school, temple, market, hospital, bus stop, ya railway station?",
        ],
        "general": ["Yeh kis area ya landmark ke paas hai?", "Main kis paas ki jagah search karun?"],
    },
}


def address_question_text(
    missing: str = "",
    language: str = "en",
    variant: int = 0,
    model_question: str = "",
    last_question: str = "",
) -> str:
    """Pick a localised, non-repeating single-piece address question."""
    lang = language if language in _ADDRESS_QUESTIONS else "en"
    piece = missing if missing in ("city", "area", "landmark") else "general"
    cleaned_model = " ".join(str(model_question or "").split())[:220]
    candidate = ""
    if cleaned_model:
        if lang == "en":
            candidate = cleaned_model
        elif lang == "hi" and re.search(r"[\u0900-\u097F]", cleaned_model):
            candidate = cleaned_model
        elif lang == "hinglish" and not re.search(r"[\u0900-\u097F]", cleaned_model):
            candidate = cleaned_model
    last = " ".join(str(last_question or "").split())
    if candidate and candidate != last:
        return candidate
    templates = _ADDRESS_QUESTIONS[lang][piece]
    start = max(0, int(variant or 0)) % len(templates)
    for offset in range(len(templates)):
        option = templates[(start + offset) % len(templates)]
        if option != last:
            return option
    return templates[start]


def address_question(question: str) -> BotText:
    return reply(str(question), location_keyboard())


def location_link_unresolved() -> BotText:
    return reply(
        "I couldn't read a location from that link. Paste the full Google Maps link, "
        "share a location pin, or type coordinates like 26.4499, 80.3319.",
        location_keyboard(),
    )


def location_coords_invalid() -> BotText:
    return reply(
        "Those coordinates don't look like a place in India. Please share a location pin, "
        "paste a Google Maps link, or type an address.",
        location_keyboard(),
    )


def location_wrong_state() -> BotText:
    return reply(
        "That location isn't in the state you chose for this report. Please send a pin, "
        "a Google Maps link, coordinates, or an address inside that state.",
        location_keyboard(),
    )


def address_fallback(language: str = "en") -> BotText:
    options = {
        "hi": (
            "मुझे वह जगह अब भी नहीं मिली। Share my location से लोकेशन पिन भेजें, "
            "Google Maps लिंक पेस्ट करें, 26.4499, 80.3319 जैसे निर्देशांक टाइप करें, या Cancel टैप करें।"
        ),
        "hinglish": (
            "Mujhe woh jagah abhi bhi nahi mili. Share my location se location pin bhejein, "
            "Google Maps link paste karein, 26.4499, 80.3319 jaise coordinates type karein, "
            "ya Cancel tap karein."
        ),
    }
    return reply(
        options.get(
            language,
            "I still couldn't find that place. Send a location pin with Share my location, "
            "paste a Google Maps link, type coordinates like 26.4499, 80.3319, or tap Cancel.",
        ),
        location_keyboard(),
    )


def address_rate_limited() -> BotText:
    return reply(
        "Too many address lookups for now. Please wait a little, then send a location pin "
        "or area name again.",
        location_keyboard(),
    )


def photo_location_hint(text: str) -> BotText:
    visible = " ".join(str(text or "").replace("'", "").split())[:60]
    return reply(
        f"I can see '{visible}' in your photo. Is it near there? Send the area or a location pin.",
        location_keyboard(),
    )


def state_prompt() -> BotText:
    return reply(
        "Which state is the problem in? Type a state name or code, for example UP or Uttar Pradesh.",
        cancel_keyboard(),
    )


def link_code_invalid() -> BotText:
    return reply(
        "That link code is invalid or has expired. Open the website, go to "
        "Profile, and tap Connect Telegram to get a new code.",
        main_menu_keyboard(),
    )


def link_success(username: str = "") -> BotText:
    return reply(
        "Your Telegram account is linked. You can now report a problem or check your reports.",
        main_menu_keyboard(),
    )


def not_linked() -> BotText:
    return reply(NOT_LINKED_TEXT, main_menu_keyboard())


def not_linked_confirm() -> BotText:
    return not_linked()


def link_first_status() -> BotText:
    return not_linked()


def status_missing_id() -> BotText:
    return reply(
        "Which report should I check? Type /status followed by the report number, like /status 12.",
        main_menu_keyboard(),
    )


def status_invalid_id() -> BotText:
    return reply(
        "That report number didn't look right. Please type it as digits, like /status 12.",
        main_menu_keyboard(),
    )


def report_not_found() -> BotText:
    return reply(
        "I couldn't find that report. It may have been deleted, or the number may be wrong.",
        main_menu_keyboard(),
    )


def report_closed(report_id: int) -> BotText:
    return reply(
        f"Report #{report_id} is closed. If the problem is back, tap Report a problem to send a new one.",
        main_menu_keyboard(),
    )


def status_report(
    report_id: int,
    status_label: str,
    title: str,
    time_info: str = "",
    site_url: str = "",
) -> BotText:
    parts = [f"Report #{report_id} is {status_label}: {title}."]
    if site_url:
        parts.append(f"You can see it here: {site_url}/reports/{report_id}/")
    parts.append("Type /myreports to see all your reports, or /new to report another problem.")
    return reply(" ".join(parts), main_menu_keyboard())


def myreports_empty() -> BotText:
    return reply(
        "You haven't reported anything yet. Tap Report a problem or type /new to start.",
        main_menu_keyboard(),
    )


def myreports_list(entries: list[tuple[int, str, str, int]], total: int) -> BotText:
    lines = ["Your recent reports:"]
    for report_id, title, status_label, days in entries:
        age_str = f"{days} days ago" if days > 0 else "just now"
        lines.append(f"Report #{report_id}: {title} — {status_label} ({age_str})")
    if total > 10:
        lines.append(f"... and {total - 10} more")
    lines.append("Tap /status N to check one, or /new to report a problem.")
    return reply("\n".join(lines), main_menu_keyboard())


def summary_replies(draft: dict) -> BotText:
    return reply(
        f"{format_summary(draft)}\n"
        "Tap Submit to send it, Edit category to change the type, or Cancel to stop.",
        summary_keyboard(),
    )


def change_category_prompt(categories) -> BotText:
    return reply(
        "Choose a category below, or type its name.",
        category_keyboard(categories),
    )


def unknown_category(categories) -> BotText:
    return reply(
        "I didn't recognize that category. Please choose one from the buttons, or type its name.",
        category_keyboard(categories),
    )


def daily_limit() -> BotText:
    return reply(
        "You've reached today's limit of 5 reports. Please try again tomorrow.",
        main_menu_keyboard(),
    )


def no_photo_stored() -> BotText:
    return reply(
        "There's no photo saved for this report. Tap Report a problem to start again.",
        main_menu_keyboard(),
    )


def photo_unusable(detail: str = "") -> BotText:
    return reply(
        "I couldn't use that photo. Please send a clear JPG or PNG photo of the issue.",
        cancel_keyboard(),
    )


def confirm_location_missing(exc: str = "") -> BotText:
    return reply(
        "I still need a location before I can submit. Please send a pin, or type the street, area, and city.",
        location_keyboard(),
    )


def confirm_state_missing() -> BotText:
    return state_prompt()


def confirm_mismatch() -> BotText:
    return reply(NOT_CIVIC_PROBLEM_TEXT, cancel_keyboard())


def report_submitted(report_id: int, category_label: str, priority_label: str) -> BotText:
    return reply(
        f"Report #{report_id} submitted. Category: {category_label}. Priority: "
        f"{priority_label}. Check progress any time with /status {report_id}.",
        post_submit_keyboard(report_id),
    )


def extra_photo_prompt(report_id: int) -> BotText:
    return reply(
        f"Send another photo of the problem for Report #{report_id}.",
        cancel_keyboard(),
    )


def extra_photo_waiting() -> BotText:
    return reply(
        "Please send a photo of the problem, or tap Cancel to stop.",
        cancel_keyboard(),
    )


def extra_photo_saved(report_id: int) -> BotText:
    return reply(
        f"Added your photo to Report #{report_id}.",
        post_submit_keyboard(report_id),
    )


def extra_report_not_found() -> BotText:
    return reply(
        "I couldn't find that report anymore. It may have been deleted.",
        main_menu_keyboard(),
    )


def unsupported_content(kind: str) -> BotText:
    messages_by_kind = {
        "sticker": (
            "I can't use stickers. I can help with photos, text, or a location pin, "
            "so please send a photo of the problem or type what's wrong."
        ),
        "voice": (
            "I can't listen to voice notes yet. Please type what's wrong, or send a photo of the problem."
        ),
        "video": "I can't use videos. A photo of the problem or a short typed note works best.",
        "video_note": (
            "I can't use round video messages. Please send a photo of the problem, or type what's wrong."
        ),
        "document": "I can't open files. Please send a photo of the problem, or type what's wrong.",
        "contact": ("I can't use contact cards. Please send a photo of the problem, or type what's wrong."),
        "poll": "I can't use polls. Please send a photo of the problem, or type what's wrong.",
        "audio": "I can't play audio files. Please type what's wrong, or send a photo of the problem.",
        "animation": "I can't use GIFs. Please send a photo of the problem, or type what's wrong.",
        "other": (
            "I can't use that kind of message. I can use photos, text, and location "
            "pins, so please send a photo or type what's wrong."
        ),
    }
    return reply(messages_by_kind.get(kind, messages_by_kind["other"]), main_menu_keyboard())


def forwarded_message() -> BotText:
    return reply(
        "It looks like you forwarded that message. Please send the photo or "
        "description yourself so I can help.",
        main_menu_keyboard(),
    )


def edited_message() -> BotText:
    return reply(
        "I can't change a message after it's sent. Please send your new details as a new message.",
        main_menu_keyboard(),
    )


def group_chat() -> BotText:
    return reply(
        "I work best in a private chat. Open a private chat with me to report a "
        "problem or check your reports.",
        main_menu_keyboard(),
    )


def empty_message() -> BotText:
    return reply(
        "I didn't see anything in that message. Send a photo of the problem, type "
        "what's wrong, or share a location pin.",
        main_menu_keyboard(),
    )


def unknown_command() -> BotText:
    return reply(
        "I don't know that command. Tap a button below, or type /help to see what I can do.",
        main_menu_keyboard(),
    )


def unknown_callback() -> BotText:
    return reply(
        "That button is no longer active. Please use the menu below.",
        main_menu_keyboard(),
    )


def generic_error() -> BotText:
    return reply(GENERIC_ERROR_TEXT, retry_cancel_keyboard())


def watchdog() -> BotText:
    return reply(WATCHDOG_TEXT)


def job_failed() -> BotText:
    return reply(GENERIC_ERROR_TEXT, retry_cancel_keyboard())


def resolution_confirmed(report_id: int) -> BotText:
    return reply(
        f"Thanks for confirming that Report #{report_id} is fixed.",
        main_menu_keyboard(),
    )


def resolution_reopened(report_id: int) -> BotText:
    return reply(
        f"Thanks for letting us know. Report #{report_id} is reopened and the team will look at it again.",
        main_menu_keyboard(),
    )


def resolution_not_allowed(report_id: int) -> BotText:
    return reply(
        f"Report #{report_id} can't be updated that way right now. Use /status "
        f"{report_id} to see where it stands.",
        main_menu_keyboard(),
    )


def resolution_already_confirmed(report_id: int) -> BotText:
    return reply(
        f"Report #{report_id} is already confirmed fixed. Thanks for checking.",
        main_menu_keyboard(),
    )


def status_notification(report_id: int, status_label: str, site_url: str = "") -> str:
    text = f"Report #{report_id} is now {status_label}."
    if site_url:
        text = f"{text} View it at {site_url}/reports/{report_id}/"
    return text


# ── Formatting helpers ───────────────────────────────────────────────
def format_summary(draft: dict) -> str:
    from reports.models import Report

    title = str(draft.get("title", ""))[:80]
    description = " ".join(str(draft.get("description", "")).split())[:120]
    category_code = draft.get("category", "other")
    category = dict(Report.CATEGORIES).get(category_code, "Other Hazard")
    location = draft.get("location_text") or "Not set"
    return "\n".join(
        [
            f"Problem: {title}",
            f"Category: {category}",
            f"Location: {location}",
            f"Details: {description}",
        ]
    )


def status_time_info(days: int, hours: int) -> str:
    if days > 0 or hours > 0:
        return f" (created {days}d {hours}h ago)"
    return " (just now)"


def status_change_text(report, site_url: str = "") -> str:
    status = report.status
    report_id = report.id
    messages_by_status = {
        "reported": f"Report #{report_id} was received and is waiting for review.",
        "acknowledged": f"Report #{report_id} was seen by the team and is being reviewed.",
        "assigned": f"Report #{report_id} has been assigned to a crew.",
        "progress": f"Report #{report_id} is in progress. The team is working on it.",
        "resolved": (
            f"Report #{report_id} is marked fixed. Can you check it? Tap Yes, fixed or No, still broken."
        ),
        "confirmed": f"Report #{report_id} is confirmed fixed. Thank you for letting us know.",
        "reopened": f"Report #{report_id} was reopened and is back with the team.",
    }
    text = messages_by_status.get(status, f"Report #{report_id} is now {report.get_status_display()}.")
    if site_url:
        text = f"{text} View it here: {site_url}/reports/{report_id}/"
    return text


def status_change_keyboard(report):
    if report.status == "resolved":
        return resolution_keyboard(report.id)
    return None


# ── Situation registry used by copy coverage tests ───────────────────
def _sample_report(status="resolved"):
    class SampleReport:
        id = 7

        def get_status_display(self):
            return self.status.title()

    SampleReport.status = status
    return SampleReport()


SITUATIONS = {
    "welcome": lambda: welcome(False),
    "menu": menu,
    "help": help_text,
    "cancel": cancel,
    "new_report": new_report,
    "waiting_for_photo": waiting_for_photo,
    "ask_location": ask_location,
    "exif_offer": lambda: exif_offer("MG Road"),
    "location_confirm_offer": lambda: location_confirm_offer("MG Road", "link"),
    "location_declined": lambda: location_declined("coords"),
    "exif_invalid": exif_invalid,
    "exif_declined": exif_declined,
    "photo_mismatch": photo_mismatch,
    "photo_unclear": photo_unclear,
    "photo_error_retry": photo_error_retry,
    "photo_checking": photo_checking,
    "unexpected_location": unexpected_location,
    "unexpected_photo": unexpected_photo,
    "address_suggestions": lambda: address_suggestions(["MG Road", "MG Road Market"]),
    "address_question": lambda: address_question(address_question_text("landmark", "en")),
    "address_question_hi": lambda: address_question(address_question_text("landmark", "hi")),
    "address_question_hinglish": lambda: address_question(address_question_text("landmark", "hinglish")),
    "address_fallback": address_fallback,
    "address_rate_limited": address_rate_limited,
    "photo_location_hint": lambda: photo_location_hint("Sharma Medical"),
    "location_link_unresolved": location_link_unresolved,
    "location_coords_invalid": location_coords_invalid,
    "location_wrong_state": location_wrong_state,
    "stored_photo_damaged_resend": stored_photo_damaged_resend,
    "stored_photo_damaged_start_over": stored_photo_damaged_start_over,
    "photo_too_large": photo_too_large,
    "photo_invalid": photo_invalid,
    "photo_unusable": photo_unusable,
    "too_many_photos": too_many_photos,
    "rate_limited": rate_limited,
    "location_invalid": location_invalid,
    "location_retry_before": location_retry_before,
    "location_skip": location_skip,
    "address_not_found": address_not_found,
    "address_verify_failed": address_verify_failed,
    "state_prompt": state_prompt,
    "link_code_invalid": link_code_invalid,
    "link_success": link_success,
    "not_linked": not_linked,
    "status_missing_id": status_missing_id,
    "status_invalid_id": status_invalid_id,
    "report_not_found": report_not_found,
    "report_closed": lambda: report_closed(7),
    "status_report": lambda: status_report(7, "In Progress", "Pothole", site_url="https://x.test"),
    "myreports_empty": myreports_empty,
    "myreports_list": lambda: myreports_list([(7, "Pothole", "In Progress", 3)], 1),
    "summary": lambda: summary_replies(
        {
            "title": "Pothole",
            "description": "Deep pothole",
            "category": "road",
            "location_text": "MG Road",
            "state": "KA",
            "hazards": [],
        }
    ),
    "change_category": lambda: change_category_prompt([("road", "Road Damage")]),
    "unknown_category": lambda: unknown_category([("road", "Road Damage")]),
    "daily_limit": daily_limit,
    "no_photo_stored": no_photo_stored,
    "confirm_location_missing": confirm_location_missing,
    "report_submitted": lambda: report_submitted(7, "Road Damage", "Medium"),
    "extra_photo_prompt": lambda: extra_photo_prompt(7),
    "extra_photo_waiting": extra_photo_waiting,
    "extra_photo_saved": lambda: extra_photo_saved(7),
    "extra_report_not_found": extra_report_not_found,
    "unsupported_sticker": lambda: unsupported_content("sticker"),
    "unsupported_voice": lambda: unsupported_content("voice"),
    "unsupported_video": lambda: unsupported_content("video"),
    "unsupported_video_note": lambda: unsupported_content("video_note"),
    "unsupported_document": lambda: unsupported_content("document"),
    "unsupported_contact": lambda: unsupported_content("contact"),
    "unsupported_poll": lambda: unsupported_content("poll"),
    "unsupported_audio": lambda: unsupported_content("audio"),
    "unsupported_animation": lambda: unsupported_content("animation"),
    "unsupported_other": lambda: unsupported_content("other"),
    "forwarded_message": forwarded_message,
    "edited_message": edited_message,
    "group_chat": group_chat,
    "empty_message": empty_message,
    "unknown_command": unknown_command,
    "unknown_callback": unknown_callback,
    "generic_error": generic_error,
    "watchdog": watchdog,
    "job_failed": job_failed,
    "resolution_confirmed": lambda: resolution_confirmed(7),
    "resolution_reopened": lambda: resolution_reopened(7),
    "resolution_not_allowed": lambda: resolution_not_allowed(7),
    "resolution_already_confirmed": lambda: resolution_already_confirmed(7),
    "status_change_reported": lambda: status_change_text(_sample_report("reported")),
    "status_change_resolved": lambda: status_change_text(_sample_report("resolved")),
}
