"""The Jira settings and the connection to Jira: login, API calls, searches and JQL."""

import os
import re
import sys
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import requests


PAGE_SIZE = 100


DEFAULT_ISSUE_TYPES = ("Story",)


# The values of JIRA_DEPLOYMENT, and whether each means Jira Cloud
DEPLOYMENTS = {"cloud": True, "datacenter": False, "data center": False, "data-center": False, "dc": False,
               "server": False, "onprem": False, "on-prem": False, "on-premise": False}


CLOUD_HOST_SUFFIXES = (".atlassian.net", ".jira.com")


@dataclass
class Settings:
    """The Jira settings: the site, the login, the project and the fields that differ per site."""
    url: str = ""
    email: str = ""
    username: str = ""  # Data Center only: log in with a username and password
    api_token: str = ""
    project: str = ""
    deployment: str = ""  # "cloud" or "datacenter"; empty to find out
    story_points_field: str = "story_points"
    sprint_field: str = "customfield_10020"
    epic_link_field: str = ""  # empty to use the default or find it in Jira

    @classmethod
    def from_env(cls, environ=None):
        """Return the settings in the environment, such as those that main() reads from .env."""
        env = os.environ if environ is None else environ
        return cls(url=env.get("JIRA_URL", "").rstrip("/"),
                   email=env.get("JIRA_EMAIL", ""),
                   username=env.get("JIRA_USERNAME", ""),
                   api_token=env.get("JIRA_API_TOKEN", ""),
                   project=env.get("JIRA_PROJECT", ""),
                   deployment=env.get("JIRA_DEPLOYMENT", ""),
                   story_points_field=env.get("JIRA_STORY_POINTS_FIELD", "story_points"),
                   sprint_field=env.get("JIRA_SPRINT_FIELD", "customfield_10020"),
                   epic_link_field=env.get("JIRA_EPIC_LINK_FIELD", ""))

    @property
    def points_fields(self):
        """The fields that can hold the story points, in the order they are tried."""
        return tuple(dict.fromkeys((self.story_points_field, "story_points", "customfield_10016")))

    @property
    def points_field_list(self):
        """points_fields as a comma-separated list, as Jira takes fields."""
        return ",".join(self.points_fields)


def jql_string(text):
    """Return text as a quoted JQL string, with its backslashes and quotes escaped."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def issue_type_clause(issue_types):
    """Return the JQL condition for issues of the given Jira issue types, such as 'issuetype in ("Story")'."""
    names = ", ".join(jql_string(name) for name in issue_types)
    return f"issuetype in ({names})"


def component_clause(components):
    """Return the JQL condition for issues with one of the given Jira components, with " AND " before it,
    or "" without components."""
    if not components:
        return ""
    names = ", ".join(jql_string(name) for name in components)
    return f" AND component in ({names})"


PROJECT_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


ISSUE_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]*-\d+")


def check_issue_keys(keys, setting, path):
    """Stop with an error when one of keys is not an issue key such as SHOP-12.

    The keys go into Jira searches and addresses, so a key such as "../user" could reach another part
    of Jira with your token.
    """
    for key in keys:
        if not isinstance(key, str) or not ISSUE_KEY.fullmatch(key.strip()):
            print(f"Error: '{key}' in {setting} in {path} is not an issue key such as SHOP-12", file=sys.stderr)
            sys.exit(1)


def validate_config(require_project=True):
    """Stop with an error when a Jira setting is missing or wrong. import_hours.py needs no project."""
    required = [("JIRA_URL", settings().url), ("JIRA_API_TOKEN", settings().api_token)]
    if require_project:
        required.append(("JIRA_PROJECT", settings().project))
    missing = [name for name, value in required if not value]
    if settings().deployment.strip().lower() not in DEPLOYMENTS and settings().deployment.strip():
        print(f"Error: JIRA_DEPLOYMENT is '{settings().deployment}'; use cloud or datacenter, or leave it out "
              f"to detect it", file=sys.stderr)
        sys.exit(1)
    if settings().project and not PROJECT_KEY.fullmatch(settings().project):
        print(f"Error: JIRA_PROJECT is '{settings().project}'; use the key of the project, such as SHOP", file=sys.stderr)
        sys.exit(1)
    if settings().url and urllib.parse.urlsplit(settings().url).scheme != "https":
        print(f"Warning: JIRA_URL {settings().url} does not use https, so your token or password goes over the "
              f"network unencrypted", file=sys.stderr)
    if not missing and is_cloud() and not settings().email:
        missing.append("JIRA_EMAIL")
    if missing:
        print(f"Error: missing environment variables: {', '.join(missing)}", file=sys.stderr)
        print("Copy .env.example to .env and fill in your values.", file=sys.stderr)
        sys.exit(1)


CLOUD_EPIC_LINK_FIELD = "customfield_10014"


EPIC_LINK_FIELD_TYPE = "com.pyxis.greenhopper.jira:gh-epic-link"


class JiraClient:
    """The connection to one Jira site: its settings, and what was found out about the site.

    It finds out by itself whether the site is Jira Cloud, which address takes the API calls, and
    which field is the Epic Link. Give cloud, api_url or epic_link_field to skip finding that out, as
    the tests and the demo do. The lookups are safe to use from several threads.
    """

    def __init__(self, settings, cloud=None, api_url=None, epic_link_field=None):
        self.settings = settings
        self._cloud = cloud
        self._api_url = api_url
        self._epic_link_field = epic_link_field
        self._epic_link_failed = False  # the Epic Link lookup failed in this run
        # Always taken in this order: Epic Link, API address, Cloud
        self._epic_link_lock = threading.Lock()
        self._api_url_lock = threading.Lock()
        self._cloud_lock = threading.Lock()

    def is_cloud(self):
        """Return True for Jira Cloud and False for Jira Data Center or Server (on-premise).

        The deployment setting says which it is. Without it, a site on atlassian.net or jira.com is
        Jira Cloud, and any other site is asked through its server info, which Jira gives without a login.
        """
        url = self.settings.url
        with self._cloud_lock:
            if self._cloud is None:
                setting = self.settings.deployment.strip().lower()
                host = (urllib.parse.urlsplit(url).hostname or "").lower()
                if setting in DEPLOYMENTS:
                    self._cloud = DEPLOYMENTS[setting]
                elif host.endswith(CLOUD_HOST_SUFFIXES):
                    self._cloud = True
                else:
                    try:
                        resp = requests.get(f"{url}/rest/api/2/serverInfo", timeout=30)
                        if resp.status_code in (401, 403):
                            # Jira Cloud always shows its server info, so a site that wants a login is Data Center
                            self._cloud = False
                            return self._cloud
                        resp.raise_for_status()
                        self._cloud = resp.json().get("deploymentType", "").lower() == "cloud"
                    except (requests.RequestException, ValueError, AttributeError) as e:
                        # Guessing wrong gives the wrong login and API version, and only confusing errors later
                        print(f"Error: could not tell whether {url} is Jira Cloud or Data Center ({e}). "
                              f"Set JIRA_DEPLOYMENT=cloud or JIRA_DEPLOYMENT=datacenter in .env.", file=sys.stderr)
                        sys.exit(1)
            return self._cloud

    def api_version(self):
        """Return the version of the Jira REST API: 3 on Jira Cloud, 2 on Data Center, which has no 3."""
        return "3" if self.is_cloud() else "2"

    def auth(self):
        """Return the keyword arguments for requests that log in to Jira.

        Jira Cloud takes the email address and API token. Data Center takes a personal access token,
        or with a username, that username and its password in the API token setting.
        """
        s = self.settings
        if self.is_cloud():
            return {"auth": (s.email, s.api_token)}
        if s.username:
            return {"auth": (s.username, s.api_token)}
        return {"headers": {"Authorization": f"Bearer {s.api_token}"}}

    def api_url(self):
        """Return the address for Jira API calls: the site address for Data Center or a Cloud token
        without scopes, or else the Atlassian gateway."""
        url = self.settings.url
        with self._api_url_lock:
            if self._api_url is None and not self.is_cloud():
                self._api_url = url
            if self._api_url is None:
                resp = requests.get(f"{url}/rest/api/3/myself", timeout=30, **self.auth())
                if resp.status_code != 401:
                    resp.raise_for_status()
                    self._api_url = url
                else:
                    # The cloud ID of a site is public, so this needs no login
                    tenant = requests.get(f"{url}/_edge/tenant_info", timeout=30)
                    tenant.raise_for_status()
                    self._api_url = f"https://api.atlassian.com/ex/jira/{tenant.json()['cloudId']}"
                    print("The API token has scopes, so Jira is called through the Atlassian gateway",
                          file=sys.stderr)
            return self._api_url

    def request(self, method, path, params=None, body=None, timeout=30):
        """Make an authenticated request to the Jira REST API and return its JSON answer, or None without one."""
        url = f"{self.api_url()}/rest/api/{self.api_version()}/{path}"
        resp = requests.request(method, url, params=params, json=body, timeout=timeout, **self.auth())
        resp.raise_for_status()
        return resp.json() if resp.content else None

    def epic_link_field(self):
        """Return the id of the Epic Link field, or "" when Jira has none.

        This is the Epic Link setting, or else customfield_10014 on Jira Cloud. On Data Center its id
        differs per site, so it is looked up in the field list of Jira.
        """
        with self._epic_link_lock:
            if self._epic_link_field is None:
                if self.settings.epic_link_field or self.is_cloud():
                    self._epic_link_field = self.settings.epic_link_field or CLOUD_EPIC_LINK_FIELD
                else:
                    try:
                        found = [f["id"] for f in jira_get("field")
                                 if (f.get("schema") or {}).get("custom") == EPIC_LINK_FIELD_TYPE]
                    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
                        # Remembered for this run only: forget_failed_lookups lets the next run try again
                        print(f"Warning: could not find the Epic Link field in Jira ({e}); set "
                              f"JIRA_EPIC_LINK_FIELD in .env", file=sys.stderr)
                        self._epic_link_field, self._epic_link_failed = "", True
                        return ""
                    if not found:
                        print("Warning: Jira has no Epic Link field, so no story belongs to an epic; set "
                              "JIRA_EPIC_LINK_FIELD in .env if it has another type", file=sys.stderr)
                    self._epic_link_field = found[0] if found else ""
            return self._epic_link_field

    def forget_failed_lookups(self):
        """Let a new run, such as a refresh of `serve`, look up the Epic Link field again when it failed."""
        with self._epic_link_lock:
            if self._epic_link_failed:
                self._epic_link_field, self._epic_link_failed = None, False


_client = None


_client_lock = threading.Lock()


def client():
    """Return the Jira client in use. The first call makes one with the settings in the environment."""
    global _client
    with _client_lock:
        if _client is None:
            _client = JiraClient(Settings.from_env())
        return _client


def use_client(new_client):
    """Use new_client for every Jira call from now on, such as a client with other settings or a fake."""
    global _client
    with _client_lock:
        _client = new_client


def settings():
    """Return the settings of the Jira client in use."""
    return client().settings


def reset_jira_state(cloud=None, api_url=None, epic_link_field=None):
    """Use a new client with the same settings, which knows the given facts about the site. None means
    not known yet, so it is found out when needed. For the tests and the demo."""
    use_client(JiraClient(settings(), cloud, api_url, epic_link_field))


def is_cloud():
    return client().is_cloud()


def api_version():
    return client().api_version()


def jira_auth():
    return client().auth()


def jira_api_url():
    return client().api_url()


def jira_request(method, path, params=None, body=None, timeout=30):
    """Make an authenticated request to the Jira REST API and return its JSON answer, or None without one."""
    return client().request(method, path, params=params, body=body, timeout=timeout)


def jira_get(path, params=None):
    """Make an authenticated GET request to the Jira REST API."""
    return jira_request("GET", path, params=params)


def jira_post(path, body):
    """Make an authenticated POST request with a JSON body to the Jira REST API."""
    return jira_request("POST", path, body=body, timeout=60)


def epic_link_field():
    return client().epic_link_field()


def forget_failed_lookups():
    client().forget_failed_lookups()


def iter_worklogs(issue_key):
    """Yield every worklog of an issue, a page at a time; Cloud and Data Center page the same way."""
    start_at = 0
    while True:
        page = jira_get(f"issue/{issue_key}/worklog", params={"startAt": start_at, "maxResults": 1000})
        worklogs = page.get("worklogs", [])
        yield from worklogs
        start_at += len(worklogs)
        if not worklogs or start_at >= page.get("total", 0):
            return


def search_issues(jql, fields, limit=None, expand=None):
    """Return the issues that match the JQL query, with the given fields, all of them or at most limit.

    fields and expand are comma-separated lists, as in the Jira API. Jira Cloud pages through
    search/jql with a nextPageToken. Data Center pages through search with startAt; that is a POST,
    so a long list of keys in the query does not make the address too long.
    """
    issues = []
    next_page_token = None
    while True:
        size = min(PAGE_SIZE, limit - len(issues)) if limit else PAGE_SIZE
        if is_cloud():
            params = {"jql": jql, "fields": fields, "maxResults": size}
            if expand:
                params["expand"] = expand
            if next_page_token:
                params["nextPageToken"] = next_page_token
            data = jira_get("search/jql", params)
        else:
            body = {"jql": jql, "fields": fields.split(","), "startAt": len(issues), "maxResults": size}
            if expand:
                body["expand"] = expand.split(",")
            data = jira_post("search", body)
        page = data.get("issues", [])
        issues.extend(page)
        if limit and len(issues) >= limit:
            return issues[:limit]
        if is_cloud():
            next_page_token = data.get("nextPageToken")
            if not next_page_token:
                return issues
        elif not page or len(issues) >= data.get("total", 0):
            return issues


SEARCH_KEYS_CHUNK = 100  # keys in one search of search_keys with chunked, so the query stays short


def search_keys(keys, fields, order_by="key ASC", expand=None, chunked=False):
    """Return the issues with the given keys, with the given fields, sorted by the JQL order_by.

    Jira refuses a search with a key it does not have (HTTP 400). Then each key is checked by
    itself, PARALLEL_CALLS at a time, and the search runs again without the missing ones.
    With chunked, the keys are searched SEARCH_KEYS_CHUNK at a time, so a long list does not make a
    query too long for Jira; the order is then only that within each part.
    """
    if chunked and len(keys) > SEARCH_KEYS_CHUNK:
        issues = []
        for i in range(0, len(keys), SEARCH_KEYS_CHUNK):
            issues += search_keys(keys[i:i + SEARCH_KEYS_CHUNK], fields, order_by, expand)
        return issues

    def jql(found):
        return f"key in ({', '.join(found)}) ORDER BY {order_by}"

    try:
        return search_issues(jql(keys), fields, expand=expand)
    except requests.HTTPError as e:
        if e.response is None or e.response.status_code != 400:
            raise

    def exists(key):
        try:
            jira_get(f"issue/{key}", {"fields": "summary"})
            return True
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (400, 404):
                return False
            raise

    with ThreadPoolExecutor(max_workers=PARALLEL_CALLS) as pool:
        found = [key for key, ok in zip(keys, pool.map(exists, keys)) if ok]
    return search_issues(jql(found), fields, expand=expand) if found else []


PARALLEL_CALLS = 4
