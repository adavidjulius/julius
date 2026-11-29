"""OAuth SaaS app integrations registry for Julius Web UI.

Strictly separate from ~/.julius/connectors/ (protocol/provider packages managed
by :mod:`src.connectors.manager`).
"""
from __future__ import annotations

import os
from typing import Any, Dict, Tuple

OAUTH_INTEGRATIONS: Tuple[str, ...] = (
    "canva",
    "youtube",
    "instagram",
    "slack",
    "notion",
    "github",
    "gmail",
    "google_calendar",
    "google_drive",
    "figma",
    "trello",
    "zoom",
    "discord",
    "hubspot",
    "jira",
    "linear",
    "stripe",
    "shopify",
)

# Backward-compatible alias for legacy Web UI references
CONNECTOR_APPS: Tuple[str, ...] = OAUTH_INTEGRATIONS

# Ephemeral OAuth handshake stores (app-scoped instances recommended for servers)
OAUTH_CODES: Dict[str, Dict[str, Any]] = {}
OAUTH_TOKENS: Dict[str, Dict[str, Any]] = {}


def get_oauth_client_credentials() -> tuple[str, str]:
    """Return configured local OAuth client credentials from environment."""
    return (
        os.getenv("JULIUS_OAUTH_CLIENT_ID", "julius_client_id"),
        os.getenv("JULIUS_OAUTH_CLIENT_SECRET", "julius_client_secret"),
    )
