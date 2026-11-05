from datetime import datetime, timedelta, timezone

from app import network
from app.fusion import active_evidence, fuse
from app.sources import datex

FIXTURE = "data/fixtures/datex_20230915_roadworks_r02.xml"


def _fixture():
    raw = open(FIXTURE, "rb").read()
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8")


def ev(kind, source="datex", observed="2026-11-01T00:00:00+00:00", **kw):
    return {"kind": kind, "source": source, "observed_at": observed, **kw}


def test_datex_fixture_flags_2023_bridge_as_reported_restriction():
    now = datetime(2023, 9, 15, 12, tzinfo=timezone.utc)
    sigs = datex.records(_fixture(), "roadworks_r02", network.load(), now, "x")
    hit = [s for s in sigs if "X027" in s["crossings"]]
    assert hit and hit[0]["kind"] == "restriction"
    assert hit[0]["trigger"]


def test_fusion_ladder():
    assert (fuse([]))[0] == "normal"
    assert (fuse([ev("aoi", "cems")]))[0] == "suspected"
    assert (fuse([ev("chronic")]))[0] == "suspected"
    assert (fuse([ev("restriction")]))[0] == "reported"
    assert (fuse([ev("closure")]))[0] == "confirmed"
    assert (fuse([ev("inundation", "flood_extent"), ev("restriction")]))[0] == "confirmed"


def test_reopen_suppresses_older_feed_evidence():
    now = datetime(2026, 11, 2, tzinfo=timezone.utc)
    sig = {**ev("restriction"), "crossings": ["X1"]}
    assert active_evidence([sig], "X1", now, None)
    assert not active_evidence([sig], "X1", now, now - timedelta(hours=1))


def test_expired_evidence_dropped():
    now = datetime(2026, 11, 2, tzinfo=timezone.utc)
    sig = {**ev("restriction"), "crossings": ["X1"], "valid_until": "2026-11-01T12:00:00+00:00"}
    assert not active_evidence([sig], "X1", now, None)
