"""Weaviate connection wrapper.

Provides a thin context-manager around ``weaviate.WeaviateClient`` so the
rest of the package never imports weaviate directly.

Usage
-----
>>> from semant_ne.weaviate.client import open_weaviate
>>> with open_weaviate(cfg) as client:
...     col = client.collections.get("EntityRecord")
...     ...
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import TYPE_CHECKING, Generator

from semant_ne.config import WeaviateConfig

if TYPE_CHECKING:
    import weaviate as _weaviate  # noqa: F401 – type hint only

logger = logging.getLogger(__name__)


@contextmanager
def open_weaviate(cfg: WeaviateConfig) -> Generator:
    """Yield a connected ``weaviate.WeaviateClient`` and close it on exit.

    Parameters
    ----------
    cfg:
        Weaviate configuration (URL, API key, collection names).

    Yields
    ------
    weaviate.WeaviateClient
    """
    import weaviate  # type: ignore[import-untyped]
    from urllib.parse import urlparse

    parsed = urlparse(cfg.url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 8080
    secure = parsed.scheme == "https"

    auth = (
        weaviate.auth.AuthApiKey(api_key=cfg.api_key)
        if cfg.api_key
        else None
    )

    # Use cloud connector when a gRPC host is provided or the URL is a WCS host
    is_cloud = cfg.grpc_host is not None or (
        host and ".weaviate.cloud" in host
    )

    logger.debug(
        "Connecting to Weaviate at %s (secure=%s, cloud=%s).",
        cfg.url, secure, is_cloud,
    )

    if is_cloud:
        cluster_url = cfg.url
        # Ensure HTTPS for cloud
        if not cluster_url.startswith("https://"):
            cluster_url = f"https://{host}"
        additional_config = None
        if cfg.grpc_host:
            from weaviate.config import AdditionalConfig  # type: ignore[import-untyped]
            from weaviate.connect import ConnectionParams  # type: ignore[import-untyped]
            client = weaviate.connect_to_custom(
                http_host=host,
                http_port=443,
                http_secure=True,
                grpc_host=cfg.grpc_host,
                grpc_port=443,
                grpc_secure=True,
                auth_credentials=auth,
                skip_init_checks=True,
            )
        else:
            client = weaviate.connect_to_weaviate_cloud(
                cluster_url=cluster_url,
                auth_credentials=auth,
                skip_init_checks=True,
            )
    else:
        client = weaviate.connect_to_local(
            host=host,
            port=port,
            grpc_port=50051,
            auth_credentials=auth,
            skip_init_checks=True,
        )
    try:
        yield client
    finally:
        client.close()
        logger.debug("Weaviate connection closed.")
