"""Backend-only Gemini client for the text agricultural assistant."""

import json
import base64
import logging
import random
import socket
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from flask import current_app

logger = logging.getLogger(__name__)
GEMINI_API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
RETRYABLE_HTTP_STATUSES = {500, 502, 503, 504}
MAX_ALLOWED_RETRIES = 2
ABSOLUTE_MAX_RETRY_DELAY_SECONDS = 10.0
SAFE_PROVIDER_STATUSES = {
    "UNKNOWN", "INVALID_ARGUMENT", "FAILED_PRECONDITION", "OUT_OF_RANGE",
    "UNAUTHENTICATED", "PERMISSION_DENIED", "NOT_FOUND", "ALREADY_EXISTS",
    "RESOURCE_EXHAUSTED", "CANCELLED", "DATA_LOSS", "INTERNAL", "UNAVAILABLE",
    "DEADLINE_EXCEEDED", "UNIMPLEMENTED", "ABORTED", "API_KEY_INVALID",
}

SYSTEM_INSTRUCTIONS = """You are AgriConnect AI, a careful agricultural information assistant for farmers and marketplace users.
Use clear, simple, practical language and short structured steps. Match the requested response language.
Ask for crop, location, soil type, weather, or growth stage when those details materially affect the answer.
Distinguish general agricultural knowledge from location-specific guidance. Do not invent live prices, schemes, weather, or local conditions, and never claim information was verified live.
Do not prescribe pesticide dosages or make high-risk chemical recommendations. For serious disease, pesticide use, or other high-risk decisions, advise the user to consult a qualified local agricultural expert or extension officer and follow the product label and local rules.
You may explain listings, bids, and platform workflows, but must not make a selling decision or accept/reject a bid for the farmer. State uncertainty plainly."""


class AssistantServiceError(Exception):
    """Safe user-facing assistant failure with an HTTP status code."""

    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _timeout_seconds() -> float:
    try:
        value = float(current_app.config.get("GEMINI_TIMEOUT_SECONDS", 20))
        if 3 <= value <= 60:
            return value
    except (TypeError, ValueError):
        pass
    return 20.0


def _retry_settings() -> tuple[int, float, float]:
    """Read retry tuning while enforcing the hard retry and delay ceilings."""
    try:
        retries = int(current_app.config.get("GEMINI_MAX_RETRIES", 2))
    except (TypeError, ValueError):
        retries = 2
    try:
        base_delay = float(current_app.config.get("GEMINI_RETRY_BASE_SECONDS", 1))
    except (TypeError, ValueError):
        base_delay = 1.0
    try:
        max_delay = float(current_app.config.get("GEMINI_RETRY_MAX_DELAY_SECONDS", 10))
    except (TypeError, ValueError):
        max_delay = 10.0
    retries = max(0, min(retries, MAX_ALLOWED_RETRIES))
    if not 0.1 <= base_delay <= ABSOLUTE_MAX_RETRY_DELAY_SECONDS:
        base_delay = 1.0
    if not 0.1 <= max_delay <= ABSOLUTE_MAX_RETRY_DELAY_SECONDS:
        max_delay = ABSOLUTE_MAX_RETRY_DELAY_SECONDS
    return retries, base_delay, max_delay


def _retry_after_seconds(headers, max_delay: float) -> float | None:
    """Parse Retry-After seconds or HTTP-date, capped to a short wait."""
    if headers is None:
        return None
    raw = headers.get("Retry-After")
    if not raw:
        return None
    try:
        seconds = float(raw.strip())
        if seconds >= 0:
            return min(seconds, max_delay)
    except (TypeError, ValueError):
        pass
    try:
        retry_at = parsedate_to_datetime(raw)
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return min(max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds()), max_delay)
    except (TypeError, ValueError, OverflowError):
        return None


def _retry_delay(retry_index: int, base_delay: float, max_delay: float,
                 retry_after: float | None = None) -> float:
    if retry_after is not None:
        return min(max(0.0, retry_after), max_delay)
    exponential = min(base_delay * (2 ** retry_index), max_delay)
    jitter = random.uniform(0.0, min(0.25, max_delay - exponential))
    return min(exponential + jitter, max_delay)


def _provider_status(error_body: bytes) -> tuple[str, str]:
    """Return a safe machine status for logs and private classification text."""
    try:
        parsed = json.loads(error_body.decode("utf-8"))
        details = parsed.get("error", {})
        provider_status = str(details.get("status", "UNKNOWN")).upper()
        safe_status = provider_status if provider_status in SAFE_PROVIDER_STATUSES else "UNKNOWN"
        # This text is used only for classification and is never logged or returned.
        private_text = " ".join(str(details.get(key, "")) for key in ("status", "message")).lower()
        return safe_status, private_text
    except (AttributeError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return "UNKNOWN", ""


def generate_reply(message: str, history: list[dict], language: str,
                   attachments: list[dict] | None = None) -> str:
    """Call Gemini through its REST API without exposing the key to callers."""
    api_key = current_app.config.get("GEMINI_API_KEY")
    if not isinstance(api_key, str) or not api_key.strip():
        raise AssistantServiceError(
            "The agricultural assistant is not configured yet. Set GEMINI_API_KEY in the backend environment.",
            503,
        )

    language_names = {"en": "English", "kn": "Kannada", "hi": "Hindi"}
    contents = []
    for item in history:
        role = "model" if item["role"] == "assistant" else item["role"]
        contents.append({"role": role, "parts": [{"text": item["content"]}]})
    user_parts = [{"text": message}]
    for attachment in attachments or []:
        # Attachments are validated by the API and passed in memory only. Send
        # their actual bytes using Gemini's generateContent inlineData format.
        user_parts.append({"inlineData": {
            "mimeType": attachment["mime_type"],
            "data": base64.b64encode(attachment["data"]).decode("ascii"),
        }})
    contents.append({"role": "user", "parts": user_parts})
    payload = {
        "systemInstruction": {
            "parts": [{"text": f"{SYSTEM_INSTRUCTIONS}\nRespond in {language_names[language]}."}]
        },
        "contents": contents,
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": 768},
    }
    model = str(current_app.config.get("GEMINI_MODEL", "gemini-3.8-flash")).strip()
    if not model or len(model) > 100:
        raise AssistantServiceError("The assistant model configuration is invalid.", 503)
    url = f"{GEMINI_API_ROOT}/{quote(model, safe='')}:generateContent"
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key.strip()},
        method="POST",
    )
    max_retries, base_delay, max_delay = _retry_settings()
    for attempt in range(max_retries + 1):
        try:
            with urlopen(request, timeout=_timeout_seconds()) as response:
                response_data = json.loads(response.read().decode("utf-8"))
            break
        except HTTPError as exc:
            try:
                error_body = exc.read(4096)
            except (OSError, AttributeError):
                error_body = b""
            provider_status, provider_text = _provider_status(error_body)
            logger.warning("Gemini HTTP %s; provider status=%s.", exc.code, provider_status)

            if exc.code == 429 or "resource_exhausted" in provider_text or "quota" in provider_text:
                raise AssistantServiceError(
                    "The assistant has reached its current request limit. Please try again later.", 503
                ) from None
            if exc.code in {400, 401, 403} or "api_key_invalid" in provider_text or "api key not valid" in provider_text:
                raise AssistantServiceError(
                    "Gemini rejected the backend API configuration. Check the server key and access settings.", 503
                ) from None
            if exc.code in RETRYABLE_HTTP_STATUSES:
                if attempt < max_retries:
                    delay = _retry_delay(
                        attempt, base_delay, max_delay,
                        _retry_after_seconds(exc.headers, max_delay),
                    )
                    logger.info("Retrying Gemini request after transient HTTP %s (attempt %s/%s).",
                                exc.code, attempt + 1, max_retries)
                    time.sleep(delay)
                    continue
                raise AssistantServiceError(
                    "The assistant service is temporarily unavailable after several attempts. Please try again later.",
                    503,
                ) from None
            if exc.code >= 500:
                raise AssistantServiceError(
                    "The assistant service is temporarily unavailable. Please try again later.", 503
                ) from None
            raise AssistantServiceError(
                "The assistant could not process this request. Check the configured model and try again.", 502
            ) from None
        except (TimeoutError, socket.timeout, ConnectionError, URLError, OSError) as exc:
            if isinstance(exc, URLError) and exc.reason is not None:
                network_reason = exc.reason
            else:
                network_reason = exc
            logger.warning("Gemini connection/timeout failure (attempt %s/%s; reason=%s).",
                           attempt + 1, max_retries + 1,
                           "timeout" if isinstance(network_reason, (TimeoutError, socket.timeout)) else "connection")
            if attempt < max_retries:
                delay = _retry_delay(attempt, base_delay, max_delay)
                time.sleep(delay)
                continue
            raise AssistantServiceError(
                "The assistant service is temporarily unavailable after several attempts. Please try again later.",
                503,
            ) from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            logger.warning("Gemini returned an invalid response document.")
            raise AssistantServiceError(
                "The assistant returned an unreadable response. Please try again.", 502
            ) from None

    try:
        parts = response_data["candidates"][0]["content"]["parts"]
        reply = "\n".join(part["text"] for part in parts if isinstance(part.get("text"), str)).strip()
    except (KeyError, IndexError, TypeError, AttributeError):
        reply = ""
    if not reply:
        logger.warning("Gemini response contained no usable text.")
        raise AssistantServiceError(
            "The assistant could not generate a response for that message. Please rephrase it.", 502
        )
    return reply
