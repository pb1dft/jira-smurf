"""Shared test helpers: a Jira client with made-up settings that cannot reach the network, and a TOML writer."""
import contextlib
import os
import sys

import requests

# The exports warn about these old settings; a developer's own shell must not change the tests
for name in ("JIRA_EXCLUDE_STATUSES", "JIRA_HIGHLIGHT_RULES"):
    os.environ.pop(name, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import jira_smurf as js  # noqa: E402,F401

SITE = "https://example.atlassian.net"
SETTINGS = js.Settings(url=SITE, email="demo@example.com", api_token="demo", project="SHOP",
                       deployment="cloud", story_points_field="customfield_10016",
                       sprint_field="customfield_10020")


def no_network(*args, **kwargs):
    raise RuntimeError("a test tried to reach the network; mock the call")


# The tests use made-up settings, never those in .env or the environment. A test that forgets to mock
# a Jira call fails, and never sends a request: the site is known, and requests cannot reach the
# network. Tests that patch requests.get or requests.request still work.
js.use_client(js.JiraClient(SETTINGS, cloud=True, api_url=SITE, epic_link_field=js.CLOUD_EPIC_LINK_FIELD))
requests.get = no_network
requests.request = no_network


@contextlib.contextmanager
def jira_state(cloud=None, api_url=None, epic_link_field=None):
    """Use a client that knows the given facts about the site for a test, and restore the client
    afterwards. The settings stay the same object, so a test can patch them before or after."""
    saved = js.client()
    js.reset_jira_state(cloud, api_url, epic_link_field)
    try:
        yield js.client()
    finally:
        js.use_client(saved)


def write_toml(tmpdir, text):
    """Write text to a TOML file in tmpdir and return its path."""
    path = os.path.join(tmpdir, "test.toml")
    with open(path, "w") as f:
        f.write(text)
    return path
