Somebody claims a bug in `{{file}}`:

- Claim: {{claim}}
- Goes wrong when: {{fails_when}}

Prove it with one test in the new file `{{test}}`: it fails now because of this bug, and will pass once the bug is fixed. `{{run}} {{test}}` has to end with exit 1.

- Change no other file. Do not fix the bug.
- It has to fail on its assertion, the wrong result against the right one, not on an import or a typing mistake.
- The right result comes from the documentation, the names or the callers, not from the claim.
- Look for what asks for today's result, in the tests that are there and in the documentation. If something does, that is what the code should do.
- If the code does what it should, or no test can show the bug, write no test and record `skip` with the reason. That is a good result too.

{{prove_note}}
