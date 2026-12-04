"""Stable interface between the document service and a geometry kernel."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


class KernelError(RuntimeError):
    """A recoverable, user-facing geometry error.

    ``featureId`` and ``operation`` are kept on the exception so an API layer
    can point at the failed feature without parsing an exception string.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        featureId: str | None = None,
        operation: str | None = None,
        suggestion: str | None = None,
        featureStates: list[dict[str, Any]] | None = None,
    ) -> None:
        self.code = code
        self.featureId = featureId
        self.operation = operation
        self.message = message
        self.suggestion = suggestion or "检查该特征参数并重试"
        self.featureStates = featureStates or []
        super().__init__(message)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "featureId": self.featureId,
            "operation": self.operation,
            "message": self.message,
            "suggestion": self.suggestion,
        }


@dataclass(slots=True)
class KernelResult:
    """Result of building a feature plan.

    ``shape`` is deliberately typed as ``Any``: it is an OCCT-backed
    CadQuery Shape in the current adapter and a future adapter may use a
    different B-Rep wrapper.  It remains the single source for all outputs.
    """

    shape: Any
    featureStates: list[dict[str, Any]] = field(default_factory=list)
    diagnostics: list[dict[str, Any]] = field(default_factory=list)


class KernelAdapter(ABC):
    """Geometry-kernel contract used by the build service."""

    @property
    @abstractmethod
    def available(self) -> bool:
        """Whether the native geometry runtime is loaded."""

    @property
    @abstractmethod
    def versions(self) -> dict[str, str | None]:
        """Runtime versions suitable for ``/api/health`` and diagnostics."""

    @abstractmethod
    def build(
        self,
        template: str,
        model: dict[str, Any],
        actions: Iterable[Any] | None = None,
    ) -> KernelResult:
        """Create one authoritative B-Rep from a template and parameters."""

    @abstractmethod
    def validate(self, shape: Any) -> dict[str, Any]:
        """Return validity, solids, volume and CAD-coordinate bounds."""

    @abstractmethod
    def tessellate(self, shape: Any) -> dict[str, Any]:
        """Create a viewport mesh from the exact B-Rep passed in."""

    @abstractmethod
    def export(self, shape: Any, path: str | Path, format: str) -> Path:
        """Export the exact B-Rep as an explicitly requested exchange format."""
