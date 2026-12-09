# MY_AGENT

Current SORA candidate: [release evidence, installation and owner acceptance](docs/SORA_RELEASE_ACCEPTANCE.md).

The Phase 10B browser conversation service starts with `python3 -m app.conversation.server`. Open http://127.0.0.1:8001. See the [setup, provider configuration, API and architecture guide](docs/PHASE10B.md) and the [operations runbook](docs/SORA_OPERATIONS.md).

Historical offline workflow release and validation status: [Phase 08A fixed candidate](docs/FIXED_RELEASE.md). The distribution README contains the offline installation and exact host gate. Earlier phase descriptions and results below are historical.

স্থানীয় ইনভেন্টরির পর্যবেক্ষণ পর্যালোচনা করে প্রতিরক্ষামূলক রিপোর্টের খসড়া তৈরির Python প্রকল্প। LangGraph প্রথমে asset ID allowlist-এ আছে কি না দেখে। তারপর পর্যবেক্ষণ দেখিয়ে মানুষের সিদ্ধান্তের জন্য থামে। বৈধ অনুমোদন পেলেই খসড়া টার্মিনালে দেখায়।

**বর্তমান অবস্থা:** Phase 03-এর Scope Intelligence যাচাই সম্পন্ন। পুরো suite-এ ৪৮টি পরীক্ষা পাস করেছে। Phase 02.1-এর লোকাল যাচাই সম্পন্ন। pytest-এ ২৪টি পরীক্ষা পাস করেছে। পরিচিত secret pattern ও terminal control character checkpoint-এ যাওয়ার আগে সরানো হয়। অচেনা secret format বাদ পড়ে যেতে পারে, তাই আগে থেকেই evidence পরিষ্কার করুন। অনুমোদন চলতি প্রক্রিয়ার মেমরিতে থাকে।

## প্রজেক্ট ডকুমেন্টেশন

- [AI Handover](docs/project_context/AI_HANDOVER.md)
- [Overview](docs/project_context/PROJECT_OVERVIEW.md)
- [Current status](docs/project_context/CURRENT_STATUS.md)
- [Architecture](docs/project_context/ARCHITECTURE.md)
- [Development log](docs/project_context/DEVELOPMENT_LOG.md)
- [Decisions](docs/project_context/DECISIONS.md)
- [Roadmap](docs/project_context/ROADMAP.md)

## VSCodium থেকে চালানো

প্রজেক্ট ফোল্ডারটি VSCodium-এ খুলে Integrated Terminal-এ নিচের কমান্ড দিন।

```bash
python3.12 -I -c 'import sys; assert sys.version_info[:3] == (3,12,14)'
python3.12 -Im venv --copies .venv
.venv/bin/python -Im pip install --no-index --find-links=./wheels --require-hashes --only-binary=:all: -r requirements-linux-cp312.lock
.venv/bin/python -m pip check
.venv/bin/python -m pytest -q
```

এই release-এর যাচাইকৃত comparison baseline CPython 3.12.14, Linux x86_64। `requirements-linux-cp312.lock` এবং bundled wheels এই runtime-এর জন্য। অন্য Python version-এ চালানো ফল baseline acceptance নয়। বিদ্যমান `.venv` থাকলে সেটি পুনরায় তৈরির কমান্ড বাদ দিন।

## নমুনা চালানো

```bash
LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false .venv/bin/python -m app \
  --scope config/scope.example.json \
  --input config/review.example.json
```

টার্মিনালে পর্যবেক্ষণ দেখার পর পর্যালোচকের নাম লিখুন। খসড়া তৈরি করতে `yes` লিখুন। Scope খালি, ভুল বা asset ID তালিকার বাইরে হলে কাজ থামে। মেশিনে পড়ার উপযোগী JSON status stderr-এ যায় এবং খসড়া stdout-এ যায়।

`config/scope.example.json`-এ অনুমোদিত স্থানীয় asset ID-এর নমুনা আছে। ছোট হাতের ইংরেজি অক্ষর, সংখ্যা, হাইফেন ও আন্ডারস্কোর ব্যবহার করুন। `config/review.example.json`-এ asset ID এবং নিজের পর্যবেক্ষণ রাখুন।

## কোডের বিন্যাস

- `app/core/` স্থানীয় JSON ও ডেটার গঠন।
- `app/security/` scope যাচাই।
- `app/workflows/` অনুমোদনের জন্য অপেক্ষা ও খসড়া তৈরির ধাপ।
- `app/modules/` সাধারণ টেক্সটে রিপোর্ট তৈরি।
- `app/providers/` ভবিষ্যৎ provider integration-এর জন্য বরাদ্দ।
- `tests/` scope প্রত্যাখ্যান ও অনুমোদনের পরীক্ষাগুলো।

সিদ্ধান্ত ও UTC সময় এই CLI run-এর স্মৃতিতে থাকে। প্রোগ্রাম বন্ধ হলে checkpoint হারায়। পর্যালোচকের নাম তিনি নিজে লেখেন। খসড়ায় জমা দেওয়া পর্যবেক্ষণ যাচাই-অপেক্ষমাণ হিসেবে চিহ্নিত হয়। নমুনা চালাতে API key দরকার হয় না।

## নিরাপত্তা ও Git

অনুমোদিত স্থানীয় asset, পর্যালোচকের সিদ্ধান্ত এবং যাচাই-অপেক্ষমাণ পর্যবেক্ষণ ব্যবহার করুন। গোপন evidence, লগ ও credentials ট্র্যাক করবেন না। কাজ শেষ করার আগে পরিবর্তনের সঙ্গে সংশ্লিষ্ট নথি ও পরীক্ষার ফল আপডেট করুন।

এই Phase 09B পরিবর্তন `phase09b-offline-advisory` branch-এ রাখা হয়েছে। কোনো remote push, merge বা deployment করা হয়নি। কোনো GitHub remote যাচাই করা হয়নি।

## Scope policy v1

`config/scope.versioned.example.json`-এ integer `version: 1`, বাধ্যতামূলক ও খালি নয় এমন `allowed_assets`, এবং ঐচ্ছিক `excluded_assets` আছে। একই ID দুই তালিকায় থাকলে exclusion কার্যকর হয়। পুরোনো শুধু `allowed_assets`-সহ ফাইলও v1 হিসেবে কাজ করে। নতুন নমুনা চালাতে উপরের কমান্ডে `--scope config/scope.versioned.example.json` ব্যবহার করুন। CLI সিদ্ধান্তের কারণ ও policy version দেখায়। Scope পাস করলে শুধু লোকাল মানব পর্যালোচনার ধাপ খোলে।

## Phase 04 · অনুমোদন ও অডিট

CLI বৈধ অনুমোদন ও প্রত্যাখ্যান `.my_agent/approval-audit-v1.sqlite3`-এ রাখে। চাইলে `--audit-db PATH` দিয়ে পৃথক লোকাল ফাইল বেছে নিন। পুরোনো `approvals.sqlite3` ফাইল থাকলে সেটি স্বয়ংক্রিয়ভাবে বদলানো হয় না।

```bash
.venv/bin/python -m app --verify-audit
```

ডেটাবেসে সমস্যা হলে CLI রিপোর্ট বন্ধ করে। পুনরুদ্ধারের সময় অ্যাপ বন্ধ রেখে বিশ্বস্ত ব্যাকআপের একটি আলাদা কপি তৈরি করুন এবং `--verify-audit --audit-db PATH` দিয়ে যাচাই করুন। বিশ্বস্ত রেকর্ড সংখ্যা বা ব্যাকআপের সঙ্গে মিলিয়ে যাচাইকৃত কপিটি `--audit-db` দিয়ে ব্যবহার করুন। ক্ষতিগ্রস্ত মূল ফাইল পর্যালোচনার জন্য রেখে দিন।

Reviewer-এর নাম স্বঘোষিত। Audit-এ সিদ্ধান্ত, সময়, asset ID, operation ID, policy এবং redacted evidence-এর hash থাকে। Pending review মেমরিতে থাকে। পুরো ডেটাবেস প্রতিস্থাপন বা হ্যাশ চেইন পুনর্লিখন ঠেকাতে আলাদা বিশ্বস্ত ব্যাকআপ দরকার।

অডিট recovery সীমাবদ্ধতা ও সর্বশেষ যাচাইয়ের ফল [development log](docs/project_context/DEVELOPMENT_LOG.md)-এ আছে। Custom path-এর SQLite ফাইল ও journal-ও Git থেকে বাদ দেওয়া হয়েছে।

## Phase 05 · আলাদা checkpoint ও recovery

পুরোনো CLI আগের মতো কাজ করে। Phase 05 সুরক্ষা চাইলে যাচাই করা বিদ্যমান database-টি একবার enroll করুন। Checkpoint-এর directory আগে তৈরি করুন এবং database বদলাতে পারে এমন ব্যক্তির কাছ থেকে directory ও file দুটোই সুরক্ষিত রাখুন। প্রতিটি review এবং verification-এ একই `--checkpoint` দিন।

```bash
.venv/bin/python -m app --audit-db LIVE.sqlite3 --checkpoint /trusted/audit.json --enroll-audit
.venv/bin/python -m app --audit-db LIVE.sqlite3 --checkpoint /trusted/audit.json --verify-audit
.venv/bin/python -m app --audit-db LIVE.sqlite3 --checkpoint /trusted/audit.json --backup-audit BACKUP.sqlite3
.venv/bin/python -m app --audit-db BACKUP.sqlite3 --checkpoint /trusted/audit.json --recover-audit RECOVERED.sqlite3
.venv/bin/python -m app --audit-db RECOVERED.sqlite3 --checkpoint /trusted/audit.json --verify-audit
```

Backup ও recovery নতুন file তৈরি করে। Recovery-তে মূল database রেখে দিন এবং সফল যাচাইয়ের পরে recovered copy বেছে নিন। Backup-কে বর্তমান বিশ্বস্ত checkpoint-এর সঙ্গে মিলতে হবে। নতুন record লেখা হলে নতুন backup নিন। মাঝপথে write ব্যর্থ হয়ে checkpoint ও database অমিল হলে workflow বন্ধ থাকে। মিলে এমন বিশ্বস্ত snapshot না থাকলে স্বয়ংক্রিয় recovery সম্ভব নয়। অমিল ঠিক করতে checkpoint মুছে আবার enroll করবেন না।

স্থানীয় checkpoint নিজে কোনো external trust anchor নয়। একই পক্ষ database এবং checkpoint দুটোই পাল্টাতে পারলে পুরোনো জোড়া ফিরিয়ে আনা ঠেকানো যায় না। Checkpoint ও backup version control-এর বাইরে রাখুন। Recovery চলাকালে source, destination ও checkpoint path অন্য process থেকে পরিবর্তন করবেন না।

### একই checkpoint ব্যবহার করলে

সব database copy-তে একই canonical checkpoint path দিন। Relative path ও symlink একই path-এ resolve হলে একই lock নেয়। Checkpoint-এর hard-link alias বা আলাদা path ব্যবহার করবেন না। এক সময়ে শুধু একটি database copy-কে write করার জন্য চালু রাখুন। Recovery-তে একই বিশ্বস্ত checkpoint দিয়ে নতুন copy যাচাই করুন এবং সেটিকে চালু করার আগে পুরোনো copy-তে write বন্ধ করুন।

অ্যাপ checkpoint-এর পাশে স্থায়ী `<checkpoint-name>.lock` ফাইল রাখে। অ্যাপ চলার সময় ফাইলটি মুছবেন না, নাম বদলাবেন না বা প্রতিস্থাপন করবেন না। Directory-টি সুরক্ষিত রাখুন এবং `flock` সমর্থন করে এমন filesystem ব্যবহার করুন। এটি advisory lock, তাই সব writer-কে checkpoint mode ও একই lock মেনে চলতে হবে। Database ও checkpoint দুটোই বদলানোর ক্ষমতা থাকলে এই lock সেই পরিবর্তন শনাক্ত করে না।

## Phase 06 · যাচাইকৃত reviewer ও restart-এর পর approval

Phase 06 আলাদা, opt-in লোকাল service। পুরোনো CLI ও audit আলাদা রাখুন। এই মোডে Linux kernel Unix socket-এর সংযোগকারী process-এর UID জানায়। Service সেই UID-কে allowlist ও নির্দিষ্ট request-এর reviewer-এর সঙ্গে মেলায়। কোনো password বা TCP listener লাগে না। নতুন Python dependency নেই।

### Linux-এ প্রস্তুতি

1. প্রশাসক একটি dedicated non-root service account ও পৃথক reviewer/submitter Linux account বরাদ্দ করবেন। Reviewer এবং submitter-কে socket access group-এ দিন। Service account-এর UID allowlist-এ দেবেন না। App code/venv এবং directory-গুলোর parent path ওই ব্যবহারকারীদের writable করবেন না।
2. Service account-এর মালিকানায় একটি নতুন `STATE` directory (mode `0700`) এবং একটি আলাদা `SOCKET_DIR` (mode `2750`, group socket access group) তৈরি করুন। Group-কে socket directory-তে প্রবেশের অনুমতি দিন, লেখার অনুমতি দেবেন না। Socket নিজে `0660` হবে। এই path-গুলো repo-এর বাইরে রাখুন।
3. STATE-এ বিদ্যমান scope format অনুযায়ী `scope.json` এবং `access.json` রাখুন। উদাহরণ `{"submitters":[1101],"reviewers":[1102]}`। প্রকৃত স্থানীয় UID ব্যবহার করুন। Revocation-এর জন্য allowlist atomically বদলান। UID পুনর্বণ্টনের আগে সংশ্লিষ্ট pending review বাতিল হিসেবে বিবেচনা করুন এবং নতুন review তৈরি করুন।
4. Service account থেকে চালান (STATE ও SOCKET_DIR-এর আসল path বসান):

```bash
.venv/bin/python -m app.review_service --state STATE --initialize
.venv/bin/python -m app.review_service --state STATE --socket SOCKET_DIR/review.sock --socket-gid SOCKET_GID
```

Initialize শুধু নতুন state-এর জন্য। পুরোনো audit database এখানে সরাবেন না। Client account থেকে `.venv/bin/python -m app.review_client --socket SOCKET_DIR/review.sock --socket-gid SOCKET_GID REQUEST.json` চালান।

| কাজ | REQUEST.json-এর নমুনা |
| --- | --- |
| Submit | `{"action":"submit","asset_id":"sample-inventory","observation":"লোকাল তথ্য","reviewer_uid":1102}` |
| সিদ্ধান্ত | `{"action":"decide","operation_id":"<submit response-এর ID>"}` |
| Draft | `{"action":"draft","operation_id":"<একই ID>"}` |

Client সিদ্ধান্ত নেওয়ার আগে preview দেখায় এবং terminal-এ `approve` বা `reject` চায়। অনুমোদিত UID সরাসরি protocol client চালাতেও পারে। Kernel account যাচাই করে, মানুষের উপস্থিতি বা নতুন করে login যাচাই করে না। Shared বা compromised account ব্যক্তি-পরিচয় নিশ্চিত করে না।

### Restart, মেয়াদ ও recovery

Pending review ৩০ মিনিট পর্যন্ত থাকে। Scope policy বা sanitized evidence বদলালে নতুন request দিন। Decision commit হওয়ার পরে reply হারালে আবার approve করবেন না। একই reviewer, operation ও মেয়াদের মধ্যে `draft` দিয়ে দেখুন। Service crash-এর পরে stale socket থাকলে service বন্ধ আছে নিশ্চিত করে শুধু ওই socket সরিয়ে restart করুন। Audit lock file রেখে দিন।

Backup করার সময় service বন্ধ রাখুন এবং Phase 05 verified backup-এর সঙ্গে checkpoint, sanitized evidence files এবং trusted config-এর সুরক্ষিত snapshot রাখুন। নতুন private state directory-তে matching verified ledger copy ও evidence restore করুন। মূল state overwrite করবেন না। পুরোনো service বন্ধ রেখে cutover করুন। Missing evidence, checkpoint mismatch বা expired approval হলে draft বন্ধ থাকে। Checkpoint ও SQLite প্রকাশের মাঝখানে crash হলে স্বয়ংক্রিয় repair নেই। আলাদা বাহ্যিক trust anchor নেই।

### সর্বশেষ যাচাই · ২০২৬-১১-২২

Phase 06-এর পূর্ণ pytest suite: 85 passed, 2 skipped। অতিরিক্ত 15টি synthetic acceptance check পাস করেছে; approval-এর আগে ও পরে পৃথক process restart, replay blocking, submitter/revoked reviewer rejection এবং draft retrieval যাচাই হয়েছে domain স্তরে। 22টি Python file compile হয়েছে, pip check-এ broken requirements নেই, এবং 36টি source/test/config/doc file-এর পরিচিত credential-pattern scan-এ কোনো match নেই।

এই Work host-এ SO_PEERCRED ও Unix socket bind EPERM দেয়; sudo-ও “no new privileges” কারণে চলেনি। কোনো temporary account/group তৈরি করা হয়নি। তাই বাস্তব পৃথক UID/GID, socket 0660, outside-group connection denial এবং ledger/checkpoint/lock/access/scope/evidence-এর সরাসরি read/write denial এখনো যাচাই বাকি। 2750 directory validation-এর local test পাস হলেও এটি group isolation-এর প্রমাণ নয়। নিয়ন্ত্রণ এড়িয়ে পরীক্ষা করা হয়নি। Phase 06 deployment acceptance সম্পূর্ণ নয়।

এই যাচাইয়ে local main HEAD ছিল b2155e18317570b6c5c18f20be9e9a2023fdf18f; Phase 06 changes uncommitted। উপরের পুরোনো phase-এর status/Git বর্ণনা ঐতিহাসিক; বর্তমান runtime ফল এই অনুচ্ছেদে দেওয়া হলো।

### Phase 06 integration package · ২০২৬-১১-২২

এই handoff-এর পরের Work যাচাইয়ে Linux socketpair থেকে kernel UID পাওয়া গেছে। AF_UNIX stream socket তৈরির সময় EPERM পাওয়ায় live listener restart পরীক্ষা চালানো যায়নি। ওই পরীক্ষার capability probe এখন socket তৈরি ও bind উভয় জায়গার EPERM-এ skip করে। সার্ভিসের runtime কোড অপরিবর্তিত। পূর্ণ suite-এ ৮৬ পাস, ১ skip। Parrot Linux-এ পৃথক service, reviewer, submitter এবং socket group-এর বাইরের account দিয়ে acceptance চালান।

`access.json`-এ reviewer ও submitter UID তালিকা আলাদা রাখুন এবং service UID বাদ দিন। একই UID দুই তালিকায় থাকলে সার্ভিস উভয় ভূমিকায় সেটিকে অনুমতি দেয়। একটি অনুমোদিত UID নিজের দায়িত্বের জন্য বরাদ্দ কাজেই ব্যবহার করুন।

## Phase 07 · লোকাল inventory review demo

বিদ্যমান `.venv` ব্যবহার করে প্রজেক্ট ফোল্ডার থেকে চালান।

```bash
demo_dir="$(mktemp -d)"
.venv/bin/python -m app --phase07 \
  --scope config/scope.versioned.example.json \
  --input config/phase07.example.json \
  --audit-db "$demo_dir/demo.sqlite3"
```

Preview-তে `Possible missing inventory owner` ও `Confidence: unverified` দেখাবে। Reviewer-এর নাম লিখে `yes` দিলে সিদ্ধান্ত audit ledger-এ জমা হবে এবং `Defensive review draft` দেখা যাবে। অন্য উত্তর দিলে draft তৈরি বন্ধ হবে। `--request-id demo-1` দিলে একই audit database-এ ওই ID দিয়ে দ্বিতীয় সিদ্ধান্ত আটকে যাবে।

Input JSON-এ স্থানীয় `asset_id`, `evidence.owner_status` (`listed`, `missing` বা `unknown`) এবং আগে থেকে পরিষ্কার করা `evidence.observation` দিন। Scope v1-এর allowlist-এ ID স্পষ্টভাবে লিখুন। Exclusion আগে কার্যকর হয়। `--phase07` হলো offline mock mode। এই CLI-তে নাম স্বঘোষিত এবং pending state চলতি process-এ থাকে। Authenticated review-এর জন্য বিদ্যমান Phase 06 service ব্যবহার করুন।

ভবিষ্যতে অনুমোদিত defensive assessment-এর জন্য `app.providers.AssessmentProvider` interface ব্যবহার করা যাবে। Provider বাছাই opt-in রাখুন, credential environment বা secret manager থেকে নিন, এবং input সীমা, redaction, timeout ও output validation বজায় রাখুন। বর্তমান demo-তে API key লাগে না।


Phase 08A deployment and acceptance instructions are in [docs/PHASE08A_RUNBOOK.md](docs/PHASE08A_RUNBOOK.md).

## Phase 09B · offline synthetic advisory contract

The isolated `app.advisory` package implements a synthetic-only advisory contract using a fixed, SHA-256-pinned package fixture and a deterministic in-process fake transport. It is separate from the LangGraph local review flow and the authenticated Unix-socket approval service. It cannot approve or mutate a review. No live provider, network call, external inference, credential, or fallback exists in this phase.

See [Phase 09B architecture and security boundaries](docs/PHASE09B_OFFLINE_ADVISORY.md), [installation](docs/PHASE09B_INSTALL.md), [test report](docs/PHASE09B_TEST_REPORT.md), and [known limitations](docs/PHASE09B_KNOWN_LIMITATIONS.md). The original `MANIFEST.json` and `SHA256SUMS.txt` remain the Phase 08A baseline; the complete distribution uses the separate `PHASE09B_MANIFEST.json` and `PHASE09B_SHA256SUMS.txt`. Run the isolated tests with:

```bash
python -m pytest -q tests/test_advisory_contract.py tests/test_advisory_coordinator.py tests/test_advisory_validation.py tests/test_advisory_boundaries.py
```

The package is an offline implementation candidate, not a production LLM integration. Phase 08A remains NOT ACCEPTED for deployment until its independent host and release gates are closed.
