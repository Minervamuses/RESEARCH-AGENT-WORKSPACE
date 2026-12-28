"""httpx clients with the one bounded retry policy shared by every model provider."""

import asyncio
import logging
import time

import httpx

logger = logging.getLogger(__name__)

# Bounded retry policy for transient provider failures: any 5xx response or a
# network-level error is retried at most ``llm_max_retries`` times, however long
# the failed attempt took. Sleeps grow 1, 2, 4 s and never exceed this cap, which
# also bounds a server Retry-After hint. Read timeouts are not retried: one
# attempt may already have waited ``llm_request_timeout_ms``.
RETRY_MAX_INTERVAL_SECONDS = 8.0
_RETRYABLE_ERRORS = (httpx.ConnectTimeout, httpx.NetworkError, httpx.RemoteProtocolError)

# ``llm_request_timeout_ms`` allows for a long generation. Reaching the provider
# never takes that long, so an unreachable one is reported within a few attempts.
CONNECT_TIMEOUT_SECONDS = 10.0

# Module-level so offline tests can skip real waits.
_sleep = time.sleep
_async_sleep = asyncio.sleep


def _retry_delay(retry: int, retry_after: str | None) -> float:
    """Return the capped wait before retry number ``retry`` (1-based)."""
    if retry_after is not None:
        try:
            return min(max(float(retry_after), 0.0), RETRY_MAX_INTERVAL_SECONDS)
        except ValueError:
            return RETRY_MAX_INTERVAL_SECONDS  # HTTP dates are capped, not trusted.
    return min(2.0 ** (retry - 1), RETRY_MAX_INTERVAL_SECONDS)


def _bound_connect(request: httpx.Request) -> None:
    """Cap only the connect phase; the SDK's read limit is left as configured."""
    limits = dict(request.extensions.get("timeout") or {})
    configured = limits.get("connect")
    limits["connect"] = min(CONNECT_TIMEOUT_SECONDS, configured or CONNECT_TIMEOUT_SECONDS)
    request.extensions = {**request.extensions, "timeout": limits}


def _log_retry(provider: str, retry: int, max_retries: int, cause: str, delay: float) -> None:
    logger.info("%s request retry %d/%d after %s in %.1fs", provider, retry, max_retries, cause, delay)


class RetryingClient(httpx.Client):
    """httpx client that re-sends a request after a transient failure."""

    def __init__(self, *, provider: str, max_retries: int, **kwargs):
        super().__init__(**kwargs)
        self._provider = provider
        self._max_retries = max_retries

    def send(self, request, **kwargs):
        _bound_connect(request)
        retry = 0
        while True:
            try:
                response = super().send(request, **kwargs)
            except httpx.TransportError as exc:
                # Citation and Ollama traffic use httpx too, so the error says whose it is.
                exc.model_provider = self._provider
                if not isinstance(exc, _RETRYABLE_ERRORS) or retry >= self._max_retries:
                    raise
                retry += 1
                delay = _retry_delay(retry, None)
                _log_retry(self._provider, retry, self._max_retries, type(exc).__name__, delay)
                _sleep(delay)
                continue
            if response.status_code < 500 or retry >= self._max_retries:
                return response
            retry += 1
            delay = _retry_delay(retry, response.headers.get("retry-after"))
            _log_retry(self._provider, retry, self._max_retries, f"HTTP {response.status_code}", delay)
            response.close()
            _sleep(delay)


class RetryingAsyncClient(httpx.AsyncClient):
    """Async counterpart of ``RetryingClient``; cancellation stops it."""

    def __init__(self, *, provider: str, max_retries: int, **kwargs):
        super().__init__(**kwargs)
        self._provider = provider
        self._max_retries = max_retries

    async def send(self, request, **kwargs):
        _bound_connect(request)
        retry = 0
        while True:
            try:
                response = await super().send(request, **kwargs)
            except httpx.TransportError as exc:
                # Citation and Ollama traffic use httpx too, so the error says whose it is.
                exc.model_provider = self._provider
                if not isinstance(exc, _RETRYABLE_ERRORS) or retry >= self._max_retries:
                    raise
                retry += 1
                delay = _retry_delay(retry, None)
                _log_retry(self._provider, retry, self._max_retries, type(exc).__name__, delay)
                await _async_sleep(delay)
                continue
            if response.status_code < 500 or retry >= self._max_retries:
                return response
            retry += 1
            delay = _retry_delay(retry, response.headers.get("retry-after"))
            _log_retry(self._provider, retry, self._max_retries, f"HTTP {response.status_code}", delay)
            await response.aclose()
            await _async_sleep(delay)
