import importlib

import pytest

PACKAGES = ["core", "datasources", "shop", "casegen", "rewards", "train", "evals", "app"]


@pytest.mark.parametrize("name", PACKAGES)
def test_package_is_importable(name: str) -> None:
    importlib.import_module(name)
