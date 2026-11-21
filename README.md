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
