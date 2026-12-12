"""Experimental fixed exec chain. Not a launcher, watchdog, or admission check.

Never execute this module until an external watchdog and inherited network and
whole-tree containment have been independently qualified. Fields in its output
are self-reported; they do not authenticate the interpreter or process tree.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

# Isolated Python deliberately omits the script directory from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from langchain_network_stage import observe_stage


def run_chain(depth, port, challenge):
    """Emit one JSON line per depth and exec the same fixed script through depth 2.

    Output and lifetime must be bounded by the external owner; this function
    cannot enforce or attest network policy, identity, or descendant cleanup.
    """
    if type(depth) is not int or depth not in (0, 1, 2):
        raise ValueError('Expected depth 0, 1 or 2')
    if not os.path.isabs(sys.executable):
        raise ValueError('Expected an absolute interpreter path')
    rows = observe_stage(sys.executable, depth, port, challenge)
    print(json.dumps(rows, separators=(',', ':')), flush=True)
    if depth < 2:
        command = [sys.executable, '-I', '-B', str(Path(__file__).resolve()),
                   str(depth + 1), str(port), challenge.hex()]
        completed = subprocess.run(command, check=False)
        if completed.returncode != 0:
            raise RuntimeError('Child stage failed')


def main(args):
    if len(args) != 3:
        raise ValueError('Expected depth, port and challenge')
    depth, port, encoded = args
    if not depth.isascii() or depth not in ('0', '1', '2'):
        raise ValueError('Invalid depth')
    if not port.isascii() or not port.isdecimal() or str(int(port)) != port:
        raise ValueError('Invalid port')
    if len(encoded) != 64 or any(c not in '0123456789abcdef' for c in encoded):
        raise ValueError('Invalid challenge')
    run_chain(int(depth), int(port), bytes.fromhex(encoded))


if __name__ == '__main__':
    main(sys.argv[1:])
