"""The live engine: poll sources, keep their latest signals, derive every crossing's status, publish snapshots.

Status is derived, never accumulated: status = fuse(active evidence). Incidents and the event log record the
transitions. A source that fails keeps its last signals (marked stale) until MAX_STALE_S, then they expire (F5).
"""
import asyncio
import hashlib
import json
import logging
import random
import time
import uuid
from collections import deque
from datetime import datetime, timedelta

from . import config, http, situation
from .fusion import RANK, active_evidence, fuse
from .geo import iso, now
from .sources import ALL
from .sources.flood_extent import NotConfigured

log = logging.getLogger("engine")
ACTIONS = ("close", "report", "open", "clear", "traffic")
OPERATOR = "Operator"
MAX_POLL_S = 180


def _t(value):
    return datetime.fromisoformat(value) if value else None


def parse_at(value, current):
    if value in (None, ""):
        return current
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Time must include a timezone, e.g. 2026-11-27T10:00:00+02:00")
    if parsed > current + timedelta(minutes=5) or parsed < current - timedelta(days=30):
        raise ValueError("Time must be within the last 30 days and not in the future.")
    return parsed


def _evidence(s):
    return {"signal": s["id"], "source": s["source"], "kind": s["kind"], "confidence": s["confidence"],
            "observed_at": s.get("observed_at"), "valid_until": s.get("valid_until"), "ref": s.get("ref"),
            "stale": bool(s.get("stale")), "trigger": s.get("trigger"), "note": (s.get("note") or "")[:200]}


class Bus:
    def __init__(self):
        self.queues = set()

    def subscribe(self):
        q = asyncio.Queue(maxsize=20)
        self.queues.add(q)
        return q

    def unsubscribe(self, q):
        self.queues.discard(q)

    def publish(self, event, data):
        for q in list(self.queues):
            try:
                q.put_nowait((event, data))
            except asyncio.QueueFull:  # slow client: drop it, the browser reconnects and gets a fresh snapshot
                self.queues.discard(q)


class Engine:
    def __init__(self, store, net, sources=ALL):
        self.store, self.net, self.sources = store, net, list(sources)
        self.signals = {m.NAME: [] for m in self.sources}
        self.health = {m.NAME: {"source": m.NAME, "status": "pending", "interval_s": m.INTERVAL_S,
                                "max_stale_s": m.MAX_STALE_S, "last_attempt": None, "last_ok": None,
                                "last_error": None, "failures": 0, "signals": 0, "matched": 0,
                                "duration_ms": None, "warnings": []} for m in self.sources}
        self.actions, self.open, self.closed = [], {}, []
        self.events = deque(maxlen=300)
        self.bus = Bus()
        self.lock = asyncio.Lock()
        self.act_lock = asyncio.Lock()
        self.poll_locks = {m.NAME: asyncio.Lock() for m in self.sources}
        self.snapshot, self.snapshot_json, self.version, self._digest = None, None, 0, None
        self.started_at = iso(now())
        self.tasks = []

    # ------------------------------------------------------------ restore
    async def restore(self):
        for name, (signals, health) in (await self.store.load_sources()).items():
            if name in self.signals:
                self.signals[name] = signals
                self.health[name] |= {k: v for k, v in health.items() if k in self.health[name]}
        self.actions = await self.store.load_actions()
        for item in await self.store.load_incidents():
            if item["crossing"] not in self.net.crossings:  # stored before the extract was rebuilt
                log.warning("skipping stored incident %s: crossing %s not in the network", item["id"], item["crossing"])
                continue
            item["name"] = self.net.crossings[item["crossing"]]["name"]
            (self.closed.append(item) if item.get("closed_at") else self.open.__setitem__(item["crossing"], item))
        self.events.extend(reversed(await self.store.load_events(100)))
        await self.recompute("restore")

    # ------------------------------------------------------------ polling
    async def poll(self, module, client):
        name, h = module.NAME, self.health[module.NAME]
        async with self.poll_locks[name]:
            started, t = time.monotonic(), now()
            h["last_attempt"] = iso(t)
            before = (h["status"], self._signal_key(self.signals[name]))
            try:
                timeout_s = getattr(module, "TIMEOUT_S", MAX_POLL_S)
                signals, raws, warnings = await asyncio.wait_for(
                    module.poll(client, self.net, t, self.store), timeout_s
                )
                for url, text in raws:
                    await self.store.save_raw(name, url, text)
                self.signals[name] = signals
                h.update(status="degraded" if warnings else "ok", last_ok=iso(t), last_error=None, failures=0,
                         signals=len(signals), matched=sum(1 for s in signals if s["crossings"]), warnings=warnings[:5])
            except NotConfigured as e:
                h.update(status="not_configured", last_error=str(e))
            except Exception as e:  # any source failure is contained here
                raw_msg = str(e)
                if len(raw_msg) > 360:
                    cut = raw_msg[:360]
                    sep = max(cut.rfind("; "), cut.rfind(" "))
                    raw_msg = (cut[:sep] if sep > 120 else cut).rstrip() + "…"
                msg = f"{type(e).__name__}: {raw_msg}" if raw_msg else type(e).__name__
                h.update(status="error", last_error=msg, failures=h["failures"] + 1)
                log.warning("%s failed: %s", name, h["last_error"])
            h["duration_ms"] = round((time.monotonic() - started) * 1000)
            if (h["status"], self._signal_key(self.signals[name])) != before:
                await self.store.save_source(name, self.signals[name], h)
        await self.recompute(name)

    @staticmethod
    def _signal_key(signals):
        return hashlib.sha1(json.dumps([(s["id"], s["kind"], s["crossings"], s.get("valid_until")) for s in signals],
                                       sort_keys=True).encode()).hexdigest()

    async def _loop(self, module, client, delay):
        await asyncio.sleep(delay)
        while True:
            try:
                await self.poll(module, client)
            except Exception:  # keep polling; one bad recompute must not stop this source for good
                log.exception("%s poll loop error", module.NAME)
            failures = self.health[module.NAME]["failures"]
            wait = module.INTERVAL_S * (2 ** min(failures, 3)) if failures else module.INTERVAL_S
            if self.health[module.NAME]["status"] == "not_configured":
                wait = 3600
            await asyncio.sleep(min(wait, 3600) * random.uniform(0.95, 1.05))

    async def _ticker(self):
        while True:
            await asyncio.sleep(60)
            try:
                if not self.store.ok:
                    await self.store.reconnect(min_interval_s=60.0)
                await self.recompute("tick")
            except Exception:
                log.exception("ticker error")

    async def _keepalive(self, client):
        url = config.PUBLIC_URL.rstrip("/") + "/v1/health"
        while True:
            await asyncio.sleep(config.KEEPALIVE_MIN * 60)
            try:
                await client.get(url, timeout=20)
            except Exception as e:
                log.info("keep-alive ping failed: %s", e)

    async def _housekeeping(self):
        while True:
            await self.store.prune()
            await asyncio.sleep(24 * 3600)

    def start(self):
        self.client = http.client()
        self.tasks = [asyncio.create_task(self._ticker()), asyncio.create_task(self._housekeeping())]
        if config.POLLING:
            self.tasks += [asyncio.create_task(self._loop(m, self.client, 2 + 4 * i)) for i, m in enumerate(self.sources)]
        if config.PUBLIC_URL:
            self.tasks.append(asyncio.create_task(self._keepalive(self.client)))

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        if getattr(self, "client", None):
            await self.client.aclose()

    async def poll_now(self, module):
        client = getattr(self, "client", None)
        if client is not None:
            await self.poll(module, client)
            return
        async with http.client() as temp_client:
            await self.poll(module, temp_client)

    # ------------------------------------------------------------ operator
    async def act(self, crossing, action, at=None, note="", params=None, actor="operator-key"):
        if crossing not in self.net.crossings:
            raise ValueError("Unknown crossing.")
        if action not in ACTIONS:
            raise ValueError(f"Action must be one of: {', '.join(ACTIONS)}.")
        t = now()
        clean = {}
        for field, low, high in (("vehicles_per_day", 0, 200000), ("occupancy", 1, 5), ("expected_hours", 1, 2160)):
            value = (params or {}).get(field)
            if value not in (None, ""):
                value = float(value)
                if not low <= value <= high:
                    raise ValueError(f"{field} must be between {low} and {high}.")
                clean[field] = value
        if action == "traffic" and not clean:
            raise ValueError("Give vehicles_per_day, occupancy or expected_hours.")
        async with self.act_lock:
            row = {"id": None, "crossing": crossing, "action": action, "at": iso(parse_at(at, t)),
                   "note": str(note or "")[:300], "params": clean}
            await self.store.add_action({k: v for k, v in row.items() if k != "id"}, actor=actor)
            row["id"] = uuid.uuid4().hex[:8]
            row["actor"] = actor
            self.actions.append(row)
            await self.recompute(f"operator {action}")
            return row

    def _operator(self):
        out = {}
        for a in self.actions:
            st = out.setdefault(a["crossing"], {"signals": [], "reopened_at": None, "params": {}})
            if a["action"] in ("close", "report"):
                kind = "closure" if a["action"] == "close" else "report"
                st["signals"] = [s for s in st["signals"] if s["kind"] != kind]
                st["signals"].append({"id": f"operator-{a['action']}-{a['at']}", "source": OPERATOR, "kind": kind,
                                      "confidence": "operator", "crossings": [a["crossing"]], "observed_at": a["at"],
                                      "valid_from": None, "valid_until": None, "ref": None,
                                      "note": f"Operator {'confirmed closure' if kind == 'closure' else 'field report'}"
                                              f"{': ' + a['note'] if a['note'] else ''}"})
            elif a["action"] == "open":
                st["signals"], st["reopened_at"] = [], _t(a["at"])
            elif a["action"] == "clear":
                st["signals"], st["reopened_at"] = [], None
            elif a["action"] == "traffic":
                st["params"] |= a.get("params") or {}
        return out

    # ------------------------------------------------------------ derive
    def _live_signals(self, t):
        out = []
        for m in self.sources:
            h = self.health[m.NAME]
            last_ok = _t(h["last_ok"])
            if not last_ok or (t - last_ok).total_seconds() > m.MAX_STALE_S:
                continue  # F5: evidence from a source silent for too long expires
            stale = h["status"] == "error"
            out += [s | {"stale": stale} for s in self.signals[m.NAME] if s["crossings"]]
        return out

    async def recompute(self, reason=""):
        async with self.lock:
            t = now()
            signals, op = self._live_signals(t), self._operator()
            for cid, c in self.net.crossings.items():
                o = op.get(cid, {"signals": [], "reopened_at": None, "params": {}})
                ev = active_evidence(signals + o["signals"], cid, t, o["reopened_at"])
                status, rule = fuse(ev)
                item = self.open.get(cid)
                old = item["status"] if item else "normal"
                by = "operator" if any(e["source"] == OPERATOR for e in ev) or (o["reopened_at"] and status == "normal"
                                                                                and item) else "automatic"
                if status == "normal":
                    if item:
                        item.update(closed_at=iso(t), status="reopened" if item.get("failed_at") else "cleared",
                                    rule=rule)
                        self.closed.append(self.open.pop(cid))
                        await self._event(t, item, old, item["status"], rule, by)
                        await self.store.save_incident(item)
                    continue
                if not item:
                    item = self.open[cid] = {"id": f"{cid}-{t:%Y%m%d%H%M%S}", "crossing": cid, "name": c["name"],
                                             "status": status, "peak": status, "rule": rule, "opened_at": iso(t),
                                             "failed_at": None, "closed_at": None, "evidence": [], "params": {}}
                evidence = [_evidence(s) for s in ev]
                changed = status != old or [e["signal"] for e in evidence] != [e["signal"] for e in item["evidence"]] \
                    or o["params"] != item.get("params")
                item.update(status=status, rule=rule, evidence=evidence, params=dict(o["params"]))
                if RANK[status] > RANK[item["peak"]]:
                    item["peak"] = status
                if status == "confirmed" and not item["failed_at"]:
                    item["failed_at"] = iso(self._failed_at(ev, rule, t))
                if status != old:
                    await self._event(t, item, old, status, rule, by)
                if changed:
                    await self.store.save_incident(item)
            cutoff = t - timedelta(days=14)
            self.closed = [i for i in self.closed if _t(i["closed_at"]) >= cutoff][-100:]
            self._publish(t, reason)

    @staticmethod
    def _failed_at(ev, rule, t):
        floor = t - timedelta(days=30)
        if rule.startswith("F1"):
            times = [_t(e.get("valid_from")) or _t(e.get("observed_at")) for e in ev if e["kind"] == "closure"]
            value = min((x for x in times if x), default=t)
        else:  # F2: confirmed when the second independent source arrived
            value = max((x for x in (_t(e.get("observed_at")) for e in ev) if x), default=t)
        return min(max(value, floor), t)

    async def _event(self, t, item, old, new, rule, by):
        row = {"at": iso(t), "crossing": item["crossing"], "incident": item["id"], "from_status": old,
               "to_status": new, "rule": rule, "by": by, "note": item["name"]}
        self.events.append(row)
        await self.store.add_event(row)
        self.bus.publish("event", json.dumps(row, ensure_ascii=False, default=str))

    # ------------------------------------------------------------ snapshot
    def _sources_view(self, t):
        rows = []
        for m in self.sources:
            h = dict(self.health[m.NAME])
            last_ok = _t(h["last_ok"])
            h["last_ok_at"] = h["last_ok"]
            h["age_s"] = round((t - last_ok).total_seconds()) if last_ok else None
            h["expired"] = bool(last_ok) and h["age_s"] > m.MAX_STALE_S
            if h["status"] in ("ok", "degraded") and h["expired"]:
                h["status"] = "stale"
            rows.append(h)
        return rows

    def _publish(self, t, reason):
        open_items = sorted(self.open.values(), key=lambda i: (-RANK[i["status"]], i["opened_at"]))
        built = situation.build(open_items, self.closed, self.net, t)
        snap = {
            "generated_at": iso(t), "started_at": self.started_at, "reason": reason,
            "region": self.net.data["region"], "operator_writes": bool(config.OPERATOR_KEY),
            "polling": config.POLLING,
            "database": {"kind": self.store.kind, "ok": self.store.ok, "error": self.store.error,
                         "audit_chain_ok": self.store.audit_ok},
            "counts": {s: sum(1 for i in open_items if i["status"] == s) for s in ("suspected", "reported", "confirmed")}
                      | {"closed_recent": len(self.closed)},
            "crossings": {i["crossing"]: {"status": i["status"], "rule": i["rule"], "incident": i["id"]} for i in open_items},
            "incidents": open_items, "recent_closed": list(reversed(self.closed[-20:])),
            "sources": self._sources_view(t), "situation": built, "events": list(reversed(list(self.events)[-30:])),
        }
        key = json.dumps({k: snap[k] for k in ("crossings", "incidents", "recent_closed", "counts", "database")} |
                         {"sources": [(s["status"], s["last_ok"], s["signals"]) for s in snap["sources"]],
                          "actions": [a["kind"] + a["text"] for a in built["actions"]]}, sort_keys=True, default=str)
        digest = hashlib.sha1(key.encode()).hexdigest()
        if digest != self._digest:
            self._digest = digest
            self.version += 1
        snap["version"] = self.version
        changed = self.snapshot is None or self.snapshot["version"] != self.version
        self.snapshot = snap
        self.snapshot_json = json.dumps(snap, ensure_ascii=False, default=str)
        if changed:
            self.bus.publish("situation", self.snapshot_json)
