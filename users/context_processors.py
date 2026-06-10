def user_profile(request):
    """
    Makes `user_profile` available in every template context so the navbar
    (and any other global template) can show the user's profile photo.
    """
    if request.user.is_authenticated:
        try:
            return {'user_profile': request.user.profile}
        except Exception:
            pass
    return {'user_profile': None}
