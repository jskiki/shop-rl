"""用 OpenTelemetry 上报指标、日志和调用链。

发到哪里由环境变量 OTEL_EXPORTER_OTLP_ENDPOINT 决定；没有设置（例如跑测试时）就不上报。
"""

import logging
import os
import socket

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.instrumentation.system_metrics import SystemMetricsInstrumentor
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

# 商城代码统一用这个 logger，只有它的日志会上报
logger = logging.getLogger("shop")
logger.setLevel(logging.INFO)

# 请求耗时的分档（秒）。P95 是按分档估算的，默认在 1 到 2.5 之间没有分档，
# 慢 1 秒会被估成 2 秒以上，所以加上 1.25、1.5 和 2
DURATION_BUCKETS = (
    *(0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75),
    *(1, 1.25, 1.5, 2, 2.5, 5, 7.5, 10),
)


def setup_telemetry(app: FastAPI, service: str) -> None:
    if "OTEL_EXPORTER_OTLP_ENDPOINT" not in os.environ:
        return

    # 三类数据都带上服务名，查询时靠它区分是谁发的。
    # 发布时新旧两个容器会同时运行，所以还要带上容器编号，否则两边的指标会混在一起
    resource = Resource.create(
        {"service.name": service, "service.instance.id": socket.gethostname()}
    )

    # 调用链
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tracer_provider)

    # 指标
    reader = PeriodicExportingMetricReader(OTLPMetricExporter())
    durations = View(
        instrument_name="http.*.request.duration",  # 收到的请求和发出的请求
        aggregation=ExplicitBucketHistogramAggregation(DURATION_BUCKETS),
    )
    metrics.set_meter_provider(
        MeterProvider(resource=resource, metric_readers=[reader], views=[durations])
    )

    # 日志：一份上报，一份打印出来给 docker logs 看
    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    logger.addHandler(LoggingHandler(logger_provider=logger_provider))
    logger.addHandler(logging.StreamHandler())

    # 自动记录：收到的请求、发出的请求、SQL、Redis 命令，以及进程的 CPU 和内存
    # （不记录健康检查，也不记录每次收发数据的细节）
    FastAPIInstrumentor.instrument_app(
        app, excluded_urls="healthz", exclude_spans=["receive", "send"]
    )
    HTTPXClientInstrumentor().instrument()
    PsycopgInstrumentor().instrument()
    RedisInstrumentor().instrument()
    SystemMetricsInstrumentor(
        config={"process.cpu.utilization": None, "process.memory.usage": None}
    ).instrument()
