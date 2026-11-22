"""Persistence: SQLAlchemy 2 async Core. Postgres (asyncpg) in production, SQLite (aiosqlite) locally and in tests.

Writes only on change. If the database is unreachable the service keeps running in memory and says so in /v1/health.
"""
import hashlib
import json
import logging
import re
import time
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import (Column, Integer, MetaData, String, Table, Text, delete, insert, select, text, update)
from sqlalchemy.ext.asyncio import create_async_engine

from . import config
from .geo import iso, now

log = logging.getLogger("store")
meta = MetaData()
raw_payloads = Table("raw_payloads", meta,
                     Column("id", Integer, primary_key=True, autoincrement=True),
                     Column("source", String(80), index=True), Column("url", Text),
                     Column("sha256", String(64), index=True), Column("fetched_at", String(32), index=True),
                     Column("body", Text))
source_state = Table("source_state", meta,
                     Column("source", String(80), primary_key=True), Column("signals", Text), Column("health", Text),
                     Column("updated_at", String(32)))
operator_actions = Table("operator_actions", meta,
                         Column("id", Integer, primary_key=True, autoincrement=True),
                         Column("crossing", String(16), index=True), Column("action", String(16)),
                         Column("at", String(32)), Column("note", Text), Column("params", Text),
                         Column("created_at", String(32)))
operator_audit_chain = Table("operator_audit_chain", meta,
                             Column("id", Integer, primary_key=True, autoincrement=True),
                             Column("prev_hash", String(64), nullable=False),
                             Column("entry_hash", String(64), nullable=False),
                             Column("actor", String(64), nullable=False),
                             Column("crossing", String(16), index=True), Column("action", String(16)),
                             Column("at", String(32)), Column("note", Text), Column("params", Text),
                             Column("created_at", String(32)))
incidents = Table("incidents", meta,
                  Column("id", String(40), primary_key=True), Column("crossing", String(16), index=True),
                  Column("status", String(16)), Column("peak", String(16)), Column("rule", Text),
                  Column("opened_at", String(32)), Column("failed_at", String(32)), Column("closed_at", String(32)),
                  Column("evidence", Text), Column("params", Text))
events = Table("events", meta,
               Column("id", Integer, primary_key=True, autoincrement=True), Column("at", String(32), index=True),
               Column("crossing", String(16)), Column("incident", String(40)), Column("from_status", String(16)),
               Column("to_status", String(16)), Column("rule", Text), Column("by", String(16)), Column("note", Text))
kv = Table("kv", meta, Column("key", String(120), primary_key=True), Column("value", Text),
           Column("updated_at", String(32)))


def _engine_args(url):
    """asyncpg does not accept libpq's sslmode/channel_binding query parameters: translate them."""
    args = {"pool_pre_ping": True}
    if url.startswith("postgresql+asyncpg://"):
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query))
        ssl = query.pop("sslmode", None) or query.pop("ssl", None)
        query.pop("channel_binding", None)
        url = urlunsplit(parts._replace(query=urlencode(query)))
        # statement_cache_size=0 keeps transaction-mode poolers (Supabase 6543, PgBouncer) working.
        args["connect_args"] = {"statement_cache_size": 0} | ({"ssl": "require"} if ssl and ssl != "disable" else {})
        args |= {"pool_size": 5, "max_overflow": 2, "pool_recycle": 1800}
    return url, args


def normalise(text):
    """Payload text without the publication timestamp, so an unchanged feed is not stored again."""
    return re.sub(r"<(\w+:)?publicationTime>[^<]*</(\w+:)?publicationTime>", "", text or "")


def _clean_url(url: str) -> str:
    """Strip query parameters and fragments from stored HTTP URLs to avoid archiving tokens."""
    parts = urlsplit(str(url or ""))
    if parts.scheme and parts.netloc:
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return str(url or "")


def _audit_entry_hash(prev_hash: str, actor: str, crossing: str, action: str, at: str, note: str, params_json: str, created_at: str) -> str:
    payload = "|".join([prev_hash, actor, crossing, action, at, note, params_json, created_at])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class Store:
    def __init__(self, url=None):
        self.url, args = _engine_args(url or config.database_url())
        self.engine = create_async_engine(self.url, **args)
        self.ok = False
        self.audit_ok = True
        self.error = None
        self._last_retry = 0.0
        self._hashes = {}
        self._kv = {}

    @property
    def kind(self):
        return self.url.split(":", 1)[0]

    async def start(self):
        try:
            async with self.engine.begin() as conn:
                await conn.run_sync(meta.create_all)
            self.ok, self.error = True, None
            check = await self.verify_audit_chain()
            self.audit_ok = bool(check.get("ok", True))
        except Exception as e:  # keep serving from memory
            # only the exception type is published in the snapshot; the message can name the host or user
            self.ok, self.error = False, type(e).__name__
            self._last_retry = time.monotonic()
            log.error("database unavailable: %s: %s", self.error, str(e)[:300])

    async def reconnect(self, min_interval_s: float = 0.0) -> bool:
        if self.ok:
            return True
        if min_interval_s > 0 and (time.monotonic() - self._last_retry) < min_interval_s:
            return False
        self._last_retry = time.monotonic()
        await self.start()
        return self.ok

    async def ping(self) -> bool:
        """Verify live database reachability with a lightweight query; never expose DB URLs."""
        try:
            async with self.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            self.ok, self.error = True, None
            return True
        except Exception as e:
            self.ok, self.error = False, type(e).__name__
            return False

    async def close(self):
        await self.engine.dispose()

    async def _run(self, fn):
        if not self.ok:
            return None
        try:
            async with self.engine.begin() as conn:
                return await fn(conn)
        except Exception as e:
            self.ok = False
            self._last_retry = time.monotonic()
            self.error = type(e).__name__
            log.error("database operation failed: %s: %s", self.error, str(e)[:300])
            return None

    async def save_raw(self, source, url, text):
        clean_url = _clean_url(url)
        digest = hashlib.sha256(normalise(text).encode("utf-8")).hexdigest()
        if self._hashes.get(clean_url) == digest:
            return False
        limit = max(1, int(getattr(config, "MAX_RAW_BODY_CHARS", 2 * 1024 * 1024)))
        body = text if len(text) <= limit else text[:limit] + "\n...[truncated]"

        async def go(conn):
            last = (await conn.execute(select(raw_payloads.c.sha256).where(raw_payloads.c.url == clean_url)
                                       .order_by(raw_payloads.c.id.desc()).limit(1))).scalar()
            if last != digest:
                await conn.execute(insert(raw_payloads).values(source=source, url=clean_url, sha256=digest,
                                                               fetched_at=iso(now()), body=body))
            return last != digest
        stored = await self._run(go)
        self._hashes[clean_url] = digest
        return bool(stored)

    async def raw(self, payload_id):
        async def go(conn):
            row = (await conn.execute(select(raw_payloads).where(raw_payloads.c.id == payload_id))).mappings().first()
            return dict(row) if row else None
        return await self._run(go)

    async def raw_list(self, limit=50):
        async def go(conn):
            q = select(raw_payloads.c.id, raw_payloads.c.source, raw_payloads.c.url, raw_payloads.c.sha256,
                       raw_payloads.c.fetched_at).order_by(raw_payloads.c.id.desc()).limit(limit)
            return [dict(r) for r in (await conn.execute(q)).mappings()]
        return await self._run(go) or []

    async def prune(self):
        t = now()
        raw_cutoff = iso(t - timedelta(days=config.RAW_RETENTION_DAYS))
        audit_cutoff = iso(t - timedelta(days=max(config.RAW_RETENTION_DAYS, 30)))

        async def go(conn):
            await conn.execute(delete(raw_payloads).where(raw_payloads.c.fetched_at < raw_cutoff))
            await conn.execute(delete(events).where(events.c.at < audit_cutoff))
            await conn.execute(delete(incidents).where(incidents.c.closed_at.isnot(None), incidents.c.closed_at < audit_cutoff))

        await self._run(go)

    async def save_source(self, source, signals, health):
        values = {"signals": json.dumps(signals, ensure_ascii=False), "health": json.dumps(health), "updated_at": iso(now())}

        async def go(conn):
            done = await conn.execute(update(source_state).where(source_state.c.source == source).values(**values))
            if not done.rowcount:
                await conn.execute(insert(source_state).values(source=source, **values))
        await self._run(go)

    async def load_sources(self):
        async def go(conn):
            return {r["source"]: (json.loads(r["signals"] or "[]"), json.loads(r["health"] or "{}"))
                    for r in (await conn.execute(select(source_state))).mappings()}
        return await self._run(go) or {}

    async def add_action(self, row, actor: str = "operator-key"):
        created = iso(now())
        params_json = json.dumps(row.get("params") or {})
        action_row = dict(row, params=params_json, created_at=created)
        clean_actor = str(actor or "operator-key")[:64]

        async def go(conn):
            await conn.execute(insert(operator_actions).values(**action_row))
            prev = (await conn.execute(
                select(operator_audit_chain.c.entry_hash).order_by(operator_audit_chain.c.id.desc()).limit(1)
            )).scalar() or ("0" * 64)
            eh = _audit_entry_hash(
                prev, clean_actor, str(action_row["crossing"]), str(action_row["action"]),
                str(action_row["at"]), str(action_row.get("note") or ""), params_json, created,
            )
            await conn.execute(insert(operator_audit_chain).values(
                prev_hash=prev, entry_hash=eh, actor=clean_actor,
                crossing=action_row["crossing"], action=action_row["action"],
                at=action_row["at"], note=action_row.get("note") or "",
                params=params_json, created_at=created,
            ))

        await self._run(go)

    async def verify_audit_chain(self) -> dict:
        async def go(conn):
            rows = (await conn.execute(select(operator_audit_chain).order_by(operator_audit_chain.c.id))).mappings()
            prev = "0" * 64
            count = 0
            for r in rows:
                count += 1
                expected = _audit_entry_hash(
                    prev, str(r["actor"]), str(r["crossing"]), str(r["action"]),
                    str(r["at"]), str(r["note"] or ""), str(r["params"] or "{}"), str(r["created_at"]),
                )
                if r["prev_hash"] != prev or r["entry_hash"] != expected:
                    return {"ok": False, "entries": count, "head_hash": prev, "broken_id": r["id"]}
                prev = r["entry_hash"]
            return {"ok": True, "entries": count, "head_hash": prev, "broken_id": None}

        res = await self._run(go)
        if res is None:
            return {"ok": False, "entries": 0, "head_hash": None, "broken_id": None}
        self.audit_ok = bool(res["ok"])
        return res

    async def load_actions(self, limit: int = 5000):
        async def go(conn):
            rows = (await conn.execute(select(operator_actions).order_by(operator_actions.c.id.desc()).limit(limit))).mappings()
            return [dict(r, params=json.loads(r["params"] or "{}")) for r in reversed(list(rows))]
        return await self._run(go) or []

    async def save_incident(self, item):
        values = {k: item.get(k) for k in ("crossing", "status", "peak", "rule", "opened_at", "failed_at", "closed_at")}
        values |= {"evidence": json.dumps(item.get("evidence") or [], ensure_ascii=False),
                   "params": json.dumps(item.get("params") or {})}

        async def go(conn):
            done = await conn.execute(update(incidents).where(incidents.c.id == item["id"]).values(**values))
            if not done.rowcount:
                await conn.execute(insert(incidents).values(id=item["id"], **values))
        await self._run(go)

    async def load_incidents(self, days=14):
        cutoff = iso(now() - timedelta(days=days))

        async def go(conn):
            q = select(incidents).where((incidents.c.closed_at.is_(None)) | (incidents.c.closed_at >= cutoff))
            return [dict(r, evidence=json.loads(r["evidence"] or "[]"), params=json.loads(r["params"] or "{}"))
                    for r in (await conn.execute(q)).mappings()]
        return await self._run(go) or []

    async def add_event(self, row):
        await self._run(lambda conn: conn.execute(insert(events).values(**row)))

    async def load_events(self, limit=200):
        async def go(conn):
            q = select(events).order_by(events.c.id.desc()).limit(limit)
            return [dict(r) for r in (await conn.execute(q)).mappings()]
        return await self._run(go) or []

    async def kv_get(self, key):
        if key in self._kv:
            return self._kv[key]

        async def go(conn):
            value = (await conn.execute(select(kv.c.value).where(kv.c.key == key))).scalar()
            return json.loads(value) if value else None
        value = await self._run(go)
        if value is not None:
            self._kv[key] = value
        return value

    async def kv_set(self, key, value):
        self._kv[key] = value

        async def go(conn):
            text = json.dumps(value)
            done = await conn.execute(update(kv).where(kv.c.key == key).values(value=text, updated_at=iso(now())))
            if not done.rowcount:
                await conn.execute(insert(kv).values(key=key, value=text, updated_at=iso(now())))
        await self._run(go)
