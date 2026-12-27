Somebody fixed the bug below in this repository; `git diff {{base}}` shows the fix. Fixes like this are often half fixes: the reported example works, and a neighbour of it is still wrong. You did not write it. **Find what it misses, and prove it with a test.**

THE REPORT
{{issue}}

WHERE TO LOOK
{{look}}

{{told}}

How:
1. Try your suspects by running small pieces of code. Reading alone does not count.
2. When one is wrong **by the report, by the documentation or by how the code treats its siblings**, add a test for it to the project's own test files. Its expected value comes from those words, not from your taste.
3. The check runs `{{run}}` and wants it to fail: your test shows the gap. Everything else must still pass.

Change test files only. One or a few tests for the clearest gap are enough. If you tried them all and nothing is wrong, change nothing and say so: that is a good result.
End with: the gap in one sentence, and the exact words of the report or the documentation it goes against.
