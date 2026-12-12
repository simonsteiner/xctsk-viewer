"""Shared pytest fixtures for the xctsk-viewer test-suite."""

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pyxctsk.xcontest import DownloadedTask, XContestError

import app.services.airspace_service as airspace_module
import app.services.xctsk_service as xctsk_service_module
from app import create_app

FIXTURES = Path(__file__).parent / "fixtures"


@dataclass
class StubTaskService:
    """What the stand-in answers, and what it was asked.

    Attributes:
        answers: Per task code, the payload to send back or the error to raise.
        clients: The ``timeout`` and ``retries`` each client was opened with.
        downloads: Every download asked for, as ``(task_code, qr_format)``.
    """

    answers: dict[str, str | XContestError] = field(default_factory=dict)
    clients: list[dict[str, float]] = field(default_factory=list)
    downloads: list[tuple[str, bool]] = field(default_factory=list)

    def client(self, *, timeout: float = 30, retries: int = 3) -> "StubClient":
        """Open a client, as ``XContestClient(...)`` does."""
        self.clients.append({"timeout": timeout, "retries": retries})
        return StubClient(self)


@dataclass
class StubClient:
    """One client of the stand-in, with ``XContestClient``'s download method."""

    service: StubTaskService

    def download_task(self, task_code: str, *, qr_format: bool = False):
        """Answer from the service's queued answers, or fail the test."""
        self.service.downloads.append((task_code, qr_format))
        if task_code not in self.service.answers:
            raise AssertionError(
                f"no stubbed answer for task {task_code!r}: "
                "tests never call tools.xcontest.org"
            )
        answer = self.service.answers[task_code]
        if isinstance(answer, XContestError):
            raise answer
        return DownloadedTask(payload=answer, task_code=task_code)


@pytest.fixture(autouse=True)
def task_service(monkeypatch) -> StubTaskService:
    """Stand in for XContest's task service in every test.

    A test that loads a task by its code queues the answer on the returned
    stub; any other download fails the test instead of reaching the network.
    """
    stub = StubTaskService()
    monkeypatch.setattr(xctsk_service_module, "XContestClient", stub.client)
    return stub


@pytest.fixture
def sample_airspace_path() -> str:
    """Return the path to the bundled sample OpenAir file."""
    return str(FIXTURES / "sample_airspace.txt")


@pytest.fixture
def sample_airspace_bytes() -> bytes:
    """Return the raw bytes of the bundled sample OpenAir file."""
    return (FIXTURES / "sample_airspace.txt").read_bytes()


@pytest.fixture(autouse=True)
def reset_airspace_singleton():
    """Reset the global AirspaceService singleton around every test.

    The service caches loaded data in a module-level global, so tests that
    upload or reset datasets would otherwise leak state into one another.
    """
    airspace_module.airspace_service = None
    yield
    airspace_module.airspace_service = None


@pytest.fixture
def app():
    """Create a Flask application instance for testing."""
    application = create_app()
    application.config.update(TESTING=True)
    return application


@pytest.fixture
def client(app):
    """Return a Flask test client."""
    return app.test_client()
