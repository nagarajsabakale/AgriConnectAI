"""Small strict client for the separate Laravel merchant API."""

import json
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flask import current_app


SUPPORTED_PROVIDERS = {"phonepe_pg", "paytm_pg"}


class GatewayError(RuntimeError):
    """Safe gateway integration error suitable for mapping to an API response."""


class GatewayNotFound(GatewayError):
    pass


class GatewayUnavailable(GatewayError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


class GatewayClient:
    def __init__(self, profile):
        self.profile = profile
        try:
            self.credentials = profile.gateway_credentials()
        except ValueError:
            raise GatewayError("Gateway merchant credentials are unavailable.") from None
        self.base_url = self._validated_base_url(current_app.config.get("GATEWAY_BASE_URL"))
        self.timeout = min(max(float(current_app.config.get("GATEWAY_TIMEOUT_SECONDS", 10)), 1), 30)
        self.opener = build_opener(_NoRedirect)

    @staticmethod
    def _validated_base_url(value):
        if not isinstance(value, str):
            raise GatewayError("Gateway base URL is not configured.")
        parsed = urlsplit(value)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise GatewayError("Gateway base URL configuration is invalid.")
        if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise GatewayError("HTTP is allowed only for the local gateway development server.")
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))

    def _request(self, method, path, body=None):
        url = f"{self.base_url}/api/v1/{path.lstrip('/')}"
        payload = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "X-Api-Key": self.credentials["api_key"],
            "X-Api-Secret": self.credentials["api_secret"],
        }
        if payload is not None:
            headers["Content-Type"] = "application/json"
        req = Request(url, data=payload, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                raw = response.read(1_000_001)
                if len(raw) > 1_000_000:
                    raise GatewayError("Gateway response exceeded the permitted size.")
                parsed = json.loads(raw.decode("utf-8"))
        except HTTPError as exc:
            if exc.code == 404:
                raise GatewayNotFound("Gateway order was not found.") from None
            if exc.code in {408, 425, 429} or exc.code >= 500:
                raise GatewayUnavailable("Gateway is temporarily unavailable.") from None
            raise GatewayError(f"Gateway rejected the request (HTTP {exc.code}).") from None
        except (URLError, TimeoutError, OSError):
            raise GatewayUnavailable("Gateway is temporarily unavailable.") from None
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GatewayError("Gateway returned an invalid response.") from None
        if not isinstance(parsed, dict):
            raise GatewayError("Gateway returned an invalid response.")
        return parsed

    def list_provider_accounts(self):
        response = self._request("GET", "accounts")
        expected_environment = self.profile.environment.lower()
        if response.get("success") is not True or response.get("environment") != expected_environment:
            raise GatewayError("Gateway account identity or environment could not be verified.")
        accounts = response.get("data")
        if not isinstance(accounts, list):
            raise GatewayError("Gateway returned an invalid account list.")
        eligible = [account for account in accounts if isinstance(account, dict)
                    and account.get("provider") in SUPPORTED_PROVIDERS
                    and account.get("is_active") is True
                    and isinstance(account.get("id"), int)]
        if not eligible:
            raise GatewayError("No active PhonePe PG or Paytm PG account is configured for this farmer.")
        defaults = [account for account in eligible if account.get("is_default") is True]
        if len(defaults) == 1:
            return defaults[0]
        if len(eligible) == 1:
            return eligible[0]
        raise GatewayError("The farmer must set one provider account as the gateway default.")

    def create_order(self, payment, account):
        response = self._request("POST", "orders", {
            "amount": format(Decimal(payment.expected_amount), ".2f"),
            "client_order_id": payment.client_order_id,
            "payment_account_id": account["id"],
            "note": f"AgriConnect allocation {payment.allocation_id}",
        })
        return self._validated_order(response, payment, account=account, require_checkout=True)

    def get_order(self, payment, order_reference=None):
        lookup = order_reference or payment.client_order_id
        response = self._request("GET", f"orders/{quote(lookup, safe='')}")
        return self._validated_order(response, payment, require_checkout=False)

    def _validated_order(self, response, payment, account=None, require_checkout=False):
        if response.get("success") is not True:
            raise GatewayError("Gateway did not confirm the order request.")
        data = response.get("data")
        if not isinstance(data, dict):
            raise GatewayError("Gateway returned an incomplete order response.")
        try:
            amount = Decimal(str(data.get("amount")))
        except (InvalidOperation, ValueError):
            raise GatewayError("Gateway order amount could not be verified.") from None
        order_id = data.get("order_id")
        provider = data.get("payment_provider")
        if (not isinstance(order_id, str) or not order_id or len(order_id) > 64
                or data.get("client_order_id") != payment.client_order_id
                or amount != Decimal(payment.expected_amount)
                or data.get("currency") != payment.currency
                or data.get("environment") != payment.gateway_environment.lower()
                or data.get("status") not in {"pending", "paid", "failed", "expired", "review"}
                or provider not in SUPPORTED_PROVIDERS
                or (payment.gateway_payment_provider is not None and provider != payment.gateway_payment_provider)
                or (payment.gateway_sandbox_mode is not None and data.get("sandbox_mode") != payment.gateway_sandbox_mode)
                or (account is not None and provider != account.get("provider"))):
            raise GatewayError("Gateway order identity, merchant environment, amount, or status did not match.")

        sandbox_mode = data.get("sandbox_mode")
        if payment.gateway_environment == "SANDBOX" and sandbox_mode != "provider":
            raise GatewayError("The gateway did not confirm a genuine provider sandbox order.")
        if payment.gateway_environment == "LIVE" and sandbox_mode is not None:
            raise GatewayError("Gateway returned a sandbox order for a live merchant mapping.")

        checkout_url = data.get("payment_url")
        if require_checkout:
            if not isinstance(checkout_url, str) or not self._valid_checkout_url(checkout_url):
                raise GatewayError("Gateway did not return a valid checkout URL.")
        elif checkout_url is not None and (not isinstance(checkout_url, str) or not self._valid_checkout_url(checkout_url)):
            raise GatewayError("Gateway returned an invalid checkout URL.")

        return {
            "order_id": order_id,
            "client_order_id": data["client_order_id"],
            "amount": amount,
            "currency": data["currency"],
            "status": data["status"],
            "environment": data["environment"],
            "provider": provider,
            "sandbox_mode": sandbox_mode,
            "payment_url": checkout_url,
            "authenticated_merchant_reference": payment.gateway_merchant_reference,
            "utr": data.get("utr") if isinstance(data.get("utr"), str) else None,
        }

    def _valid_checkout_url(self, value):
        parsed = urlsplit(value)
        base = urlsplit(self.base_url)
        if parsed.scheme == "https":
            return parsed.hostname == base.hostname and parsed.port == base.port and not parsed.username and not parsed.password
        return (base.scheme == "http" and parsed.scheme == "http"
                and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
                and parsed.port == base.port and not parsed.username and not parsed.password)
