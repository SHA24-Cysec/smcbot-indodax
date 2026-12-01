import hashlib
import hmac
from urllib.parse import urlencode


def sign_tapi_body(api_secret: str, body: str) -> str:
    return hmac.new(
        api_secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha512
    ).hexdigest()


def build_tapi_body(
    method: str,
    params: dict,
    timestamp_ms: int,
    recv_window_ms: int,
) -> str:
    payload: dict = {
        "method": method,
        "timestamp": timestamp_ms,
        "recvWindow": recv_window_ms,
    }
    for key, value in params.items():
        if value is None:
            continue
        payload[key] = value
    return urlencode(payload)
