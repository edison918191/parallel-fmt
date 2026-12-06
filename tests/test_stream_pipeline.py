#!/usr/bin/env python3
"""Check streaming progress before EOF and actual executor diagnostics."""
import json
import os
import pathlib
import subprocess
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
BINARY = ROOT / 'parallel_fmt'
ENV = dict(os.environ, LC_ALL='C')


def main():
    for data, tasks in [(b'', 0), (b'one paragraph\n', 1),
                        (b'first paragraph\n\nsecond paragraph\n', 2)]:
        result = subprocess.run(
            [str(BINARY), '-j', '8', '--batch', 'fixed', '--batch-size', '4',
             '--stats-detail'], input=data, capture_output=True, check=True, env=ENV)
        metrics = json.loads(result.stderr)
        assert metrics['schema'] == 2 and metrics['pipeline'] == 'stream'
        assert metrics['worker_threads'] == 0 and metrics['requested_workers'] == 8
        assert metrics['inline_execution'] == bool(tasks)
        assert metrics['tasks'] == tasks
        assert sum(w['tasks'] for w in metrics['workers']) == tasks
        assert result.stdout == subprocess.check_output(['fmt', '-w', '75'], input=data, env=ENV)

    # Leave stdin open after a sizable prefix. Output must appear before EOF;
    # buffering the complete pipe in a temporary file would fail this contract.
    data = b'alpha beta gamma delta epsilon zeta eta theta\n\n' * 4000
    close_input = threading.Event()
    errors = []
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(
            [str(BINARY), '-j', '4', '--queue-size', '2', '--batch', 'fixed',
             '--batch-size', '4', '--stats-detail'], stdin=subprocess.PIPE,
            stdout=output, stderr=subprocess.PIPE, env=ENV)

        def feed():
            try:
                process.stdin.write(data)
                process.stdin.flush()
                close_input.wait(10)
            except (OSError, ValueError) as error:
                errors.append(error)
            finally:
                process.stdin.close()

        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
        try:
            deadline = time.monotonic() + 5
            while os.fstat(output.fileno()).st_size == 0 and time.monotonic() < deadline:
                time.sleep(.01)
            assert os.fstat(output.fileno()).st_size > 0, 'no streaming output before EOF'
            assert process.poll() is None, 'input should still be open'
        finally:
            close_input.set()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
            feeder.join(timeout=1)
        assert not feeder.is_alive() and not errors, errors
        assert process.returncode == 0, process.stderr.read()
        metrics = json.loads(process.stderr.read())
        assert metrics['worker_threads'] == 4 and not metrics['inline_execution']
        assert metrics['peak_outstanding_batches'] <= 2
        output.seek(0)
        assert output.read() == subprocess.check_output(['fmt', '-w', '75'], input=data, env=ENV)
    print('stream pipeline: empty/inline executors, bounded queue, pre-EOF pipe output PASS')


if __name__ == '__main__':
    main()
