"""Print the version for the workflow, and stop if a tag does not fit it."""

import os
import sys
from importlib.metadata import version

release = version("pdfglot-desktop")
name = os.environ.get("GITHUB_REF_NAME")
if os.environ.get("GITHUB_REF_TYPE") == "tag" and name != f"v{release}":
    sys.exit(f"the tag {name} does not fit the version {release}")
print(f"VERSION={release}")
