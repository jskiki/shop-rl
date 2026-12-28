"""告警规则：不启动商城，用假的 Prometheus 检查。"""

from datetime import UTC, datetime

import httpx
import pytest

from casegen.alert import P95_QUERY, Reading, make_alert, read_metrics

NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("reading", "exceeded"),
    [
        (Reading(error_rate=0.0, p95_seconds=0.02), None),
        (Reading(error_rate=0.05, p95_seconds=0.5), None),  # 刚好等于阈值，不算超过
        (Reading(error_rate=1.0, p95_seconds=0.006), ["error_rate"]),  # 很快失败
        (Reading(error_rate=0.0, p95_seconds=1.2), ["p95_latency"]),
        (Reading(error_rate=0.2, p95_seconds=1.2), ["error_rate", "p95_latency"]),
    ],
)
def test_alert_fires_only_above_a_threshold(reading: Reading, exceeded: list[str] | None) -> None:
    alert = make_alert(reading, NOW)

    assert (alert and alert["exceeded"]) == exceeded


def _prometheus(error_rate: str | None, p95: str | None) -> httpx.Client:
    def reply(request: httpx.Request) -> httpx.Response:
        value = p95 if request.url.params["query"] == P95_QUERY else error_rate
        result = [] if value is None else [{"metric": {}, "value": [0, value]}]
        return httpx.Response(200, json={"status": "success", "data": {"result": result}})

    return httpx.Client(transport=httpx.MockTransport(reply), base_url="http://grafana")


def test_metrics_are_read_from_prometheus() -> None:
    assert read_metrics(_prometheus("0.2", "0.03")) == Reading(0.2, 0.03)


@pytest.mark.parametrize("values", [(None, None), ("NaN", "NaN")])
def test_no_recent_requests_is_not_an_alert(values: tuple[str | None, str | None]) -> None:
    assert read_metrics(_prometheus(*values)) is None
