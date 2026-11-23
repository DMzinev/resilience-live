"""Async HTTP with explicit timeouts, retry, back-off, streaming byte limits and conditional GET cache."""
import asyncio
import random
from collections import OrderedDict

import httpx

from . import config


class FeedError(Exception):
    pass


class NotModified(Exception):
    pass


_MAX_VALIDATORS = 512
_validators: OrderedDict[str, tuple[str | None, str | None]] = OrderedDict()  # url -> (etag, last_modified)


def _remember_validator(url: str, etag: str | None, modified: str | None) -> None:
    if url in _validators:
        _validators.move_to_end(url)
    _validators[url] = (etag, modified)
    while len(_validators) > _MAX_VALIDATORS:
        _validators.popitem(last=False)


def _decode_bounded(raw: bytes, status_code: int, headers, url: str, limit: int) -> str:
    if len(raw) > limit:
        raise FeedError(f"Response from {url} exceeds {limit} bytes")
    # r.aiter_bytes() and r.content are already decompressed; strip content-encoding to avoid double decode.
    clean_headers = httpx.Headers(
        [(k, v) for k, v in httpx.Headers(headers or {}).multi_items() if k.lower() != "content-encoding"]
    )
    return httpx.Response(status_code, content=raw, headers=clean_headers).text


def client():
    eff = max(0.5, float(getattr(config, "HTTP_TIMEOUT_S", 20.0)))
    return httpx.AsyncClient(
        timeout=httpx.Timeout(eff, connect=min(10.0, eff)),
        follow_redirects=True,
        max_redirects=5,
        headers={"User-Agent": config.USER_AGENT},
    )


async def get(http, url, conditional=False, attempts=3, params=None, timeout: float | None = None):
    """Body text; NotModified if conditional and unchanged; FeedError for timeouts, 4xx, oversized or retries."""
    headers = {}
    if conditional and url in _validators:
        _validators.move_to_end(url)
        etag, modified = _validators[url]
        if etag:
            headers["If-None-Match"] = etag
        if modified:
            headers["If-Modified-Since"] = modified
    limit = max(1, int(getattr(config, "MAX_HTTP_BYTES", 15 * 1024 * 1024)))
    eff_timeout = max(0.01, float(timeout if timeout is not None else getattr(config, "HTTP_TIMEOUT_S", 20.0)))
    is_real_client = isinstance(http, httpx.AsyncClient)
    req_kwargs: dict = {"headers": headers, "params": params}
    if is_real_client:
        req_kwargs["timeout"] = httpx.Timeout(eff_timeout, connect=min(10.0, eff_timeout))
    wait_limit = eff_timeout + (0.5 if is_real_client else 0.0)

    async def _fetch_once():
        if hasattr(http, "stream"):
            async with http.stream("GET", url, **req_kwargs) as r:
                if r.status_code == 304:
                    raise NotModified(url)
                if r.status_code == 429 or r.status_code >= 500:
                    return None, FeedError(f"HTTP {r.status_code} from {url}")
                if r.status_code >= 400:
                    raise FeedError(f"HTTP {r.status_code} from {url}")
                cl = r.headers.get("content-length")
                if cl and cl.isdigit() and int(cl) > limit:
                    raise FeedError(f"Response from {url} exceeds {limit} bytes")
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > limit:
                        raise FeedError(f"Response from {url} exceeds {limit} bytes")
                text = _decode_bounded(bytes(buf), r.status_code, r.headers, url, limit)
                if conditional:
                    _remember_validator(url, r.headers.get("etag"), r.headers.get("last-modified"))
                return text, None
        r = await http.get(url, **req_kwargs)
        if r.status_code == 304:
            raise NotModified(url)
        if r.status_code == 429 or r.status_code >= 500:
            return None, FeedError(f"HTTP {r.status_code} from {url}")
        if r.status_code >= 400:
            raise FeedError(f"HTTP {r.status_code} from {url}")
        text = _decode_bounded(r.content, r.status_code, r.headers, url, limit)
        if conditional:
            _remember_validator(url, r.headers.get("etag"), r.headers.get("last-modified"))
        return text, None

    error = None
    cause = None
    for attempt in range(attempts):
        try:
            text, retryable = await asyncio.wait_for(_fetch_once(), timeout=wait_limit)
            if retryable is None:
                return text
            error, cause = retryable, None
        except asyncio.TimeoutError as e:
            error, cause = FeedError(f"TimeoutError for {url}"), e
        except httpx.HTTPError as e:
            error, cause = FeedError(f"{type(e).__name__} for {url}"), e
        if attempt + 1 < attempts:
            await asyncio.sleep((2 ** attempt) + random.random())
    if cause is not None:
        raise error from cause
    raise error


async def get_json(http, url, params=None, attempts=3, timeout: float | None = None):
    import json
    text = await get(http, url, params=params, attempts=attempts, timeout=timeout)
    try:
        return json.loads(text)
    except ValueError as e:
        raise FeedError(f"Invalid JSON from {url}") from e
