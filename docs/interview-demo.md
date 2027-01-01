# Interview walkthrough

[Live demo](https://mobile-number-search.vercel.app/) · [Hosted benchmark](turso-vercel.md#cold-start-retest)

## Three-minute demo

1. **Show the search problem.** Click `XXXXX12345` and search. Point out that the fixed suffix is highlighted in the results. Add `X9X9X9X9X9X` to show an 11-position alternative. Explain that a 10-position input can match a national number stored with a country code and that **Exact length only** is available when the full length matters.
2. **Find and compare candidates.** Apply an inclusive range or sort by **Longest digit repeat**. Step through one page. Describe the sort as a concrete V1 rule that can be changed if the product needs a different definition of a desirable number.
3. **Show the failure case live.** Open a second browser profile or private window. In both, search for the same available result using **Exact length only**. Click **Hold** in the first window, then try the stale result in the other. Show the winner’s countdown and the second browser’s clear explanation. Refresh the winner’s tab to show the hold persists.
4. **Show the evidence.** Open the [hosted cold-start report](turso-vercel.md#cold-start-retest). Show the success counts, dropped-iteration count, and p95 latencies. The [local SQLite test](benchmark.md) measured a separate environment.

## STAR answer

**Situation.** “The assignment was to let people find mobile numbers by patterns across up to nine million entries. Two people could see the same available number, so I also had to handle both selecting it at once.”

**Task.** “I needed to deliver a usable search flow and show that it stayed responsive under mixed traffic, while one person at most could hold a number at any moment.”

**Action.** “I indexed digits by position so suffixes and scattered patterns could both match exactly. The database decides holds in one atomic statement. Hosted load tests hit Turso’s connection limit, so I closed read streams immediately and batched overlapping reads and hold writes. I then reduced Vercel startup work with on-demand bitmap loading and asynchronous hold handling. I ran the full mixed load against a fresh deployment without sending it any warm-up traffic.”

**Result.** “The hosted cold-start test completed 6,000 searches and 3,600 successful holds in a 60-second run on nine million synthetic records. There were zero drops and zero HTTP errors. Search p95 was 217 ms and hold p95 was 967 ms. The two-browser test produced one confirmed hold and one conflict, and the held number disappeared from search.”

The hosted result covers a one-minute burst against the existing Turso Mumbai catalog on fresh Vercel instances. A production capacity claim would require a longer test with representative traffic and a deployment budget. The founder can confirm whether longest consecutive digit repeat matches how users want to rank numbers.
