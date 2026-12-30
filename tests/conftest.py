"""The suite checks the default public name; tests/test_canonical.py sets another one itself.

It never depends on the settings of the machine it runs on (config/site.toml)."""
import os
import tempfile

os.environ.setdefault("PWP_DATA", tempfile.mkdtemp(prefix="pwp-test-"))

from pwp import siteconf  # noqa: E402

siteconf.set_site(siteconf.DEFAULT, [siteconf.DEFAULT])
siteconf.set_services({}, False)

import pytest  # noqa: E402

from pwp import store  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "paid_deposit: the test checks the rule where the depositor pays the solver")


@pytest.fixture(autouse=True)
def _deposit_rule(request, monkeypatch):
    """Deposits are free for now. The rule where the depositor pays the solver stays in the code, and the
    tests written for it keep checking it: their module says `pytestmark = pytest.mark.paid_deposit`."""
    monkeypatch.setattr(store, "DEPOSIT_FREE", request.node.get_closest_marker("paid_deposit") is None)


from pwp import waiting  # noqa: E402

waiting.WAIT_MCP = 0  # read_answer holds the call in production; tests/test_waiting.py covers it
