"""跨进程项目写锁，保护需要“读取－修改－写回”的复合操作。"""

import importlib
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Protocol, cast

from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.project import ProjectContext

_LOCAL_LOCKS: dict[Path, threading.RLock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()
_HELD = threading.local()


class _FcntlModule(Protocol):
    LOCK_EX: int
    LOCK_NB: int
    LOCK_UN: int

    def flock(self, file_descriptor: int, operation: int) -> None: ...


@contextmanager
def project_write_lock(
    context: ProjectContext,
    timeout_seconds: float = 30,
) -> Iterator[None]:
    """获取项目级可重入写锁；进程异常退出时由操作系统自动释放。"""

    path = (context.paths.runtime / "write.lock").resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCAL_LOCKS_GUARD:
        local_lock = _LOCAL_LOCKS.setdefault(path, threading.RLock())
    with local_lock:
        held: set[Path] = getattr(_HELD, "paths", set())
        if path in held:
            yield
            return
        held.add(path)
        _HELD.paths = held
        try:
            with path.open("a+b") as stream:
                _ensure_lock_byte(stream)
                _acquire_os_lock(stream, path, timeout_seconds)
                try:
                    yield
                finally:
                    _release_os_lock(stream)
        finally:
            held.remove(path)


def _ensure_lock_byte(stream: BinaryIO) -> None:
    stream.seek(0, os.SEEK_END)
    if stream.tell() == 0:
        stream.write(b"0")
        stream.flush()
    stream.seek(0)


def _acquire_os_lock(stream: BinaryIO, path: Path, timeout_seconds: float) -> None:
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl = _load_fcntl()
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as error:
            if time.monotonic() >= deadline:
                raise Novel2ScriptError(
                    f"项目正被另一个写入任务占用：{path.parent.parent}"
                ) from error
            time.sleep(0.05)


def _release_os_lock(stream: BinaryIO) -> None:
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl = _load_fcntl()
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _load_fcntl() -> _FcntlModule:
    """仅在 POSIX 分支动态加载，避免 Windows 类型环境解析不存在的属性。"""

    return cast(_FcntlModule, importlib.import_module("fcntl"))
