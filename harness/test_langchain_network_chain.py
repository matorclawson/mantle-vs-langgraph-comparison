import contextlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import langchain_network_chain as chain


class NetworkChainTests(unittest.TestCase):
    def test_fixed_exec_and_terminal_depth(self):
        for depth in (0, 1, 2):
            with self.subTest(depth=depth), patch.object(chain, 'observe_stage', return_value=[{'depth': depth}]) as stage, \
                 patch.object(chain.subprocess, 'run') as run, contextlib.redirect_stdout(io.StringIO()) as output:
                run.return_value.returncode = 0
                chain.run_chain(depth, 1234, b'x' * 32)
                self.assertEqual(json.loads(output.getvalue()), [{'depth': depth}])
                stage.assert_called_once_with(chain.sys.executable, depth, 1234, b'x' * 32)
                if depth == 2:
                    run.assert_not_called()
                else:
                    run.assert_called_once_with([chain.sys.executable, '-I', '-B', str(Path(chain.__file__).resolve()),
                                                 str(depth + 1), '1234', (b'x' * 32).hex()], check=False)

    def test_failed_child_is_not_success(self):
        with patch.object(chain, 'observe_stage', return_value=[]), \
             patch.object(chain.subprocess, 'run') as run, contextlib.redirect_stdout(io.StringIO()):
            run.return_value.returncode = 1
            with self.assertRaises(RuntimeError):
                chain.run_chain(0, 1234, b'x' * 32)

    def test_invalid_command_arguments_do_not_start_stage(self):
        with patch.object(chain, 'run_chain') as run:
            for args in ([], ['3', '1234', '78' * 32], ['0', '01234', '78' * 32],
                         ['0', '1234', '78' * 31], ['0', '1234', 'XX' * 32]):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    chain.main(args)
            run.assert_not_called()
