"""The serve command: the chart on a local web server with a refresh button."""

import contextlib
import http.server
import io
import os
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


def run_serve(config_path, history_dir, since, port, open_browser, components=None):
    """Serve the Gantt chart on localhost. Its refresh button fetches the stories from Jira again.

    With history_dir, each refresh also stores a plan snapshot and the chart as
    gantt-YYYY-MM-DD.html there, like generate-gantt.sh does.
    """
    if history_dir:
        os.makedirs(history_dir, exist_ok=True)
    print("Building the chart...", file=sys.stderr)
    server = make_chart_server(config_path, history_dir, since, port, components)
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


def make_chart_server(config_path, history_dir, since, port, components=None):
    """Build the chart and return the web server of `serve` on 127.0.0.1, not yet serving.

    Port 0 takes a free port, which is then the server's server_port.
    """
    state = {"page": None, "error": None}
    lock = threading.Lock()

    def refresh():
        page, error = build_gantt_page(config_path, history_dir, since, components)
        state["error"] = error if page is None else None
        if page is None:
            return error
        state["page"] = page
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
            """Return True for a request to this server by its own name. Another name is a web site that
            points its name at this computer (DNS rebinding) to read the chart or start a refresh."""
            port = self.server.server_port
            allowed = (f"localhost:{port}", f"127.0.0.1:{port}")
            if port == 80:
                allowed += ("localhost", "127.0.0.1")  # browsers leave out the default port
            origin = self.headers.get("Origin")
            if self.headers.get("Host") in allowed and (origin is None or origin in [f"http://{a}" for a in allowed]):
                return True
            self.send_text(421, "Open the chart at http://localhost:%d/" % port)
            return False

        def do_GET(self):
            if not self.from_this_computer():
                return
            if urllib.parse.urlsplit(self.path).path not in ("/", "/index.html"):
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
            if self.path != "/refresh" or self.headers.get("X-Jira-Smurf") != "refresh":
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

    # Only this computer can open the chart: it shows Jira data, fetched with your token. The port is
    # taken first, so a port in use fails before the wait for Jira.
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    refresh()
    return server
