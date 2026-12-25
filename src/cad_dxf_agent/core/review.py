"""Shared limits and refusal types for local drawing review operations."""

from collections.abc import Callable
from functools import wraps
from pathlib import Path
from stat import S_ISREG
from typing import Literal, ParamSpec, TypeVar

from ezdxf.lldxf.const import DXFError
from pydantic import BaseModel, ConfigDict, ValidationError

Reason = Literal[
    "invalid", "limit", "unavailable", "sheet", "mixed", "changed", "drawing_set", "before", "after"
]
MAX_EVIDENCE = 25 * 1024 * 1024
MAX_SOURCE = 512 * 1024 * 1024


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class ReviewError(ValueError):
    """The reason is stable across adapters. Detail may contain local paths."""

    def __init__(self, reason: Reason, detail: str):
        self.reason = reason
        super().__init__(detail)


def check_files(*paths: Path | None, limit: int = MAX_EVIDENCE) -> None:
    for path in paths:
        if path is None:
            continue
        info = path.stat()
        if not S_ISREG(info.st_mode) or info.st_size > limit:
            raise ReviewError("limit", f"Choose a regular file of at most {limit} bytes.")


_P = ParamSpec("_P")
_T = TypeVar("_T")


def operation(fn: Callable[_P, _T]) -> Callable[_P, _T]:
    """Keep programming errors distinguishable from expected input failures."""

    @wraps(fn)
    def run(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        try:
            return fn(*args, **kwargs)
        except ReviewError:
            raise
        except ValidationError as exc:
            issue = exc.errors(include_input=False)[0]
            field = ".".join(map(str, issue["loc"]))
            message = issue["msg"]
            raise ReviewError("invalid", f"{field}: {message}" if field else message) from exc
        except ImportError as exc:
            raise ReviewError("unavailable", str(exc)) from exc
        except (ValueError, OSError, DXFError, ArithmeticError, RecursionError) as exc:
            raise ReviewError("invalid", str(exc)) from exc

    return run
