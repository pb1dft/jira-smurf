"""The serve command: the chart on a local web server with a refresh button."""

import contextlib
import http.server
import io
import os
import socket
import sys
import threading
import urllib.parse
import webbrowser

from . import clock, commands


class _Tee(io.TextIOBase):
    """Write to several streams at once."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for stream in self.streams:
            stream.write(text)
        return len(text)

    def flush(self):
        for stream in self.streams:
            stream.flush()


def build_gantt_page(config_path, history_dir=None, since=None, components=None):
    """Run the gantt command and return (HTML of the chart, None), or (None, error message)."""
    page, log = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(page), contextlib.redirect_stderr(_Tee(sys.stderr, log)):
            commands.run_gantt(config_path, history_dir, since, components)
    except (Exception, SystemExit) as e:
        # Errors in the configuration print a message and exit; Jira errors raise an exception
        lines = [line for line in log.getvalue().splitlines() if line.strip()]
        message = lines[-1] if isinstance(e, SystemExit) and lines else f"{type(e).__name__}: {e}"
        print(f"Refresh failed: {message}", file=sys.stderr)
        return None, message
    return page.getvalue(), None


LOCAL_ADDRESSES = ("127.0.0.1", "localhost", "::1")
# The tag that serve puts in its page, to show the refresh button. Charts stored on disk do not have it.
SERVE_TAG = '<meta name="jira-smurf-serve" content="refresh">'


def parse_host_names(value):
    """Return the host names of SERVE_ALLOWED_HOSTS or --allow-host, separated by commas or spaces, in
    lowercase."""
    return tuple(name.lower() for name in value.replace(",", " ").split())


def name_of(url):
    """Return the host name of url in lowercase, without its port, or None when it has none."""
    try:
        return urllib.parse.urlsplit(url).hostname
    except ValueError:
        return None


def run_serve(config_path, history_dir, since, port, open_browser, components=None, host="127.0.0.1",
              allowed_hosts=()):
    """Serve the Gantt chart on host and port. Its refresh button fetches the stories from Jira again.

    With history_dir, each refresh also stores a plan snapshot and the chart as
    gantt-YYYY-MM-DD.html there, like generate-gantt.sh does. allowed_hosts are the names, besides
    localhost, that the chart may be opened by, such as the name of a reverse proxy.
    """
    if history_dir:
        os.makedirs(history_dir, exist_ok=True)
    print("Building the chart...", file=sys.stderr)
    server = make_chart_server(config_path, history_dir, since, port, components, host, allowed_hosts)
    if host not in LOCAL_ADDRESSES:
        print(f"Warning: the chart is open to other computers on {host}, without a login. "
              "Put it behind a reverse proxy that asks for one.", file=sys.stderr)
    url = f"http://localhost:{port}/"
    print(f"Serving the Gantt chart at {url} — press Ctrl+C to stop", file=sys.stderr)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
    finally:
        server.server_close()


def make_chart_server(config_path, history_dir, since, port, components=None, host="127.0.0.1",
                      allowed_hosts=()):
    """Build the chart and return the web server of `serve` on host, not yet serving.

    Port 0 takes a free port, which is then the server's server_port.
    """
    allowed_hosts = tuple(name.lower() for name in allowed_hosts)
    state = {"page": None, "error": None}
    lock = threading.Lock()

    def refresh():
        page, error = build_gantt_page(config_path, history_dir, since, components)
        state["error"] = error if page is None else None
        if page is None:
            return error
        state["page"] = page.replace("<head>", "<head>\n" + SERVE_TAG, 1)
        if history_dir:
            path = os.path.join(history_dir, f"gantt-{clock.current_date()}.html")
            try:
                with open(path, "w", encoding="utf-8", newline="") as f:
                    f.write(page)
            except OSError as e:
                state["error"] = f"The chart is up to date, but could not be stored in {path}: {e}"
                return state["error"]
            print(f"Wrote {path}", file=sys.stderr)
        return None

    class Handler(http.server.BaseHTTPRequestHandler):
        def send_text(self, status, text, content_type="text/plain"):
            body = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            # No other web site can show the chart in a frame and trick a click on its refresh button
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def from_this_computer(self):
            """Return True for a request to this server by its own name, or by one of allowed_hosts.
            Another name is a web site that points its name at this computer (DNS rebinding) to read
            the chart or start a refresh."""
            port = self.server.server_port
            allowed = (f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}")
            if port == 80:
                allowed += ("localhost", "127.0.0.1", "[::1]")  # browsers leave out the default port
            host, origin = self.headers.get("Host"), self.headers.get("Origin")
            # A reverse proxy may pass on the name of the chart, or put its own address in Host
            host_ok = host in allowed or name_of(f"//{host}") in allowed_hosts
            origin_ok = (origin is None or origin in [f"http://{a}" for a in allowed]
                         or (origin.startswith(("http://", "https://")) and name_of(origin) in allowed_hosts))
            if host_ok and origin_ok:
                return True
            self.send_text(421, "Open the chart at http://localhost:%d/, or add its name to "
                                "SERVE_ALLOWED_HOSTS" % port)
            return False

        # A reverse proxy may pass a path prefix such as /gantt on, or remove it: both work, because
        # only the end of the path counts
        def do_GET(self):
            if not self.from_this_computer():
                return
            path = urllib.parse.urlsplit(self.path).path
            if not (path.endswith("/") or path.endswith("/index.html")):
                self.send_text(404, "Not found")
            elif state["page"] is None:
                self.send_text(503, "The chart is not ready. See the terminal for the error, "
                                    "then click refresh or restart the server.")
            else:
                self.send_text(200, state["page"], "text/html")

        def do_POST(self):
            if not self.from_this_computer():
                return
            # The custom header keeps other web sites from starting a refresh: browsers do not
            # send it across sites without a CORS answer, which this server never gives.
            path = urllib.parse.urlsplit(self.path).path
            if not path.endswith("/refresh") or self.headers.get("X-Jira-Smurf") != "refresh":
                self.send_text(404, "Not found")
                return
            if not lock.acquire(blocking=False):
                # A refresh is already running; wait for it instead of starting another one
                with lock:
                    error = state["error"]
                self.send_text(500, error) if error else self.send_text(200, "ok")
                return
            try:
                error = refresh()
            finally:
                lock.release()
            if error:
                self.send_text(500, error)
            else:
                self.send_text(200, "ok")

        def log_message(self, format, *args):
            pass  # keep the terminal for the progress of the refresh

    # By default only this computer can open the chart: it shows Jira data, fetched with your token. The
    # port is taken first, so a port in use fails before the wait for Jira.
    server_class = http.server.ThreadingHTTPServer
    if ":" in host:
        server_class = type("ThreadingHTTPServerV6", (server_class,), {"address_family": socket.AF_INET6})
    server = server_class((host, port), Handler)
    refresh()
    return server
