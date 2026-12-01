"""Authenticated, stateless agricultural assistant endpoint."""

import json
import warnings
from io import BytesIO
from pathlib import Path

from flask import Blueprint, jsonify, request
from PIL import Image, UnidentifiedImageError

from ..services.assistant import AssistantServiceError, generate_reply
from .auth import roles_required

assistant_blueprint = Blueprint("assistant", __name__)
SUPPORTED_LANGUAGES = {"en", "kn", "hi"}
MAX_MESSAGE_LENGTH = 2000
MAX_HISTORY_MESSAGES = 12
MAX_HISTORY_ITEM_LENGTH = 2000
MAX_HISTORY_TOTAL_LENGTH = 12000
MAX_ATTACHMENTS = 2
MAX_ATTACHMENT_BYTES = 1536 * 1024
MAX_TOTAL_ATTACHMENT_BYTES = 3 * 1024 * 1024
IMAGE_MIME_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".png": "image/png", ".webp": "image/webp",
}
SUPPORTED_ATTACHMENT_LABEL = "JPEG, PNG, WEBP images, or PDF documents"


def _error(message: str, status_code: int):
    return jsonify(status="error", message=message), status_code


def _success(message: str, data: dict):
    return jsonify(status="success", message=message, data=data)


def _request_body():
    if request.is_json:
        body = request.get_json(silent=True)
    elif request.mimetype == "multipart/form-data":
        body = request.form.to_dict()
        if "history" in body:
            try:
                body["history"] = json.loads(body["history"])
            except (TypeError, ValueError):
                body["history"] = None
    else:
        body = None
    return body if isinstance(body, dict) else None


def _read_attachments():
    uploads = request.files.getlist("attachments") if request.mimetype == "multipart/form-data" else []
    if len(uploads) > MAX_ATTACHMENTS:
        raise ValueError(f"Attach no more than {MAX_ATTACHMENTS} files.")
    attachments = []
    total = 0
    for upload in uploads:
        if not upload or not upload.filename:
            raise ValueError("Choose a file before sending.")
        suffix = Path(upload.filename).suffix.lower()
        declared_type = (upload.mimetype or "").lower()
        data = upload.stream.read(MAX_ATTACHMENT_BYTES + 1)
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise ValueError("Each attachment must be 1.5 MB or smaller.")
        total += len(data)
        if total > MAX_TOTAL_ATTACHMENT_BYTES:
            raise ValueError("Attachments must total 3 MB or less.")

        if suffix in IMAGE_MIME_TYPES:
            mime_type = IMAGE_MIME_TYPES[suffix]
            if declared_type != mime_type:
                raise ValueError("The image content type does not match its file extension.")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", Image.DecompressionBombWarning)
                    image = Image.open(BytesIO(data))
                    actual_format = image.format
                    image.verify()
                if actual_format not in {"JPEG", "PNG", "WEBP"}:
                    raise ValueError("This image format is not supported.")
            except (UnidentifiedImageError, OSError, Image.DecompressionBombError,
                    Image.DecompressionBombWarning):
                raise ValueError("The image file is invalid or could not be read.") from None
        elif suffix == ".pdf":
            mime_type = "application/pdf"
            if declared_type != mime_type:
                raise ValueError("The document content type does not match its file extension.")
            if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-2048:]:
                raise ValueError("The PDF file is invalid or could not be read.")
        else:
            raise ValueError(f"Supported attachments: {SUPPORTED_ATTACHMENT_LABEL}.")
        attachments.append({"mime_type": mime_type, "data": data})
    return attachments


@assistant_blueprint.post("/chat")
@roles_required("FARMER")
def chat():
    body = _request_body()
    if body is None:
        return _error("Send a JSON object or multipart form data.", 400)

    message = body.get("message")
    if not isinstance(message, str) or not message.strip():
        return _error("message must be a non-empty string.", 400)
    message = message.strip()
    if len(message) > MAX_MESSAGE_LENGTH:
        return _error(f"message must be no longer than {MAX_MESSAGE_LENGTH} characters.", 400)

    language = body.get("language", "en")
    if not isinstance(language, str) or language not in SUPPORTED_LANGUAGES:
        return _error("language must be one of en, kn, or hi.", 400)

    history = body.get("history", [])
    if not isinstance(history, list) or len(history) > MAX_HISTORY_MESSAGES:
        return _error(f"history must be a list of at most {MAX_HISTORY_MESSAGES} messages.", 400)
    normalized_history = []
    total_length = 0
    for item in history:
        if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
            return _error("Each history item must have role user or assistant and string content.", 400)
        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            return _error("Each history item must have role user or assistant and string content.", 400)
        content = content.strip()
        if len(content) > MAX_HISTORY_ITEM_LENGTH:
            return _error("Each history message must be no longer than 2000 characters.", 400)
        total_length += len(content)
        normalized_history.append({"role": item["role"], "content": content})
    if total_length + len(message) > MAX_HISTORY_TOTAL_LENGTH:
        return _error("The conversation context is too long. Start a new chat and try again.", 400)

    try:
        attachments = _read_attachments()
    except ValueError as exc:
        return _error(str(exc), 400)

    try:
        if attachments:
            reply = generate_reply(message, normalized_history, language, attachments=attachments)
        else:
            reply = generate_reply(message, normalized_history, language)
    except AssistantServiceError as exc:
        return _error(exc.message, exc.status_code)
    return _success("Assistant response generated.", {"reply": reply, "language": language})
