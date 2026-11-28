"""Dump the API schema offline: `python -m tala.openapi`. The running backend doesn't serve it."""

import json
import os
from unittest import mock

from tala.api.app import create_app


def main() -> None:
    # Placeholders only so create_app() can build; nothing here is served or used as a secret.
    placeholders = {"TALA_SESSION_TOKEN": "x" * 32, "TALA_ALLOWED_ORIGIN": "app://tala"}
    with mock.patch.dict(os.environ, placeholders):
        schema = create_app().openapi()
    print(json.dumps(schema, indent=2))


if __name__ == "__main__":
    main()
