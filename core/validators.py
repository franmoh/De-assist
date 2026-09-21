import re

from PIL import Image, UnidentifiedImageError

MAX_UPLOAD_SIZE = 8 * 1024 * 1024  # 8 MB

# Punctuation allowed in a password — excludes quotes/backslash/backtick, which
# cause the most trouble round-tripping through forms, logs, and shells.
PASSWORD_SPECIAL_CHARS = '!@#$%^&*()-_=+[]{};:,.?'
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 15
_PASSWORD_ALLOWED_RE = re.compile(r'^[A-Za-z0-9' + re.escape(PASSWORD_SPECIAL_CHARS) + r']+$')

EMAIL_ERROR = 'Please enter a valid email address — it must contain "@" and ".".'
# Same rule, for the HTML pattern="" attribute on email inputs (browser-side check).
EMAIL_HTML_PATTERN = r'[^@\s]+@[^@\s]+\.[^@\s]+'


def is_valid_email(email):
    """Django's email validation plus the site rule: an "@" and a "." in the domain
    (Django alone accepts dotless domains such as user@localhost)."""
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    local, at, domain = email.rpartition('@')
    if not at or not local or '.' not in domain:
        return False
    try:
        validate_email(email)
    except ValidationError:
        return False
    return True


def validate_strong_password(password):
    """
    Return a list of error messages for a password that doesn't meet the site's
    strength rules (8-15 chars, at least one lowercase/uppercase/digit/special
    char, no characters outside the allowed set). Empty list means it's valid.
    """
    errors = []
    if not (PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH):
        errors.append(f'Password must be {PASSWORD_MIN_LENGTH}-{PASSWORD_MAX_LENGTH} characters long.')
    if not re.search(r'[a-z]', password):
        errors.append('Password must contain at least one lowercase letter.')
    if not re.search(r'[A-Z]', password):
        errors.append('Password must contain at least one uppercase letter.')
    if not re.search(r'[0-9]', password):
        errors.append('Password must contain at least one number.')
    if not any(c in PASSWORD_SPECIAL_CHARS for c in password):
        errors.append(f'Password must contain at least one special character ({PASSWORD_SPECIAL_CHARS}).')
    if not _PASSWORD_ALLOWED_RE.match(password):
        errors.append('Password contains a character that isn\'t allowed.')
    return errors

# Magic-byte signatures for the document types agents are allowed to upload
# as a licence document. Checking bytes (not the filename extension) stops a
# renamed .html/.svg/.php file from being stored and later served as a
# "document" from its raw media URL.
_DOC_SIGNATURES = {
    b'%PDF-':                              'pdf',
    b'\xff\xd8\xff':                       'jpg',
    b'\x89PNG\r\n\x1a\n':                  'png',
}


def is_genuine_image(uploaded_file):
    """
    Verify the upload is actually decodable image data, not just something with an
    image-like extension. A raw model.save() (no ModelForm) skips Django's own
    ImageField content validation, so this has to be enforced explicitly — otherwise
    any file (e.g. an .svg/.html with embedded <script>) can be stored and later
    opened directly via its raw media URL.
    """
    try:
        uploaded_file.seek(0)
        Image.open(uploaded_file).verify()
        uploaded_file.seek(0)
        return True
    except (UnidentifiedImageError, OSError, ValueError):
        return False


def is_safe_document(uploaded_file):
    """Allow only PDF/JPEG/PNG for document uploads (e.g. agent licences), checked
    by magic bytes rather than filename/extension."""
    try:
        uploaded_file.seek(0)
        header = uploaded_file.read(16)
        uploaded_file.seek(0)
    except (OSError, ValueError):
        return False
    return any(header.startswith(sig) for sig in _DOC_SIGNATURES)
