'''Replay failed HTTP traces from JSONL logs with capped retries.'''
from __future__ import annotations

import argparse
import csv
import json
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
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


@dataclass(frozen=True)
class ReplayResult:
    trace_id: str
    attempts: int
    status: int | None
    ok: bool
    error: str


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


def _build_request(trace: TraceRecord) -> urllib.request.Request:
    data = trace.body.encode('utf-8') if trace.body is not None else None
    return urllib.request.Request(
        trace.url,
        data=data,
        headers=trace.headers,
        method=trace.method,
    )


def _status_from_response(response: object) -> int:
    status = getattr(response, 'status', None)
    if status is None:
        status = getattr(response, 'code', 0)
    return int(status)


def replay_trace(
    trace: TraceRecord,
    max_retries: int,
    opener: Callable[..., object] = urllib.request.urlopen,
) -> ReplayResult:
    if max_retries < 0:
        raise ValueError('max_retries must be zero or greater')
    request = _build_request(trace)
    last_error = ''
    last_status: int | None = None
    for attempt in range(1, max_retries + 2):
        try:
            with opener(request, timeout=trace.timeout) as response:
                status = _status_from_response(response)
                last_status = status
                if status < 500:
                    return ReplayResult(trace.trace_id, attempt, status, status < 400, '')
                last_error = f'HTTP {status}'
        except urllib.error.HTTPError as exc:
            last_status = exc.code
            last_error = f'HTTP {exc.code}'
            if exc.code < 500:
                return ReplayResult(trace.trace_id, attempt, exc.code, False, last_error)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc) or exc.__class__.__name__
        if attempt <= max_retries:
            continue
    return ReplayResult(trace.trace_id, max_retries + 1, last_status, False, last_error)


def replay_all(
    traces: Sequence[TraceRecord],
    max_retries: int,
    opener: Callable[..., object] = urllib.request.urlopen,
) -> list[ReplayResult]:
    return [replay_trace(trace, max_retries, opener) for trace in traces]


CSV_FIELDS = ['trace_id', 'attempts', 'status', 'ok', 'error']


def write_csv(path: Path, results: Iterable[ReplayResult]) -> None:
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for result in results:
            writer.writerow({
                'trace_id': result.trace_id,
                'attempts': result.attempts,
                'status': '' if result.status is None else result.status,
                'ok': 'true' if result.ok else 'false',
                'error': result.error,
            })


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='tracereplay', description='Replay failed HTTP traces from a JSONL log.')
    parser.add_argument('log_file', type=Path, help='JSONL file with failed traces')
    parser.add_argument('--max-retries', type=int, default=2, help='retry count after the first attempt (default: 2)')
    parser.add_argument('--csv', type=Path, help='write replay results to this CSV file')
    parser.add_argument('--dry-run', action='store_true', help='validate traces without sending requests')
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_retries < 0:
        print('error: --max-retries must be zero or greater', file=sys.stderr)
        return 2
    try:
        traces = load_traces(args.log_file)
    except (OSError, TraceFormatError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 1
    if args.dry_run:
        for trace in traces:
            print(f'{trace.trace_id}\t{trace.method}\t{trace.url}')
        return 0
    results = replay_all(traces, args.max_retries)
    for result in results:
        state = 'ok' if result.ok else 'failed'
        status = '-' if result.status is None else str(result.status)
        print(f'{result.trace_id}\t{state}\tattempts={result.attempts}\tstatus={status}')
    if args.csv:
        try:
            write_csv(args.csv, results)
        except OSError as exc:
            print(f'error: {exc}', file=sys.stderr)
            return 1
    return 0 if all(result.ok for result in results) else 3


if __name__ == '__main__':
    raise SystemExit(main())
