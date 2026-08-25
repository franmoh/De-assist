from PIL import Image, UnidentifiedImageError

MAX_UPLOAD_SIZE = 8 * 1024 * 1024  # 8 MB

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
