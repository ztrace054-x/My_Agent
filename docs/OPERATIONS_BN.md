# বাংলা পরিচালনা নির্দেশিকা · Phase 08A candidate

**বর্তমান অবস্থা** — Parrot Linux-এ চার অ্যাকাউন্টের পরীক্ষা বাকি। এই প্যাকেজটি পরীক্ষার জন্য। চলমান সার্ভিসের state directory ব্যবহার করবেন না।

১. আলাদা ডিরেক্টরিতে ZIP খুলুন। সেখান থেকে `sha256sum -c SHA256SUMS.txt` চালান। কোনো ফাইলে FAILED দেখালে থামুন। Git preflight-এর জন্য মূল repository-তে baseline commit-এর প্রমাণ এবং এই candidate-এর পর্যালোচিত commit লাগবে। প্রস্তাবিত branch `security/08a-checkpoint-recovery`। ZIP খুললেই Git history পাওয়া যায় না।

২. CPython 3.12 ও Linux x86_64-এ আলাদা virtual environment তৈরি করুন। সেখানে `python -m pip install --only-binary=:all: --require-hashes -r requirements-linux-cp312.lock` ও `python -m pip check` চালান। অন্য architecture বা Python version হলে উপযুক্ত যাচাইকৃত lock লাগবে। প্রজেক্টের মূল directory থেকে `python -m pytest -q -rs` চালান। SKIPPED হলে কারণটি লিখে রাখুন।

৩. চারটি আলাদা non-root account লাগবে — service, reviewer, submitter ও outsider। আসল UID/GID ও fresh login-এর group তালিকা ব্যবহার করুন। কেবল অনুমোদিত account-গুলো socket group-এ রাখুন। প্রশাসকের নিয়ন্ত্রণে checkout, interpreter ও fixture mapping রাখুন। কোনো client যেন এগুলো পরিবর্তন করতে না পারে। `docs/PHASE08A_RUNBOOK.md`-এ JSON নমুনা এবং `verification/PHASE08_ACCOUNT_SETUP_BN.md`-এ account প্রস্তুতির ধাপ আছে।

৪. নতুন service-owned private state directory-র mode 0700 এবং আলাদা socket directory-র mode 2750 দিন। socket directory-র group হবে নির্ধারিত socket group। state directory-তে শুরুতে কেবল service-owned 0600 access.json ও scope.json থাকবে। পুরোনো database, socket বা evidence সরিয়ে নতুন পরীক্ষার ভান করবেন না।

৫. অনুমোদিত administrator হিসেবে যাচাইকৃত checkout থেকে নিচের কমান্ডটি চালান। চারটি argument নিজের আসল তথ্য দিয়ে বদলাবেন। শেষ argument হবে root-owned mapping ফাইলের absolute path।

```sh
sudo bash verification/run_parrot_acceptance.sh /opt/my-agent-venv BRANCH RELEASE_COMMIT /etc/my-agent/phase08a-fixture.json > /absolute/private/results/acceptance-result.json
```

ফলাফলটি checkout-এর বাইরে রাখুন (যেমন redirect-এ /var/tmp-এর নিজের private directory ব্যবহার করুন)। checkout-এর ভেতরে নতুন output ফাইল হলে Git preflight থামবে। বাস্তব expiry পরীক্ষা করতে ৩০ মিনিটের একটু বেশি সময় লাগে। শেষ JSON-এ ২৪টি case-এর প্রত্যেকটির ফল দেখুন। ব্যর্থ হলে fresh fixture দিয়ে পুনরায় পরীক্ষা করুন। ব্যক্তিগত evidence বা credential শেয়ার করবেন না।

৬. পরীক্ষার বাইরে নতুন private state প্রস্তুত করার পরে service account দিয়ে `python -m app.review_service --initialize --state STATE` একবার চালান। তারপর `python -m app.review_service --state STATE --socket SOCKET --socket-gid GID` চালান। client-এ `python -m app.review_client --socket SOCKET --service-uid UID request.json` ব্যবহার করুন। submitter একটি synthetic observation পাঠাবেন। reviewer preview দেখে terminal-এ সিদ্ধান্ত দেবেন। draft নেওয়ার সময় একই assignment, policy ও সময়সীমা যাচাই হয়। কোনো রিপোর্ট নিজে থেকে প্রকাশিত হয় না।

৭. সংযোগ বিচ্ছিন্ন হলে একই submit পুনরায় পাঠাতে আগে থেকেই একই ৩২ অক্ষরের lowercase hexadecimal request_id দিন। response-এর operation_id সংরক্ষণ করুন। request_id ছাড়া পুরোনো request পুনরায় পাঠালে নতুন operation তৈরি হতে পারে।

৮. restart-এর সময় audit ও checkpoint মিললে কাজ চলবে। অসমাপ্ত mutation-এর প্রমাণ ঠিক থাকলে service সেটি একবার সম্পন্ন করে। mismatch, missing pin বা corrupted intent হলে service বন্ধ রেখে state, checkpoint, intent ও evidence সংরক্ষণ করুন। নিজে pin সম্পাদনা বা delete করবেন না। verified backup আলাদা private directory-তে restore করে যাচাই করুন। enrollment অসমাপ্ত থাকলে পুরোনো fixture অক্ষত রাখুন। ADR-002-এ প্রতিটি অবস্থার সিদ্ধান্ত দেওয়া আছে।
