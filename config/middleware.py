import time


class ServerTimingMiddleware:
    """Adds `Server-Timing: app;dur=<ms>` so the server's own share of a page
    load can be read in the browser's DevTools (Network > Timing) or curl -I."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started = time.perf_counter()
        response = self.get_response(request)
        ms = (time.perf_counter() - started) * 1000
        response["Server-Timing"] = f"app;dur={ms:.1f}"
        return response
