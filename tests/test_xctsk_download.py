"""Loading a task by its code: XCTSKService over pyxctsk's task service client.

The ``task_service`` fixture in ``conftest.py`` stands in for the service.
"""

from pathlib import Path

import pytest
from pyxctsk.xcontest import TaskNotFoundError, XContestError

import app.utils.route_helpers as route_helpers
from app.services.xctsk_service import XCTSKService

SAMPLE_TASK = (Path(__file__).parent / "fixtures" / "sample_task.xctsk").read_text()


@pytest.fixture(autouse=True)
def no_umami(monkeypatch):
    """Keep the task route from sending analytics events over the network."""
    monkeypatch.setattr(route_helpers.umami, "new_page_view", lambda **_: None)
    monkeypatch.setattr(route_helpers.umami, "new_event", lambda **_: None)


def test_service_keeps_its_timeout_and_retries(task_service):
    XCTSKService()

    assert task_service.clients == [{"timeout": 30, "retries": 3}]


def test_download_returns_the_payload_as_sent(task_service):
    task_service.answers["demo"] = SAMPLE_TASK

    result = XCTSKService().download_task_data("demo")

    assert result == (True, "Successfully downloaded task demo", SAMPLE_TASK, 200)
    assert task_service.downloads == [("demo", False)]


def test_download_version_2_asks_for_the_qr_format(task_service):
    task_service.answers["demo"] = SAMPLE_TASK

    XCTSKService().download_task_data("demo", version=2)

    assert task_service.downloads == [("demo", True)]


def test_unknown_code_is_a_404_with_the_not_found_message(task_service):
    task_service.answers["nope"] = TaskNotFoundError("nope", "Not found")

    ok, message, data, status = XCTSKService().download_task_data("nope")

    assert (ok, data, status) == (False, None, 404)
    assert message == (
        "Task '<strong>nope</strong>' not found. "
        "Please check the task code spelling and try again."
    )


def test_refusal_names_the_status_and_body(task_service):
    task_service.answers["demo"] = XContestError("busy", 503, "Service Unavailable")

    result = XCTSKService().download_task_data("demo")

    assert result == (
        False,
        "Download failed with status 503: Service Unavailable",
        None,
        503,
    )


def test_no_answer_is_a_network_error_without_status(task_service):
    task_service.answers["demo"] = XContestError(
        "downloading task 'demo' failed: timed out"
    )

    result = XCTSKService().download_task_data("demo")

    assert result == (
        False,
        "Network error downloading task demo: "
        "downloading task 'demo' failed: timed out",
        None,
        None,
    )


def test_task_page_shows_the_downloaded_task_distances(client, task_service):
    task_service.answers["demo"] = SAMPLE_TASK

    html = client.get("/xctsk/view/demo").get_data(as_text=True)

    assert "58.0km (through centers)" in html
    assert "53.1km (optimized)" in html


def test_task_page_reports_an_unknown_code(client, task_service):
    task_service.answers["nope"] = TaskNotFoundError("nope")

    html = client.get("/xctsk/view/nope").get_data(as_text=True)

    assert "<strong>nope</strong>' not found" in html


def test_json_api_serves_the_distance_report(client, task_service):
    task_service.answers["demo"] = SAMPLE_TASK

    distances = client.get("/api/xctsk/demo").get_json()["distances"]

    assert round(distances["task_distance_m"] / 1000, 1) == 53.1
    assert round(distances["center_distance_m"] / 1000, 1) == 58.0
    assert [row["name"] for row in distances["route"]] == ["TO", "SSS", "TP1", "GOAL"]


def test_task_page_escapes_markup_in_the_task_code(client, task_service):
    code = "<img src=x onerror=alert(1)>"
    task_service.answers[code] = TaskNotFoundError(code)

    html = client.get("/xctsk/view", query_string={"taskCode": code}).get_data(
        as_text=True
    )

    assert "<img src=x" not in html
    assert "<strong>&lt;img src=x onerror=alert(1)&gt;</strong>' not found" in html


def test_task_page_escapes_markup_in_the_service_answer(client, task_service):
    task_service.answers["demo"] = XContestError(
        "failed", 502, "<script>alert(2)</script>"
    )

    html = client.get("/xctsk/view/demo").get_data(as_text=True)

    assert "<script>alert(2)</script>" not in html
    assert "Download failed with status 502: &lt;script&gt;alert(2)" in html
