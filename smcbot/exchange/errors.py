

class ExchangeError(Exception):
    pass


class ApiHttpError(ExchangeError):
    def __init__(self, status_code: int, body: str):
        super().__init__(f"HTTP {status_code}: {body[:200]}")
        self.status_code = status_code
        self.body = body


class ApiResponseError(ExchangeError):
    def __init__(self, message: str, error_code: str | None = None):
        super().__init__(message)
        self.error_code = error_code


class ApiValidationError(ExchangeError):
    pass


class BuyAuthorizationDenied(ExchangeError):
    """Local authorization denied before transport dispatch; no request was sent."""
