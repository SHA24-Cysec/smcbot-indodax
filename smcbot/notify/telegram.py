import httpx


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, timeout: float = 10.0):
        if not token or not chat_id:
            raise ValueError("token dan chat_id wajib diisi")
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat_id = chat_id
        self._client = httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        await self._client.aclose()

    async def send(self, text: str) -> bool:
        try:
            response = await self._client.post(
                self._url,
                json={"chat_id": self._chat_id, "text": text[:4000]},
            )
            return response.status_code == 200
        except httpx.HTTPError:
            return False
