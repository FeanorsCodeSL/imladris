"""Imladris — cross-harness multi-model deliberation (Fusion) MCP server."""

from importlib.metadata import PackageNotFoundError, version

__all__ = ["__version__"]

try:
    __version__ = version("imladris")
except PackageNotFoundError:
    __version__ = "0.1.0"
