"""Atomic optimistic design history with last-good geometry snapshots.

Snapshots are in-memory and limited to this process. Document history stores
validated command metadata; persisted undo snapshots are a later-stage concern.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from threading import RLock
from typing import Any, Literal

from .compiler import Compilation, compile_document
from .dependency import CacheVersions, IncrementalPlan, plan_changes
from .diagnostics import ParametricError, diagnostic, fail
from .execution import BuildSnapshot, execute_compilation, runtime_versions
from .model import (DesignDocument, EditCommand, ParametricFeature, TransactionMetadata,
                    copy_feature, document_hash, new_id, object_ids, validate_document)


@dataclass
class Transaction:
    id: str
    baseRevision: int
    candidate: dict[str, Any]
    state: Literal["open", "validated", "executing", "committed", "rolled_back", "failed"] = "open"
    commands: list[EditCommand] = field(default_factory=list)
    validatedDocument: DesignDocument | None = None
    compilation: Compilation | None = None
    plan: IncrementalPlan | None = None
    diagnostics: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class _HistoryEntry:
    transactionId: str
    before: DesignDocument
    after: DesignDocument
    beforeResult: BuildSnapshot
    afterResult: BuildSnapshot
    commands: list[EditCommand]


class TransactionManager:
    def __init__(self, document: DesignDocument | dict, *, versions: CacheVersions | None = None,
                 executor=execute_compilation, history_limit: int = 50):
        if not 1 <= history_limit <= 256:
            raise ValueError("history_limit must be 1..256")
        self._lock = RLock()
        self._versions = versions or runtime_versions()
        self._executor = executor
        self._history_limit = history_limit
        self._document = validate_document(document)
        compilation = compile_document(self._document)
        keys = plan_changes(None, self._document, self._versions).cacheKeys
        self._result = executor(compilation, keys, self._versions).clone()
        self._undo: list[_HistoryEntry] = []
        self._redo: list[_HistoryEntry] = []
        self._transactions: dict[str, Transaction] = {}
        self._known_ids = object_ids(self._document) | set(self._document.retiredIds)

    @property
    def document(self):
        with self._lock:
            return self._document.model_copy(deep=True)

    @property
    def result(self):
        with self._lock:
            return self._result.clone()

    @property
    def can_undo(self):
        with self._lock:
            return bool(self._undo)

    @property
    def can_redo(self):
        with self._lock:
            return bool(self._redo)

    def begin(self) -> str:
        with self._lock:
            tid = new_id()
            self._transactions[tid] = Transaction(tid, self._document.revision, self._document.model_dump(mode="json"))
            return tid

    def _get(self, tid, states=("open", "validated")):
        transaction = self._transactions.get(tid)
        if transaction is None or transaction.state not in states:
            fail("TRANSACTION_STATE", phase="transaction")
        if transaction.baseRevision != self._document.revision:
            fail("TRANSACTION_CONFLICT", phase="transaction")
        return transaction

    def inspect(self, tid) -> dict:
        with self._lock:
            transaction = self._transactions.get(tid)
            if transaction is None:
                fail("TRANSACTION_STATE", phase="transaction")
            return {"id": tid, "state": transaction.state, "baseRevision": transaction.baseRevision,
                    "candidate": copy.deepcopy(transaction.candidate), "diagnostics": copy.deepcopy(transaction.diagnostics),
                    "plan": transaction.plan.as_dict() if transaction.plan else None}

    def apply(self, tid: str, command: EditCommand | dict) -> dict:
        with self._lock:
            transaction = self._get(tid)
            if len(transaction.commands) >= 256:
                fail("TRANSACTION_STATE", phase="transaction")
            try:
                command = EditCommand.model_validate(command.model_dump(mode="json") if isinstance(command, EditCommand) else command)
                candidate = copy.deepcopy(transaction.candidate)
                self._apply_command(candidate, command)
                transaction.candidate = candidate
                transaction.commands.append(command.model_copy(deep=True))
                transaction.validatedDocument = transaction.compilation = transaction.plan = None
                transaction.state = "open"
                return command.model_dump(mode="json")
            except ParametricError:
                raise
            except Exception:
                fail("DOCUMENT_INVALID", phase="transaction")

    def _apply_command(self, raw, cmd: EditCommand):
        def feature():
            found = next((f for f in raw["features"] if f["id"] == cmd.targetId), None)
            if found is None:
                fail("UNKNOWN_INPUT", featureId=cmd.targetId, phase="transaction")
            return found

        def insert(f):
            if len(raw["features"]) >= 64:
                fail("DOCUMENT_INVALID", phase="transaction", field="features")
            if cmd.afterId is None:
                raw["features"].append(f)
            else:
                index = next((i for i, item in enumerate(raw["features"]) if item["id"] == cmd.afterId), None)
                if index is None:
                    fail("UNKNOWN_INPUT", phase="transaction", featureId=cmd.afterId)
                raw["features"].insert(index+1, f)

        if cmd.kind in {"set_parameter", "set_expression"}:
            if cmd.parameter is None or cmd.parameter in raw["readOnlyParameters"]:
                fail("PARAMETER_INVALID", phase="transaction", field="parameters")
            if cmd.kind == "set_parameter":
                if cmd.parameter not in raw["parameters"] or cmd.parameter in raw["parameterExpressions"]:
                    fail("PARAMETER_INVALID", phase="transaction", field="parameters")
                raw["parameters"][cmd.parameter] = cmd.value
            else:
                if cmd.parameter in raw["parameters"]:
                    fail("PARAMETER_INVALID", phase="transaction", field="parameterExpressions")
                raw["parameterExpressions"][cmd.parameter] = copy.deepcopy(cmd.value)
        elif cmd.kind == "rename_feature":
            feature()["name"] = cmd.value
        elif cmd.kind == "update_feature":
            if not isinstance(cmd.value, dict) or set(cmd.value)-{"params", "inputFeatureIds", "inputSketchIds", "inputReferenceIds"}:
                fail("DOCUMENT_INVALID", phase="transaction", featureId=cmd.targetId)
            feature().update(copy.deepcopy(cmd.value))
        elif cmd.kind == "add_feature":
            if cmd.feature is None:
                fail("DOCUMENT_INVALID", phase="transaction")
            insert(cmd.feature.model_dump(mode="json"))
        elif cmd.kind == "delete_feature":
            raw["features"].remove(feature())
        elif cmd.kind == "copy_feature":
            copied = copy_feature(ParametricFeature.model_validate(feature()))
            cmd.createdId = copied.id
            # A copied feature owns distinct references; external sources keep their IDs.
            for rid in list(copied.inputReferenceIds):
                ref = next((r for r in raw["references"] if r["id"] == rid), None)
                if ref is None:
                    fail("UNKNOWN_REFERENCE", phase="transaction", referenceId=rid)
                new_ref = copy.deepcopy(ref)
                new_ref.update(id=new_id(), ownerFeatureId=copied.id)
                raw["references"].append(new_ref)
                copied.inputReferenceIds[copied.inputReferenceIds.index(rid)] = new_ref["id"]
            insert(copied.model_dump(mode="json"))
        elif cmd.kind == "move_feature":
            item = feature()
            if cmd.afterId == cmd.targetId:
                fail("DOCUMENT_INVALID", phase="transaction", field="afterId")
            raw["features"].remove(item)
            insert(item)
        elif cmd.kind == "set_suppressed":
            if not isinstance(cmd.value, bool):
                fail("DOCUMENT_INVALID", phase="transaction", field="suppressed")
            feature()["suppressed"] = cmd.value
        elif cmd.kind == "set_output":
            raw["outputFeatureId"] = feature()["id"]
        elif cmd.kind in {"put_sketch", "put_reference"}:
            item = cmd.sketch if cmd.kind == "put_sketch" else cmd.reference
            key = "sketches" if cmd.kind == "put_sketch" else "references"
            if item is None:
                fail("DOCUMENT_INVALID", phase="transaction")
            existing = next((i for i, old in enumerate(raw[key]) if old["id"] == item.id), None)
            if existing is None:
                raw[key].append(item.model_dump(mode="json"))
            else:
                raw[key][existing] = item.model_dump(mode="json")
        elif cmd.kind in {"delete_sketch", "delete_reference"}:
            key = "sketches" if cmd.kind == "delete_sketch" else "references"
            item = next((s for s in raw[key] if s["id"] == cmd.targetId), None)
            if item is None:
                fail("DOCUMENT_INVALID", phase="transaction", field=key)
            raw[key].remove(item)

    def validate(self, tid: str) -> dict:
        with self._lock:
            transaction = self._get(tid)
            try:
                current_ids = object_ids(self._document)
                raw = copy.deepcopy(transaction.candidate)
                candidate = validate_document(raw)
                new_ids = object_ids(candidate)-current_ids
                if new_ids & self._known_ids:
                    fail("ID_REUSED", phase="transaction", field="id")
                candidate.retiredIds = sorted(self._known_ids-object_ids(candidate))
                candidate = validate_document(candidate)
                compilation = compile_document(candidate)
                plan = plan_changes(self._document, candidate, self._versions, previousVersions=self._result.versions)
                transaction.validatedDocument, transaction.compilation, transaction.plan = candidate, compilation, plan
                transaction.state = "validated"
                transaction.diagnostics = []
                return {"valid": True, "plan": plan.as_dict()}
            except ParametricError as error:
                transaction.state = "open"
                transaction.diagnostics = [error.as_dict()]
                raise

    def commit(self, tid: str) -> DesignDocument:
        # Validate under lock, execute outside lock, then compare revision again.
        # Parallel edits cannot publish a stale geometry snapshot over a newer one.
        with self._lock:
            transaction = self._get(tid)
            self.validate(tid)
            candidate = transaction.validatedDocument.model_copy(deep=True)
            compilation = transaction.compilation
            keys = dict(transaction.plan.cacheKeys)
            base_revision = transaction.baseRevision
            transaction.state = "executing"
        try:
            result = self._executor(compilation, keys, self._versions).clone()
        except Exception as error:
            with self._lock:
                if transaction.state == "executing":
                    transaction.state = "failed"
                    public_error = error if isinstance(error, ParametricError) else ParametricError("TRANSACTION_FAILED", phase="transaction")
                    transaction.diagnostics = [public_error.as_dict()]
            if isinstance(error, ParametricError):
                raise
            fail("TRANSACTION_FAILED", phase="transaction")
        with self._lock:
            if transaction.state != "executing" or self._document.revision != base_revision:
                if transaction.state != "rolled_back":
                    transaction.state = "failed"
                transaction.diagnostics = [diagnostic("TRANSACTION_CONFLICT", phase="transaction").model_dump(mode="json")]
                fail("TRANSACTION_CONFLICT", phase="transaction")
            before = self._document.model_copy(deep=True)
            candidate.revision = before.revision+1
            event = TransactionMetadata(id=tid, event="commit", baseRevision=before.revision, revision=candidate.revision,
                beforeHash=document_hash(before), afterHash=document_hash(candidate), commands=copy.deepcopy(transaction.commands))
            candidate.history = (copy.deepcopy(before.history)+[event])[-256:]
            candidate = validate_document(candidate)
            entry = _HistoryEntry(tid, before, candidate.model_copy(deep=True), self._result, result, copy.deepcopy(transaction.commands))
            self._undo.append(entry)
            self._undo = self._undo[-self._history_limit:]
            self._redo.clear()
            self._known_ids |= object_ids(candidate)
            self._document, self._result = candidate, result
            transaction.state = "committed"
            return self.document

    def rollback(self, tid: str):
        with self._lock:
            transaction = self._transactions.get(tid)
            if transaction is None or transaction.state in {"committed", "rolled_back"}:
                fail("TRANSACTION_STATE", phase="transaction")
            transaction.state = "rolled_back"
            transaction.validatedDocument = transaction.compilation = transaction.plan = None

    def _restore(self, kind: Literal["undo", "redo"]):
        with self._lock:
            source = self._undo if kind == "undo" else self._redo
            if not source:
                fail("HISTORY_EMPTY", phase="transaction")
            entry = source[-1]
            restored = (entry.before if kind == "undo" else entry.after).model_copy(deep=True)
            result = (entry.beforeResult if kind == "undo" else entry.afterResult).clone()
            before = self._document
            restored.revision = before.revision+1
            restored.retiredIds = sorted(self._known_ids-object_ids(restored))
            event = TransactionMetadata(event=kind, targetTransactionId=entry.transactionId, baseRevision=before.revision,
                revision=restored.revision, beforeHash=document_hash(before), afterHash=document_hash(restored))
            restored.history = (copy.deepcopy(before.history)+[event])[-256:]
            restored = validate_document(restored)
            source.pop()
            (self._redo if kind == "undo" else self._undo).append(entry)
            self._document, self._result = restored, result
            return self.document

    def undo(self):
        return self._restore("undo")

    def redo(self):
        return self._restore("redo")
