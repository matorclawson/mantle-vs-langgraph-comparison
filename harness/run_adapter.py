"""Plan a native adapter run without model calls.

The adapter runner is under construction. Live execution is refused until the
metered gateway and evaluator lifecycle are implemented and tested.
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Adapter owners should replace each pending entry with the module, environment,
# binding builder and fixture identifier that their worker actually accepts.
BINDINGS = {
    "agno": {"module": "agents.agno.worker", "environment": ".venv-agno", "binding": "nested", "fixture": None},
    "crewai": {"module": None, "environment": ".venv-crewai", "binding": None, "fixture": None},
    "deepagents": {"module": "agents.deepagents.server", "environment": ".venv-deepagents", "binding": None, "fixture": None},
    "langchain": {"module": "agents.langchain.worker", "environment": ".venv-langchain", "binding": "flat", "fixture": None},
    "livekit": {"module": "agents.livekit.server", "environment": ".venv-livekit", "binding": "flat", "fixture": "agents.livekit.qualify"},
    "pipecat": {"module": "agents.pipecat.server", "environment": ".venv-pipecat", "binding": None, "fixture": None},
    "strands": {"module": "agents.strands.worker", "environment": ".venv-strands", "binding": "flat", "fixture": None},
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("framework", choices=sorted(BINDINGS))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--results-dir", type=Path, default=Path("results"))
    args = parser.parse_args(argv)
    if not args.dry_run:
        parser.error("Adapter execution is not implemented; no model calls were made")
    spec = BINDINGS[args.framework]
    print(json.dumps({"framework": args.framework, "worker": spec,
                      "mode": "plan-only", "provider_calls": 0,
                      "fixture_exercised": False, "runner_ready": False,
                      "smoke": args.smoke, "results_dir": str(args.results_dir)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
