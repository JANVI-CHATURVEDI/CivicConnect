from .roles import get_profile


def user_profile(request):
    if not request.user.is_authenticated:
        return {"user_profile": None, "unread_notifications": 0}
    return {
        "user_profile": get_profile(request.user),
        "unread_notifications": request.user.notifications.filter(read=False).count(),
    }
