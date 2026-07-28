import csv
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from tracereplay import (
    ReplayResult,
    TraceFormatError,
    load_traces,
    main,
    parse_trace,
    replay_trace,
    write_csv,
)


class FakeResponse:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def make_opener(*statuses: int):
    calls: list[object] = []

    def opener(request, timeout):
        calls.append((request, timeout))
        index = min(len(calls) - 1, len(statuses) - 1)
        return FakeResponse(statuses[index])

    return opener, calls


def sample_record() -> dict[str, object]:
    return {
        'id': 'checkout-1',
        'method': 'POST',
        'url': 'https://api.test/checkout',
        'headers': {'content-type': 'application/json'},
        'body': 'ping',
        'timeout': 2.5,
    }


class ParseTraceTest(unittest.TestCase):
    def test_valid_record(self) -> None:
        trace = parse_trace(sample_record(), 1)
        self.assertEqual(trace.trace_id, 'checkout-1')
        self.assertEqual(trace.method, 'POST')
        self.assertEqual(trace.headers['content-type'], 'application/json')
        self.assertEqual(trace.timeout, 2.5)

    def test_rejects_bad_url(self) -> None:
        record = sample_record()
        record['url'] = 'ftp://api.test/checkout'
        with self.assertRaises(TraceFormatError):
            parse_trace(record, 4)

    def test_rejects_bad_headers(self) -> None:
        record = sample_record()
        record['headers'] = {'x': 1}
        with self.assertRaises(TraceFormatError):
            parse_trace(record, 5)

    def test_rejects_bad_timeout(self) -> None:
        record = sample_record()
        record['timeout'] = 0
        with self.assertRaises(TraceFormatError):
            parse_trace(record, 6)


class LoadTracesTest(unittest.TestCase):
    def test_skips_blank_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'traces.jsonl'
            path.write_text('\n' + json.dumps(sample_record()) + '\n\n', encoding='utf-8')
            traces = load_traces(path)
        self.assertEqual(len(traces), 1)
        self.assertEqual(traces[0].trace_id, 'checkout-1')

    def test_reports_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'traces.jsonl'
            path.write_text('{not-json}\n', encoding='utf-8')
            with self.assertRaises(TraceFormatError):
                load_traces(path)


class ReplayTraceTest(unittest.TestCase):
    def test_retries_server_error_then_succeeds(self) -> None:
        opener, calls = make_opener(503, 200)
        result = replay_trace(parse_trace(sample_record()), 2, opener)
        self.assertTrue(result.ok)
        self.assertEqual(result.attempts, 2)
        self.assertEqual(result.status, 200)
        self.assertEqual(len(calls), 2)

    def test_stops_at_retry_cap(self) -> None:
        opener, calls = make_opener(500)
        result = replay_trace(parse_trace(sample_record()), 2, opener)
        self.assertFalse(result.ok)
        self.assertEqual(result.attempts, 3)
        self.assertEqual(result.status, 500)
        self.assertEqual(len(calls), 3)

    def test_does_not_retry_client_error(self) -> None:
        opener, calls = make_opener(404, 200)
        result = replay_trace(parse_trace(sample_record()), 2, opener)
        self.assertFalse(result.ok)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.status, 404)
        self.assertEqual(len(calls), 1)

    def test_retries_network_error(self) -> None:
        calls: list[int] = []

        def opener(request, timeout):
            calls.append(1)
            raise urllib.error.URLError('connection reset')

        result = replay_trace(parse_trace(sample_record()), 1, opener)
        self.assertFalse(result.ok)
        self.assertEqual(result.attempts, 2)
        self.assertEqual(len(calls), 2)


class CsvExportTest(unittest.TestCase):
    def test_writes_header_and_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'report.csv'
            write_csv(path, [
                ReplayResult('a', 1, 200, True, ''),
                ReplayResult('b', 3, None, False, 'connection reset'),
            ])
            with path.open(encoding='utf-8', newline='') as handle:
                rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['status'], '200')
        self.assertEqual(rows[1]['status'], '')
        self.assertEqual(rows[1]['ok'], 'false')


class MainTest(unittest.TestCase):
    def test_dry_run_lists_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'traces.jsonl'
            path.write_text(json.dumps(sample_record()) + '\n', encoding='utf-8')
            self.assertEqual(main([str(path), '--dry-run']), 0)

    def test_rejects_negative_retries(self) -> None:
        self.assertEqual(main(['missing.jsonl', '--max-retries', '-1']), 2)


if __name__ == '__main__':
    unittest.main()
