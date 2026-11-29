import contextlib
import io
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import private_command


class PrivateCommandTest(unittest.TestCase):
    def test_heartbeat_stops_and_private_output_is_not_replayed(self):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / 'operation.log'
            process = Mock()
            process.wait.side_effect = [subprocess.TimeoutExpired('terraform', 30), 0]
            output = io.StringIO()
            argv = ['private_command.py', 'test', 'plan', str(log), '--',
                    'terraform', 'plan']
            with patch.dict(os.environ, {'RUNNER_TEMP': temp}), \
                 patch('private_command.sys.argv', argv), \
                 patch('private_command.subprocess.Popen', return_value=process), \
                 contextlib.redirect_stdout(output):
                self.assertEqual(private_command.main(), 0)
            text = output.getvalue()
            self.assertEqual(text.count('is still running'), 1)
            self.assertIn('[PASS] Terraform TEST plan completed.', text)
            self.assertNotIn('terraform plan', text)
            self.assertTrue(text.endswith('::endgroup::\n'))

    def test_failure_status_propagates(self):
        with tempfile.TemporaryDirectory() as temp:
            process = Mock()
            process.wait.return_value = 7
            argv = ['private_command.py', 'prod', 'ownership',
                    str(Path(temp) / 'operation.log'), '--', 'private-command']
            with patch.dict(os.environ, {'RUNNER_TEMP': temp}), \
                 patch('private_command.sys.argv', argv), \
                 patch('private_command.subprocess.Popen', return_value=process), \
                 contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(private_command.main(), 7)


    def test_cancelled_child_returning_zero_is_not_success(self):
        with tempfile.TemporaryDirectory() as temp:
            process = Mock()
            process.poll.return_value = None
            handlers = {}
            output = io.StringIO()

            def register(sig, handler):
                handlers[sig] = handler
                return signal.SIG_DFL

            def wait(timeout):
                handlers[signal.SIGTERM](signal.SIGTERM, None)
                return 0

            process.wait.side_effect = wait
            argv = ['private_command.py', 'test', 'apply',
                    str(Path(temp) / 'operation.log'), '--', 'private-command']
            with patch.dict(os.environ, {'RUNNER_TEMP': temp}), \
                 patch('private_command.sys.argv', argv), \
                 patch('private_command.subprocess.Popen', return_value=process), \
                 patch('private_command.signal.signal', side_effect=register), \
                 patch('private_command.os.killpg', create=True) as killpg, \
                 contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                self.assertEqual(private_command.main(), 128 + signal.SIGTERM)
            self.assertIn('[CANCELLED]', output.getvalue())
            self.assertNotIn('[PASS]', output.getvalue())
            if os.name == 'posix':
                killpg.assert_called_once_with(process.pid, signal.SIGTERM)
            else:
                process.terminate.assert_called_once()


if __name__ == '__main__':
    unittest.main()
