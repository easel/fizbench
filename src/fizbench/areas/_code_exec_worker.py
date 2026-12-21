"""Data-only RPC for the code-exec candidate process.

The grader decodes only JSON and built-in containers from candidate replies.
"""

from __future__ import annotations

import json
from typing import Any, BinaryIO

_MAX_MESSAGE = 1024 * 1024


def _pack(value: Any) -> Any:
    # Preserve tuples (including tuples inside lists) and dictionary keys.
    if isinstance(value, tuple):
        return {"tuple": [_pack(item) for item in value]}
    if isinstance(value, list):
        return [_pack(item) for item in value]
    if isinstance(value, dict):
        return {"dict": [[_pack(key), _pack(item)] for key, item in value.items()]}
    return value


def _unpack(value: dict[str, Any]) -> Any:
    if set(value) == {"tuple"}:
        return tuple(value["tuple"])
    if set(value) == {"dict"}:
        return dict(value["dict"])
    raise ValueError("invalid candidate RPC data")


def send(stream: BinaryIO, value: Any) -> None:
    data = json.dumps(_pack(value)).encode("ascii") + b"\n"
    if len(data) > _MAX_MESSAGE:
        raise ValueError("candidate RPC message too large")
    stream.write(data)
    stream.flush()


def receive(stream: BinaryIO) -> Any:
    data = stream.readline(_MAX_MESSAGE + 1)
    if not data:
        raise EOFError("candidate exited before completing tests")
    if len(data) > _MAX_MESSAGE or not data.endswith(b"\n"):
        raise ValueError("invalid candidate RPC message")
    return json.loads(data, object_hook=_unpack)


def _restrict_candidate() -> None:
    import _socket
    import os
    import socket
    import subprocess
    import sys
    import sysconfig

    def blocked_network(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("network access disabled in fizbench code-exec sandbox")

    def blocked_process(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("process spawning disabled in fizbench code-exec sandbox")

    # Deny file opens that resolve outside the sandbox working directory so the
    # candidate cannot reach fixtures, answer keys, or host files. Interpreter
    # stdlib stays readable so lazily imported modules keep working.
    allowed_roots: list[str] = []
    try:
        allowed_roots.append(os.path.realpath(os.getcwd()))
    except OSError:
        pass
    config_paths = sysconfig.get_paths()
    for key in ("stdlib", "platstdlib"):
        value = config_paths.get(key)
        if value:
            try:
                allowed_roots.append(os.path.realpath(value))
            except OSError:
                pass

    def blocked_filesystem(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("filesystem access outside the sandbox cwd disabled")

    def guard_open(args: tuple[Any, ...]) -> None:
        raw = args[0] if args else None
        try:
            path = os.fspath(raw)
            if isinstance(path, (bytes, bytearray)):
                path = os.fsdecode(path)
            resolved = os.path.realpath(path)
        except (TypeError, ValueError, OSError):
            blocked_filesystem()
            return
        for root in allowed_roots:
            if resolved == root or resolved.startswith(root + os.sep):
                return
        blocked_filesystem()

    process_events = {
        "subprocess.Popen",
        "os.system",
        "os.posix_spawn",
        "os.fork",
        "os.forkpty",
        "os.spawn",
        "os.exec",
    }

    def audit(event: str, args: tuple[Any, ...]) -> None:
        # Block by prefix so no audited socket operation can slip through
        # (socket.socketpair, socket.gethostbyname, socket.recvmsg, ...).
        if event.startswith("socket."):
            blocked_network()
        if event in process_events:
            blocked_process()
        if event == "open":
            guard_open(args)

    sys.addaudithook(audit)
    _socket.socket = blocked_network
    for name in ("socketpair", "fromfd", "dup"):
        if hasattr(_socket, name):
            setattr(_socket, name, blocked_network)
    for name in ("socket", "SocketType", "create_connection", "socketpair", "fromfd"):
        if hasattr(socket, name):
            setattr(socket, name, blocked_network)
    for name in (
        "Popen",
        "run",
        "call",
        "check_call",
        "check_output",
        "getoutput",
        "getstatusoutput",
    ):
        setattr(subprocess, name, blocked_process)
    for name in dir(os):
        if name.startswith(("spawn", "exec")) or name in {
            "system",
            "popen",
            "fork",
            "forkpty",
            "posix_spawn",
            "posix_spawnp",
        }:
            setattr(os, name, blocked_process)


def _serve(requests: BinaryIO, replies: BinaryIO) -> None:
    import sys
    from types import ModuleType

    program, entry_point = receive(requests)
    solution = ModuleType("solution")
    sys.modules[solution.__name__] = solution
    try:
        exec(compile(program, "<solution>", "exec", dont_inherit=True), vars(solution))
        target = getattr(solution, entry_point, None)
        if not callable(target):
            raise TypeError(f"entry_point {entry_point!r} is missing or not callable")
    except Exception as exc:
        send(replies, ["error", f"{type(exc).__name__}: {exc}"])
        return

    send(replies, ["ready", isinstance(target, type)])
    instances = []
    while True:
        operation, instance, method, args, kwargs = receive(requests)
        if operation == "finish":
            send(replies, ["finished", None])
            return
        try:
            if operation == "construct":
                value = len(instances)
                instances.append(target(*args, **kwargs))
            elif operation == "method":
                value = getattr(instances[instance], method)(*args, **kwargs)
            else:
                value = target(*args, **kwargs)
            send(replies, ["result", value])
        except ValueError as exc:
            send(replies, ["value_error", str(exc)])
        except Exception as exc:
            send(replies, ["error", f"{type(exc).__name__}: {exc}"])


def _main(cpu_limit: int) -> None:
    import os

    try:
        import resource
    except ImportError:
        pass
    else:
        try:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit))
        except (OSError, ValueError):
            pass

    # Move the transport away from standard IO before loading the candidate.
    # Popen supplies these pipes on both POSIX and Windows.
    with (
        os.fdopen(os.dup(0), "rb") as requests,
        os.fdopen(os.dup(1), "wb") as replies,
        open(os.devnull, "r+b", buffering=0) as devnull,
    ):
        os.dup2(devnull.fileno(), 0)
        os.dup2(devnull.fileno(), 1)
        _restrict_candidate()
        _serve(requests, replies)


if __name__ == "__main__":
    import sys

    cpu_limit = int(sys.argv[1])
    # Drop the worker location and any inherited arguments before loading the
    # candidate so sys.argv leaks no paths from the operator's machine.
    sys.argv.clear()
    _main(cpu_limit)
