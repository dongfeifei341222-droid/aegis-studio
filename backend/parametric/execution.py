"""In-process bridge for atomic design transactions; no exports before commit."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..engine import _kernel_lock, adapter
from ..generative_engine import execute_graph
from ..kernel.base import KernelError
from .compiler import Compilation, compile_document
from .dependency import CacheVersions, plan_changes
from .diagnostics import ParametricError, fail
from .model import DesignDocument


def runtime_versions() -> CacheVersions:
    return CacheVersions(kernel=adapter.versions)


@dataclass
class BuildSnapshot:
    """Snapshot owns a private shape copy. Not a cross-process cache/worker value."""
    shape: Any
    stats: dict[str, Any]
    featureStates: list[dict[str, Any]]
    cacheKeys: dict[str, str]
    versions: CacheVersions

    def clone(self):
        import copy
        with _kernel_lock:
            return BuildSnapshot(self.shape.copy(), copy.deepcopy(self.stats), copy.deepcopy(self.featureStates),
                                 dict(self.cacheKeys), copy.deepcopy(self.versions))


def execute_compilation(compilation: Compilation, keys: dict[str, str], versions: CacheVersions) -> BuildSnapshot:
    contexts = {node: keys[source] for node, source in compilation.sourceFeatureIds.items()}
    try:
        with _kernel_lock:
            shape, states = execute_graph(compilation.document, cache_context=contexts)
            stats = adapter.validate(shape)
            if not stats["valid"] or stats["solidCount"] != 1 or stats["volumeMm3"] <= 0:
                fail("FINAL_SOLID_INVALID", featureId=compilation.sourceFeatureIds[compilation.document.outputId], phase="execute", operation="validate")
            result_states = []
            for state in states:
                # Public identity always refers to the persistent feature.
                result_states.append({**state, "id": compilation.sourceFeatureIds[state["id"]],
                    "featureId": compilation.sourceFeatureIds[state["id"]], "executionNodeId": state["id"],
                    "sourceFeatureId": compilation.sourceFeatureIds[state["id"]]})
            return BuildSnapshot(shape.copy(), stats, result_states, dict(keys), versions)
    except ParametricError:
        raise
    except KernelError as error:
        fail(error.code, featureId=compilation.sourceFeatureIds.get(error.featureId), operation=error.operation or "build", phase="execute")
    except Exception:
        fail("EXECUTION_FAILED", phase="execute", operation="build")


def build_document(value: DesignDocument | dict, *, versions: CacheVersions | None = None) -> BuildSnapshot:
    compilation = compile_document(value)
    from .model import validate_document
    doc = validate_document(value)
    versions = versions or runtime_versions()
    plan = plan_changes(None, doc, versions)
    return execute_compilation(compilation, plan.cacheKeys, versions)
