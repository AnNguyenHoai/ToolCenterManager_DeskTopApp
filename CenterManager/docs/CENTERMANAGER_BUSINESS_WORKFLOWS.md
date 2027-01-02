# CENTERMANAGER — END-TO-END BUSINESS WORKFLOWS (READ FIRST)

**Document ID:** CM-WF | **Version:** 1.2 | **Updated:** 2026-11-11
**Verified base for Recovery policy change:** `main_coursefee` @ `dcb5f33f77524c46d5c2002d975436d7fbbfbffd` (merged hardening phases). Read this approved contract against the final tested EXE SHA; implementation remains subject to Windows SQLCipher acceptance.
**Paired authoritative index:** [CENTERMANAGER_REQUIREMENTS.md](CENTERMANAGER_REQUIREMENTS.md).

> **MANDATORY:** Before changing a feature, read **both documents**, locate its `WF-xx` flow and `CM-REQ` requirement IDs, follow the implementation links and tests, then record how normal, historical, permission and failure paths will behave. This describes the **course-based** CenterManager tool. The monthly-tuition product exists separately and is NOT this release.

## How to read this file

Every workflow records **actor/trigger → prerequisites → steps → accepted output → exceptions/invariants → code entry points**. Steps are business contracts at a stable level; actual UI wording, service signatures and schema constraints must be verified at the source HEAD before modifying them. `[VERIFY]` means the flow or edge case needs a real Windows/SQLCipher UAT rather than assumed proof. Terms:
- **Source branch** = program code (for this edition `main_coursefee`).
- **Git DB MAIN** = private authoritative data repository's configured branch (currently `main`).
- **Runtime DB** = currently active local SQLCipher database materialized from accepted Git MAIN.
- **READ** = browse authorized information, no business mutation.
- **WRITE/Edit session** = exclusive remotely verified editing authority; still requires domain capabilities.
- **Recovery evidence** = historical local changes and diagnostic files for human review; **never a second automatic source of truth**.
- **FinancePeriod** = accounting/Settlement range, not course/session pricing period.
- **Enrollment** = one student's particular tuition and teaching contract in a class, with its own ID, snapshot and session eligibility.

## Platform & lifecycle

### WF-01 — Startup, authentication and authoritative DB

**Actors:** Windows user; platform bootstrap. **Requires:** authorized provisioning/configuration, Git identity/credentials, SQLCipher key and a verifiable dataset. **Requirements:** SYS-001/005/006; COL-001..004/009/011/012.

1. Launch packaged EXE; load paths, logging, config, source/version/package identity.
2. Resolve Git DB repository identity and configured data branch **independently of source branch**; authenticate and fetch remote Git MAIN.
3. Verify accepted remote OID, repository identity, database artifacts, SQLCipher/metadata and migration/schema compatibility for this build.
4. Handle any old runtime DB/WAL/attachments and Recovery notice according to the verified-protection policy; install accepted MAIN into the single active runtime, without merging old unaccepted data.
5. Open domain session and present user login; check credentials and enforce permitted navigation. Initial application mode is READ.
6. After independently authenticating Git MAIN and SQLCipher/schema, allow login even if a prior force-close left an OPEN/UNVERIFIED journal or a Recovery log fails. On a review-startup, use **read-only Alembic schema verification** to avoid migrating a historical OPEN journal. Neither Reviewed nor Skip is required for Start Editing. Notify the user after login without giving historical records any WRITE authority.

**Client-server mode (COL-016):** steps 2–4 and 6 do not run. If no server address is stored, the app asks for it, checks it and remembers it (COL-022). The user signs in to the configured server and the window opens on its data; before that, “Đổi máy chủ” leads to another server. Waiting for the sign-in can be cancelled, and the same window shows the loading until the main window is there (COL-028). “Đăng xuất” at the foot of the menu (SYS-011) ends the session, after a question if work would be lost, and leads back to the sign-in of the same server, where another user can go on. Every page opens at once and fills itself when its data has come, and an unchanged page opens again without asking the server (COL-029). Searching, opening a dialog and saving leave the window usable or show what it waits for, and no click is sent twice (COL-030). If the session expires, the same user signs in again and stays on the same screen. A lost connection or a server error shows a banner with “Thử lại”, and the open screen adds no message box of its own; an automatic refresh follows the same rule. An outdated app is asked to update and told where the new version is. A form that is open when its save fails keeps its content and shows one line inside the form (“Chưa lưu: …”, or “Chưa chắc đã lưu: …” if the answer was lost), because the banner is behind it; saving again removes the line.

**Success:** opened authorized READ using authenticated MAIN, no unaccepted writes promoted. **Exceptions:** offline network may permit explicitly verified cached READ, never WRITE; invalid key/schema/remote identity blocks unsafe acceptance; unverified old files must not be deleted; long paths/locks/WAL need verified protection. **Never** force database branch to the name `main_coursefee`. **Code:** `app.py`, `platform/bootstrap/`, `platform/sync/startup_sync.py`, `database/`, `ui/login_dialog.py` (verify exact path).

### WF-02 — READ, Start Editing and WRITE arbitration

**Actors:** logged-in user with mutation capability. **Requirements:** COL-005/006/010, SYS-004.

1. User opens a workspace in READ and may search, view history and export if authorized.
2. User invokes Start Editing; platform verifies the exact accepted Git MAIN OID, signed runtime integrity, current domain permissions and independent local/remote WRITE state, then requests the distributed WRITE lease. **Do not read Recovery journal status as an admission gate.**
3. If another owner holds WRITE, queue/wait using remote lock/heartbeat/arbitration; show status; no domain business write yet.
4. After grant and revalidation, start durable edit session/recovery journal; UI projects WRITE state and relevant controls.
5. For each save, service validates user's capability and domain-state rule; repository writes transactionally; durable audit/change evidence is recorded.

**Client-server mode (COL-016):** Start and Finish Editing (WF-02, WF-03) and Recovery (WF-04) do not exist. A button is enabled only if the server offers its operation to the signed-in user, and a save is stored at once. If the answer to a save is lost, the app says “Chưa chắc đã lưu” and offers to reload; it never repeats the save by itself. An edit is refused if somebody has changed the data since the form was opened, and nothing is stored (COL-018): the form keeps what the user entered and offers “Tải bản mới” to continue from the stored data. What somebody else saves appears on the open screen by itself within about 10 seconds; a page or form with unsaved content offers it with “Tải lại” instead (COL-019).

**Success:** exactly one verified writer; READ users remain readers. **Exceptions:** stale/offline lock or unknown remote state never grants WRITE on a guess; role permission is independent of ownership; lock loss triggers safe state/recovery handling. **Code:** `services/write_transaction.py`, `platform/collaboration/`, `database/mutation_authority.py`.

### WF-03 — Finish Editing / publication and read refresh

**Actors:** writer. **Requirements:** COL-007/010/011, SYS-007.

1. User selects Finish Editing; reject double-completion or invalid local state.
2. Quiesce necessary writers and finalize primary domain transactions. Attempt durable Recovery capture as **best-effort observability**: capture/log failure is reported but must not veto an independently authorized publication; never report an incomplete capture as successful.
3. Verify current remote WRITE owner, lease and accepted base MAIN OID; publish through established Git CAS, not direct arbitrary push.
4. Observe/verify new authoritative remote commit; only then treat publication as accepted and release remote WRITE. Recording the advisory Recovery publication/release receipt must not reclassify a Git-verified success as failed.
5. Other clients refresh authenticated Git MAIN into runtime in a safe READ transition; derived reports may update separately.

**Failure:** network/remote OID drift/lease expiration or uncertain Git CAS → preserve original evidence, inform user, do not automatically replay/double-publish. Recovery log/capture failure alone is only an evidence-completeness warning; where logging fails, the system cannot guarantee reconstruction of an uncommitted operation. Never mark success solely because local SQLite commit succeeded. **Code:** `services/write_transaction.py`, `platform/synchronization/git_synchronization_provider.py`, CollaborationManager.

### WF-04 — Recovery review, skip and manual reconciliation

**Actors:** user/admin with required access. **Requirements:** COL-003/008/012.

1. Startup/menu discovers authenticated Recovery Cases and notices; display pending count/status, diagnostic category and safe information about source/published state.
2. Open notice/log and compare local evidence against accepted Git MAIN; do not assume differing file hash means a real business transaction was lost.
3. If **Skip**, retain pending notice for future startups; if **Reviewed**, mark that specific case reviewed without rewriting historical evidence or mutating business records.
4. If genuine missed business changes are discovered, manually re-enter through normal Student/Finance/etc service with verified WRITE; check for duplication before re-entry.
5. Maintain archives for audit/restore investigation under security policy.

**Exceptions:** corrupt/unknown case, missing backup, invalid SQLCipher, uncertain publication → clearly surface uncertainty; no automatic database merge, migration stamp, force-push or bypass of write fencing. The presence of Recovery log alone is not supposed to block verified READ; independently unsafe database/remote may still block. **Code:** `platform/write_recovery.py`, `platform/recovery_case_registry.py`, `ui/recovery_cases_dialog.py`, `ui/main_window.py`.

### WF-05 — New machine and cross-machine provisioning

**Actors:** authorized administrator and workstation operator. **Requirements:** COL-001/002/009/010, SYS-001/005.

1. Install clean packaged EXE/ZIP; never ship live center.db, DPAPI secrets or Git PAT inside release ZIP.
2. On clean machine, create/export provisioning request or import encrypted provisioned bundle under authorized process.
3. Bind Git database repository identity + data branch and shared SQLCipher key through workstation-protected configuration; **do not confuse with source Git branch**.
4. First verified MAIN fetch materializes runtime; log in as appropriate user; start in READ.
5. Test WRITE acquisition/release on test/copy before production deployment; verify cross-machine SQLCipher and Git publication consistency.

**Exceptions:** wrong key, wrong private DB repo, invalid bundle, stale secret or unexpected schema → fail safe with actionable re-provisioning; never “fix” by replacing authoritative database. **Code:** `services/git_config_service.py`, `platform/bootstrap/`, `platform/synchronization/`, provisioning Admin tools. **[VERIFY]** Real-machine acceptance and key transfer.

## Student & family

### WF-06 — Student CRUD, family, status and historical views

**Actors:** receptionist/manager/teacher according to capabilities. **Requirements:** STU-001..006/011/012.

1. Open Student Workspace dashboard or list. Normal Student List and Student Overview **default to Active**; user can intentionally choose All or Archived.
2. Search by code/name/guardian contact, apply filters (status, class, tuition)/sort/pagination; exact Student ID is kept for detail navigation. The row shows classes, sessions left, debt **and** prepaid (not netted) and the guardian to call (STU-005).
3. Create/update Student profile and guardian links under authorized WRITE; validate required name, code identity and uniqueness.
4. In Detail view, the left column holds debt/prepaid, guardians, information and notes; the tabs hold enrollments, session attendance, assessments, notes, timeline, related financial view. A row of the attendance and finance tables opens its session, tuition or income to be looked at; “Mở lớp” goes on to the class, and Back returns (SYS-010).
5. Archive a Student through lifecycle command; archive hides it from normal Active list **but not** historical debt, payment, audit or completed session records. The question names the classes whose Enrollments end, with debt or prepaid balance only for users with `finance.view`; the same transaction ends them like a withdrawal. A Student with an open tuition pause is refused until the pause ends. Reactivate explicitly; the question says that Enrollments stay ended (D-021, BUG-027).
6. Export selected/filtered records under permitted READ without altering database.

**Exceptions:** soft-deleted Student, duplicated code, archived class, missing parent, read-only mode → service-specific user-facing rejection. Do not reclassify archived records as deleted.

**Client-server mode (COL-020):** documents and the photo are sent and opened in the background; the page keeps showing the photo it has and fetches it again only when somebody has changed it.

**Code:** `ui/student_workspace/`, `services/student_service.py`, `parent_service.py`, `repositories/student_repository.py`.

### WF-07 — Student Import & Export (full scope)

**Actors:** authorized operations staff. **Requirements:** STU-007..010.

**Import:**
1. Enter Student List → Import (WRITE/capability required); choose **.xlsx** workbook only.
2. File header/column order: Code | Full Name | Preferred Name | Date of Birth | Gender | Status | Level | Notes.
3. Preflight: required full name, optional `HS...` unique code, valid status (ACTIVE/ARCHIVED), date format `YYYY-MM-DD`/supported Excel date, intra-file duplicates and correct template. Show count/errors before mutation. Messages are in Vietnamese, with the Excel line and the heading.
4. User explicitly confirms; for each valid new Student, preserve supplied unique code or allocate canonical code if absent. Existing code is not overwritten. Record errors and successes.
5. Refresh Student table and show accurate result; close/cancel without imports must **not** be reported as success. Import does not auto-create class enrollment/tuition/debt.
6. **[CODE-OBSERVED]** Local mode: some runtime validation/DB errors may lead to per-row partial success after confirmation; document exact success/failure count. Atomic bulk import remains an unapproved separate enhancement.

**Export:**
1. Choose Export Filtered (all matching server pages and sort, including rows not visible on current page), Export All ACTIVE (explicit status), or Export Selected.
2. Check capability and filter total/stable pagination; if result changes during multi-page fetch, fail and ask to retry rather than quietly truncate.
3. Write Excel/CSV only with authorized student fields; export from READ does not acquire WRITE.
4. Do not confuse `StudentRepository.list_active()` (historically only “not deleted”) with strict `Student.status == ACTIVE`.

**Client-server mode (COL-021):**
1. Export: choose the same three scopes, then where to save the file. The server returns all rows of the scope in one read; the desktop writes the file in the background. Nothing is written if it fails, and “Thử lại” repeats it.
2. Import: the desktop reads and checks the file, then the server compares it with the students that exist. The question names the number of new students, of skipped codes, and of rows that equal an existing student in full name and birth date.
3. After “Yes” the server checks every row again and adds all new students in one transaction, or none. The dialog cannot be closed until the answer is there, then lists the skipped codes.
4. If the answer is lost, the dialog says “Chưa chắc đã lưu”: look at the student list before importing the file again. Nothing is sent again by itself.

**Code:** `ui/student_workspace/student_list_page.py`, `ui/students/student_import_dialog.py`, `services/student_import_service.py`, `student_export_service.py`, `student_service.py`.

## Classes, academics and teaching

### WF-08 — Create/update Class and course contract

**Actors:** authorized manager. **Requirements:** CLS-001/006, TUI-002/003.

1. Open Class workspace → list/dashboard → Create Class; provide course/class identity, teacher/cadence and required course fee + planned session count.
2. Validate nonnegative fee, positive planned sessions/cadence, applicable class lifecycle constraints.
3. Persist via ClassService; record fee/history where applicable, audit and refresh Class Dashboard/list.
4. Editing an existing class must not silently reprice historical Enrollment snapshots or posted tuition; effective dates/history are preserved.
5. In the class detail a student or teacher opens by double click, “Back” returns to the class, and the menu of a student also has “Xem học phí”. A session opens as with its “View” button, for editing only where that button allows it (SYS-010).

**Exceptions:** archived/deleted class, invalid planned sessions, missing course settings, concurrency/permission denial. **Code:** `services/class_service.py`, `ui/class_workspace/`, `models/class_.py`.

### WF-09 — Enroll mid-course, freeze/resume, withdraw and rejoin

**Actors:** manager/reception with `student.update` for enroll, withdraw and complete; only admin/manager, or a custom role with `enrollment.manage`, for freeze/resume, transfer, restore, and a new Enrollment in a class that the student withdrew from before (D-024). **Requirements:** CLS-002..005, TUI-003/007/010.

1. Open Class detail or Student enrollment view; select exact Student and Class, inspect history.
2. Select effective enrollment start session and optional end session; preview course fee, unit fee, discount, planned eligible sessions and effective range. The preview names the sessions already taught that are charged at once. Several students with different suggested starts get the start of a new student, and the screen asks to enroll those whose contract just ran out separately (BUG-042).
3. Validate capacity/active class, duplicate or overlapping live/historical enrollment segments; persist **new Enrollment ID** and agreed tuition snapshot.
4. Teacher/session roster reflects eligibility range; tuition accrual is tied to billable completed sessions within that Enrollment range.
5. On freeze/resume, validate service policy and record explicit exemption/interval; on withdrawal, record effective boundary; on completion, close appropriate lifecycle.
6. On rejoin, restore only when service explicitly permits or create separate historical contract. Never identify all payments by Student+Class only. Before a restore the screen states how many completed sessions of the absence are waived; the service writes them as closed pauses and sets the range again before it activates the Enrollment (D-021, BUG-029). The preview and the restore are refused while a past session of the absence is neither completed nor cancelled; the message names each one, and the user completes, moves or cancels it first (BUG-037). A user without `enrollment.manage` who selects a student with a withdrawn Enrollment in the class dialog gets neither the restore nor a new Enrollment: the student is skipped, the others are enrolled, and one message names who needs a manager (D-024, FEAT-010). “Enroll in class” on the student profile follows the same rule: without the permission it says “Cần quản lý xử lý” before the tuition terms and saves nothing; with it, the same question as on the class page offers the restore, with its preview, or a new Enrollment, and cancelling saves nothing. The service checks this itself after it has locked the student and the class, so a withdrawal by somebody else at the same moment is seen (BUG-040).
7. Class transfer in client-server mode (STU-013): a user without `finance.view` does not see the balance, so the service moves the whole available prepaid credit (if any); only a user with `finance.view` may choose the amount.
8. Class transfer keeps the discount of the old Enrollment as the same share of the new agreed fee (D-021). The preview shows the kept discount and the fee after it, and says when the old Enrollment had an individually agreed fee: the new class uses its list price (D-022).
9. Renewal (BUG-042): “Gia hạn hợp đồng” on the Class page, on the attendance sheet and on the student profile lists the open contracts. One that still has sessions to teach is shown with the reason and cannot be chosen. The user chooses students, sees the new range, the fee, the sessions already taught that are charged at once and, with `finance.view`, the balance of the old contract, then confirms. Each student is renewed on its own; a refusal is shown in that student’s row and does not stop the others. A contract that somebody else has just renewed is refused.

**Exceptions:** overlapping ranges, withdrawn/canceled class, archived Student, fee ambiguity, unapproved discount, insufficient capacity. Review retained debt/prepayment before withdraw/rejoin; do not auto-net unrelated enrollments. **Code:** `services/enrollment_service.py`, `class_service.py`, `models/enrollment.py`.

### WF-10 — Archive/restore Class with financial impact

**Actors:** authorized manager. **Requirements:** CLS-001/005, TUI-007/008, FIN-014.

1. Select Class → request Archive; display finance-impact preview including active student/enrollment, outstanding/prepaid and any needed refund review. Archiving selected Classes of the list also names them in the question: up to 10 names, then “và N lớp khác” (BUG-019).
2. Confirm with user; lifecycle service records archive and adjusts active roster/enrollment status according to implemented policy, preserving immutable history and amounts.
3. Class no longer accepts normal new teaching/session mutations; related old debt remains available in Outstanding and historical Income.
4. Restore explicitly after validating class lifecycle, not by recreating or deleting financial history.
5. In client-server mode the archive preview and the archive itself need both `class.delete` and `finance.view`; restore needs only `class.delete` (D-016).

**Exceptions:** unresolved debt, missing finance snapshot, changed preview between confirmation and commit, concurrent editor. Never silently forgive or transfer debt during archive. **Code:** `services/class_service.py::preview_archive_class/archive_class/restore_class`.

### WF-11 — Schedule and deliver Sessions

**Actors:** teacher/manager. **Requirements:** SES-001..007, CLS-006.

1. Open Class → Add Session: the window of a session without a sheet (title, date, start and end time). SessionService gives the number.
2. Save planned session through SessionService under WRITE and permission.
3. During teaching, open the session: one window with title, date, times and the attendance sheet (SES-007). “Lưu” saves what was changed and asks nothing.
4. “Lưu và hoàn thành buổi” saves the session information, then the attendance, then completes the session; a failed step stops the rest, and the window says what is saved and what is not. Completion and actual date affect tuition billing eligibility. The actual date exists only for a Completed Session: it is the scheduled date unless the user then enters another day in the window (not after today, not before 2020). A Session scheduled after today cannot be completed; move its schedule first (SES-006, BUG-039). Attendance saving is never rolled back or re-run if completion is declined or fails (SES-003).
5. Changes update Class/Student projections and timeline; do not mark an unheld/canceled session billable merely because it was scheduled.
   Cancelling asks first and is final. It adds one session to the end of every ACTIVE Enrollment that covered the cancelled one, whether it is cancelled in the window (menu “Khác”), by the cancel command or saved as cancelled at once; completed and withdrawn Enrollments stay as they are (D-021, BUG-028).

5. Class Schedule shows past-dated **Scheduled** lessons, even with no attendance, as a read-only warning list with a Session Status column and a View route. Never auto-finish based only on date or presence of attendance. Cancelled/Postponed are not unfinished-delivery alerts.
6. “Lưu và hoàn thành buổi” is offered for due Scheduled sessions only. Without WRITE it is disabled, archived history has no buttons that write, and future, Cancelled and Postponed sessions cannot be completed. Pressing it re-reads the persisted state, warns with the number of unmarked students, confirms with **No default**, checks live WRITE again and calls `SessionService.complete_scheduled_session()` (SES-005). Class Schedule is read again after the window is closed, also with X/Esc, if something was saved.
7. Completing a session with unmarked rostered students stays possible after the warning. The completion then writes one audit entry, `SESSION_COMPLETED_WITHOUT_ATTENDANCE`, in the same transaction, on every way a session becomes completed. Class Schedule shows “Thiếu điểm danh: N” beside its status (FEAT-006).

**Exceptions:** class archived, invalid time range, duplicate/out-of-range session, wrong teacher permission, attempted editing of closed state. **Code:** `services/session_service.py`, `ui/class_workspace/`.

### WF-12 — Session attendance, teaching evaluation, corrections

**Actors:** assigned teacher/authorized operator. **Requirements:** ATT-001..003, TEA-001/002.

1. Open session → load eligible roster using historical Enrollment start/end/withdrawal range. A replacement for a cancelled session is within that range, also when its number is above the planned sessions of the Class (BUG-028). Students of the Class who are not in the roster are named below the sheet with the reason (ATT-001, BUG-042).
2. Enter attendance status (present/late/absent/excused as supported) and optional arrival context; batch save through AttendanceService atomically.
3. Add assessments to the Student on the student page; save intentionally, not via unsafe unreviewed autosave. The app no longer records session notes and highlights (SES-007).
4. On completed Session, TuitionAccrualService delegates chargeability to versioned BillableSessionPolicy: attendance semantics and missing status fallback depend on Enrollment policy version.
5. Correct historical attendance only through valid write state/capabilities, refresh summaries, tuition and reports consistently.
6. The monthly attendance page has a second tab, “Buổi thiếu điểm danh”: date, class, session, teacher and number of unmarked students, also in its CSV. Opening a row opens that session for catch-up marking; once everyone is marked the session leaves the list, and the audit entry stays (FEAT-006).
7. A row of the first tab, by student, opens the sessions of that student in that class and month that the row counts, each with its attendance; sessions inside a tuition pause count only when they were marked (BUG-041); from there a session opens only to be looked at (SYS-010).

**Exceptions:** student not eligible on session date/number, class archived, session not writable, duplicate/partial batch updates. Two people with the same session open do not overwrite each other (COL-018). **Code:** `services/attendance_service.py`, `tuition_policy.py`, `tuition_accrual_service.py`, `ui/session/`.

## Course tuition and debts (NOT monthly tuition)

### WF-13 — Contract pricing & accrual by completed sessions

**Actors:** domain service; no separate monthly operator. **Requirements:** TUI-001..004/010.

1. New Enrollment stores agreed course fee, discount, planned eligible session count/range, unit fee and billing-policy version at confirmation. A discount above 0 is refused without `tuition.enrollment.override` or without a reason (Issue #95). An individually agreed fee is refused for every role (D-022). The range holds that number of sessions without the cancelled ones; the preview, the enrollment and a transfer count them in the same way (BUG-028).
2. At as-of date, get sessions for exact class/enrollment; exclude future, canceled/uncompleted and out-of-range sessions.
3. For each eligible completed session evaluate `BillableSessionPolicy.evaluate` with attendance if applicable; count billable sessions.
4. Accrued-to-date tuition = canonical billable-session amount after agreed fee/discount policy. Preserve money precision and historical snapshots; no direct FinancePeriod multiplication.
5. Return canonical accrued/unresolved result to Outstanding, Student Finance and report readers.

**Exceptions:** no agreed tuition snapshot, zero/invalid planned sessions, overlapping historical contracts, missing attendance under different policy versions; explicit unresolved outcome, not arbitrary zero. **Code:** `enrollment_service.py`, `tuition_accrual_service.py`, `tuition_policy.py`.

### WF-14 — Collect tuition or other Income

**Actors:** receptionist/finance user. **Requirements:** TUI-005..008, FIN-001..004/009/016..018.

1. Select accounting FinancePeriod and Income action. If student tuition, search and select **exact Enrollment** (including old debt if appropriate), not just a Student name.
2. Verify Enrollment balance/identity, payment date, wallet/method, amount, receiver and attachment rights. Choose “Hóa đơn”: Có hóa đơn or Không hóa đơn (FIN-021).
3. IncomeService checks WRITE, capability, allowed FinancePeriod/date, exact Enrollment attribution, audit/financial status and stores payment.
4. Wallet is increased for realized ACTIVE Income in its FinancePeriod. Separately Enrollment qualifying-paid total increases for tuition calculation.
5. Refresh Student tuition detail, Outstanding, Income list, Finance Dashboard and reports.
6. Permit valid collection of old debt for withdrawn/archived Enrollment through explicit selection mode; do not require current Student ACTIVE when historic receivable remains.

**Exceptions:** closed period, invalid future payment, nonpositive amount, unmatched Enrollment, ambiguous legacy payment, duplicate submission, denied capability. Do not create a new tuition accrual simply because cash arrived. **Code:** `services/income_service.py`, tuition enrollment picker, Income list/form, `outstanding_service.py`.

### WF-15 — Outstanding, prepaid, refund/credit and historical reconciliation

**Actors:** finance/manager. **Requirements:** TUI-006..010, FIN-014/016/017.

1. OutstandingService obtains exact Enrollment lifetime accrued-to-date and qualifying Income/adjustment paid-to-date.
2. Compute and label signed balance: owed (positive), prepaid (negative) or settled (zero), with unresolved exception if contract cannot be priced.
3. Select Open Receivables, Course Balances or Period Activity deliberately; period accounting movements must never be renamed as the entire course obligation. The first two count up to today and do not change with the chosen FinancePeriod; Period Activity stops at the end of that period. The line under the totals names the day. Debts of students who completed or left are found with the “Ghi danh” filter; a settled ended contract is listed only when a status or “Ghi danh” filter asks for it (BUG-043).
4. For refund/credit/fee adjustment, preserve original reference and adjustment type, authorize and audit; classify Wallet effect separately from academic credit effect. A refund is limited to the real money for lessons not yet learned; the limit is calculated again in the transaction that saves the refund, and the limit of a chosen origin payment applies as well (D-021). The discount of those lessons is taken back with the refund, and the dialog names the money received, the discount, the tuition learned, the refundable amount and the discount taken back (D-028). Voiding the refund gives that discount back. Earlier refunds above the money received are only listed, in Finance Diagnostics D13. The user also says whether the refunded income had an invoice, so that the refund is taken from that part (FIN-021).
5. Archived Student, archived Class, withdrawn/completed and re-enrolled histories remain traceable; do not lose old debt when operational default is Active.
6. If the outcome of a refund or credit is unknown (“Chưa chắc đã lưu”), entering the same content again repeats the same command and never pays twice; the app then says that the earlier attempt had been saved.
7. A double click on an Outstanding row opens the tuition detail; closing it returns to the same page, filter, sort order and row. Its “Mở học sinh” button, shown with `student.view`, goes on to the Student record (BUG-035). The context menu also offers “Mở học sinh”, “Mở lớp” and “Các khoản đã thu của em này” (all periods); in the tuition detail a session opens to be looked at and a payment opens its income (SYS-010).

**Exceptions:** voided payment, already refunded credit, duplicate Enrollment, fee-history ambiguity, historical discount mismatch; do not silently apply credits across different enrollments. **Code:** `services/outstanding_service.py`, `tuition_adjustment_service.py`, `income_service.py`, `ui/finance_workspace/outstanding_list_page.py`.

### WF-16 — Tuition history spanning multiple FinancePeriods

**Actors:** finance report reader. **Requirements:** TUI-002/005/009, FIN-001/007.

1. Student enrolls in one course spanning multiple weeks/months; completed sessions accrue course tuition cumulatively under session eligibility.
2. The student may pay partially or in advance in different calendar months. Each Income posts to its actual FinancePeriod, yet relates to the **same Enrollment ID**.
3. Course Outstanding at cutoff uses lifetime accrued/paid for that Enrollment; the cutoff is today, or the last day of an ended period in Period Activity (TUI-009, BUG-043); accounting report for one FinancePeriod shows realized movement in that period only. A start date after today does not hide a debt for lessons already taught (BUG-044).
4. Do not generate 8/9/10-day per-calendar-month charge rules or quarterly installments in this product. Such a feature is a separately approved new edition/migration.

**Example:** 24-session Enrollment, 8 eligible completed sessions and a partial payment: report earned amount to date and remaining academic obligation separately from cash received during selected accounting period. **Code:** `tuition_accrual_service.py`, `outstanding_service.py`, `finance_period_service.py`.

## Finance Wallet & accounting

### WF-17 — FinancePeriod selection and Dashboard

**Actors:** finance reader/manager. **Requirements:** FIN-001/007/008/015/018.

1. Open Finance workspace; resolve currently valid canonical FinancePeriod by effective date, exact start/end and configuration.
2. Navigate Dashboard, Income, Expense, Wallet transfers, Outstanding, Settlement and Diagnostics with shared period context. The choice stands beside the name of the page, and its configuration under “Khác” (FEAT-023).
3. Read Cash/Bank realized results and relevant finance projections; these are **accounting** totals, not fresh per-period tuition repricing.
4. Change period to an actual configured period; refresh all dependent panels/exports and indicate closed/no-configuration state.
5. In client-server mode the current period, “today” and default dates follow the center’s time zone (COL-017), and each Finance read is checked against its permission on the server (FIN-015). The workspace opens for `finance.view`, also for a user without Student or Class access; only the visible page is read, and there is no Start Editing (FIN-018).
6. A recent income or expense opens its detail on the Dashboard; closing it returns to the Dashboard as it was (BUG-035). A wallet transfer opens its detail by double click; it is cancelled only from the menu or the button (SYS-010).

**Exceptions:** no covering FinancePeriod → explicit “not configured” and restrict operations needing a period, without fabricating one. **Code:** `ui/finance_workspace/finance_workspace_shell.py`, `finance_period_service.py`, `finance_dashboard_service.py`.

### WF-18 — Create/update/void Income and voucher attachment

**Actors:** finance user. **Requirements:** FIN-002..004/009/014/016/017/021, WF-14.

1. Select Income period/filter; create Tuition payment for exact Enrollment or other Income with explicit source and fields.
2. Validate date, amount, method/wallet, the answer to “Hóa đơn”, identity, permissions and period openness; persist with transaction audit. To classify older income, filter “Hóa đơn: Chưa phân loại” in an open period and edit each entry; for a refund only this answer can be edited.
3. Upload PDF/JPG/PNG supporting document through FinanceAttachmentService; file stored content-addressed, metadata linked to `entity_type=INCOME`, exact Income ID.
4. On update/void/delete, check closed FinancePeriod/tuition credit impact; preserve historical reference/audit and never silently drop existing evidence.
5. List, detail and CSV/ZIP exports reflect voucher metadata and actual files. The menu of an income also leads to its tuition detail, student and class (SYS-010).
6. In client-server mode the server checks and keeps the file (COL-020): the same content for the same record is saved once, a sixth voucher is refused even when several people add at once, and removing a voucher hides it while its file stays. The vouchers of a new income or expense are sent after it is saved. If some fail, the form stays open and names them; saving again sends only these and never creates a second income or expense.

**Exceptions:** missing file, invalid MIME/signature, duplicate file hash, missing receipt, permission denied, locked period. **Code:** `income_service.py`, `finance_attachment_service.py`, `ui/finance_workspace/income_list_page.py`.

### WF-19 — Create/update Expense, personal advance, reimbursement

**Actors:** finance user. **Requirements:** FIN-002..006/009/016/017.

1. Select Expense period; create an Expense with payment date, category, description, amount, payment method and funding source.
2. Service distinguishes realized company expenditure from pending/paid-personal advance according to configured funding rules; only realized company-wallet movement hits Wallet/Settlement.
3. When the company reimburses a personal advance, record explicit reimbursement date/source and transition with audit, without double counting the initial personal spend as realized company outflow.
4. Attach invoice/receipt to exact `entity_type=EXPENSE` + Expense ID; changes in attachments do not alter amount.
5. Closed-period, status-reversal, invalid future payment, duplicate or unapproved adjustments are rejected by service.

**Code:** `expense_service.py`, `models/expense.py`, `ui/finance_workspace/expense_list_page.py`.

### WF-20 — CSV export (metadata-only) and ZIP export (real documents)

**Actors:** user with `finance.view`. **Requirements:** FIN-009..014/018.

**Normal CSV:**
1. Open Income or Expense page; choose exact accounting period/date range/status and search/sort.
2. Click “Xuất CSV”; export **all qualifying transactions**, not only visible page.
3. Include **Transaction ID**, transaction fields, **Voucher Count**, **Voucher Filenames**, **Voucher SHA256**; no absolute machine paths or binary bytes.
4. Represent 0, 1 and many vouchers; sanitize spreadsheet-formula-leading filenames. Read-only export never acquires WRITE.

5. In client-server mode the server sends the content and the desktop writes the file; it equals the local file byte for byte. The ZIP below is built on the server and sent when it is complete (FIN-018); if that takes longer than 90 seconds, the user is asked to filter a shorter time (COL-025).

**Portable ZIP with actual attachments:**
1. Click “Xuất ZIP + chứng từ” in Income/Expense page, same filtering.
2. Generate `transactions.csv`; fetch active voucher rows for exact transaction IDs with bounded batches.
3. Find content-addressed files in authorized runtime or pulled Git repository attachment roots. Check relative paths/no traversal/symlinks, read bytes and validate SHA256.
4. ZIP stores `transactions.csv` plus `vouchers/INCOME_<transaction_id>/...` or `vouchers/EXPENSE_<transaction_id>/...`; preserve identification even when filenames duplicate.
5. Write atomically: if missing/tampered voucher, fail, discard incomplete output, show error. User must not receive “exported successfully” for an incomplete evidence package.

**CSV itself cannot contain PDFs/PNGs**; actual files are in ZIP. ZIP is an evidence copy, not a live file store or restore mechanism. **[VERIFY]** Windows UAT: corrupt file, two same-named vouchers, very large attachments, concurrent exported-row changes. **Code:** `services/finance_csv_vouchers.py`, `income_service.py`, `expense_service.py`, `repositories/finance_attachment_repository.py`, Income/Expense list UI.

### WF-21 — Wallet balance, Settlement draft/confirm/reopen

**Actors:** finance role; confirmation/reopen needs the stronger configured capability/admin rule. **Requirements:** FIN-001..007/016/018..021.

1. Select exact FinancePeriod. Compute complete starting balances and realized CASH/BANK Income/Expense from repositories, plus the transfers between the wallets in their own rows “Chuyển vào” and “Chuyển ra”. Below the income, “Thu có hóa đơn”, “Thu không hóa đơn” and, if there is any, “Chưa phân loại” show its parts (FIN-021). The opening balance is the actual closing balance of the period before and cannot be edited; only the first closed period takes one by hand. If the period before is not closed, the page shows “Chưa có, cần chốt kỳ …” instead (D-025, FEAT-013).
2. Show expected closing balances and enter actual physical Cash/Bank closing amounts; compute differences and require reason where difference nonzero.
3. Save draft without closing ledger, also while the period before is still open. If the draft held another opening balance, the page shows the carried one and names the replaced figure.
4. If income of the period is still unclassified, the question before confirming says how many entries; the user may go on or classify them first. Confirm Settlement after the last day of the period, once the period before is closed and while no later one is, with domain permission, audit and atomic snapshot; period then closes normal realized Income/Expense changes and wallet transfers. On the server, confirming waits for entries being saved in the period; an entry that arrives later is refused, so the snapshot equals the ledger.
5. Read/export confirmed history; administrative reopen requires explicit reason, audit and authorized guard; re-evaluate period state. Only the latest closed period can be reopened: to correct an older one, reopen one after the other from the latest back, then close them again in order.
6. After a draft, confirmation, reopening or period configuration the open page reads itself again. If a save fails because the connection is lost, the counted amounts and the comment stay on the page until they are saved (client-server mode, COL-016). If somebody else changes the finance data meanwhile, the page offers “Tải lại” and does not replace them by itself (COL-019).

**Transfer between Cash and Bank (FEAT-014, FIN-020):**
1. On the page “Chuyển ví” choose the source wallet, amount, date and note, for example when cash is paid into the bank. The other wallet is the target. The transfer is no income and no expense.
2. If the expected balance of the source wallet is known and would become negative, the form asks before saving. If it is not known, nothing is asked and the transfer can be recorded.
3. Dashboard, Settlement and the page show the transfer at once; total income, total expense and the sum of both wallets stay the same. The CSV file holds all transfers of the chosen period and status.
4. To correct a transfer, cancel it with a reason and record a new one. The cancelled one stays in the list. Both are refused in a closed period.
5. If the answer to a save is lost, saving the unchanged form again records it once (COL-016, FIN-017).

**Exceptions:** incomplete period, wrong wallet aliases, future transactions, nonmatching dates, another writer, unapproved reopen. An opening balance that has changed since the page was read, a period that has not ended, a later closed period, days without a period configuration between two periods. **Code:** `opening_balance.py`, `wallet_service.py`, `wallet_transfer_service.py`, `financial_settlement_service.py`, `finance_period_service.py`.

### WF-22 — Finance Diagnostics, closed-period history and exceptions

**Actors:** authorized finance reader/admin. **Requirements:** FIN-007/008/014.

1. Access Finance Diagnostics under `finance.view` and inspect issue classifications and financial invariant checks.
2. Inspect source entities/transactions for unpaid legacy/unknown funding sources, unmatched enrollment, missing voucher evidence or other emitted diagnostics. The menu of a finding leads to its income, student and class (SYS-010). D11 and D12 list open Enrollments that BUG-027 and BUG-028 left behind; they are listed only, never changed. D15 and D16 list closed periods that do not continue the closed period before; the way to correct them is to reopen and close again in order (WF-21).
3. Diagnostics only reads and reports; fixes must be separately authorized WRITE business operations with audit.
4. Archived/withdrawn student/class and closed period records remain historically available; do not apply UI Active default as an accounting exclusion.

**Code:** `finance_diagnostics_service.py`, `ui/finance_workspace/finance_diagnostics_page.py`.

## Staff, reports & administration

### WF-23 — Teacher identity, assignments and class access

**Actors:** teacher manager/admin. **Requirements:** HR-001, CLS-006.

1. Open Teacher Workspace; list/search teachers, inspect profile, assigned classes and teaching sessions.
2. Create/update teacher identity with role/service validation and authorized WRITE.
3. Assign/remove teachers to Class via ClassService/assignment boundary.
4. Teacher self-use reads permitted classes/sessions and records teaching activity under attendance/lesson permissions, not global center Finance administration.
5. In client-server mode the buttons follow the server’s permissions (HR-005); teacher documents are sent and opened as in COL-020, and an archived teacher gets no new ones.
6. A recent activity on the Teacher dashboard opens its teacher, on the Class and Student dashboards its class (SYS-010).

**Code:** `ui/teacher_workspace/`, teacher/assignment services, `class_service.py`.

### WF-24 — Employee profile, documents, schedule and working time

**Actors:** employee or authorized HR manager. **Requirements:** HR-002/003/004/006.

1. Employee Workspace offers manager list/detail and self-service profile as allowed.
2. Manager maintains employment status, job identity and approved documents; employee sees authorized own data and restricted editable personal details.
3. Open expected schedule; record/inspect working time or attendance through owning services.
4. Preserve role separation: self-profile access ≠ other-employee edit; planned schedule ≠ worked time ≠ approved payroll.
5. Lazy-loaded tabs must respect permission, refresh and correct employee identity when navigating.
6. In client-server mode the server sets the acting user and the check-in/check-out time, and limits an employee to their own rows (HR-005). A form stays open with its content until the server has saved it (COL-016). Employee documents are sent and opened as in COL-020: a manager adds them to every profile, an employee to their own.
7. When the manager saves the status TERMINATED, the form asks first, then the status and the lock of the linked account are saved together (HR-006). Somebody who comes back is unlocked by an administrator.
8. A row of the working time or schedule tables opens its form: for editing where the buttons beside the table allow it, else only to be looked at. A weekly assignment and a date exception cannot be edited, so they are always only looked at (SYS-010).

**[VERIFY]** Payroll rate and overtime calculations require their separate current approved specification; do not invent rates from UI. **Code:** `ui/employee_workspace/`, `services/employee_service.py` and related schedule/working-time services.

### WF-25 — Work registration and review/approval

**Actors:** employee, assigned reviewer/manager. **Requirements:** HR-002/003.

1. Employee submits schedule/work registration with date/time and required context.
2. Reviewer sees submitted registration, checks overlap/eligibility and records approval/rejection with actor and timestamp.
3. Approved registration may inform schedule/working time as the owning service defines; do not implicitly create payroll or cash Expense from an unapproved registration.
4. Corrections/reversals retain audit/history.
5. In client-server mode the reviewer is shown by name only, without contact data (HR-005).
6. A row of the own registration opens for editing while the week is a draft, afterwards only to be looked at (SYS-010).

**[VERIFY]** Exact state machine/approval permissions depend on current `work_registration` implementation and may be stricter than this conceptual flow. **Code:** `ui/employee_workspace/`; relevant registration service/repository.

### WF-26 — Assessments, learning reports, exports and dashboards

**Actors:** teacher/manager/reception as permitted. **Requirements:** TEA-001/002, REP-001/002, STU-006/011.

1. Record student/session attendance, assessments and teaching notes via owning services.
2. Read Student timeline and dashboards; select target period/student/class as appropriate.
3. Generate/refresh parent-facing student reports or PDF/other authorized exports from accepted source data; no hidden change to tuition or attendance.
4. A post-publish report failure is a derived artifact warning, not grounds to claim an already accepted core transaction failed.
5. Never expose another child's sensitive records without capability.
6. In client-server mode a report is made on request on the user's computer (COL-021), from what the server returns to this user: without `finance.view` the student PDF has no tuition section at all. The Reports tab keeps no history and there is no automatic daily report.
7. The tuition section of the student PDF has one row for each Enrollment with accrued tuition, a payment, debt or prepaid credit, ended ones included. It gives total debt and total prepaid as two lines, never their difference, and names an Enrollment whose tuition cannot be determined (BUG-030).

**Code:** `services/report_service.py`, assessment/note services, `ui/student_workspace/`.

### WF-27 — Admin users, roles, permissions, configuration, audit

**Actors:** authorized Admin. **Requirements:** ADM-001..006, SYS-004/005.

1. Open Administration → Users/Roles; view/create/change account and capabilities via permission service with audit.
2. Change approved application/platform settings, including Git provisioning, only through authorized screens/tools.
3. Access Audit and Diagnostics according to explicit capabilities; do not treat Admin role name as an unconditional bypass of source/service security.
4. Restrict credential/key exposure and preserve source of truth when changing configuration.
5. In client-server mode accounts, roles, the audit log and the center’s settings go through the server (ADM-005/006); tools for one computer or the whole database do not, and their pages are absent. A temporary password is shown once, with a copy button.
6. The question before resetting a password or activating/deactivating an account names it by username and full name (BUG-019).
7. An account, a role and a line of the Audit Log open to be looked at without WRITE; a role is changed only after “Edit” in its form. “Mở hồ sơ nhân viên” leads from an account to its employee, and “Mở tài khoản” in the employee list shows the linked account (SYS-010).

**Exceptions:** role conflict, locked user, missing capability, credential/key mismatch, denied WRITE. **Code:** `ui/admin_workspace/`, `services/permission_service.py`, audit/security services.

### WF-28 — Backup, diagnostic, deploy and release acceptance

**Actors:** Admin, authorized maintainer/release owner. **Requirements:** SYS-001/005..009, COL-003/009..012, COL-022..027.

1. For backup/export, capture and verify the proper data, WAL/SHM, attachment files, metadata/key provenance and Git OID evidence as required; do not assume a CSV/ZIP financial export is a restorable full backup.
2. On suspected recovery/publish failure, diagnose before discarding local changes; compare to Git MAIN and manually reconcile missing domain operations.
3. Build a clean Windows portable package from **specific audited source SHA**; verify `RELEASE_MANIFEST.json` source commit and packaged Alembic migration head.
4. Test with **copy of real encrypted database**: SQLCipher/DPAPI provisioning, first-start, existing-machine start, READ, Start Editing, one-owner WRITE arbitration, Finish Editing, new MAIN OID, restart. A failed schema upgrade changes nothing in the database (SYS-006), so the older app can still open it.
5. Test finance and teaching domain regression on copied data; verify archived histories, legitimate old debt, Student import/export and CSV/ZIP voucher integrity.
6. Do not deploy a speculative migration or branch guard because CI is green; CI is one gate, Windows on-disk and multi-machine acceptance are separate gates.
7. Record test evidence and PO acceptance before merging/releasing critical change.
8. The app for client computers (COL-022): raise `VERSION`, then run `windows-client-release.yml` from `main` or push the tag `v<VERSION>`. It runs all tests on that commit, installs, updates and uninstalls the built installer on Windows beside the older app, and publishes exactly these files on GitHub Releases. Raise `CM_SERVER_MIN_CLIENT_VERSION` on the server only after the release is there.
9. Backup of the server (COL-024): set it up with `deploy/cm.sh backup setup`, put the key away outside the computer, and accept it only after `restore --test` has succeeded; no real data on the server before that. Repeat the test monthly. If the computer is lost: install on another one, connect it to the same store with the key, `restore latest`, and never let the old computer go on with the same store. Guide: `docs/BACKUP_RESTORE_VI.md`.
10. Going live with the server (COL-025): follow `docs/GO_LIVE_SERVER_VI.md` in its order. `cm.sh check` has nothing left to repair, `cm.sh tunnel setup` has checked the address from outside, `backup setup` and `restore --test` have succeeded, and the server has come back after a restart of the computer and after a loss of the Internet, **before** real data goes on it.
11. Taking the data out of the old app (COL-026): close the old app on every computer, run `CenterManagerExport-v….exe` where the data is newest, compare the numbers it shows with the old app, and write the password down on paper. From then on nothing more is entered in the old app. It is published with the app for client computers (step 8) and tried on Windows by the same workflow.
12. Bringing the data into the server (COL-027): after step 9 has succeeded, run `cm.sh import --test` with the file of step 11 and compare its report with the old app; then `cm.sh import`, copy the attached files (`docs/MIGRATE_FILES_VI.md`), compare again in the app, `backup now` and `restore --test`. A newer file can be imported later in the same way; it replaces everything that was entered on the server. Delete the file and the password at the end. Guide: `docs/MOVE_DATA_VI.md`.

**Exceptions:** mismatched source/data branch, earlier broken-source regression, wrong Alembic chain, Windows path-length error, missing attachment, disk full, interrupted publish, old EXE with Git credentials. No silent reset of database to “fix” app startup. **Code:** `build_release.py`, `.github/workflows/`, `platform/sync/`, `platform/write_recovery.py`.

## Startup acceptance matrix — Phase 1 to Phase 5

> This matrix is the required **release acceptance record**, not a claim of test success. Enter PASS/FAIL, Windows EXE source commit, test artifact/log and operator for **every** row before marking the five-phase task complete. Run only on disposable/copied SQLCipher data; never manipulate authoritative Git MAIN or a real production key in fault injection.

| Gate | Exercise | Expected behavior | Evidence status |
| --- | --- | --- | --- |
| A1 | Windows pytest all 3 shards on final release SHA | PASS; all startup fault-injection tests included | PENDING |
| A2 | Cold install, approved provisioning + encrypted copied SQLCipher DB | Login in READ with verified Git DB MAIN identity, not source branch | PENDING — Windows EXE |
| A3 | Existing installation restart after normal Finish Editing | Fetch accepted MAIN, SQLCipher/schema validated, no data loss | PENDING — Windows EXE |
| A4 | Different writer holds remote lease | Start Editing denied/queued; only one verified writer | PENDING — multi-machine |
| A5 | Normal Start Editing → permitted edit → Finish Editing → restart | CAS publication acknowledged, subsequent READ reflects same MAIN OID | PENDING — multi-machine |
| A6 | Interrupted install between snapshot, DB replacement and asset refresh | Original DB/WAL evidence retained, marker replay verified; no unsafe overwrite | PENDING — Windows EXE |
| A7 | Long Vietnamese/nested Employee attachment, locked obsolete rollback copy | Original content intact; accepted MAIN READ not failed merely by obsolete cleanup | PENDING — Windows EXE |
| A8 | Disk full/permission denial **during required backup capture** | Fail-safe preservation and no silent deletion of local unaccepted bytes | PENDING — Windows EXE |
| A9 | Malformed/unwritable Recovery notice and audit receipt | If Git MAIN/schema/remote WRITE proofs pass, startup and Start Editing work; log error is diagnostic only; never mint false capture success | PENDING — Windows EXE |
| A10 | Wrong SQLCipher key, identity, branch or incompatible Alembic revision | Refuse unsafe bootstrap; no stamp/forced migration/branch rewrite | PENDING — Windows EXE |
| A11 | Git unavailable but independently signed accepted-MAIN cached data | Offline READ only; untrusted cache/key mismatch fails closed. Recovery OPEN/Skip/Reviewed is irrelevant | PENDING — Windows EXE |
| A12 | Build portable EXE; verify full SHA, bundled Alembic, manifest digest and no secrets | Release gate PASS; EXE can open tested copied DB; signer/maintainer records source SHA | PENDING |
| A13 | Read-first docs updated and scope diff reviewed | SYS/COL/START invariants and WF-01..05/28 checked; no unauthorized files | PENDING |

**Phase chain:**
1. Phase 1: baseline tests characterize Windows cleanup failure, crash snapshot and advisory Recovery (test-only).
2. Phase 2: after successful install, stale backup *deletion* faults become deferred cleanup with original evidence retained. Required preinstall capture/rollback failures still stop unsafe replacement.
3. Phase 3 prior receipt READ-only latch was superseded by the PO's Recovery observability-only decision: an audit failure no longer blocks WRITE or requires restart. Only failed Git MAIN/SQLCipher/remote lease proofs block. Offline READ uses a signed cache separate from Recovery.
4. Phase 4: `scripts/verify_startup_release.py` and `build_release.py` check release SHA, migration asset digest, packaged Git/EXE and secret exclusions before producing a release ZIP.
5. Phase 5: these documents and the Windows acceptance matrix, kept in sync with actual approved behavior.

**Important limitation:** the CI runner and static release gate cannot prove machine-bound DPAPI provisioning, Windows long-path behavior on the operator's machine, a live Git ownership lease or real SQLCipher data compatibility. Do not mark the project complete without Windows test logs and the user's operational acceptance.

## Cross-workflow invariant map — anti-regression guard

| Scenario | Required outcome | Review workflows |
| --- | --- | --- |
| User closes app with Recovery notice | Accepted Git MAIN remains data authority; unresolved manual review stays pending | WF-01, 04 |
| Local file differs from clean receipt | Diagnose/preserve; never assert a lost business row from hash alone; no unverified replacement | WF-01, 04, 28 |
| Another machine currently edits | Current user READ / queue; never dual WRITE | WF-02, 03 |
| Old source branch `main_coursefee` but DB branch `main` | Valid independence; no forced branch rename | WF-01, 05 |
| Student Archived | Hidden from default operational Student list; open Enrollments end, old class/payment/debt remains queryable | WF-06, 10, 15, 22 |
| Import two existing HS codes | Clearly report duplicates; do not silently overwrite students or create tuition | WF-07 |
| Export filtered with >250 results | Export all qualifying pages or explicitly fail on changed pagination | WF-07 |
| Course spans multiple months | Tuition remains course/Enrollment/session based, FinancePeriod only accounts for payments | WF-13..17 |
| Student withdraws with debt | Preserve exact old Enrollment and collectable debt; new contract remains separate | WF-09, 10, 14, 15 |
| Session canceled by center | Not counted as completed billable session; ACTIVE Enrollments get one session more at the end, for the same fee | WF-11..13 |
| Withdrawn student is restored | Sessions completed during the absence are waived and can be refunded | WF-09, 13, 15 |
| Student absent/excused | Apply stored BillableSessionPolicy version, not fixed UI assumption | WF-12, 13 |
| FinancePeriod confirmed | Normal realized ledger mutation denied; permitted read/export unchanged | WF-18..22 |
| One student (class, period) opened after another | Nothing of the first is shown under the name of the second while it is loading | WF-06, 08, 17 |
| Cash paid into the bank | One wallet transfer; never an Expense plus an Income | WF-21 |
| Income without an invoice | Same ledger and totals, shown in its own row of the Settlement | WF-14, 18, 21 |
| Expense paid personally, later reimbursed | No double company-wallet subtraction | WF-19, 21 |
| Income/Expense has two invoices | CSV records both metadata; ZIP contains both actual files | WF-18..20 |
| Voucher missing/modified on disk | ZIP fails rather than claiming successful complete archive | WF-20 |
| Generated report fails after data published | Accepted core transaction remains accepted; separate report warning | WF-03, 26 |
| New build changes schema | Audit migrations/SQLCipher on a copy and Windows EXE before release | WF-28 |

## Developer change-impact worksheet (copy into every PR)

- **Current source SHA / source branch:** ...
- **Configured private DB repository & data branch (separate):** ...
- **Affected requirement IDs:** SYS-/COL-/STU-/CLS-/SES-/ATT-/TEA-/TUI-/FIN-/HR-/REP-/ADM-...
- **Affected workflow IDs:** WF-...
- **Current behavior evidenced by:** exact source files, approved spec, tests, screenshots/logs (state evidence type).
- **Required new behavior:** normal path + edge/historical states + permission + failure/recovery behavior.
- **Out of scope:** migration / Git sync / Recovery / Finance history / unrelated UI refactor, unless explicitly approved.
- **Regression test matrix:** focused tests, Windows pytest three shards, packaged source SHA and UAT when appropriate.
- **Data/invariant checks:** archive/debt, privacy, concurrency, checksum, period identity, historical course snapshots.
- **Documentation update:** both files changed iff contract changed; explain any unresolved `[VERIFY]`/conflict.
- **Release gate:** PR review, CI, owner manual sign-off; do not claim ready before evidence.

## Specific code/spec pointers

- Product and workspace architecture: `docs/Bussiness/ARCHITECTURE_V2.md`.
- Accounting policy: `docs/finance/FINANCE_WALLET_V2_DOMAIN_SPEC.md` (excluding superseded tuition-per-period sections).
- Tuition boundary: `docs/finance/FINANCE_WALLET_V2_TUITION_BOUNDARY.md` — explicitly controls course vs FinancePeriod.
- Current implementation details: `src/centermanager/services/`, `repositories/`, `models/`, `platform/`, `ui/`.
- Domain store/head: `migrations/`; secret/SQLCipher boundaries under `src/centermanager/database/`.
- Maintenance rules: root `AGENTS.md`, `docs/AI_COLLABORATION_PROTOCOL.md`.
- These two files are living acceptance references: update them when a product rule changes, not merely on cosmetic code refactors.
