# Copyright (c) 2026 TinyFish
# SPDX-License-Identifier: MIT

"""TinyFish web_search and web_fetch tools for DeerFlow.

The tools load through ``use:`` in ``config.yaml`` (see ``tools.py``), so
``install`` registers nothing and keeps the extension importable without
side effects.
"""

from deerflow_extension_api import extension


@extension(api="0.2.0", name="tinyfish")
def install(registry, config):
    """The tools are selected in config.yaml; there is nothing to register."""
