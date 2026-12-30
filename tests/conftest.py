"""The modules of this repository, found by flex as if they were installed. flex itself is the one that runs the tests."""
import os
import tempfile
from pathlib import Path

import pytest

MODULES = Path(__file__).resolve().parents[1] / "modules"
os.environ["FLEX_MODULE_PATH"] = os.pathsep.join([str(MODULES), str(MODULES / "agents")])
os.environ.setdefault("SOMA_ALLOW_EPHEMERAL", "1")   # the tests' files lie under /tmp
# Before flex is imported: a home of the tests' own, so no database, skill or service of the person running them is touched.
_HOME = tempfile.mkdtemp(prefix="flex-labs-tests-")
os.environ["HOME"] = os.environ["USERPROFILE"] = _HOME
os.environ["FLEX_HOME"] = os.path.join(_HOME, ".flex")
os.environ["FLEX_RUNTIME_OWNER"] = "external"

from flex.modules.specs import discover_install_modules  # noqa: E402

discover_install_modules()


@pytest.fixture(scope="session")
def modules():
    return MODULES
