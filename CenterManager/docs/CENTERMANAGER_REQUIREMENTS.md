# CENTERMANAGER — PRODUCT & SYSTEM REQUIREMENTS (CANONICAL INDEX)

**Document ID:** CM-REQ | **Version:** 1.2 | **Updated:** 2026-11-11
**Verified recovery-policy change base:** `main_coursefee` @ `dcb5f33f77524c46d5c2002d975436d7fbbfbffd` (merged Phases 1–5). Resolve current HEAD and packaged EXE SHA before deployment; this document states the *new approved Recovery observability-only behavior*, not proof of Windows UAT.
**Product:** AnTechKids CenterManager — Windows portable desktop; **current product: course-based tuition**.
**Paired document:** [CENTERMANAGER_BUSINESS_WORKFLOWS.md](CENTERMANAGER_BUSINESS_WORKFLOWS.md).

> **READ-FIRST RULE (mandatory for every maintenance / feature / QA task).** Before modifying ANY CenterManager implementation, developer or AI agent MUST read this requirements file and its paired workflows file; identify affected requirement IDs and workflow IDs; examine the cited domain specifications/current source and tests; write an impact/regression checklist; and only then edit. In the PR state whether each contract is preserved or changed intentionally. Never silently change a requirement to fit code. These documents are a **domain-level index and change-control contract**, not a replacement for the detailed approved specifications or actual migration/permission code.

## 0. Evidence, precedence, and interpretation

- **[CONFIRMED]** denotes an approved product decision or behavior directly evidenced in the current source/docs. **[CODE-OBSERVED]** documents implementation that may still contain defects. **[VERIFY]** marks behavior that needs integration/Windows UAT or explicit owner confirmation. **[PROPOSED]** is not permission to change production behavior.
- Priority: (1) explicit current PO decision, (2) approved current domain amendment, (3) approved domain specification, (4) assigned issue/accepted change, (5) architecture contract, (6) source and regression tests. Where two authorities disagree, document the conflict; do not improvise. Follow root `AGENTS.md` and `docs/AI_COLLABORATION_PROTOCOL.md`.
- Accounting `FINANCE_WALLET_V2_DOMAIN_SPEC.md` remains authoritative **except its superseded tuition-per-FinancePeriod sections**. `docs/finance/FINANCE_WALLET_V2_TUITION_BOUNDARY.md` explicitly supersedes those sections. Inspect `services/tuition_policy.py`, `tuition_accrual_service.py`, `outstanding_service.py` for current tuition policy.
- The **source branch** `main_coursefee` and the **private database Git branch** (currently `main`) are independent. No code may infer database schema/product identity or force a database branch from the source branch name. Do not import monthly-tuition migration assumptions from another product/repository.
- The earlier migrations/branch-guard regression after commit `a747672fef350b61e08d3b9f6264d7fe75c2f7cd` caused startup failures; the user confirmed an EXE rebuilt from that SHA worked. The current documentation baseline is later and includes the three narrowly scoped Student/Finance PRs. Before any release, verify packaged EXE source SHA, migration head, and actual encrypted DB compatibility.
- Current docs describe intent/contracts and code-read observations, **not** a proof that every screen, role or machine has passed production UAT. Do not claim CI/EXE acceptance from this document.

## 1. Product scope, actors, architecture

| ID | Requirement / non-negotiable contract | Source owner |
| --- | --- | --- |
| SYS-001 | Windows desktop, packaged portable EXE/ZIP with Python/PySide6 UI; runtime assets/config located by `core/paths.py`, without production data/secrets embedded in release. | `build_release.py`, `core/paths.py` |
| SYS-002 | Workspaces: Home, Student, Class/Teaching, Teacher, Employee, Finance, Administration; shared navigation/events. Each owns its domain; Home/dashboard is a read projection. | `ui/main_window.py`; `ui/*_workspace/*shell.py` |
| SYS-003 | UI calls services; services own orchestration/validation; repositories own queries/mutations via RepositoryProvider; models own persisted shapes. No SQL/transaction/financial formula in UI. | `docs/Bussiness/ARCHITECTURE_V2.md`, `repositories/provider.py` |
| SYS-004 | Roles are capability-based (Admin, Manager, teacher, employee/reception and configurable roles are functional examples; exact entitlements are configured, **not assumed**). Any mutation needs WRITE authority + permission + domain-state guard. UI hiding a button is not an authorization guarantee. | `models/permission.py`, `services/permission_service.py`, permission guards |
| SYS-005 | Personal data of children, parents and employees must be protected. Logs and exports must not leak tokens, passwords, database keys, unredacted Git remotes, or unnecessary sensitive paths. Server answers never contain a stored credential (password or token hash), for any role (BUG-009). | `core/logging.py`, security services |
| SYS-006 | Core business state in encrypted SQLite/SQLCipher; schema via Alembic; attached documents stored as files plus metadata. No schema change without separate migration/backup/test plan. | `database/`, `migrations/`, `docs/DATABASE_DESIGN.md` |
| SYS-007 | History/audit remains interpretable: never silently rewrite old charges, ledger entries, enrollment contracts, archived records or payment provenance. | domain services and audit logs |
| SYS-008 | Finance/accounting aggregates must be complete, not computed from only a displayed page or arbitrary limit. Read operations must not implicitly mutate business data. | finance repositories/services |
| SYS-009 | Avoid speculative hosted coordinator, server, real-time multiwriter database merge or broad architecture refactor in normal maintenance. | configured Git-only policy |

## 2. Git-only collaboration, source of truth, security and lifecycle

| ID | Requirement |
| --- | --- |
| COL-001 | Private **database Git repository MAIN** is the authoritative accepted dataset. A downloaded/validated MAIN is used to materialize the **single active runtime DB**; previous unpublished local files are not alternative authorities. |
| COL-002 | Startup resolves configuration and SQLCipher/DPAPI key, authenticates Git remote identity, fetches/checks current MAIN and constructs runtime before login. Source and DB Git branch names remain independent. |
| COL-003 | Startup must protect unsent local artifacts before authoritative replacement; keep evidence and provide review notice. A historical Recovery case **by itself** is advisory, not an instruction to auto-publish or merge old data. Never discard an unverified local DB/WAL/attachment. |
| COL-004 | When MAIN cannot be authenticated or runtime SQLCipher/schema verified, do not silently treat stale local data as authoritative or grant WRITE. Any offline READ fallback is explicitly read-only, evidence-verified and subject to current platform guards. Security/integrity failures can still prevent safe startup; do not interpret “nonblocking Recovery notice” as license to bypass those gates. |
| COL-005 | Collaboration has READ and controlled WRITE/edit session. One accepted writer at a time via remote ownership/lease/queue/heartbeat; no parallel free-form multi-writer merging. |
| COL-006 | Start Editing verifies ownership, accepted MAIN identity and mutation admission before allowing domain writes. No UI role alone bypasses the lock. |
| COL-007 | Finish Editing atomically completes local transaction/capture checks and publishes via guarded Git/CAS; verify remote acceptance; release WRITE. Failed or uncertain publication retains recovery evidence. Never report unverified success. |
| COL-008 | Recover/review is a **manual reconciliation workflow**: after login, show pending logs without delaying admission. **Đã kiểm tra** acknowledges that case only, suppressing future reminders; **Để lần sau**/close leaves the notice pending for next startup. Neither action changes Git MAIN, tuition, transactions or WRITE rights. No automatic replay or publishing of legacy databases. |
| COL-013 | **[CONFIRMED PO 2026-11-11] Recovery is observability only.** An old `OPEN`/`UNVERIFIED`/invalid receipt, an unreviewed notice, or failure to create/capture/update a Recovery log may **never** by itself deny application startup, login, Start Editing, WRITE mutation or an independently confirmed Finish Editing. Log failures are surfaced to diagnostics and do not falsely report successful evidence capture. Recovery does not grant WRITE either. This supersedes any former `RecoveryRequired` or process-lifetime READ-only latch contract. |
| COL-014 | **[CONFIRMED PO]** Independent permissions, signed SQLCipher/Git artifact and physical schema, accepted exact Git MAIN OID, exclusive verified remote WRITE lease, local mutation lifecycle and Git CAS **must still fail closed**. Old runtime DB/WAL, local Git changes and attachments are preserved for manual review before replacement; Recovery metadata status itself is not the authority. If a required safety backup cannot be captured, preservation/integrity—not Recovery review status—may prevent destructive replacement. |
| COL-015 | Offline READ cache provenance is independent of Recovery: a locally protected, HMAC-authenticated accepted MAIN receipt binds exact DB hashes and accepted commit. It is minted only after independently verified online Git/SQLCipher/schema; stale Recovery `OPEN` does not disqualify an unchanged verified cache. Missing/tampered cache or unavailable key denies offline use (not because a Recovery notice is pending). Offline mode itself never enables WRITE. |
| COL-016 | **Client-server mode only** (`backend.mode=remote`, TECH-101 AD-05, Issue #45): COL-001..015 do not apply. The app signs in to `backend.server_url` (HTTPS; HTTP only for localhost) and runs no Git sync, SQLCipher, Alembic, WRITE lease, poller or Recovery; it neither creates nor opens `center.db`. There is no Start/Finish Editing: each save goes to the server at once and only permissions decide it. Workspaces and file/report/import/export functions the server does not offer yet are locked with “Chưa hỗ trợ ở chế độ server” and never fall back to local data. When the connection or the session is lost, the user sees one message only: the banner or the sign-in dialog of the main window; a screen adds no box of its own and never offers a form that could not be loaded (Issue #47). An open form or dialog whose save fails for such a reason, or because of a server error, additionally shows one line inside itself (never a box): what was not saved, why and what to do next; the entered content stays and the line disappears when the user saves again. If the answer to the save was lost, or the server saved the change but could not send its result (Issue #64), the line says “Chưa chắc đã lưu”, never that nothing was saved (Issue #60). A list that could not be read is empty and says so, with “—” for its totals; it never keeps rows or totals of another filter or period (Issue #65). The default stays `local`, unchanged. |
| COL-017 | **Client-server mode only** (Issue #63): “today”, “now” and every business date default on the server follow the **center’s time zone**, server setting `CM_SERVER_TIMEZONE` (IANA name, default `Asia/Ho_Chi_Minh`), never the zone of the server’s operating system. An unknown name stops the server from starting. Sign-in tokens, sessions and stored row timestamps stay in UTC. Local mode keeps using the computer’s clock. The last sign-in and the end of a sign-in lock are stored in the center’s time in both modes, and a lock lasts exactly its 15 minutes (Issue #67). |
| COL-009 | Runtime credentials/database keys use machine/workstation protected provisioning (DPAPI and encrypted bundle as implemented); tokens never placed in source, docs, generic logs or build artifacts. |
| COL-010 | Git MAIN is data authority, **not** permission to overwrite another editor's work; independent remote OID/CAS and WRITE lease checks remain required. Do not introduce bypass paths from backup/admin/recovery routines. |
| COL-011 | Version numbers have distinct meanings: source release SemVer, runtime publication/version counter, Git commit OID and database Alembic revision. Never use one in place of another. A new client-only check cannot fence an old EXE retaining Git credentials. |
| COL-012 | Windows backup paths, long Vietnamese filenames, file locks, WAL/SHM, interrupted copies and checksum mismatch are release-relevant safety cases. Any backup workaround must preserve verification and originals; no “skip backup to unblock startup” fix. |

**Principal code:** `app.py`, `platform/bootstrap/`, `platform/sync/startup_sync.py`, `platform/synchronization/`, `platform/collaboration/`, `services/write_transaction.py`, `platform/write_recovery.py`. **Workflow:** WF-01 through WF-05 in paired document.

## 3. Student, family and learning profile

| ID | Requirement |
| --- | --- |
| STU-001 | Student has stable ID and human student code (typically `HS...`), names, optional DOB/gender/level/notes and lifecycle status. Parent/contact relationships are kept through Student/Parent services. |
| STU-002 | Student lifecycle distinguishes ACTIVE, ARCHIVED, and deletion/soft-delete. Archive does not erase student history, Enrollment, financial obligations or audit trail; restore/reactivate is explicit. |
| STU-003 | Operational Student List **defaults to ACTIVE**; Student Overview **defaults to ACTIVE**. User can explicitly choose All or Archived. Filter/clear semantics must be visible and consistent; this is a display filter, not a destructive data exclusion. |
| STU-004 | Historical financial/debt, reports and enrollment history must still include archived participants where business semantics require it; “Active default” must never secretly reduce accounting totals. |
| STU-005 | Student List search/filter/sort/pagination is server-backed; filter, count and displayed rows must have the same scope. Navigation to Student Detail preserves exact Student identity. |
| STU-006 | Student Detail includes related enrollments, attendance/learning history, assessments, notes/timeline and finance projections. Operations use owning services/read models rather than duplicate calculations. |
| STU-007 | Import accepts **.xlsx** template with header order: Code, Full Name, Preferred Name, Date of Birth, Gender, Status, Level, Notes. Prevalidate before mutation (headers, required name, code format/duplicates, status, date); present row-level preview/errors and require operator confirmation. No silent bulk overwrite. |
| STU-008 | Import can preserve a supplied valid unique Student code; absent code uses canonical generator. Existing codes are not overwritten; keep explicit duplicate/error report. The import **does not automatically create enrollments, tuition, debt or wallet entries**. [CODE-OBSERVED] Per-row creation may partly succeed after user confirmation if a runtime write fails; atomic all-or-nothing import is **not** promised. |
| STU-009 | Student export modes: **Filtered** (all matching server pages, not only visible page), **All ACTIVE** (excludes archived), and **Selected**. Stable sorting, visible scope, reasonable failure if records change mid-pagination. Excel/CSV uses UTF-8-compatible encoding as applicable. |
| STU-010 | Import/export must require correct permissions; export should work in authorized READ without acquiring WRITE, import requires WRITE and service permission. Avoid exposing student PII through logs or unauthorized paths. |
| STU-011 | Dashboard/Analytics/Overview are projections; totals and attendance are calculated from canonical services, not independently from only the page currently displayed. |
| STU-012 | Parents/guardians are linked records (contact, identity, relationship); avoid treating one parent contact as a unique Student identity or overwriting other students sharing a guardian. |
| STU-013 | [CONFIRMED PO 2026-12-23, D-016] **Client-server mode only:** a user without `finance.view` does not receive collected amounts, debt or prepaid balances from Student/Class screens (timeline details, legacy duplicate totals, transfer balances, class archive preview). A withheld value is shown as “—” or left out, never as 0. Class list price and the agreed Enrollment fee stay visible. A refused refund does not quote the available amount to such a user (Issue #64). The local app is unchanged. |

**Principal code:** `services/student_service.py`, `student_import_service.py`, `student_export_service.py`, `student_overview_service.py`, `repositories/student_repository.py`, `ui/student_workspace/`; **Workflows:** WF-06, WF-07.

## 4. Class, course, Enrollment, Session and teaching

| ID | Requirement |
| --- | --- |
| CLS-001 | Class includes identity/code, lifecycle, course/tuition contract and planned sessions, cadence, assigned teachers and enrolled students. No session/roster mutation on an archived class unless explicitly restored. |
| CLS-002 | Enrollment is a **separate historical contract identity** linking one Student to one Class for a session/date range. Do not identify tuition by Student+Class alone; repeated/withdrawn/rejoined Enrollments remain distinct. |
| CLS-003 | Enrollment start/end session, pricing preview, discount snapshot, effective range and overlapping-contract checks are handled by EnrollmentService. Entry mid-course uses eligible remaining course sessions, not month/FinancePeriod guesswork. |
| CLS-004 | Enrollment statuses/transitions (enroll, withdraw, complete, restore, freeze/resume if allowed) are validated; withdrawal boundary and historical eligibility affect roster and tuition. No arbitrary deletion of paid/owed history. |
| CLS-005 | Class archive requires finance-impact preview/confirmation where implemented; historic enrollments and outstanding debt remain collectible, with separate credit/refund handling. Archived class must not vanish from debt/financial history. |
| CLS-006 | Class teacher assignment and active teacher selection are controlled by Class/Teacher services; class detail links students, session schedule, teacher and attendance. |
| SES-001 | Session belongs to one Class and has session number/date/time/status/title; create/update/cancel/delete use SessionService and permitted state transitions. |
| SES-002 | Session completion and planned/enrollment session boundary determine which sessions can accrue tuition; a canceled session cannot be treated as a completed billable teaching session. |
| SES-003 | [CONFIRMED 2026-11-11] After a successful atomic attendance save for an eligible Scheduled session, ask the operator **separately** whether teaching has actually concluded; default answer is No. Only an explicit Yes under current WRITE and `lesson.update` permission may mark that same Scheduled session Completed through SessionService; verify current lifecycle, active class, and not-future effective date inside the transaction. Declining or failing completion does **not** roll back already committed attendance or create tuition. |
| SES-004 | [CONFIRMED 2026-11-11] Class Schedule shows a read-only, navigable list/marker of past-dated Scheduled sessions whether or not attendance exists; never auto-complete them. Postponed and Cancelled are excluded from overdue Scheduled alerts. Assessment progress and Session lifecycle are distinct columns. |
| SES-005 | [CONFIRMED 2026-11-11] Session Detail prominently displays the current lifecycle state and a standalone **Hoàn thành buổi học** action ABOVE Attendance/Teaching Overview tabs. Scheduled sessions at or before actual/scheduled date show the action, enabled only with live WRITE and not in archived history; READ displays a disabled action and guidance. Completed shows a success status (no action). Cancelled, Postponed and future sessions cannot complete there. Clicking must re-read persisted state, show a warning for any unmarked roster rows (missing attendance can still bill under the existing policy), fail safely if attendance coverage cannot be read, ask confirmation (No default), recheck WRITE and call the SAME `SessionService.complete_scheduled_session()` as the post-Attendance prompt; do not duplicate academic/financial policy. On success update header, banner, attendance read-only state and Class Schedule even if dialog closes via X/Esc. No new schema or automatic mutation. |
| ATT-001 | Attendance is saved per student/session with valid roster based on Enrollment historical coverage, not simply current ACTIVE roster. Bulk per-session saves must preserve atomicity and service authorization. |
| ATT-002 | Attendance statuses (including present, absent, late, excused where supported) and missing-attendance fallback are interpreted by the **versioned BillableSessionPolicy**, not a UI rule. |
| ATT-003 | Attendance corrections on historical sessions obey eligibility, freeze/withdrawal and completed-session rules and must refresh student/class projections and relevant accruals. |
| TEA-001 | Teaching note, progress, assessment and student session feedback are separate domain concepts. Keep UI save/cancel semantics explicit; avoid unreviewed background writes/autosave. |
| TEA-002 | Student assessments/timeline/report generation are related but distinct: primary saved teaching state is authoritative; derived reports/events must not cause a committed write to appear failed merely from best-effort delivery failure. |

**Principal code:** `services/class_service.py`, `enrollment_service.py`, `session_service.py`, `attendance_service.py`, `tuition_policy.py`, `ui/class_workspace/`. **Workflows:** WF-08 through WF-12.

## 5. Course-based tuition, credit and debts — highest-impact domain

| ID | Requirement |
| --- | --- |
| TUI-001 | **This edition is COURSE-BASED**, not monthly or quarterly billing. A separate product/repository holds monthly tuition experiments. No automatic monthly charge schedule or monthly schema migration in this edition. |
| TUI-002 | FinancePeriod is an **accounting / settlement** period; NOT a course duration, Enrollment billing cycle, fee source, or session allocation calendar. Do not reintroduce superseded `Class.fee per FinancePeriod` formulas. |
| TUI-003 | Class course fee and planned sessions determine Enrollment agreed-course-fee snapshot and unit fee for the contract's effective session range; agreed fee override/discount is explicit and validated by EnrollmentService. |
| TUI-004 | Tuition accrual is by eligible **completed, billable sessions** as of cutoff using the Enrollment's stored policy version, with attendance-aware exceptions where configured. Do not charge uncompleted/center-canceled sessions as completed sessions. |
| TUI-005 | Tuition Income is attributable to an **exact Enrollment ID**. Payment date determines accounting FinancePeriod/wallet, while Enrollment ID determines academic tuition paid. These dimensions must not be conflated. |
| TUI-006 | Enrollment balance = accrued eligible tuition minus qualified payments and adjustments under canonical service rules. Distinguish **OWED**, **PREPAID**, **SETTLED**, unresolved/unconfigured pricing; never implicitly net across Students/Enrollments. |
| TUI-007 | Student withdrawal, archived Student/Class, course completion, repeat Enrollment and historical debt collection must preserve original contract/payment lineage. A withdrawn/archived Enrollment may still have collectable debt. |
| TUI-008 | Voided/deleted financial records, refunds, credits, fee amendments and paid advance adjustments must follow domain rules, keep audit/provenance and not silently rewrite historical accrual. |
| TUI-009 | Outstanding has multiple read scopes (open receivables, course balances, period activity); title/scope must clearly distinguish lifetime Enrollment balance from period cash movement. A period-scoped screen must not mislabel lifetime accrued/paid values as that period's new charge. |
| TUI-010 | A missing/unresolvable contract is an exception requiring explicit reconciliation, never assumed zero debt or “paid”. |
| TUI-011 | Any proposed tuition policy change requires impact tests for 8/9/10 monthly calendar sessions (as report periods only), mid-course joining, center cancellation, student absence/makeup, freeze, withdrawal, credits/refunds, cross-period prepayment and legacy contracts; do not implement monthly billing under this requirement. |

**Principal code:** `services/enrollment_service.py`, `tuition_policy.py`, `tuition_accrual_service.py`, `outstanding_service.py`, `income_service.py`, `tuition_adjustment_service.py`. **Workflows:** WF-13 through WF-16.

## 6. FinancePeriod, Income, Expense, Wallet, Settlement, attachments

| ID | Requirement |
| --- | --- |
| FIN-001 | All Finance views share an explicitly selected **canonical FinancePeriod** with exact start/end; selector identity is not merely month/year. Finance Dashboards, Income, Expense and Settlement use consistent period context. |
| FIN-002 | Realized ACTIVE Income and realized COMPLETED Expense belong to one FinancePeriod based on actual posting date and cannot be future-dated. PENDING/personal-advance Expense has a distinct policy. |
| FIN-003 | Canonical wallets are **CASH** and **BANK** for realized flows; normalize permitted aliases through owning services, never guess unknown historical methods. |
| FIN-004 | Finance transaction writes require collaboration WRITE, correct capability and period-not-closed guard. Posted/voided income and realized/pending Expense status have different wallet effects; mutation has audit trail. |
| FIN-005 | Settlement computes full expected balances by Wallet = opening + realized Income − realized Expense (+ explicit authorized adjustments/transfers, where supported), compares to entered actual, drafts/confirms/reopens with capability, reason and audit. CONFIRMED period closes normal realized ledger mutation. |
| FIN-006 | Pending personal expense and company-wallet reimbursement are separate states; no double counting personal advance as company outflow before reimbursement. Editing/reversing reimbursed historical rows must remain controlled. |
| FIN-007 | Finance dashboards, accounting reports, Wallet and Settlement must derive the same realized transaction definitions and complete aggregates; account period selection must not reprice course tuition. |
| FIN-008 | Finance Diagnostics is permission-gated (finance.view as current service contract); flags financial invariants/unknown legacy data. Diagnostics is **read-only** and never silently repairs ledger/DB. |
| FIN-009 | Each voucher is metadata in `finance_attachments` plus immutable PDF/PNG/JPG file in runtime/repository attachment tree; indexed by exact `INCOME` or `EXPENSE` transaction ID. Removing metadata is soft-delete; do not delete historical ledger transaction automatically. |
| FIN-010 | Income and Expense normal CSV export includes transaction identity and voucher count/filenames/SHA256, including multiple vouchers; no absolute local paths, binary data or unsafe spreadsheet formula execution. |
| FIN-011 | Separate ZIP-with-vouchers export contains `transactions.csv` plus real original PDF/image bytes under per-transaction paths. Resolve authorized stored locations, verify SHA256, prevent path traversal and report failure if a required voucher is absent/corrupt; do not claim incomplete ZIP success. |
| FIN-012 | CSV format cannot embed PDF/image bytes. A standalone CSV therefore contains **metadata only**; use ZIP to hand over actual evidence. ZIP export is a read-only action, available to permitted Finance readers without WRITE. |
| FIN-013 | Filtered CSV/ZIP export uses the same transaction scope as the UI (date/period/status/type/sort); downloads must not silently truncate long result sets. |
| FIN-014 | Financial history, archived Class/Student or closed FinancePeriod remains readable/exportable when authorized; historical ledger edits remain restricted. |
| FIN-015 | **Client-server mode only** (Issue #63): every Finance read needs `finance.view`; the period configuration list also needs `finance.period.view`, the settlement preview also needs `finance.settlement.view`. Figures equal local mode to the đồng: amounts are exact decimals, totals cover all matching rows, and a page larger than the server’s limit is refused, never cut. The Income form’s student and class pickers need only `finance.view` and return id, code/name, course and status, never phone, parents or birth date; `student.view`/`class.view` are not granted for them. Without `student.view`, any Finance answer names the student by id, code, full name and status only (Issue #64). |
| FIN-016 | **Client-server mode only** (Issue #64): several users may record money at once. Closing, reopening or saving the draft of a FinancePeriod waits for the entries being saved in it and keeps new ones out, so each entry is either in the confirmed totals or refused because the period is closed. Refund, credit, reimbursement, class transfer and class archive follow the same order, and changing the period configuration waits for all of them. Closing, reopening and configuring periods stay with the administrator; `finance` and `manager` may save the draft. |
| FIN-017 | A repeated submission with the same content after an unknown outcome is the same command: one Income, Expense, refund or credit is saved, also when both arrive at once. The same key with other content is refused. Refund and tuition credit on the student profile keep their key until the outcome is known; changed content is a new command (Issue #64). If the repetition only found the refund or credit of an earlier attempt, the user is told exactly that, not that another one was recorded (Issue #65). |
| FIN-018 | **Client-server mode only** (Issue #65): the Finance workspace opens for `finance.view`; the `finance` role works there without access to Student and Class. Each action follows the permissions of the server; a locked one says why (no permission, period closed, not supported yet). Income, Expense, Outstanding and Diagnostics CSV files equal the local ones byte for byte: the server sends the content, the desktop writes the file where the user chooses, and no path is ever sent. Vouchers and ZIP export stay locked until TECH-110. After a settlement or period change the open page reads itself again. |

**Principal code:** `services/finance_period_service.py`, `income_service.py`, `expense_service.py`, `wallet_service.py`, `financial_settlement_service.py`, `finance_attachment_service.py`, `finance_csv_vouchers.py`, `repositories/finance_attachment_repository.py`, `ui/finance_workspace/`. **Workflows:** WF-17 through WF-22.

## 7. Teacher, Employee, shifts, reports, Admin

| ID | Requirement |
| --- | --- |
| HR-001 | Teacher records, class assignments, details and active/archived identity are managed by teacher/assignment services. Teacher workspace supports dashboard, list, detail and class navigation. |
| HR-002 | Employee workspace includes employee profile, employment state, private docs, expected schedule, attendance/working-time and work registration/review as permitted by role. |
| HR-003 | Self-service employee views may expose own information and authorized updates, but must not grant employee-wide HR administration. Work registrations/approvals require explicit roles and leave audit state. |
| HR-004 | Salary/hours/payment calculations must use their owning schedule/working-time/payroll service rules; avoid treating unapproved hours or planned shifts as paid/approved work. [VERIFY] Exact pay rates and payroll approval rules are configuration/operational decisions and require inspection before implementation. |
| HR-005 | **Client-server mode only** (Issue #66): the server decides who is acting from the sign-in token and the time of a check-in or check-out from the center’s clock (COL-017); a client that sends either is refused. An employee reads and changes only their own hours, schedule and registration, and no answer carries another employee's rows. A planner's draft week needs `schedule.manage`, even for the employee it concerns. Changes to one employee's hours, schedule or registration wait for each other, so a double check-in or an overlapping entry is saved once. The Teacher and Employee workspaces themselves stay locked on the server until TECH-107c (COL-016). The person who accepted a registration is named by id and full name only, whoever asks, unless the caller has `user.manage` (Issue #67). |
| REP-001 | Reports/analytics are read-oriented projections. Student study reports, session notes, assessments, attendance and finance reports must use canonical service data and respect permissions/history. |
| REP-002 | Report generation/export must not write core business state as a side effect of mere READ. Failure in best-effort derived report delivery after verified publish must be reported separately from successful core data publication. |
| ADM-001 | Admin Workspace owns Users, Roles & Permissions, system settings, Git configuration, Audit, System Operations, Diagnostics and Backup/Recovery. Pages have independent capability checks. |
| ADM-002 | Account/role/permission changes use PermissionService and audit; no global implicit Admin grant if custom account lacks a required capability. |
| ADM-003 | Provisioning/admin/backup operations must not bypass schema validation, Git authority, WRITE/CAS, SQLCipher identity, secret protection or Recovery review. |
| ADM-004 | Audit log is historic and permission restricted; timestamps, actor, action and relevant entity IDs are retained according to owning transaction's rules. |
| ADM-005 | **Client-server mode only** (Issue #67): every account and role method, reads included, needs its own permission **and** `user.manage`. Deactivating or deleting an account or resetting its password ends all its sessions at once, sign-ins and renewals in progress included. Nobody deactivates, deletes or demotes the own account, and one active administrator always remains, also when two act at the same moment. An account named in schedules or registrations is not deleted, only deactivated. A temporary password is sent once, to the person who created it, and never reaches a log, the audit or an event. |
| ADM-006 | **Client-server mode only** (Issue #67): the center’s name, address, phone, email, currency and academic year are one shared, audited row on the server, read and changed with `setting.update` under the same validation as local mode; the time zone is shown but belongs to `CM_SERVER_TIMEZONE`. The audit log is read-only, needs `audit.view` and is filtered and paged on the server. Git configuration, Backup & Recovery, System Operations, Diagnostics and the data reset are not reachable over RPC. |

**Principal code:** `ui/teacher_workspace/`, `ui/employee_workspace/`, `ui/admin_workspace/`, Employee/Teacher/Schedule/WorkingTime services, `services/report_service.py`, `models/permission.py`. **Workflows:** WF-23 through WF-28.

## 8. Regression/change-control matrix

| Change area | Must review | Minimum required evidence |
| --- | --- | --- |
| Student filters/import/export | STU-002..010, WF-06/07 | ACTIVE vs ARCHIVED, large page >250, selected vs filtered export, malformed XLSX, duplicate codes, READ/WRITE |
| Class/Enrollment/Session/Attendance | CLS-001..006, SES/ATT, TUI-003..010, WF-08..16 | midcourse join, withdrawal, archive with debt, session cancel, missing attendance, historical roster |
| Course tuition/outstanding | TUI-001..011, FIN-001/004, WF-13..16 | per-Enrollment accrual & paid, refund/credit, old debt, prepaid, cross-period |
| Finance/CSV/ZIP | FIN-001..014, WF-17..22 | closed period, no/one/many vouchers, missing/tampered bytes, path safety, large exports, permissions |
| Employee/teacher/report | HR/REP and WF-11/23..26 | self-role vs manager, registration approval, audit, report read-only |
| Git/Startup/Recovery/DB | COL-001..015, START-001..006, SYS-005..009, WF-01..05/27..28 | Git MAIN exact OID, single writer, independent accepted cache, DPAPI, WAL, crash/restart, manual Reviewed/Skip, SQLCipher |
| Any schema change | SYS-006/007, COL-011, applicable domain spec | copy of encrypted DB; full Alembic lineage; forward migration; rollback & independent Windows EXE |
| Any release | ALL affected IDs | diff review, 3 Windows CI shards, source SHA + packaged migration, real EXE smoke on copy of database, Start/Finish Editing |

## 9. Mandatory developer/AI pre-change protocol

1. Read **this document and `CENTERMANAGER_BUSINESS_WORKFLOWS.md` first**, then `AGENTS.md`, current Issue/PR discussion and the relevant approved specialist domain spec. Never rely on old handovers alone.
2. Record: current HEAD SHA and **source branch**, exact target Git DB repo/branch (separately), package version, feature requirements and workflow IDs, user-visible before/after behavior.
3. Classify change: UI-only, read model/query, service/domain, persistence/migration, collaboration/recovery, credentials, release. Identify unrelated/high-risk boundaries explicitly **out of scope**.
4. Before coding, identify invariants, impacted files, caller chains, permission paths, mutation/READ paths, historical exceptions and tests. Resolve any conflict with source or superseded specs.
5. Create a focused branch/PR from the explicitly verified base SHA; **do not reset user-confirmed working source** to repair a small feature. Avoid speculative schema guards, Alembic stamps, migration lineage guesses and Git DB branch inference.
6. Add targeted tests, run Windows CI, inspect all changed paths, verify no unexpected `migrations/`, `database/`, `platform/sync/`, `write_recovery.py` changes, unless that domain was expressly authorized.
7. For high-impact domains run real EXE UAT on isolated copy of SQLCipher DB; verify login, READ, Start Editing, Finish Editing and subsequent restart.
8. Update these **two files in the same PR** if the accepted requirement/workflow actually changes. Include IDs and state `confirmed`, `code-observed`, `verify` or `proposed`; do not silently rewrite older approved decisions.
9. A PR is complete only after required CI, review, manual acceptance and human authorization. No merging speculative behavior to overcome a failed startup.

## 9A. Startup reliability acceptance contract (2026-11-11, approved hardening scope)

| ID | Requirement | Rejection vs advisory outcome |
| --- | --- | --- |
| START-001 | Exact remote DB Git MAIN OID, SQLCipher key, signed identity/generation and real Alembic physical schema remain mandatory before usable READ. Source `main_coursefee` remains independent from database branch `main`. | **Fail closed** when proof is missing; never trust local unaccepted database. |
| START-002 | Old unsent DB, WAL/SHM/journal, assets or Recovery evidence must survive rejected/uncertain installs and interruption. Backup capture/verification failures before install must not be bypassed. | Abort unsafe replacement, keep originals and pending recovery marker. |
| START-003 | After accepted MAIN DB is installed and sessions refreshed, failure removing **obsolete rollback copies** may be logged and deferred; it does not invalidate the accepted data. Never delete unverified evidence or claim WRITE authorization from cleanup. | Continue verified READ; preserve locked stale backup for later manual cleanup. |
| START-004 | Historical Recovery receipt/notice may not veto startup or WRITE after separately authenticated MAIN. With pending old local edits, verify MAIN schema read-only and preserve old encrypted DB/WAL. Failure of advisory journal writes does not latch READ. WRITE is decided by independent remote lease, accepted Git MAIN, signed artifact, mutation rights and CAS. | Normal READ/WRITE permitted after independent proofs. Wrong key/schema/OID or lost lease still fails closed. |
| START-005 | Frozen EXE migration assets are bundled, release manifest records full source SHA and deterministic migration tree SHA256; a packaging gate rejects mismatched assets, missing Git/EXE or embedded runtime secrets. | Fail packaging before ZIP; this **does not replace** runtime SQLCipher and EXE UAT. |
| START-006 | Release acceptance requires 3 Windows CI shards PASS; clean and existing installation on copied encrypted DB; wrong key/identity, interrupted startup, locked backup, long Vietnamese path, invalid receipt, offline READ; Start/Finish Editing and restart. | **Task stays OPEN** until evidence for each criterion is attached. CI green alone is insufficient. |

**Preservation rule:** the hardening PRs must not modify `migrations/`, database schema/contents, `database/artifact_identity.py`, DB source-of-truth branch, Git CAS/write locking, tuition formulas or archived financial history. Corrections beyond this scope need a separate user-approved architecture decision.

**Cross-reference:** `CENTERMANAGER_BUSINESS_WORKFLOWS.md` WF-01/WF-04/WF-05/WF-28 and its Startup Acceptance Matrix.

## 10. Detailed source references / disputed or non-current rules

- `docs/Bussiness/ARCHITECTURE_V2.md` — approved workspace ownership.
- `docs/finance/FINANCE_WALLET_V2_DOMAIN_SPEC.md` — Wallet/FinancePeriod/Settlement rules; **its tuition-per-period clause is superseded**.
- `docs/finance/FINANCE_WALLET_V2_TUITION_BOUNDARY.md` — approved academic vs accounting boundary.
- `docs/finance/FINANCE_CURRENT_STATE_AUDIT.md` — older source audit, inspect date and supersession before reuse.
- `docs/DATABASE_DESIGN.md`; `migrations/`; `models/` — exact storage schema, not inferred from this summary.
- `docs/Deployment_Docs/200_COLLABORATIVE_ARCHITECTURE.md` — concept-level; current Git-only startup path/source is decisive for exact failure handling.
- `docs/qa/stability/16_EXE_VERSION_FINANCE_PERIOD_STUDENT_TABLE_AUDIT.md` — historical unresolved risks, **not** acceptance that all proposals are deployed.
- Root `PRODUCT_CONTEXT.md` explicitly describes itself as draft and can refer to older `main_repos`; use versioned evidence rather than treating old status as current.
- **Unverified and not promised by this index:** exhaustive employee payroll policy, legal retention periods, old-EXE Git-side revocation, guaranteed all-or-nothing bulk student import, exact performance SLAs, hosted server/coordinator, monthly tuition.
