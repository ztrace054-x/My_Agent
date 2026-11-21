# MY_AGENT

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
python3 --version
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
.venv/bin/python -m pytest -q
```

এই পর্যায়ের লক্ষ্য Python 3.13.5। বিদ্যমান `.venv` থাকলে সেটি পুনরায় তৈরির কমান্ড বাদ দিন।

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

বর্তমান কানোনিক্যাল ফোল্ডারকে Git repository হিসেবে শনাক্ত করা যায়নি। কোনো GitHub remote যাচাই করা হয়নি।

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
