"""Validate paths as written, before normalization could hide a traversal."""
import re
import stat
from pathlib import Path

_COMPONENT = re.compile(r"[A-Za-z0-9._-][A-Za-z0-9._ -]{0,119}")
_DEVICE = re.compile(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", re.I)


def local_path(root: Path, value: str) -> Path:
    """Resolve a portable project-relative path, allowing missing leaf components."""
    if not isinstance(value, str) or len(value) > 512:
        raise ValueError("expected a relative workspace path")
    parts = value.removeprefix("./").split("/")
    current = root.resolve(strict=True)
    for part in parts:
        if (not _COMPONENT.fullmatch(part) or part.endswith((".", " "))
                or _DEVICE.fullmatch(part.split(".")[0].rstrip())):
            raise ValueError("unsafe path component, traversal or wildcard")
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ValueError("cannot verify path component") from exc
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (not stat.S_ISDIR(info.st_mode)
                    and (not stat.S_ISREG(info.st_mode) or info.st_nlink > 1))):
            raise ValueError("links and special files are not permitted")
    return current


def within(path: Path, boundary: Path) -> bool:
    # Restrictive conditions must also cover aliases on case-insensitive volumes.
    return Path(str(path).casefold()).is_relative_to(str(boundary).casefold())
