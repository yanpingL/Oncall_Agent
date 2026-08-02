"""Shared test configuration."""

import os

# Several service singletons are created during module import. Tests never call the
# external embedding API, but a non-empty key is required to construct the client.
os.environ.setdefault("DASHSCOPE_API_KEY", "test-dashscope-key")
os.environ.setdefault("MILVUS_CONNECT_ON_STARTUP", "false")
