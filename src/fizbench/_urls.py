"""Shared OpenAI-compatible base-URL normalization (item 152, polish P4A-1).

Every ``--url`` value eventually reaches a path that appends an
OpenAI-style suffix (``/v1/models``, ``/v1/chat/completions``, ``/props``,
``/health``). Operators paste endpoints in several equivalent shapes —
bare host, trailing slash, an already-suffixed ``/v1``, or a proxied
``/proxy/v1`` prefix — and naive suffix appending produced doubled-up
``/v1/v1/chat/completions`` URLs that 404 on well-behaved servers.

This module centralizes the single normalization rule so every call site
(runner, preflight, probe, snapshot, forge, agent_recorded) agrees
on one shape:

* strip surrounding whitespace and any trailing slashes;
* strip exactly ONE trailing ``/v1`` path segment — never lookalikes such
  as ``/v1beta``, ``/v11``, or ``/v2``.

After normalization callers may safely append ``/v1/...`` themselves. Each
call strips at most ONE terminal ``/v1`` segment, so normalization is not
iterated safely: ``http://host/v1/v1`` becomes ``http://host/v1`` after one
call and ``http://host`` after two. Normalize each raw URL exactly once;
re-normalizing an already-normalized URL (no trailing ``/v1``) is a no-op.
"""

from __future__ import annotations

_V1_SUFFIX = "/v1"


def normalize_base_url(url: str | None) -> str:
    """Return ``url`` stripped of trailing slashes and a trailing ``/v1``.

    Examples::

        http://host:18440          -> http://host:18440
        http://host:18440/         -> http://host:18440
        http://host:18440/v1       -> http://host:18440
        http://host:18440/v1/      -> http://host:18440
        http://host:18440/proxy/v1 -> http://host:18440/proxy
        https://api.example.com/v1beta -> unchanged (not a /v1 segment)

    ``None`` / empty input yields ``""``.
    """
    base = (url or "").strip().rstrip("/")
    if base.endswith(_V1_SUFFIX):
        base = base[: -len(_V1_SUFFIX)].rstrip("/")
    return base
