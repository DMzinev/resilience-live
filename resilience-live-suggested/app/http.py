"""Async HTTP with retry, back-off and conditional GET (ETag / Last-Modified)."""
import asyncio
import random

import httpx

from . import config


class FeedError(Exception):
    pass


class NotModified(Exception):
    pass


_validators = {}  # url -> (etag, last_modified)


def client():
    return httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0), follow_redirects=True,
                             headers={"User-Agent": config.USER_AGENT})


async def get(http, url, conditional=False, attempts=3, params=None):
    """Body text; NotModified if conditional and unchanged; FeedError for 4xx (no retry) or after retries."""
    headers = {}
    if conditional and url in _validators:
        etag, modified = _validators[url]
        if etag:
            headers["If-None-Match"] = etag
        if modified:
            headers["If-Modified-Since"] = modified
    error = None
    for attempt in range(attempts):
        try:
            r = await http.get(url, headers=headers, params=params)
            if r.status_code == 304:
                raise NotModified(url)
            if r.status_code == 429 or r.status_code >= 500:
                error = FeedError(f"HTTP {r.status_code} from {url}")
            elif r.status_code >= 400:
                raise FeedError(f"HTTP {r.status_code} from {url}")
            else:
                if conditional:
                    _validators[url] = (r.headers.get("etag"), r.headers.get("last-modified"))
                return r.text
        except httpx.HTTPError as e:
            error = FeedError(f"{type(e).__name__} for {url}")
        await asyncio.sleep((2 ** attempt) + random.random())
    raise error


async def get_json(http, url, params=None, attempts=3):
    import json
    text = await get(http, url, params=params, attempts=attempts)
    try:
        return json.loads(text)
    except ValueError as e:
        raise FeedError(f"Invalid JSON from {url}") from e
