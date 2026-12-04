"""Website ASGI boundary: trace and correlation include framework errors."""
from fastapi import FastAPI

from app.middleware.request_id import RequestIDMiddleware


class CorrelatedFastAPI(FastAPI):
    _request_instrumentation = None

    def instrument_requests(self, *, tracer_provider=None):
        """Instrument our actual ASGI boundary without rewriting FastAPI internals.

        FastAPIInstrumentor assumes an outer ServerErrorMiddleware, while this
        application intentionally has request correlation outside that boundary.
        The supported ASGI middleware observes normal and framework-generated
        error responses and leaves that correlation lifetime intact.
        """
        if self.middleware_stack is not None:
            raise RuntimeError("Request instrumentation must be configured before serving")
        from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware

        self._request_instrumentation = (OpenTelemetryMiddleware, tracer_provider)

    def build_middleware_stack(self):
        stack = super().build_middleware_stack()
        if self._request_instrumentation is not None:
            middleware, provider = self._request_instrumentation
            stack = middleware(stack, tracer_provider=provider)
        return RequestIDMiddleware(stack, correlate_access=True)
