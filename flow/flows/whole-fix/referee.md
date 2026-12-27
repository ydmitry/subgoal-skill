A bug was reported and fixed. A reader now claims that the fix is incomplete, and added a test that fails. You decide whether the test asks for something people are entitled to. Do not change any file.

THE REPORT
{{issue}}

THE CLAIM
{{claim}}

The test was added in these files (`git diff HEAD~1` or `git diff {{base}}` shows it):
{{files}}

- `only_tests`: were only tests, or data for tests, changed by the reader?
- `demanded`: does the test's expected result follow from the report, from the documentation in this repository, or from how the same code treats the like cases? Look it up. Say false when it is only one of several sensible choices, a new feature, or behaviour that was there before the fix and that nobody complained about.
- `by`: one sentence with the gap and the words that demand it, or why nothing does.
