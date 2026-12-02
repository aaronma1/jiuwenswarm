"""Where exhibits live: the root folder of the local store, and the id rule.

Finding an exhibit by id, short code or reference is exhibits.find_exhibit, which asks the store. Kept free of
openjiuwen imports so both the AgentServer (tool, rail) and the Gateway (application plugin RPCs) can use it.
"""

from __future__ import annotations

import re
from pathlib import Path

from jiuwenswarm.common.paths import get_workspace_root_dir

EXHIBITS_DIR_NAME = "exhibits"
EXHIBIT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def exhibits_root() -> Path:
    """The folder holding every exhibit: `<workspace root>/exhibits` (per tenant in the enterprise edition)."""
    return get_workspace_root_dir() / EXHIBITS_DIR_NAME
