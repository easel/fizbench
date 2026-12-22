"""Canonical fizbench result schema."""

from __future__ import annotations

import dataclasses
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

SCHEMA_VERSION = 2


@dataclass
class GpuInfo:
    """One GPU's identity facts; mirrors ``/props.host.gpus[*]``."""

    index: int | None = None
    uuid: str | None = None
    pci_bus_id: str | None = None
    name: str | None = None
    sm: str | None = None
    vram_gb: int | None = None
    power_limit_w: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HostInfo:
    """Host-identity facts mirroring the ``/props.host`` JSON shape."""

    os_pretty: str | None = None
    kernel: str | None = None
    wsl_version: str | None = None
    docker_version: str | None = None
    nvidia_driver: str | None = None
    nvidia_ctk_version: str | None = None
    cpu_model: str | None = None
    nproc: int | None = None
    ram_gb: int | None = None
    gpus: list[GpuInfo] = field(default_factory=list)
    cuda_visible_devices: str | None = None
    source: str | None = None
    collector: str | None = None
    collected_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ClientThinking:
    """Client-thinking-budget provenance for one row."""

    mode: Literal["native_effort", "native_budget", "client_abort", "off"] = "off"
    requested_budget: int | None = None
    engaged: bool = False
    marking: Literal["reasoning_content", "think_tags", "unmarked"] = "unmarked"
    reasoning_tokens_at_abort: int = 0
    continuation: Literal["ok", "unsupported", "skipped"] = "skipped"
    answer_started_before_abort: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CanonicalRow:
    """One per-case row in canonical form."""

    case_id: str
    source: str = ""
    kind: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cached_read_tokens: int | None = None
    reasoning_tokens: int | None = None
    ttft_seconds: float | None = None
    wall_seconds: float = 0.0
    prefill_ms: float | None = None
    decode_ms: float | None = None
    decode_tokens_per_sec: float | None = None
    timing_source: str | None = None
    thinking_style: str | None = None
    content: str = ""
    reasoning_content: str | None = None
    finish_reason: str | None = None
    http_status: int | None = None
    error: str | None = None
    card_source: str | None = None
    card_stem: str | None = None
    sampling_source: str | None = None
    sampling: dict[str, Any] | None = None
    client_thinking: ClientThinking | None = None
    graded: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _row_passed(row: CanonicalRow) -> bool:
    return bool(row.graded.get("pass") or row.graded.get("strict_pass"))


@dataclass
class CanonicalResult:
    """One canonical result file."""

    schema_version: int = SCHEMA_VERSION
    fizbench_version: str = ""
    grader_version: str = ""
    area: str = ""
    model: str = ""
    quant: str | None = None
    serving_url: str = ""
    mode: Literal["think", "nothink"] = "nothink"
    seed: int | None = None
    n: int = 0
    started_at: str = ""
    thinking_control_requested: str = "nothink"
    thinking_control_honored: bool = True
    contradicting_rows: int = 0
    strict_pass_rate: float = 0.0
    format_pass_rate: float = 0.0
    semantic_hint_rate: float = 0.0
    metrics: dict[str, Any] = field(default_factory=dict)
    rows: list[CanonicalRow] = field(default_factory=list)
    host: HostInfo | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)


def from_dict(d: dict[str, Any]) -> CanonicalResult:
    row_dicts = d.get("rows") or []
    rows = [_row_from_dict(r) for r in row_dicts]
    kept = {
        f.name: d.get(f.name)
        for f in dataclasses.fields(CanonicalResult)
        if f.name in d and f.name not in {"rows", "host"}
    }
    if "fizbench_version" not in kept and "lucebench_version" in d:
        kept["fizbench_version"] = d.get("lucebench_version") or ""
    host_raw = d.get("host")
    host = host_from_dict(host_raw) if isinstance(host_raw, dict) else None
    return CanonicalResult(rows=rows, host=host, **kept)


def host_from_dict(d: dict[str, Any] | None) -> HostInfo | None:
    if not isinstance(d, dict):
        return None
    gpus_raw = d.get("gpus") or []
    gpus: list[GpuInfo] = []
    if isinstance(gpus_raw, list):
        for entry in gpus_raw:
            if isinstance(entry, dict):
                kept_g = {
                    f.name: entry.get(f.name)
                    for f in dataclasses.fields(GpuInfo)
                    if f.name in entry
                }
                gpus.append(GpuInfo(**kept_g))
    kept = {
        f.name: d.get(f.name)
        for f in dataclasses.fields(HostInfo)
        if f.name in d and f.name != "gpus"
    }
    return HostInfo(gpus=gpus, **kept)


def client_thinking_from_dict(d: dict[str, Any] | None) -> ClientThinking | None:
    if not isinstance(d, dict):
        return None
    kept: dict[str, Any] = {
        f.name: d.get(f.name) for f in dataclasses.fields(ClientThinking) if f.name in d
    }
    return ClientThinking(**kept)


def _row_from_dict(d: dict[str, Any]) -> CanonicalRow:
    kept = {
        f.name: d.get(f.name)
        for f in dataclasses.fields(CanonicalRow)
        if f.name in d and f.name != "client_thinking"
    }
    kept.setdefault("case_id", d.get("case_id") or d.get("id") or "")
    ct = client_thinking_from_dict(d.get("client_thinking"))
    return CanonicalRow(client_thinking=ct, **kept)


__all__ = [
    "SCHEMA_VERSION",
    "CanonicalResult",
    "CanonicalRow",
    "ClientThinking",
    "GpuInfo",
    "HostInfo",
    "client_thinking_from_dict",
    "from_dict",
    "host_from_dict",
]
