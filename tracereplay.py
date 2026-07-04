'''Parse failed HTTP traces from JSONL logs.'''
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

VALID_METHODS = {'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD'}


@dataclass(frozen=True)
class TraceRecord:
    trace_id: str
    method: str
    url: str
    headers: dict[str, str]
    body: str | None
    timeout: float


class TraceFormatError(ValueError):
    '''Raised when a JSONL record cannot be converted into a trace.'''


def _require_text(record: Mapping[str, object], field: str, line_no: int) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise TraceFormatError(f'line {line_no}: {field} must be a non-empty string')
    return value


def parse_trace(record: Mapping[str, object], line_no: int = 1) -> TraceRecord:
    trace_id = _require_text(record, 'id', line_no)
    method = _require_text(record, 'method', line_no).upper()
    if method not in VALID_METHODS:
        raise TraceFormatError(f'line {line_no}: unsupported method {method}')
    url = _require_text(record, 'url', line_no)
    if not url.startswith(('http://', 'https://')):
        raise TraceFormatError(f'line {line_no}: url must use http or https')
    headers_value = record.get('headers', {})
    if not isinstance(headers_value, Mapping):
        raise TraceFormatError(f'line {line_no}: headers must be an object')
    headers: dict[str, str] = {}
    for key, value in headers_value.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise TraceFormatError(f'line {line_no}: headers must map strings to strings')
        headers[key] = value
    body_value = record.get('body')
    if body_value is not None and not isinstance(body_value, str):
        raise TraceFormatError(f'line {line_no}: body must be a string or null')
    timeout_value = record.get('timeout', 5.0)
    if not isinstance(timeout_value, (int, float)) or timeout_value <= 0:
        raise TraceFormatError(f'line {line_no}: timeout must be a positive number')
    return TraceRecord(trace_id, method, url, headers, body_value, float(timeout_value))


def load_traces(path: Path) -> list[TraceRecord]:
    traces: list[TraceRecord] = []
    with path.open('r', encoding='utf-8') as handle:
        for line_no, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise TraceFormatError(f'line {line_no}: invalid JSON: {exc.msg}') from exc
            if not isinstance(record, Mapping):
                raise TraceFormatError(f'line {line_no}: record must be a JSON object')
            traces.append(parse_trace(record, line_no))
    return traces
