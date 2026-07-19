"""核心缓存迁移的可回滚原子文件事务。"""

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.json_store import atomic_write_text


@dataclass(frozen=True, slots=True)
class DirectorySwap:
    """把旧目录归档，并可选安装一个已准备的新目录。"""

    source: Path
    archive: Path
    replacement_files: dict[str, str] | None = None


class AtomicMigrationTransaction:
    """预先准备全部内容，逐项原子替换；失败时恢复旧状态。"""

    def __init__(self, project_root: Path, migration_id: str) -> None:
        self.project_root = project_root.resolve()
        self.stage = self.project_root / ".novel2script" / f"migration-{migration_id}.stage"

    def apply(
        self,
        files: dict[Path, str],
        directories: list[DirectorySwap],
        verify: Callable[[], None] | None = None,
    ) -> None:
        if self.stage.exists():
            raise Novel2ScriptError(f"迁移暂存目录已存在，请先人工核查：{self.stage}")
        self.stage.mkdir(parents=True)
        prepared: list[tuple[Path, Path, Path | None]] = []
        moved: list[tuple[DirectorySwap, bool]] = []
        try:
            prepared = self._prepare_files(files)
            replacements = self._prepare_directories(directories)
            self._validate_destinations(directories)
            for staged, target, _backup in prepared:
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staged, target)
            for swap in directories:
                swap.archive.parent.mkdir(parents=True, exist_ok=True)
                existed = swap.source.exists()
                if existed:
                    os.replace(swap.source, swap.archive)
                moved.append((swap, existed))
                replacement = replacements.get(swap.source)
                if replacement is not None:
                    swap.source.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(replacement, swap.source)
            if verify is not None:
                verify()
        except Exception as error:
            rollback_errors = self._rollback(prepared, moved)
            detail = "；".join(rollback_errors)
            suffix = f"；回滚异常：{detail}" if detail else ""
            raise Novel2ScriptError(f"缓存迁移失败，已尝试恢复原状态{suffix}") from error
        finally:
            self._remove_stage()

    def _prepare_files(
        self,
        files: dict[Path, str],
    ) -> list[tuple[Path, Path, Path | None]]:
        prepared: list[tuple[Path, Path, Path | None]] = []
        payload_root = self.stage / "payloads"
        backup_root = self.stage / "backups"
        for index, (target, content) in enumerate(files.items()):
            resolved = self._inside_project(target)
            if resolved.exists() and not resolved.is_file():
                raise Novel2ScriptError(f"迁移文件目标不是普通文件：{resolved}")
            staged = payload_root / f"{index:03d}.json"
            atomic_write_text(staged, content, newline="")
            backup: Path | None = None
            if resolved.exists():
                backup = backup_root / f"{index:03d}.bak"
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(resolved, backup)
            prepared.append((staged, resolved, backup))
        return prepared

    def _prepare_directories(
        self,
        directories: list[DirectorySwap],
    ) -> dict[Path, Path]:
        replacements: dict[Path, Path] = {}
        for index, swap in enumerate(directories):
            source = self._inside_project(swap.source)
            self._inside_project(swap.archive)
            if source.exists() and not source.is_dir():
                raise Novel2ScriptError(f"迁移目录源不是目录：{source}")
            if swap.replacement_files is None:
                continue
            staged = self.stage / "directories" / f"{index:03d}"
            staged.mkdir(parents=True)
            for relative, content in swap.replacement_files.items():
                path = (staged / relative).resolve()
                try:
                    path.relative_to(staged.resolve())
                except ValueError as error:
                    raise Novel2ScriptError(f"逐场文件名越界：{relative}") from error
                atomic_write_text(path, content, newline="")
            replacements[source] = staged
        return replacements

    def _validate_destinations(self, directories: list[DirectorySwap]) -> None:
        for swap in directories:
            archive = self._inside_project(swap.archive)
            if archive.exists():
                raise Novel2ScriptError(f"迁移归档目录已存在，拒绝覆盖：{archive}")

    def _rollback(
        self,
        prepared: list[tuple[Path, Path, Path | None]],
        moved: list[tuple[DirectorySwap, bool]],
    ) -> list[str]:
        errors: list[str] = []
        for swap, existed in reversed(moved):
            try:
                if swap.replacement_files is not None and swap.source.exists():
                    shutil.rmtree(swap.source)
                if existed and swap.archive.exists():
                    os.replace(swap.archive, swap.source)
            except OSError as error:
                errors.append(f"目录 {swap.source.name}: {error}")
        for _staged, target, backup in reversed(prepared):
            try:
                if backup is None:
                    target.unlink(missing_ok=True)
                elif backup.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(backup, target)
            except OSError as error:
                errors.append(f"文件 {target.name}: {error}")
        return errors

    def _inside_project(self, path: Path) -> Path:
        resolved = path.resolve()
        try:
            resolved.relative_to(self.project_root)
        except ValueError as error:
            raise Novel2ScriptError(f"迁移路径越出项目目录：{path}") from error
        return resolved

    def _remove_stage(self) -> None:
        if not self.stage.exists():
            return
        try:
            self.stage.relative_to(self.project_root / ".novel2script")
        except ValueError:
            return
        shutil.rmtree(self.stage, ignore_errors=True)
