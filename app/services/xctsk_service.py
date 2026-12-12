"""Service for handling XCTSK file operations including download and processing."""

import base64
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple

from markupsafe import Markup
from pyxctsk import (
    DistanceReport,
    generate_task_geojson,
    parse_task,
)
from pyxctsk.distance import RouteRow
from pyxctsk.xcontest import TaskNotFoundError, XContestClient, XContestError

# Display label and table row class per turnpoint type.
_TURNPOINT_DISPLAY: Dict[str, Tuple[str, str]] = {
    "TAKEOFF": ("Takeoff", ""),
    "SSS": ("SSS", "table-primary"),
    "ESS": ("ESS", "table-primary"),
    "GOAL": ("Goal", "table-danger"),
}


class XCTSKService:
    """Service for downloading and processing XCTSK files."""

    def __init__(self, timeout: int = 30, retry_count: int = 3):
        """Initialize the service with a client for XContest's task service."""
        self.client = XContestClient(timeout=timeout, retries=retry_count)

    def download_task_data(
        self, task_code: str, version: int = 1
    ) -> Tuple[bool, str, Optional[str], Optional[int]]:
        """Download task data from XContest API.

        Args:
            task_code: The task code to download
            version: API version (1 or 2)

        Returns:
            Tuple of (success, message, task_data_string, status_code)
        """
        try:
            downloaded = self.client.download_task(task_code, qr_format=version != 1)
        except TaskNotFoundError:
            return (
                False,
                # Markup keeps the <strong> and escapes the code: the page
                # autoescapes every other message.
                Markup(
                    "Task '<strong>{}</strong>' not found. "
                    "Please check the task code spelling and try again."
                ).format(task_code),
                None,
                404,
            )
        except XContestError as e:
            if e.status_code is None:
                return (
                    False,
                    f"Network error downloading task {task_code}: {e}",
                    None,
                    None,
                )
            return (
                False,
                f"Download failed with status {e.status_code}: {e.body}",
                None,
                e.status_code,
            )

        # The raw text, not parsed JSON: parse_task expects a JSON string.
        return (
            True,
            f"Successfully downloaded task {task_code}",
            downloaded.payload,
            200,
        )

    def process_task_data(self, task_data: str) -> Tuple[bool, str, Optional[Dict]]:
        """Process XCTSK task data using pyxctsk functions.

        Args:
            task_data: Raw task data string from XContest API

        Returns:
            Tuple of (success, message, processed_data)
        """
        try:
            # Parse the task
            task = parse_task(task_data)

            # Measure the task once. The JSON API serves the report's dict;
            # the page reads the report's rows and totals, rounding them itself.
            report = DistanceReport.from_task(task)
            route = report.route()

            # Generate GeoJSON
            geojson = generate_task_geojson(task)

            # Build task info using data from pyxctsk calculations
            task_info = {
                "task": task,
                "distances": report.as_dict(),
                "geojson": geojson,
                "turnpoints": self._format_turnpoints_for_display(task, route),
                "metadata": self._extract_task_metadata(task, report),
            }

            # Generate QR code for the task
            qr_code_data = self.generate_qr_code_string(task)
            if qr_code_data:
                task_info["qr_code"] = qr_code_data
                qr_code_base64 = self.generate_qr_code_base64(qr_code_data)
                if qr_code_base64:
                    task_info["qr_code_base64"] = qr_code_base64

            return True, "Task processed successfully", task_info

        except Exception as e:
            return False, f"Error processing task data: {str(e)}", None

    def load_and_process_task(
        self, task_code: str
    ) -> Tuple[bool, str, Optional[Dict], Optional[int]]:
        """Download and process a task in one operation.

        Args:
            task_code: The task code to load and process

        Returns:
            Tuple of (success, message, processed_task_data, status_code)
        """
        # Download task data
        success, message, task_data, status_code = self.download_task_data(task_code)
        if not success:
            return success, message, None, status_code

        # Process task data
        process_success, process_message, processed_data = self.process_task_data(
            task_data if task_data is not None else ""
        )
        return process_success, process_message, processed_data, status_code

    def get_task_data_by_code(self, task_code: str) -> Optional[dict]:
        """Get processed task data as a dict for a given task code, or None if not found/invalid."""
        success, _, processed_data, _ = self.load_and_process_task(task_code)
        if success and processed_data:
            return processed_data
        return None

    def generate_qr_code_string(self, task) -> Optional[str]:
        """Generate the task's XCTSK: QR code string via pyxctsk's `Task.to_qr_code_task()`.

        Args:
            task: The task object to generate QR code for

        Returns:
            str: The QR code string in XCTSK format, or None if generation fails.
        """
        try:
            # Use pyxctsk to get the QR code string (XCTSK:...)
            qr_task = task.to_qr_code_task()
            qr_string: str = qr_task.to_string()
            return qr_string
        except Exception as e:
            print(f"Error generating QR code: {e}")
            return None

    def generate_qr_code_base64(self, qr_string) -> Optional[str]:
        """Render an XCTSK: QR code string as a base64-encoded PNG using the `qrcode` library.

        Args:
            qr_string: The QR code string to generate a base64 image for

        Returns:
            Base64 encoded PNG image data or None if generation fails
        """
        try:
            # Use qrcode only for image encoding
            import qrcode

            qr = qrcode.QRCode(
                version=1,
                error_correction=qrcode.constants.ERROR_CORRECT_M,
                box_size=8,
                border=2,
            )
            qr.add_data(qr_string)
            qr.make(fit=True)
            qr_image = qr.make_image(fill_color="black", back_color="white")  # type: ignore[no-untyped-call]
            buffer = BytesIO()
            qr_image.save(buffer)  # Remove format parameter to fix mypy error
            img_bytes = base64.b64encode(buffer.getvalue())
            img_str: str = img_bytes.decode()
            return img_str
        except Exception as e:
            print(f"Error generating QR code: {e}")
            return None

    def _format_utc_time(self, time_str: Optional[str]) -> Optional[str]:
        """Format a UTC time string (e.g., "09:30:00Z" or '"09:30:00Z"') as 'HH:MM (UTC)'.

        Returns None if input is None or invalid.
        """
        if not time_str:
            return None
        # Remove quotes if present
        if time_str.startswith('"') and time_str.endswith('"'):
            time_str = time_str[1:-1]
        try:
            parts = time_str.split(":")
            if len(parts) < 2:
                return None
            hour = int(parts[0])
            minute = int(parts[1])
            return f"{hour:02d}:{minute:02d} (UTC)"
        except Exception:
            return None

    def _extract_task_metadata(self, task, report: DistanceReport) -> Dict[str, Any]:
        """Extract task metadata from task object and distance report."""
        # The goal as flown: an absent goal defaults to CYLINDER.
        goal = task.effective_goal
        return {
            # Meters, unrounded: the template rounds them for display.
            "task_distance_center": report.center_distance_m or 0.0,
            "task_distance_optimized": report.task_distance_m,
            "earth_model": task.earth_model.value if task.earth_model else "Unknown",
            "task_type": task.task_type.value if task.task_type else "Unknown",
            "takeoff_open": self._format_utc_time(
                task.takeoff.time_open.to_json_string()
                if task.takeoff and task.takeoff.time_open
                else None
            ),
            "takeoff_close": self._format_utc_time(
                task.takeoff.time_close.to_json_string()
                if task.takeoff and task.takeoff.time_close
                else None
            ),
            "sss_time": self._format_utc_time(
                task.sss.time_gates[0].to_json_string()
                if task.sss and task.sss.time_gates
                else None
            ),
            "sss_type": (task.sss.type.value if task.sss and task.sss.type else None),
            "goal_deadline": self._format_utc_time(
                goal.deadline.to_json_string() if goal and goal.deadline else None
            ),
            "goal_type": (goal.type.value if goal and goal.type else "Unknown"),
        }

    def _format_turnpoints_for_display(self, task, route: List[RouteRow]) -> List[Dict]:
        """Format turnpoints for display using the distance report's route rows."""
        turnpoints: List[Dict[str, Any]] = []

        if not task.turnpoints or not route:
            return turnpoints

        goal_type_value = self._goal_type_value(task)
        is_w_task = self._is_w_task(task)

        for i, row in enumerate(route):
            # Get the corresponding task turnpoint
            tp = task.turnpoints[i] if i < len(task.turnpoints) else None

            # For the last turnpoint, pass goal_type_value
            this_goal_type = goal_type_value if i == len(route) - 1 else None

            # Determine display type and styling
            tp_type, table_class = self._determine_turnpoint_display_type(
                tp,
                i,
                len(route),
                row.radius_m,
                this_goal_type,
            )

            # For W task, set first turnpoint table_class to table-primary
            if is_w_task and i == 0:
                table_class = "table-primary"

            turnpoint_info = {
                "index": i + 1,
                "name": row.name,
                "description": tp.waypoint.description if tp and tp.waypoint else "",
                "radius": row.radius_m,
                # Kilometers, unrounded: the template rounds them for display.
                "cumulative_distance_center": row.cumulative_center_m / 1000,
                "cumulative_distance_optimized": row.cumulative_m / 1000,
                "type": tp_type,
                "table_class": table_class,
            }

            turnpoints.append(turnpoint_info)

        return turnpoints

    @staticmethod
    def _goal_type_value(task) -> Optional[str]:
        """Return the task goal's type as a string (``"LINE"``, …), or None."""
        goal_type = getattr(task.effective_goal, "type", None)
        if not goal_type:
            return None
        return goal_type.value if hasattr(goal_type, "value") else str(goal_type)

    @staticmethod
    def _is_w_task(task) -> bool:
        """Return whether the task is a W task, whether its type is a str or enum."""
        if not hasattr(task, "task_type"):
            return False
        ttype = getattr(task.task_type, "value", task.task_type)
        return ttype in ("w", "W")

    @staticmethod
    def _goal_line_display(tp, radius: float) -> Tuple[str, str]:
        """Label a goal line by its length, twice the turnpoint's radius."""
        try:
            radius_val = float(getattr(tp, "radius", radius) or radius)
        except (TypeError, ValueError):
            radius_val = radius
        return f"Goal Line ({int(radius_val * 2)}m)", "table-danger"

    def _determine_turnpoint_display_type(
        self,
        tp,
        index: int,
        total_count: int,
        radius: float = 0,
        goal_type: Optional[str] = None,
    ) -> Tuple[str, str]:
        """Determine the display type and CSS class for a turnpoint."""
        is_last = index == total_count - 1
        is_goal_line = is_last and goal_type == "LINE"

        if tp and tp.type:
            if is_goal_line:
                return self._goal_line_display(tp, radius)
            tp_type_value = tp.type.value if hasattr(tp.type, "value") else str(tp.type)
            return _TURNPOINT_DISPLAY.get(tp_type_value, (tp_type_value, ""))

        # Fallback to position-based determination
        if index == 0:
            return "Takeoff", ""
        if is_goal_line:
            return self._goal_line_display(None, radius)
        if is_last:
            return "Goal", "table-danger"
        return "Turnpoint", ""
