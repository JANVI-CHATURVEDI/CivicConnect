from localflavor.in_.in_states import STATE_CHOICES

STATES = STATE_CHOICES
STATE_NAME_LOOKUP = {name.lower(): code for code, name in STATES}


def match_state(value):
    """Return the state code for a code or full name, or ``""`` when unknown."""
    text = (value or "").strip().lower()
    if not text:
        return ""
    for code, name in STATES:
        if text in (code.lower(), name.lower()):
            return code
    return ""


ROLES = [
    ("citizen", "Citizen"),
    ("officer", "Field Officer"),
    ("admin", "State Admin"),
    ("superadmin", "Super Admin"),
]

DEPARTMENTS = [
    ("", "Select a department"),
    ("Roads & Infrastructure Dept.", "Roads & Infrastructure Dept."),
    ("Water Supply Dept.", "Water Supply Dept."),
    ("Sanitation Dept.", "Sanitation Dept."),
    ("Electrical Dept.", "Electrical Dept."),
    ("Parks & Horticulture Dept.", "Parks & Horticulture Dept."),
    ("Public Works Dept.", "Public Works Dept."),
    ("Traffic Police Dept.", "Traffic Police Dept."),
    ("General Grievance Cell", "General Grievance Cell"),
]

SLA_HOURS = {
    "critical": 24,
    "high": 48,
    "medium": 5 * 24,
    "low": 10 * 24,
}

SAFETY_TYPES = [
    ("open_manhole", "Open manhole"),
    ("exposed_wire", "Exposed live wire"),
    ("gas_leak", "Gas leak"),
    ("fallen_tree", "Fallen tree"),
    ("deep_flooding", "Deep flooding"),
    ("structural_risk", "Structural collapse risk"),
    ("sinkhole", "Sinkhole"),
]
