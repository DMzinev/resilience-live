"""Async HTTP with retry, back-off, streaming byte limits and bounded conditional GET cache."""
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
    return httpx.Response(status_code, content=raw, headers=headers).text


def client():
    return httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0), follow_redirects=True, max_redirects=5,
                             headers={"User-Agent": config.USER_AGENT})


async def get(http, url, conditional=False, attempts=3, params=None):
    """Body text; NotModified if conditional and unchanged; FeedError for 4xx/oversized or after retries."""
    headers = {}
    if conditional and url in _validators:
        _validators.move_to_end(url)
        etag, modified = _validators[url]
        if etag:
            headers["If-None-Match"] = etag
        if modified:
            headers["If-Modified-Since"] = modified
    limit = max(1, int(getattr(config, "MAX_HTTP_BYTES", 15 * 1024 * 1024)))
    error = None
    for attempt in range(attempts):
        try:
            if hasattr(http, "stream"):
                async with http.stream("GET", url, headers=headers, params=params) as r:
                    if r.status_code == 304:
                        raise NotModified(url)
                    if r.status_code == 429 or r.status_code >= 500:
                        error = FeedError(f"HTTP {r.status_code} from {url}")
                    elif r.status_code >= 400:
                        raise FeedError(f"HTTP {r.status_code} from {url}")
                    else:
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
                        return text
            else:
                r = await http.get(url, headers=headers, params=params)
                if r.status_code == 304:
                    raise NotModified(url)
                if r.status_code == 429 or r.status_code >= 500:
                    error = FeedError(f"HTTP {r.status_code} from {url}")
                elif r.status_code >= 400:
                    raise FeedError(f"HTTP {r.status_code} from {url}")
                else:
                    text = _decode_bounded(r.content, r.status_code, r.headers, url, limit)
                    if conditional:
                        _remember_validator(url, r.headers.get("etag"), r.headers.get("last-modified"))
                    return text
        except httpx.HTTPError as e:
            error = FeedError(f"{type(e).__name__} for {url}")
        if attempt + 1 < attempts:
            await asyncio.sleep((2 ** attempt) + random.random())
    raise error


async def get_json(http, url, params=None, attempts=3):
    import json
    text = await get(http, url, params=params, attempts=attempts)
    try:
        return json.loads(text)
    except ValueError as e:
        raise FeedError(f"Invalid JSON from {url}") from e
