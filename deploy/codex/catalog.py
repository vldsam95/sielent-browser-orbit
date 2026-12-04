"""Freeze the installed Codex model metadata while removing draft-irrelevant tools."""
import json
import subprocess
from pathlib import Path

catalog = json.loads(subprocess.check_output(["codex", "debug", "models", "--bundled"]))
for model in catalog["models"]:
    # Some bundled models request apply_patch even with no environment. An explicit
    # null here suppresses that tool while retaining the official model's parameters.
    model["apply_patch_tool_type"] = None
    model["experimental_supported_tools"] = []
Path("/opt/draft-models.json").write_text(json.dumps(catalog))
