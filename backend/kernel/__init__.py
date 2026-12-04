"""Kernel adapters used by Aegis Studio.

The application should depend on this small interface rather than importing
CadQuery directly.  The adapter owns the authoritative B-Rep and produces
both the viewport tessellation and exchange files from that same shape.
"""

from .base import KernelAdapter, KernelError, KernelResult
from .cadquery_occt import CadQueryOCCTAdapter

__all__ = ["KernelAdapter", "KernelError", "KernelResult", "CadQueryOCCTAdapter"]
