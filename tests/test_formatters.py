from __future__ import annotations

import json
import logging

from cells.log.config import LogConfig, _default_json_dumps
from cells.log.formatters import JsonLineFormatter


def _record() -> logging.LogRecord:
    record = logging.LogRecord(
        name="demo.worker",
        level=logging.ERROR,
        pathname="/app/worker.py",
        lineno=42,
        msg="failed",
        args=(),
        exc_info=None,
    )
    record.trace_id = "trace"
    record._context_fields = {"shared": "context", "request_id": "r1"}
    record._fields = {"shared": "bound", "value": object()}
    return record


def test_json_formatter_merges_fields_with_bound_precedence() -> None:
    payload = json.loads(JsonLineFormatter(LogConfig()).format(_record()))

    assert payload["trace_id"] == "trace"
    assert payload["fields"]["shared"] == "bound"
    assert payload["fields"]["request_id"] == "r1"
    assert isinstance(payload["fields"]["value"], str)


def test_default_json_dumps_contract_and_overrides() -> None:
    value = {"name": "中文", "item": object()}

    encoded = _default_json_dumps(value, ensure_ascii=False)
    assert "中文" in encoded
    assert isinstance(json.loads(encoded)["item"], str)
    assert "\\u4e2d\\u6587" in _default_json_dumps(value, ensure_ascii=True)
    assert _default_json_dumps({"b": 1, "a": 2}, sort_keys=True, separators=(",", ":")) == (
        '{"a":2,"b":1}'
    )


def test_owned_record_ignores_external_record_attributes() -> None:
    record = _record()
    record._cells_owned = True
    record.external = "must-not-leak"

    payload = json.loads(JsonLineFormatter(LogConfig()).format(record))

    assert "external" not in payload["fields"]


def test_field_processor_failure_is_isolated() -> None:
    def fail(_fields: dict[str, object]) -> dict[str, object]:
        raise RuntimeError("processor failed")

    payload = json.loads(JsonLineFormatter(LogConfig(field_processor=fail)).format(_record()))

    assert payload["fields"]["_field_processor_error"] == "RuntimeError"


def test_exception_formatter_includes_traceback() -> None:
    try:
        raise ValueError("broken")
    except ValueError:
        record = logging.LogRecord(
            name="demo",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="failure",
            args=(),
            exc_info=__import__("sys").exc_info(),
        )

    payload = json.loads(JsonLineFormatter(LogConfig()).format(record))

    assert "ValueError: broken" in payload["exception"]
