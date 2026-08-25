from django.shortcuts import redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages

from .models import Payment
from core.validators import is_genuine_image, MAX_UPLOAD_SIZE as MAX_PROOF_SIZE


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

    if not is_genuine_image(proof):
        messages.error(request, 'Please upload a valid image file (JPG, PNG, etc.) as your proof of payment.')
        return redirect('Profile')

    payment.proof_of_payment       = proof
    payment.user_confirmed_payment  = True
    payment.save()

    from core.emails import send_proof_submitted_to_staff, send_payment_completed_admin_notice
    try:
        send_proof_submitted_to_staff(payment.booking)
        send_payment_completed_admin_notice(payment.booking)
    except Exception:
        pass

    messages.success(request, 'Payment proof submitted! We will confirm your booking shortly.')
    return redirect('Profile')
