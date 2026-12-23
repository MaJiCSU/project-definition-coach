"""Command line entry point.

    python -m project_coach                          # terminal interface, pick a project
    python -m project_coach my_project.json          # open (or create) it in the terminal interface
    python -m project_coach my_project.json --web    # the same in the browser (Streamlit)
    python -m project_coach my_project.json --classic  # the plain question-and-answer menu
    python -m project_coach my_project.json --check  # print readiness report only
    python -m project_coach --schema schema.json     # write the JSON Schema
"""

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from .coach import Coach
from .models import ProjectDefinition


def _need(package: str) -> bool:
    if importlib.util.find_spec(package):
        return True
    print(f"This interface needs {package}:  pip install {package}\n"
          "(or use --classic for the plain menu)", file=sys.stderr)
    return False


def run_web(path: str | None) -> int:
    app = Path(__file__).with_name("streamlit_app.py")
    cmd = [
        sys.executable, "-m", "streamlit", "run", str(app),
        "--server.address=localhost",  # it reads and writes local files: don't expose it to the network
        "--server.fileWatcherType=none",  # reloading modules would break sessions that are open
        "--browser.gatherUsageStats=false", "--server.showEmailPrompt=false",
    ]
    try:
        return subprocess.call(cmd + (["--", path] if path else []))
    except KeyboardInterrupt:
        return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="project_coach", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", help="project JSON file (created if missing)")
    ui = ap.add_mutually_exclusive_group()
    ui.add_argument("--web", action="store_true", help="use the browser interface (Streamlit)")
    ui.add_argument("--classic", action="store_true", help="use the plain question-and-answer menu")
    ap.add_argument("--check", action="store_true", help="print the readiness report and exit")
    ap.add_argument("--spec", action="store_true", help="print the optimiser spec (search space, objectives...) and exit")
    ap.add_argument("--schema", metavar="FILE", help="write the JSON Schema of a project file and exit")
    args = ap.parse_args(argv)

    if args.schema:
        Path(args.schema).write_text(json.dumps(ProjectDefinition.model_json_schema(), indent=2))
        print(f"Schema written to {args.schema}")
        return 0
    if (args.check or args.spec) and not (args.path and Path(args.path).exists()):
        ap.error("--check/--spec need an existing project file")
    if not (args.check or args.spec or args.classic):
        if args.web:
            return run_web(args.path) if _need("streamlit") else 1
        if not _need("textual"):
            return 1
        from .tui import run
        from .workspace import ProjectFileError

        try:
            run(args.path)
        except ProjectFileError as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0
    coach = Coach(path=args.path)
    if args.check:
        report = coach.check()
        return 0 if report.ready else 1
    if args.spec:
        print(json.dumps(coach.project.to_optimiser_spec(), indent=2))
        return 0
    coach.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
