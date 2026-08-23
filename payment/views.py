from django.shortcuts import redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from PIL import Image, UnidentifiedImageError

from .models import Payment

MAX_PROOF_SIZE = 8 * 1024 * 1024  # 8 MB


def _is_genuine_image(uploaded_file):
    """
    Verify the upload is actually decodable image data, not just something with an
    image-like extension. A raw model.save() (no ModelForm) skips Django's own
    ImageField content validation, so this has to be enforced explicitly — otherwise
    any file (e.g. an .svg/.html with embedded <script>) can be stored and later
    opened directly by staff via its raw media URL.
    """
    try:
        uploaded_file.seek(0)
        Image.open(uploaded_file).verify()
        uploaded_file.seek(0)
        return True
    except (UnidentifiedImageError, OSError, ValueError):
        return False


@login_required(login_url='/login/')
def submit_proof(request, payment_id):
    """Client uploads proof of payment → sets user_confirmed_payment = True."""
    if request.method != 'POST':
        return redirect('Profile')

    payment = get_object_or_404(Payment, id=payment_id, user=request.user)

    proof = request.FILES.get('proof_of_payment')
    if not proof:
        messages.error(request, 'Please attach your proof of payment before submitting.')
        return redirect('Profile')

    if proof.size > MAX_PROOF_SIZE:
        messages.error(request, 'That file is too large (max 8 MB). Please upload a smaller image.')
        return redirect('Profile')

    if not _is_genuine_image(proof):
        messages.error(request, 'Please upload a valid image file (JPG, PNG, etc.) as your proof of payment.')
        return redirect('Profile')

    payment.proof_of_payment       = proof
    payment.user_confirmed_payment  = True
    payment.save()

    from core.emails import send_proof_submitted_to_staff
    try:
        send_proof_submitted_to_staff(payment.booking)
    except Exception:
        pass

    messages.success(request, 'Payment proof submitted! We will confirm your booking shortly.')
    return redirect('Profile')
