"""Tests for XCTSKService.process_task_data (the pyxctsk integration)."""

import json
from types import SimpleNamespace

import pytest
from pyxctsk import GoalType, TaskType, TurnpointType

from app.services.xctsk_service import XCTSKService


def _waypoint(name: str, lat: float, lon: float) -> dict:
    return {"name": name, "lat": lat, "lon": lon, "altSmoothed": 500}


def _task_json(goal: dict | None) -> str:
    task: dict = {
        "taskType": "CLASSIC",
        "version": 1,
        "earthModel": "WGS84",
        "turnpoints": [
            {"type": "TAKEOFF", "radius": 400, "waypoint": _waypoint("TO", 46.0, 8.0)},
            {"type": "SSS", "radius": 3000, "waypoint": _waypoint("S", 46.0, 8.0)},
            {"radius": 1000, "waypoint": _waypoint("TP", 46.2, 8.2)},
            {"type": "ESS", "radius": 1000, "waypoint": _waypoint("E", 46.3, 8.0)},
            {"radius": 200, "waypoint": _waypoint("G", 46.3, 8.0)},
        ],
    }
    if goal is not None:
        task["goal"] = goal
    return json.dumps(task)


def test_process_task_without_goal_defaults_to_cylinder():
    ok, message, info = XCTSKService().process_task_data(_task_json(goal=None))

    assert ok, message
    assert info is not None
    # The distances are the report's dict: the JSON API serves them as-is.
    assert isinstance(info["distances"], dict)
    assert info["distances"]["task_distance_m"] > 0
    assert info["metadata"]["goal_type"] == "CYLINDER"
    assert info["turnpoints"][-1]["type"] == "Goal"
    assert info["qr_code"].startswith("XCTSK:")
    assert info["qr_code_base64"]
    assert info["geojson"]["features"]


def test_process_task_with_goal_line():
    goal = {"type": "LINE", "deadline": "17:00:00Z"}
    ok, message, info = XCTSKService().process_task_data(_task_json(goal=goal))

    assert ok, message
    assert info is not None
    assert info["metadata"]["goal_type"] == "LINE"
    assert info["metadata"]["goal_deadline"] == "17:00 (UTC)"
    assert info["turnpoints"][-1]["type"] == "Goal Line (400m)"


def test_page_distances_are_the_report_unrounded():
    """The page's totals are meters and its rows kilometers, both unrounded."""
    ok, message, info = XCTSKService().process_task_data(_task_json(goal=None))

    assert ok, message
    assert info is not None
    report, meta = info["distances"], info["metadata"]
    assert meta["task_distance_optimized"] == report["task_distance_m"]
    assert meta["task_distance_center"] == report["center_distance_m"]
    last_row, goal = report["route"][-1], info["turnpoints"][-1]
    assert goal["cumulative_distance_optimized"] == last_row["cumulative_m"] / 1000
    assert goal["cumulative_distance_center"] == last_row["cumulative_center_m"] / 1000
    assert goal["radius"] == last_row["radius_m"] == 200


_svc = XCTSKService()


def _tp(tp_type, radius=1000):
    return SimpleNamespace(type=tp_type, radius=radius)


@pytest.mark.parametrize(
    ("tp", "index", "goal_type", "expected"),
    [
        (_tp(TurnpointType.TAKEOFF), 0, None, ("Takeoff", "")),
        (_tp(TurnpointType.SSS), 1, None, ("SSS", "table-primary")),
        (_tp(TurnpointType.ESS), 3, None, ("ESS", "table-primary")),
        (_tp("FOO"), 2, None, ("FOO", "")),  # unknown types pass through
        (_tp(TurnpointType.NONE), 2, None, ("Turnpoint", "")),
        (
            _tp(TurnpointType.ESS, radius=150),
            4,
            "LINE",
            ("Goal Line (300m)", "table-danger"),
        ),
        (None, 0, None, ("Takeoff", "")),
        (None, 2, "LINE", ("Turnpoint", "")),
        (None, 4, None, ("Goal", "table-danger")),
        (None, 4, "CYLINDER", ("Goal", "table-danger")),
        (None, 4, "LINE", ("Goal Line (400m)", "table-danger")),
    ],
)
def test_turnpoint_display_type(tp, index, goal_type, expected):
    """Typed turnpoints map by type; untyped ones fall back to their position."""
    assert (
        _svc._determine_turnpoint_display_type(tp, index, 5, 200, goal_type) == expected
    )


@pytest.mark.parametrize(
    ("task", "expected"),
    [
        (SimpleNamespace(task_type=TaskType.WAYPOINTS), True),
        (SimpleNamespace(task_type="w"), True),
        (SimpleNamespace(task_type=TaskType.CLASSIC), False),
        (SimpleNamespace(), False),
    ],
)
def test_is_w_task(task, expected):
    assert XCTSKService._is_w_task(task) is expected


@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        (None, None),
        (SimpleNamespace(type=None), None),
        (SimpleNamespace(type=GoalType.LINE), "LINE"),
        (SimpleNamespace(type="CYLINDER"), "CYLINDER"),
    ],
)
def test_goal_type_value(goal, expected):
    task = SimpleNamespace(effective_goal=goal)
    assert XCTSKService._goal_type_value(task) == expected
