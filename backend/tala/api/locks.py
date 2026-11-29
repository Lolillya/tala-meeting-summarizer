"""One lock for the check-then-act steps that must not interleave: delete a meeting, and the
check-and-submit of a transcribe or summary job for it."""

import threading

meeting_lock = threading.Lock()
