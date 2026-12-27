Somebody audited `{{id}}`, in `{{place}}`, and wrote the findings into `{{found}}`. A command confirmed each one, but a command cannot tell whether the claim is true or matters. **You try to refute each finding.**

What the auditor was asked:

{{what}}

For each finding, read the places it names and what stands around them, and run its `repro`. Then add two fields to its entry and change nothing else:
- `real`: false when the claim misreads the text, when the repro shows something else than the claim, when it is one of the things that are not a defect, when nobody who follows the instructions would be misled, or when it repeats another entry. Otherwise true.
- `because`: one sentence with what decided it.

The check exits 0 when every entry has both.
