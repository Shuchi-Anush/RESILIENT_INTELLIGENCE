"""Opt-in lifecycle check. Reads the local service, never edits the selected project."""
from pathlib import Path
import json
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from cli import api, scope, pin


def check():
    project = os.environ.get("RI_PROJECT_ID", "")
    guide = api(scope(project) + "/v1/guide")
    if guide["project_id"] != project or guide["freshness"] != "current":
        raise ValueError("No current project snapshot")
    return dict(project_id=project, **pin(guide))


if __name__ == "__main__":
    try:
        print(json.dumps(check()))
    except (OSError, ValueError, KeyError, TypeError):
        print(json.dumps({"error": "No verified current snapshot. Check RI before continuing."}))
        sys.exit(1)
