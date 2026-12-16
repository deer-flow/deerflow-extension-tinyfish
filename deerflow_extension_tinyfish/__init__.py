# Copyright (c) 2026 TinyFish
# SPDX-License-Identifier: MIT

from deerflow_extension_api import extension


@extension(api="0.2.0", name="tinyfish")
def install(registry, config):
    """Register this extension's contributions."""
