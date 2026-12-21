"""The built-in domain groups now live in ``ogk_shared.dnscategories`` so the Server can show them
to the parent too; this module keeps the agent's import path."""
from ogk_shared.dnscategories import (  # noqa: F401
    ALWAYS_ALLOWED_DOMAINS,
    CATEGORY_DOMAINS,
    DEFAULT_BLOCKED_CATEGORIES,
    DOH_DOMAINS,
    SAFESEARCH_CNAME,
)
