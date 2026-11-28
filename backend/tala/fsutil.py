"""Small file helpers shared by modules."""

import time
from collections.abc import Callable

# Antivirus, indexers and OneDrive can hold a file open for a moment on Windows.
RETRIES = 5
RETRY_DELAY = 0.05  # seconds; tests set it to 0


def retry_on_permission_error[T](fn: Callable[[], T]) -> T:
    """Run `fn`, retrying a few times on PermissionError (a file held open by another program)."""
    for attempt in range(RETRIES):
        try:
            return fn()
        except PermissionError:
            if attempt == RETRIES - 1:
                raise
            time.sleep(RETRY_DELAY)
    raise AssertionError("unreachable")
