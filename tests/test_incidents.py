"""故障的注入和恢复：不启动商城，用假的 Toxiproxy 检查。"""

import pytest

from casegen import incidents


@pytest.fixture
def proxies(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    """假的 Toxiproxy。值表示连接是否接通。"""
    state = {"redis": True, "payment": True}

    def fake_run(*command: str) -> str:
        if command[-2] == "toggle":
            state[command[-1]] = not state[command[-1]]
            return ""
        assert command[-1] == "list"
        return "\n".join(
            f"{name}\t[::]:1\tupstream:1\t{'enabled' if on else 'disabled'}\t0"
            for name, on in state.items()
        )

    monkeypatch.setattr(incidents, "run", fake_run)
    return state


def test_redis_is_cut_and_then_restored(proxies: dict[str, bool]) -> None:
    with incidents.redis_down("shop-1"):
        assert proxies == {"redis": False, "payment": True}

    assert proxies == {"redis": True, "payment": True}


@pytest.mark.parametrize("error", [SystemExit, KeyboardInterrupt])
def test_redis_is_restored_when_interrupted(
    proxies: dict[str, bool], error: type[BaseException]
) -> None:
    with pytest.raises(error), incidents.redis_down("shop-1"):
        raise error

    assert proxies["redis"]


def test_already_cut_connection_is_not_switched_back_on(proxies: dict[str, bool]) -> None:
    proxies["redis"] = False

    with incidents.redis_down("shop-1"):
        assert not proxies["redis"]

    assert proxies["redis"]
