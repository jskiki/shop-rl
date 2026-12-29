"""故障的注入和恢复：不启动商城，用假的 Toxiproxy 检查。"""

from dataclasses import dataclass, field

import pytest

from casegen import incidents


@dataclass
class FakeToxiproxy:
    enabled: dict[str, bool] = field(default_factory=lambda: {"redis": True, "payment": True})
    toxics: dict[str, list[str]] = field(default_factory=lambda: {"redis": [], "payment": []})

    def run(self, *command: str) -> str:
        arguments = command[command.index("/toxiproxy-cli") + 1 :]
        name = arguments[-1]
        match arguments[:2]:
            case ("list",):
                return "\n".join(
                    f"{n}\t[::]:1\tup:1\t{'enabled' if on else 'disabled'}\t{len(self.toxics[n])}"
                    for n, on in self.enabled.items()
                )
            case ("inspect", _):
                return "\n".join(f"{t}\ttype=latency\tstream=down" for t in self.toxics[name])
            case ("toggle", _):
                self.enabled[name] = not self.enabled[name]
            case ("toxic", "add"):
                self.toxics[name].append("latency_downstream")
            case ("toxic", "remove"):
                self.toxics[name].remove(arguments[arguments.index("-n") + 1])
            case _:
                raise AssertionError(arguments)
        return ""


NORMAL = FakeToxiproxy()


@pytest.fixture
def toxiproxy(monkeypatch: pytest.MonkeyPatch) -> FakeToxiproxy:
    fake = FakeToxiproxy()
    monkeypatch.setattr(incidents, "run", fake.run)
    return fake


def test_redis_is_cut_and_then_restored(toxiproxy: FakeToxiproxy) -> None:
    with incidents.redis_down("shop-1"):
        assert toxiproxy.enabled == {"redis": False, "payment": True}

    assert toxiproxy == NORMAL


def test_payment_is_slowed_but_stays_connected(toxiproxy: FakeToxiproxy) -> None:
    with incidents.slow_payment("shop-1"):
        assert toxiproxy.enabled == NORMAL.enabled
        assert toxiproxy.toxics == {"redis": [], "payment": ["latency_downstream"]}

    assert toxiproxy == NORMAL


@pytest.mark.parametrize("kind", incidents.INCIDENTS)
@pytest.mark.parametrize("error", [SystemExit, KeyboardInterrupt])
def test_connections_are_restored_when_interrupted(
    toxiproxy: FakeToxiproxy, kind: str, error: type[BaseException]
) -> None:
    with pytest.raises(error), incidents.INCIDENTS[kind]("shop-1"):
        raise error

    assert toxiproxy == NORMAL


def test_leftovers_of_a_killed_run_are_cleaned_up(toxiproxy: FakeToxiproxy) -> None:
    toxiproxy.enabled["redis"] = False
    toxiproxy.toxics["payment"] = ["latency_downstream", "added_by_hand"]

    incidents.restore_connections("shop-1")

    assert toxiproxy == NORMAL


def test_spike_never_reaches_the_order_timeout_or_30_seconds() -> None:
    assert incidents.SPIKE_LATENCY_MS + incidents.SPIKE_JITTER_MS < 2000
    assert incidents.SPIKE_SECONDS <= 30
