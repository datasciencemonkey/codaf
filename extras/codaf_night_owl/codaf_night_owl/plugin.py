"""`codaf.auth_plugins` entry point for Night Owl (dev builds only; excluded from Marketplace)."""

from __future__ import annotations


class NightOwlAuthPlugin:
    """Implements codaf.protocols.AuthPlugin for dev-variant Night Owl installs."""

    name = "night-owl"
