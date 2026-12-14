import pytest

from tachyonpulse.contracts import (
    CaptureConfig, Frame, InvalidConfig, ProfileNode, StackSample, to_json_dict,
)


def test_defaults_match_design():
    c = CaptureConfig(pid=4521)
    assert (c.sample_rate_hz, c.duration_s, c.mode) == (100, 10, "wall")
    assert c.include_async is True and c.blocker_threshold_ms == 20


@pytest.mark.parametrize("kwargs", [
    {"pid": 0}, {"pid": 1, "sample_rate_hz": 0},
    {"pid": 1, "sample_rate_hz": 1001}, {"pid": 1, "duration_s": 61},
    {"pid": 1, "mode": "gil"}, {"pid": 1, "blocker_threshold_ms": 0},
])
def test_invalid_config_rejected(kwargs):
    with pytest.raises(InvalidConfig):
        CaptureConfig(**kwargs)


def test_sample_requires_frames():
    with pytest.raises(ValueError):
        StackSample("c", 0, 0, "t1", None, "thread", "unknown", ())


def test_sample_serializes_snake_case():
    s = StackSample("c", 0, 1, "t1", None, "thread", "running",
                    (Frame("main", "app.py", 3),))
    d = to_json_dict(s)
    assert d["schema_version"] == 1
    assert d["frames"][0]["function_name"] == "main"


def test_empty_profile_is_valid():
    assert ProfileNode("root").value == 0
