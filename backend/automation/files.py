from __future__ import annotations

import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .security import AutomationSecurityError, validate_safe_path

SUPPORTED_TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".json",
        ".csv",
        ".tsv",
        ".log",
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".yaml",
        ".yml",
        ".ini",
        ".cfg",
        ".toml",
        ".xml",
        ".html",
        ".css",
        ".sql",
    }
)


class FileOperationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _stat_entry(path: Path) -> dict[str, Any]:
    st = path.stat()
    is_dir = path.is_dir()
    return {
        "name": path.name,
        "path": str(path),
        "is_dir": is_dir,
        "extension": "" if is_dir else path.suffix.lower(),
        "size_bytes": 0 if is_dir else int(st.st_size),
        "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
    }


class FileManagerService:
    """
    Safe, bounded local file & folder automation service with strict path confinement,
    overwrite protection, locked/missing file error handling, and supported text-format reading.
    """

    def __init__(
        self,
        *,
        extra_protected_dirs: Optional[list[Path]] = None,
        opener_fn: Optional[Any] = None,
    ) -> None:
        self._extra_protected_dirs = extra_protected_dirs or []
        self._opener_fn = opener_fn

    def _safe_path(
        self,
        raw_path: str,
        *,
        allowed_roots: Optional[list[str]] = None,
        allow_system_read: bool = False,
    ) -> Path:
        try:
            return validate_safe_path(
                raw_path,
                allowed_roots=allowed_roots,
                extra_protected_dirs=self._extra_protected_dirs,
            )
        except AutomationSecurityError as exc:
            raise FileOperationError(exc.code, exc.message) from exc

    def list_directory(
        self,
        raw_path: str,
        *,
        allowed_roots: Optional[list[str]] = None,
        include_hidden: bool = False,
    ) -> dict[str, Any]:
        p = self._safe_path(raw_path, allowed_roots=allowed_roots)
        if not p.exists() or not p.is_dir():
            raise FileOperationError("directory_not_found", f"Directory '{raw_path}' does not exist or is not a directory.")

        entries: list[dict[str, Any]] = []
        try:
            for child in p.iterdir():
                if not include_hidden and child.name.startswith("."):
                    continue
                try:
                    entries.append(_stat_entry(child))
                except (PermissionError, OSError):
                    continue
        except PermissionError as exc:
            raise FileOperationError("permission_denied", f"Permission denied listing directory '{raw_path}': {exc}") from exc

        entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
        return {
            "path": str(p),
            "count": len(entries),
            "entries": entries,
        }

    def search_files(
        self,
        root_path: str,
        query: str,
        *,
        allowed_roots: Optional[list[str]] = None,
        extension: Optional[str] = None,
        max_depth: int = 4,
    ) -> dict[str, Any]:
        root = self._safe_path(root_path, allowed_roots=allowed_roots)
        if not root.exists() or not root.is_dir():
            raise FileOperationError("directory_not_found", f"Root search path '{root_path}' does not exist.")

        q = (query or "").strip().lower()
        ext = (extension or "").strip().lower()
        if ext and not ext.startswith("."):
            ext = f".{ext}"

        matches: list[dict[str, Any]] = []
        root_depth = len(root.parts)

        for dirpath, dirnames, filenames in os.walk(str(root)):
            try:
                curr_path = Path(dirpath)
                if len(curr_path.parts) - root_depth > max_depth:
                    dirnames.clear()
                    continue
                for fname in filenames + dirnames:
                    if q and q not in fname.lower():
                        continue
                    full_p = curr_path / fname
                    if ext and full_p.is_file() and full_p.suffix.lower() != ext:
                        continue
                    try:
                        matches.append(_stat_entry(full_p))
                    except (PermissionError, OSError):
                        continue
                    if len(matches) >= 200:
                        break
            except (PermissionError, OSError):
                continue
            if len(matches) >= 200:
                break

        return {
            "root": str(root),
            "query": query,
            "count": len(matches),
            "matches": matches,
        }

    def read_text_file(
        self,
        raw_path: str,
        *,
        allowed_roots: Optional[list[str]] = None,
        max_chars: int = 15000,
    ) -> dict[str, Any]:
        p = self._safe_path(raw_path, allowed_roots=allowed_roots)
        if not p.exists() or not p.is_file():
            raise FileOperationError("file_not_found", f"File '{raw_path}' does not exist or is not a file.")

        if p.suffix.lower() not in SUPPORTED_TEXT_EXTENSIONS:
            raise FileOperationError(
                "unsupported_file_format",
                f"File extension '{p.suffix}' is not supported for text reading (supported: {', '.join(sorted(SUPPORTED_TEXT_EXTENSIONS))}).",
            )

        try:
            size = p.stat().st_size
            if size > 2 * 1024 * 1024:
                raise FileOperationError("file_too_large", "File exceeds 2MB limit for text reading.")
            content = p.read_text(encoding="utf-8", errors="replace")
            truncated = len(content) > max_chars
            if truncated:
                content = content[:max_chars]
            return {
                "path": str(p),
                "size_bytes": size,
                "truncated": truncated,
                "content": content,
            }
        except Exception as exc:
            if isinstance(exc, FileOperationError):
                raise exc
            raise FileOperationError("read_failed", f"Failed to read file '{raw_path}': {exc}") from exc

    def create_folder(
        self,
        raw_path: str,
        *,
        allowed_roots: Optional[list[str]] = None,
        exist_ok: bool = False,
    ) -> dict[str, Any]:
        p = self._safe_path(raw_path, allowed_roots=allowed_roots)
        try:
            p.mkdir(parents=True, exist_ok=exist_ok)
            return {"path": str(p), "created": True}
        except FileExistsError as exc:
            raise FileOperationError("folder_already_exists", f"Folder '{raw_path}' already exists.") from exc
        except Exception as exc:
            raise FileOperationError("create_folder_failed", f"Failed to create folder '{raw_path}': {exc}") from exc

    def create_text_file(
        self,
        raw_path: str,
        content: str,
        *,
        allowed_roots: Optional[list[str]] = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        p = self._safe_path(raw_path, allowed_roots=allowed_roots)
        if p.exists() and not overwrite:
            raise FileOperationError(
                "file_already_exists",
                f"File '{raw_path}' already exists. Pass overwrite=True to replace it.",
            )
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content or "", encoding="utf-8")
            return {"path": str(p), "bytes_written": len((content or "").encode("utf-8")), "overwritten": overwrite}
        except Exception as exc:
            raise FileOperationError("write_file_failed", f"Failed to write file '{raw_path}': {exc}") from exc

    def rename_path(
        self,
        src_path: str,
        new_name: str,
        *,
        allowed_roots: Optional[list[str]] = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        src = self._safe_path(src_path, allowed_roots=allowed_roots)
        if not src.exists():
            raise FileOperationError("path_not_found", f"Source path '{src_path}' does not exist.")
        clean_name = (new_name or "").strip()
        if not clean_name or "/" in clean_name or "\\" in clean_name:
            raise FileOperationError("invalid_new_name", "New name must be a valid file or folder name without path separators.")

        dst = src.parent / clean_name
        # Validate dst path confinement
        self._safe_path(str(dst), allowed_roots=allowed_roots)

        if dst.exists() and not overwrite:
            raise FileOperationError("destination_exists", f"Destination path '{dst}' already exists.")
        try:
            if dst.exists() and overwrite:
                if dst.is_dir():
                    shutil.rmtree(dst)
                else:
                    dst.unlink()
            src.rename(dst)
            return {"old_path": str(src), "new_path": str(dst)}
        except Exception as exc:
            raise FileOperationError("rename_failed", f"Failed to rename path: {exc}") from exc

    def copy_path(
        self,
        src_path: str,
        dst_path: str,
        *,
        allowed_roots: Optional[list[str]] = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        src = self._safe_path(src_path, allowed_roots=allowed_roots)
        dst = self._safe_path(dst_path, allowed_roots=allowed_roots)
        if not src.exists():
            raise FileOperationError("path_not_found", f"Source path '{src_path}' does not exist.")
        if dst.exists() and not overwrite:
            raise FileOperationError("destination_exists", f"Destination path '{dst_path}' already exists.")
        try:
            if dst.exists() and overwrite:
                if dst.is_dir():
                    shutil.rmtree(dst)
                else:
                    dst.unlink()
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            return {"src_path": str(src), "dst_path": str(dst)}
        except Exception as exc:
            raise FileOperationError("copy_failed", f"Failed to copy path: {exc}") from exc

    def move_path(
        self,
        src_path: str,
        dst_path: str,
        *,
        allowed_roots: Optional[list[str]] = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        src = self._safe_path(src_path, allowed_roots=allowed_roots)
        dst = self._safe_path(dst_path, allowed_roots=allowed_roots)
        if not src.exists():
            raise FileOperationError("path_not_found", f"Source path '{src_path}' does not exist.")
        if dst.exists() and not overwrite:
            raise FileOperationError("destination_exists", f"Destination path '{dst_path}' already exists.")
        try:
            if dst.exists() and overwrite:
                if dst.is_dir():
                    shutil.rmtree(dst)
                else:
                    dst.unlink()
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            return {"src_path": str(src), "dst_path": str(dst)}
        except Exception as exc:
            raise FileOperationError("move_failed", f"Failed to move path: {exc}") from exc

    def delete_path(
        self,
        raw_path: str,
        *,
        allowed_roots: Optional[list[str]] = None,
        recursive: bool = False,
    ) -> dict[str, Any]:
        p = self._safe_path(raw_path, allowed_roots=allowed_roots)
        if not p.exists():
            raise FileOperationError("path_not_found", f"Path '{raw_path}' does not exist.")
        try:
            if p.is_dir():
                if not recursive:
                    try:
                        p.rmdir()
                    except OSError as exc:
                        raise FileOperationError(
                            "directory_not_empty",
                            f"Directory '{raw_path}' is not empty. Pass recursive=True to delete recursively.",
                        ) from exc
                else:
                    shutil.rmtree(p)
            else:
                p.unlink()
            return {"path": str(p), "deleted": True}
        except Exception as exc:
            if isinstance(exc, FileOperationError):
                raise exc
            raise FileOperationError("delete_failed", f"Failed to delete path '{raw_path}': {exc}") from exc

    def open_path(
        self,
        raw_path: str,
        *,
        allowed_roots: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        p = self._safe_path(raw_path, allowed_roots=allowed_roots)
        if not p.exists():
            raise FileOperationError("path_not_found", f"Path '{raw_path}' does not exist.")
        try:
            if self._opener_fn is not None:
                self._opener_fn(str(p))
            elif sys.platform == "win32":
                os.startfile(str(p))
            elif sys.platform == "darwin":
                import subprocess

                subprocess.run(["open", str(p)], check=True)
            else:
                import subprocess

                subprocess.run(["xdg-open", str(p)], check=True)
            return {"path": str(p), "opened": True}
        except Exception as exc:
            raise FileOperationError("open_failed", f"Failed to open path '{raw_path}': {exc}") from exc
