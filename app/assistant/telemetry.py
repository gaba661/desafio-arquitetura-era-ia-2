"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector.

Política de conteúdo (ADR 0006): uma configuração só, o APP_ENV. Em development, pergunta,
mensagens enviadas ao modelo e resposta vão para o trace; em qualquer outro valor, nada de
conteúdo sai da aplicação. O Collector repete a regra e redige CPF e valores antes do Jaeger.
"""

import json

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config

CAPTURE_CONTENT = config.APP_ENV == "development"

_provider: TracerProvider | None = None


def setup() -> None:
    global _provider
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    _provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    _provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(_provider)


def shutdown() -> None:
    if _provider is not None:
        _provider.shutdown()


def set_content(span: trace.Span, key: str, value: str) -> None:
    """Único caminho para gravar conteúdo (texto do colaborador, do RH ou do modelo) num span."""
    if CAPTURE_CONTENT:
        span.set_attribute(key, value)


def genai_messages(messages: list[dict]) -> str:
    """Mensagens no formato das GenAI semantic conventions, como string JSON."""
    return json.dumps([{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages],
                      ensure_ascii=False)


def genai_parts(texts: list[str]) -> str:
    """Instruções de sistema no formato das GenAI semantic conventions, como string JSON."""
    return json.dumps([{"type": "text", "content": t} for t in texts], ensure_ascii=False)


tracer = trace.get_tracer("assistant")
