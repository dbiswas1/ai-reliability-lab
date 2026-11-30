"""Tracing set-up shared by the three services.

Every service sends its spans to the OpenTelemetry Collector. The request ID
that the lab prints is the trace ID, so one ID finds every hop.
"""
import os

from opentelemetry import propagate, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def setup(service_name: str) -> trace.Tracer:
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    endpoint = os.environ.get("OTLP_ENDPOINT", "http://otel-collector:4318")
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces"), schedule_delay_millis=500)
    )
    trace.set_tracer_provider(provider)
    return trace.get_tracer(service_name)


def incoming(headers) -> object:
    """Context carried in by the caller's traceparent header, if there is one."""
    return propagate.extract(dict(headers))


def outgoing() -> dict:
    """Headers that carry the current trace to the next hop."""
    headers: dict = {}
    propagate.inject(headers)
    return headers


def trace_id(span) -> str:
    return format(span.get_span_context().trace_id, "032x")


# Stamping is the difference this lesson is about. With STAMP=off a span says
# only that a hop happened and how long it took, which is what ordinary HTTP
# tracing gives you. With STAMP=on it also says what flowed through the hop:
# which model, which prompt, which index, which chunks.
def stamping() -> bool:
    return os.environ.get("STAMP", "off").lower() == "on"


def stamp(span, attributes: dict) -> None:
    if stamping():
        for key, value in attributes.items():
            if value is not None:
                span.set_attribute(key, value)
