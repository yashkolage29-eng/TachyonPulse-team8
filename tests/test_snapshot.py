import pytest

from tachyonpulse.contracts import CaptureConfig, CaptureSummary, Frame, StackSample
from tachyonpulse.profiles.snapshot import ComparisonError, load_snapshot
from tachyonpulse.profiles.store import ProfileStore

CID = "a" * 32


def save(store, status="completed", samples=True):
    if samples:
        frames = (Frame("work", "app.py", 9),)
        store.write_samples(CID, [
            StackSample(CID, i, i, "t1", None, kind, "unknown", frames)
            for i, kind in enumerate(["thread", "thread", "task"])
        ])
    store.write_summary(CaptureSummary(CID, CaptureConfig(pid=1), status, "2026-12-28T00:00:00Z"))


def test_loads_one_view(tmp_path):
    store = ProfileStore(tmp_path)
    save(store)
    snap = load_snapshot(store, CID, "thread")
    assert (snap.capture_id, snap.mode, snap.total) == (CID, "wall", 2)
    assert load_snapshot(store, CID, "task").total == 1


@pytest.mark.parametrize("capture_id", ["b" * 32, "../etc"])
def test_unknown_or_bad_id(tmp_path, capture_id):
    with pytest.raises(ComparisonError) as err:
        load_snapshot(ProfileStore(tmp_path), capture_id, "thread")
    assert err.value.detail.code == "CAPTURE_NOT_FOUND"


@pytest.mark.parametrize("status, samples, retryable", [
    ("running", True, True), ("failed", True, False), ("cancelled", False, False),
])
def test_not_ready(tmp_path, status, samples, retryable):
    store = ProfileStore(tmp_path)
    save(store, status, samples)
    with pytest.raises(ComparisonError) as err:
        load_snapshot(store, CID, "thread")
    assert err.value.detail.code == "PROFILE_NOT_READY"
    assert err.value.detail.retryable is retryable
