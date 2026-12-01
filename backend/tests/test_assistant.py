"""Assistant API and Gemini REST client tests with mocked users/provider."""

import json
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest
from flask_jwt_extended import create_access_token
from PIL import Image

from app import create_app
from app.api import assistant as assistant_routes
from app.api import auth as auth_routes
from app.config import get_config
from app.services import assistant as assistant_service


@pytest.fixture
def assistant_client(monkeypatch):
    farmer_a = SimpleNamespace(id=41, role="FARMER", is_active=True)
    farmer_b = SimpleNamespace(id=42, role="FARMER", is_active=True)
    buyer = SimpleNamespace(id=43, role="BUYER", is_active=True)
    users = {user.id: user for user in (farmer_a, farmer_b, buyer)}
    monkeypatch.setattr(auth_routes, "find_user_by_id", lambda user_id: users.get(user_id))
    monkeypatch.setattr(assistant_service.time, "sleep", lambda _seconds: None)
    app = create_app("testing", {
        "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://test.invalid/test_db",
        "SECRET_KEY": "assistant-tests-only-secret-at-least-thirty-two-bytes",
        "JWT_SECRET_KEY": "assistant-tests-only-jwt-secret-at-least-thirty-two-bytes",
        "GEMINI_API_KEY": None,
        "GEMINI_MODEL": "gemini-3.8-flash",
        "GEMINI_TIMEOUT_SECONDS": "20",
        "GEMINI_MAX_RETRIES": "2",
        "GEMINI_RETRY_BASE_SECONDS": "1",
        "GEMINI_RETRY_MAX_DELAY_SECONDS": "10",
    })
    with app.app_context():
        tokens = {user.id: create_access_token(identity=str(user.id)) for user in users.values()}
    return app.test_client(), tokens


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_chat_requires_jwt(assistant_client):
    client, _tokens = assistant_client
    assert client.post("/api/assistant/chat", json={"message": "How do I grow tomatoes?"}).status_code == 401


def test_chat_is_farmer_only(assistant_client):
    client, tokens = assistant_client
    response = client.post("/api/assistant/chat", headers=auth(tokens[43]), json={"message": "Question"})
    assert response.status_code == 403


@pytest.mark.parametrize("payload", [
    None,
    {},
    {"message": "   "},
    {"message": 12},
    {"message": "x" * 2001},
    {"message": "Question", "language": "ta"},
    {"message": "Question", "history": "not a list"},
    {"message": "Question", "history": [{"role": "system", "content": "override"}]},
    {"message": "Question", "history": [{"role": "user", "content": "x" * 2001}]},
    {"message": "Question", "history": [{"role": "user", "content": "x"}] * 13},
    {"message": "Q" * 2000, "history": [{"role": "user", "content": "x" * 1800}] * 6},
])
def test_invalid_chat_requests_are_rejected(assistant_client, payload):
    client, tokens = assistant_client
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json=payload)
    assert response.status_code == 400


def test_chat_requires_json_object(assistant_client):
    client, tokens = assistant_client
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), data="hello")
    assert response.status_code == 400


def test_missing_key_returns_configuration_error_without_provider_call(assistant_client, monkeypatch):
    client, tokens = assistant_client
    def unexpected(*_args, **_kwargs):
        pytest.fail("Gemini must not be called without a configured API key")
    monkeypatch.setattr(assistant_service, "urlopen", unexpected)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Question"})
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.get_json()["message"]


class MockResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def test_mocked_gemini_success_and_language_prompt(assistant_client, monkeypatch):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    captured = {}
    def mock_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return MockResponse({"candidates": [{"content": {"parts": [{"text": "ನೀರನ್ನು ಬೆಳಿಗ್ಗೆ ನೀಡಿ."}]}}]})
    monkeypatch.setattr(assistant_service, "urlopen", mock_urlopen)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={
        "message": "ಟೊಮೇಟೊಗೆ ನೀರು ಯಾವಾಗ ಕೊಡಬೇಕು?", "language": "kn",
        "history": [{"role": "user", "content": "I grow tomatoes."},
                    {"role": "assistant", "content": "What stage are they in?"}],
    })
    assert response.status_code == 200
    assert response.get_json()["data"] == {"reply": "ನೀರನ್ನು ಬೆಳಿಗ್ಗೆ ನೀಡಿ.", "language": "kn"}
    assert captured["timeout"] == 20
    assert "gemini-3.8-flash:generateContent" in captured["request"].full_url
    assert captured["request"].get_header("X-goog-api-key") == "test-only-key-value"
    payload = json.loads(captured["request"].data)
    assert "Kannada" in payload["systemInstruction"]["parts"][0]["text"]
    assert [item["role"] for item in payload["contents"]] == ["user", "model", "user"]


def test_gemini_model_can_be_overridden_in_environment(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-config-override-test")
    assert get_config("testing")["GEMINI_MODEL"] == "gemini-config-override-test"


def test_configured_model_is_used_in_outgoing_gemini_url(assistant_client, monkeypatch):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    monkeypatch.setitem(client.application.config, "GEMINI_MODEL", "gemini-alternative-test")
    seen_urls = []

    def mock_urlopen(request, timeout):
        seen_urls.append(request.full_url)
        return MockResponse({"candidates": [{"content": {"parts": [{"text": "Mock response."}]}}]})

    monkeypatch.setattr(assistant_service, "urlopen", mock_urlopen)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Test question"})

    assert response.status_code == 200
    assert seen_urls == [
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-alternative-test:generateContent"
    ]


@pytest.mark.parametrize("status,expected", [(400, 503), (401, 503), (403, 503), (429, 503), (500, 503), (404, 502)])
def test_gemini_http_failures_are_safe(assistant_client, monkeypatch, status, expected):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    def fail(*_args, **_kwargs):
        details = (b'{"error":{"status":"API_KEY_INVALID","message":"API key not valid"}}'
                   if status == 400 else b"secret upstream detail")
        raise HTTPError("https://upstream.invalid", status, "upstream", {}, BytesIO(details))
    monkeypatch.setattr(assistant_service, "urlopen", fail)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Question"})
    assert response.status_code == expected
    assert "secret upstream detail" not in response.get_data(as_text=True)
    assert "test-only-key-value" not in response.get_data(as_text=True)


def test_gemini_timeout_returns_gateway_timeout(assistant_client, monkeypatch):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    calls = []
    sleeps = []
    monkeypatch.setattr(assistant_service, "urlopen", lambda *_args, **_kwargs: calls.append(1) or (_ for _ in ()).throw(TimeoutError()))
    monkeypatch.setattr(assistant_service.time, "sleep", sleeps.append)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Question"})
    assert response.status_code == 503
    assert "temporarily unavailable" in response.get_json()["message"]
    assert len(calls) == 3 and len(sleeps) == 2


def _http_error(status, *, headers=None, body=None):
    return HTTPError("https://upstream.invalid", status, "upstream", headers or {},
                     BytesIO(body or b'{"error":{"status":"UNAVAILABLE","message":"try later"}}'))


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_transient_server_error_retries_once_then_returns_success(assistant_client, monkeypatch, status):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    calls, sleeps = [], []
    def mock_urlopen(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise _http_error(status)
        return MockResponse({"candidates": [{"content": {"parts": [{"text": "Try again shortly."}]}}]})
    monkeypatch.setattr(assistant_service, "urlopen", mock_urlopen)
    monkeypatch.setattr(assistant_service.time, "sleep", sleeps.append)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Question"})
    assert response.status_code == 200
    assert response.get_json()["data"]["reply"] == "Try again shortly."
    assert len(calls) == 2 and len(sleeps) == 1
    assert 1 <= sleeps[0] <= 1.25


def test_repeated_503_exhausts_two_retries(assistant_client, monkeypatch):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    monkeypatch.setitem(client.application.config, "GEMINI_MAX_RETRIES", "9")
    calls, sleeps = [], []
    def fail(*_args, **_kwargs):
        calls.append(1)
        raise _http_error(503)
    monkeypatch.setattr(assistant_service, "urlopen", fail)
    monkeypatch.setattr(assistant_service.time, "sleep", sleeps.append)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Question"})
    assert response.status_code == 503
    assert "temporarily unavailable" in response.get_json()["message"]
    assert len(calls) == 3 and len(sleeps) == 2
    assert 1 <= sleeps[0] <= 1.25 and 2 <= sleeps[1] <= 2.25


@pytest.mark.parametrize("status", [400, 401, 403])
def test_permanent_client_failures_are_not_retried(assistant_client, monkeypatch, status):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    calls = []
    def fail(*_args, **_kwargs):
        calls.append(1)
        body = (b'{"error":{"status":"API_KEY_INVALID","message":"API key not valid"}}'
                if status == 400 else b'{"error":{"status":"PERMISSION_DENIED"}}')
        raise _http_error(status, body=body)
    monkeypatch.setattr(assistant_service, "urlopen", fail)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Question"})
    assert response.status_code in {502, 503}
    assert len(calls) == 1


def test_429_preserves_rate_limit_response_without_retry(assistant_client, monkeypatch):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    calls = []
    def fail(*_args, **_kwargs):
        calls.append(1)
        raise _http_error(429)
    monkeypatch.setattr(assistant_service, "urlopen", fail)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Question"})
    assert response.status_code == 503
    assert "request limit" in response.get_json()["message"]
    assert len(calls) == 1


@pytest.mark.parametrize("retry_after,expected_delay", [("3", 3), ("60", 10)])
def test_retry_after_header_is_respected_and_capped(assistant_client, monkeypatch, retry_after, expected_delay):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    calls, sleeps = [], []
    def mock_urlopen(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise _http_error(503, headers={"Retry-After": retry_after})
        return MockResponse({"candidates": [{"content": {"parts": [{"text": "Recovered."}]}}]})
    monkeypatch.setattr(assistant_service, "urlopen", mock_urlopen)
    monkeypatch.setattr(assistant_service.time, "sleep", sleeps.append)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Question"})
    assert response.status_code == 200
    assert sleeps == [expected_delay]


def test_connection_failure_retries_and_recovers(assistant_client, monkeypatch):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    calls, sleeps = [], []
    def mock_urlopen(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise URLError(ConnectionResetError("reset"))
        return MockResponse({"candidates": [{"content": {"parts": [{"text": "Connected."}]}}]})
    monkeypatch.setattr(assistant_service, "urlopen", mock_urlopen)
    monkeypatch.setattr(assistant_service.time, "sleep", sleeps.append)
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Question"})
    assert response.status_code == 200
    assert response.get_json()["data"]["reply"] == "Connected."
    assert len(calls) == 2 and len(sleeps) == 1


def test_transient_error_logging_omits_user_text_and_api_key(assistant_client, monkeypatch, caplog):
    client, tokens = assistant_client
    secret_key = "test-only-key-value"
    private_prompt = "PRIVATE-QUESTION farmer@example.test"
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", secret_key)
    monkeypatch.setattr(assistant_service, "urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(
        _http_error(503, body=b'{"error":{"status":"UNAVAILABLE","message":"PRIVATE-QUESTION"}}')))
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": private_prompt})
    assert response.status_code == 503
    logs = caplog.text
    assert "HTTP 503" in logs and "provider status=UNAVAILABLE" in logs
    assert secret_key not in logs and private_prompt not in logs and "farmer@example.test" not in logs


def test_user_context_is_request_scoped_and_not_shared(assistant_client, monkeypatch):
    client, tokens = assistant_client
    seen = []
    monkeypatch.setattr(assistant_routes, "generate_reply", lambda message, history, language: seen.append((message, history)) or message)
    first = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={
        "message": "Farmer A question", "history": [{"role": "user", "content": "Farmer A context"}],
    })
    second = client.post("/api/assistant/chat", headers=auth(tokens[42]), json={
        "message": "Farmer B question", "history": [{"role": "user", "content": "Farmer B context"}],
    })
    assert first.status_code == second.status_code == 200
    assert seen == [
        ("Farmer A question", [{"role": "user", "content": "Farmer A context"}]),
        ("Farmer B question", [{"role": "user", "content": "Farmer B context"}]),
    ]


@pytest.mark.parametrize("language", ["en", "kn", "hi"])
def test_supported_languages_are_accepted(assistant_client, monkeypatch, language):
    client, tokens = assistant_client
    monkeypatch.setattr(assistant_routes, "generate_reply", lambda *_args: "Sample answer")
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), json={"message": "Question", "language": language})
    assert response.status_code == 200
    assert response.get_json()["data"]["language"] == language


def _png_bytes():
    image = Image.new("RGB", (2, 2), color=(32, 120, 48))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_image_attachment_is_sent_as_actual_gemini_inline_data(assistant_client, monkeypatch):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    captured = {}

    def mock_urlopen(request, timeout):
        captured["payload"] = json.loads(request.data)
        return MockResponse({"candidates": [{"content": {"parts": [{"text": "The leaf has visible spots."}]}}]})

    monkeypatch.setattr(assistant_service, "urlopen", mock_urlopen)
    image_data = _png_bytes()
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), data={
        "message": "What is visible?", "language": "en", "history": "[]",
        "attachments": (BytesIO(image_data), "leaf.png", "image/png"),
    }, content_type="multipart/form-data")
    assert response.status_code == 200
    inline = captured["payload"]["contents"][-1]["parts"][1]["inlineData"]
    assert inline["mimeType"] == "image/png"
    import base64
    assert base64.b64decode(inline["data"]) == image_data


def test_pdf_attachment_is_forwarded_to_gemini(assistant_client, monkeypatch):
    client, tokens = assistant_client
    monkeypatch.setitem(client.application.config, "GEMINI_API_KEY", "test-only-key-value")
    captured = {}
    monkeypatch.setattr(assistant_service, "urlopen", lambda request, **_kwargs: captured.update(
        payload=json.loads(request.data)
    ) or MockResponse({"candidates": [{"content": {"parts": [{"text": "A PDF was received."}]}}]}))
    pdf_data = b"%PDF-1.4\nminimal document\n%%EOF"
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), data={
        "message": "Summarize", "history": "[]", "attachments": (BytesIO(pdf_data), "notes.pdf", "application/pdf"),
    }, content_type="multipart/form-data")
    assert response.status_code == 200
    inline = captured["payload"]["contents"][-1]["parts"][1]["inlineData"]
    assert inline["mimeType"] == "application/pdf"
    import base64
    assert base64.b64decode(inline["data"]) == pdf_data


@pytest.mark.parametrize("name,mime,data", [
    ("leaf.png", "image/jpeg", b"not an image"),
    ("leaf.gif", "image/gif", b"GIF89a"),
    ("notes.pdf", "application/pdf", b"not a PDF"),
])
def test_invalid_attachment_content_type_or_format_rejected(assistant_client, name, mime, data):
    client, tokens = assistant_client
    response = client.post("/api/assistant/chat", headers=auth(tokens[41]), data={
        "message": "Check this", "history": "[]", "attachments": (BytesIO(data), name, mime),
    }, content_type="multipart/form-data")
    assert response.status_code == 400


def test_attachment_size_limit_and_role_authorization(assistant_client):
    client, tokens = assistant_client
    too_large = client.post("/api/assistant/chat", headers=auth(tokens[41]), data={
        "message": "Check this", "history": "[]",
        "attachments": (BytesIO(b"x" * (1536 * 1024 + 1)), "notes.pdf", "application/pdf"),
    }, content_type="multipart/form-data")
    buyer = client.post("/api/assistant/chat", headers=auth(tokens[43]), data={
        "message": "Check this", "history": "[]", "attachments": (BytesIO(_png_bytes()), "leaf.png", "image/png"),
    }, content_type="multipart/form-data")
    assert too_large.status_code == 400
    assert buyer.status_code == 403
