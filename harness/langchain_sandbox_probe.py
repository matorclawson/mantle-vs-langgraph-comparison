"""Descriptor transport diagnostic; this is not a network-denial probe."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from langchain_sandbox_launch import inherited_listeners


def main():
    with inherited_listeners(json.loads(sys.argv[1])) as listeners:
        print(json.dumps({'state': 'descriptors-only', 'ports': {
            role: listener.getsockname()[1] for role, listener in sorted(listeners.items())
        }}, sort_keys=True), flush=True)


if __name__ == '__main__':
    main()
