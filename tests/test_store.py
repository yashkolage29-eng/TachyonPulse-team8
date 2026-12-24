import json
import stat

import pytest
import gzip

from tachyonpulse.contracts import (
    CaptureConfig, CaptureSummary, ErrorDetail, Frame, StackSample,
)
from tachyonpulse.profiles.store import ProfileStore

CID = "a" * 32


def sample(i: int, thread: str = "t1") -> StackSample:
    return StackSample(
        capture_id=CID, sample_index=i, observed_at_ns=1000 + i,
        thread_id=thread, task_id=None, stack_kind="thread",
        task_state="unknown",
        frames=(Frame("main", "app.py", 1), Frame("work", "app.py", 9)),
    )


def test_samples_round_trip(tmp_path):
    store = ProfileStore(tmp_path)
    assert store.write_samples(CID, [sample(0), sample(1, "t2")]) == 2
    rows = list(store.read_samples(CID))
    assert [r["sample_index"] for r in rows] == [0, 1]
    assert rows[1]["thread_id"] == "t2"
    assert rows[0]["frames"][0] == {
        "function_name": "main", "file_path": "app.py", "line_number": 1,
    }


def test_one_json_object_per_line(tmp_path):
    ProfileStore(tmp_path).write_samples(CID, [sample(0), sample(1)])
    with gzip.open(tmp_path / CID / "samples.ndjson.gz", "rt", encoding = "utf-8") as f:
        lines = f.read().splitlines()
    assert len(lines) == 2
    assert all(json.loads(line)["schema_version"] == 1 for line in lines)


def test_streams_a_generator(tmp_path):
    gen = (sample(i) for i in range(5))      # not a list: consumed once
    assert ProfileStore(tmp_path).write_samples(CID, gen) == 5


def test_empty_capture_is_valid_empty_file(tmp_path):
    store = ProfileStore(tmp_path)
    assert store.write_samples(CID, []) == 0
    assert gzip.decompress((tmp_path / CID / "samples.ndjson.gz") .read_bytes()) == b""
    assert list(store.read_samples(CID)) == []


def test_crash_mid_write_leaves_no_file(tmp_path):
    def broken():
        yield sample(0)
        raise RuntimeError("sampler blew up")

    with pytest.raises(RuntimeError):
        ProfileStore(tmp_path).write_samples(CID, broken())
    assert list((tmp_path / CID).iterdir()) == []    # no final file, no temp file


def test_crash_keeps_previous_file(tmp_path):
    store = ProfileStore(tmp_path)
    store.write_samples(CID, [sample(0), sample(1)])

    def broken():
        yield sample(9)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        store.write_samples(CID, broken())
    assert [r["sample_index"] for r in store.read_samples(CID)] == [0, 1]


def test_rewrite_replaces_old_file(tmp_path):
    store = ProfileStore(tmp_path)
    store.write_samples(CID, [sample(0), sample(1)])
    store.write_samples(CID, [sample(7)])
    assert [r["sample_index"] for r in store.read_samples(CID)] == [7]


def test_summary_round_trip(tmp_path):
    store = ProfileStore(tmp_path)
    summary = CaptureSummary(
        capture_id=CID, config=CaptureConfig(pid=42), status="failed",
        created_at="2026-12-16T00:00:00+00:00",
        error=ErrorDetail("TARGET_NOT_FOUND", "target exited", False),
    )
    path = store.write_summary(summary)
    assert path == tmp_path / CID / "summary.json"
    got = store.read_summary(CID)
    assert got["status"] == "failed"
    assert got["config"]["pid"] == 42
    assert got["error"] == {
        "code": "TARGET_NOT_FOUND", "message": "target exited", "retryable": False,
    }


@pytest.mark.parametrize("bad", ["../etc", "", "A" * 32, "a" * 31, "a/b", "a" * 33])
def test_rejects_unsafe_capture_id(tmp_path, bad):
    with pytest.raises(ValueError):
        ProfileStore(tmp_path).write_samples(bad, [])
    assert list(tmp_path.iterdir()) == []            # nothing created


def test_artifacts_are_owner_only(tmp_path):
    ProfileStore(tmp_path).write_samples(CID, [sample(0)])
    file_mode = stat.S_IMODE((tmp_path / CID / "samples.ndjson.gz").stat().st_mode)
    dir_mode = stat.S_IMODE((tmp_path / CID).stat().st_mode)
    assert file_mode == 0o600
    assert dir_mode == 0o700
