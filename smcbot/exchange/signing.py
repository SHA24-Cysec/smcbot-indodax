import hashlib
import hmac
from urllib.parse import urlencode


def sign_v2_payload(api_secret: str, payload: str) -> str:
    return hmac.new(
        api_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def build_v2_payload(
    params: dict,
    timestamp_ms: int,
    recv_window_ms: int,
) -> str:
    payload: dict = {
        key: value for key, value in params.items() if value is not None
    }
    payload["timestamp"] = timestamp_ms
    payload["recvWindow"] = recv_window_ms
    return urlencode(payload)
