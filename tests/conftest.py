"""Keep test runs out of the evidence audit database."""
import os
import tempfile

os.environ.setdefault(
    "CLOUDSERVE_AUDIT_DB",
    os.path.join(tempfile.mkdtemp(prefix="cloudserve_tests_"), "audit.db"),
)
