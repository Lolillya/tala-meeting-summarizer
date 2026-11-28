import json

import pytest

from tala import openapi


def test_openapi_dump_is_valid_json_with_health(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TALA_SESSION_TOKEN", raising=False)
    monkeypatch.delenv("TALA_ALLOWED_ORIGIN", raising=False)
    openapi.main()
    assert "/api/v1/health" in json.loads(capsys.readouterr().out)["paths"]
