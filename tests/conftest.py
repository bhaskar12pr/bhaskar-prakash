import shutil

import pytest


def pytest_collection_modifyitems(config, items):
    if shutil.which("iverilog") is None:
        skip = pytest.mark.skip(reason="iverilog not installed")
        for item in items:
            if "sim" in item.keywords:
                item.add_marker(skip)
