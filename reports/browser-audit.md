# Aegis Studio browser and HTTP audit

Date: 2026-10-12  
Frontend: `http://127.0.0.1:4173/index.html`  
Backend: `http://127.0.0.1:8000`  

后续更新：主代理已完成实际浏览器验收，见 [browser-verification.md](browser-verification.md)；本报告下方是当时分代理的静态/HTTP 审查记录。`requestPlan` 超时缺口已经修复为 15 秒客户端超时与 AbortController；最终后端全量为 219/219 通过。

The local service was listening and `/api/health` reported CadQuery 2.8.0 / OCCT 7.9.3.1, B-Rep geometry, document schema 1.0. A browser automation tab was unavailable in this agent session, so browser-only click, keyboard, and canvas assertions remain pending. The HTTP workflow was exercised with [`http-audit.py`](http-audit.py); all 25 cases passed. The complete test suite passed with **214 tests**, and the frontend JavaScript passed `node --check`.

| Area | Result | Evidence |
| --- | --- | --- |
| Health and CORS | PASS | `/api/health` 200, `engine=cadquery-occt`, allowed origin returned |
| Bracket plan/build | PASS | plan, valid one-solid build, STEP/STL exports |
| Flange plan/build | PASS | plan, valid one-solid build, STEP/STL exports |
| Gearbox plan/build | PASS | plan, valid one-solid build, STEP/STL exports |
| Save/open round trip | PASS | build document validates byte-for-byte after JSON round trip |
| Parameter rebuild | PASS | changed dimensions produce a new valid build |
| Diagnostics | PASS | negative, fractional, out-of-bound, flange and shell-invalid inputs return 422 diagnostics |
| Export endpoints | PASS | STEP/STL links return 200 and non-empty payloads; mesh is present in build response |

The browser pass should still verify, in order:

1. Clicking each of the three library buttons marks the matching template active and opens a plan with the expected step count.
2. Executing a plan shows a build-in-progress state and then `OCCT / B-REP`, enables Save, and creates STEP/STL links.
3. Selecting body and feature-tree rows exposes the expected inspector fields. Editing a valid field updates the revision, invalidates old exports, and eventually enables fresh exports.
4. Undo and redo rebuild the previous document and do not allow a stale response to overwrite the latest state.
5. Save downloads a `.aegis.json`; Open validates it and rebuilds the same document.
6. Invalid parameter edits leave the model unchanged and show a diagnostic toast; the local service remains available.

## Code-level audit findings

- **P0 fixed during audit:** `adoptDocument(document)` had a parameter named `document` and called `document.querySelectorAll`, which invoked a method on the CAD JSON object. The call was changed to the browser document API by the parent agent.
- **P2 keyboard behavior fixed during audit:** the global handler now ignores input, select, textarea, and contenteditable elements; Ctrl+Shift+Z invokes redo.
- **P2 document metadata fixed during audit:** `state.documentMeta` now retains tolerance and feature labels across parameter rebuilds, keyed by stable feature UUIDs.
- **P2 request latency limitation:** `requestPlan` has sequence guards but no timeout/AbortController. If a server accepts a request and never replies, the plan button can remain in its checking state indefinitely. Build requests already have a 60-second timeout.
- **P3 diagnostics:** `renderDiagnostics` correctly exposes server diagnostics and the pending state during a build. The UI should still be visually inspected for legibility.

The revised request flow checks `requestSerial` after both the plan request and build request. Parameter changes, undo, new design, and import invalidate pending requests. No stale build/adoption path was found by static review. Plan generation and import validation use `planSerial` to discard old responses.

No core code was modified by this audit. The runnable HTTP audit and its JSON evidence are included for repeatability.
