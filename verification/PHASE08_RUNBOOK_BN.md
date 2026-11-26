# Phase 08A runbook

## 1. Package ও baseline

ZIP আলাদা directory-তে extract করুন। সেখানে `sha256sum --check SHA256SUMS.txt` চালান। এরপর `bash preflight.sh` চালান এবং আউটপুট পাঠান। Exit 1 হলে branch বা commit পরীক্ষা করুন। স্ক্রিপ্ট Git fetch, group change বা service start করে না।

## 2. Account ও path

চারটি fresh login session-এ `id` চালান। Private state ও socket-এর স্থায়ী path বাছাইয়ের পর `python3 isolation.py --help` দেখে প্রতিটি client role-এর checks চালান। Fixture তৈরি ও account পরিবর্তন এই স্ক্রিপ্টের বাইরে আলাদা অনুমোদিত ধাপ।

## 3. Review workflow

Phase 06 README-এর initialize command শুধু নতুন synthetic state-এ চালান। এরপর service হিসেবে start করুন। Reviewer ও submitter হিসাবে README-এর review_client দিয়ে matrix-এর synthetic কাজগুলো চালান। Approval prompts-এ reviewer নিজে সিদ্ধান্ত দেবেন। Operation ID এবং status নথিভুক্ত করুন। Private evidence বা credential output পাঠাবেন না।

## 4. Restart

Running service-এর UID, PID, start time এবং socket mode নথিভুক্ত করতে service session-এ `python3 lifecycle.py --help` দেখে snapshot নিন। নিজের controlled foreground service স্বাভাবিকভাবে থামান। একই state নিয়ে পুনরায় চালিয়ে snapshot নিন এবং আগের operation ID দিয়ে pending review বা approved draft যাচাই করুন। PID evidence একা persistence প্রমাণ করে না। Verify audit চালিয়ে matrix L1–L4 পূরণ করুন। মেয়াদ শেষ হলে আলাদা synthetic run করুন।
