# Phase 08A account setup

প্রথমে preflight চালিয়ে লোকাল baseline মিলান। এরপর বিদ্যমান অ্যাকাউন্টের মধ্যে service, reviewer, submitter ও outsider ভূমিকা ঠিক করুন। নির্বাচিত অ্যাকাউন্টগুলোর নাম জানা হলে preflight-এর অতিরিক্ত argument হিসেবে চারটি নাম দেওয়া যাবে। নতুন অ্যাকাউন্ট বা group প্রয়োজন হলে বিদ্যমান নাম ও membership দেখে আলাদা অনুমোদন নিন।

Service-এর source ও virtual environment এমন জায়গায় রাখুন যেখানে service ও প্রয়োজনীয় client পড়তে পারে এবং client বদলাতে পারে না। Source, virtual environment ও তাদের parent path-এ ACL এবং symlink target-ও দেখুন। Synthetic state ও socket-এর জন্য আলাদা directory ব্যবহার করুন। Service state mode 0700 এবং socket directory mode 2750 রাখুন। Socket group-এ reviewer ও submitter রাখুন। Outsider ওই group-এর বাইরে থাকবে।

প্রকৃত UID দেখে synthetic access.json তৈরি করুন। Reviewer ও submitter তালিকা আলাদা রাখুন। Service ও outsider UID বাদ দিন। Membership বদলালে নতুন login session-এ id দিয়ে ফল দেখুন। বিদ্যমান production state বা audit file ব্যবহার করবেন না।
