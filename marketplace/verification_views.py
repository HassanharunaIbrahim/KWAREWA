import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .models import VerificationRequest

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024

# The first bytes of each file type. This catches files that are renamed to look like images.
FILE_SIGNATURES = {
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG",),
    ".pdf": (b"%PDF",),
}


def _content_matches_extension(upload, extension):
    head = upload.read(8)
    upload.seek(0)
    return any(head.startswith(signature) for signature in FILE_SIGNATURES[extension])


@login_required
@require_http_methods(["GET", "POST"])
def get_verified(request):
    latest = VerificationRequest.objects.filter(user=request.user).first()

    if request.method == "POST":
        if latest and latest.status == VerificationRequest.Status.VERIFIED:
            messages.info(request, "Your account is already verified.")
            return redirect("get_verified")
        if latest and latest.status == VerificationRequest.Status.SUBMITTED:
            messages.info(request, "You already have a request waiting for review.")
            return redirect("get_verified")

        id_type = request.POST.get("id_type", "")
        upload = request.FILES.get("document")
        error = None

        if id_type not in VerificationRequest.IdType.values:
            error = "Choose the type of ID you are submitting."
        elif upload is None:
            error = "Choose a file to upload."
        elif os.path.splitext(upload.name)[1].lower() not in ALLOWED_EXTENSIONS:
            error = "Upload a JPG, PNG or PDF file."
        elif upload.size > MAX_UPLOAD_BYTES:
            error = "The file must be 5 MB or smaller."
        elif not _content_matches_extension(upload, os.path.splitext(upload.name)[1].lower()):
            error = "That file does not look like the type its name suggests. Upload a clear JPG, PNG or PDF."
        elif not request.POST.get("confirm_name"):
            error = "Confirm that the name on the ID matches your payout account."

        if error:
            messages.error(request, error)
        else:
            VerificationRequest.objects.create(user=request.user, id_type=id_type, document=upload)
            messages.success(request, "Thank you. Your ID is waiting for review.")
            return redirect("get_verified")

    return render(
        request,
        "marketplace/get_verified.html",
        {"latest": latest, "id_types": VerificationRequest.IdType.choices},
    )


@login_required
def verification_document(request, request_id):
    """Only staff can open an ID document. No public page links to it."""
    if not request.user.is_staff:
        raise Http404
    record = get_object_or_404(VerificationRequest, id=request_id)
    if not record.document:
        raise Http404
    response = FileResponse(record.document.open("rb"))
    response["Cache-Control"] = "private, no-store"
    return response