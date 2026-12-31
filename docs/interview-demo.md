# Interview walkthrough

## Three-minute demo

1. **Show the search problem.** Click `XXXXX12345` and search. Point out that the fixed suffix is highlighted in the results. Add `X9X9X9X9X9X` to show an 11-position alternative. Explain that a 10-position input can match a national number stored with a country code and that **Exact length only** is available when the full length matters.
2. **Find and compare candidates.** Apply an inclusive range or sort by **Longest digit repeat**. Step through one page. Describe the sort as a concrete V1 rule that can be changed if the product needs a different definition of a desirable number.
3. **Show the failure case live.** Open a second browser profile or private window. In both, search for the same available result using **Exact length only**. Click **Hold** in the first window, then try the stale result in the other. Show the winner’s countdown and the second browser’s clear explanation. Refresh the winner’s tab to show the hold persists.
4. **Show the evidence.** Open the [benchmark report](benchmark.md). Distinguish the 60-second local k6 run from a deployment capacity claim. Explain that early tests exposed connection churn and that reusing readers and a writer made the system steadier under load.

## STAR answer

**Situation.** “The assignment was to let people find mobile numbers by patterns across up to nine million entries. Two people could see the same available number, so I also had to handle both selecting it at once.”

**Task.** “I needed to deliver a usable search flow and show that it stayed responsive under mixed traffic, while one person at most could hold a number at any moment.”

**Action.** “I indexed digit positions so a suffix and a scattered pattern could both find exact matches. I let SQLite own availability and put the hold check and write in the same transaction. In the UI I highlighted the fixed digits, showed a countdown for a successful hold, and gave the other person a clear way to continue searching. I tested both browser sessions against the real API and ran search and hold traffic together.”

**Result.** “On nine million synthetic records, the local benchmark sustained 100 searches and 60 successful holds per second together for one minute, with zero drops or HTTP errors. Search p95 was 4.58 ms and hold p95 was 5.15 ms. The two-browser test produced one confirmed hold and one conflict, and the held number disappeared from search.”

If asked about scale, explain the remaining verification clearly. SQLite still serializes writes, so the next capacity check is a longer mixed-load run on the intended deployment host. The founder can also confirm whether the repeat-based ranking matches how users choose their numbers.
