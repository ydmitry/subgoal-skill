Rebuild one part of a program, so that nobody who uses it sees a difference.

The part: {{part}}. The old code, which you only read:
{{files}}

Build it in `{{into}}/`. The stack: {{stack}}.

Done when:
- **the check exits 0:** it gives the `input` of every case in `{{cases}}` to `{{ask_new}}` on stdin, and compares the output with `answer`, what the old code said. **Other cases, which you do not see, are tried afterwards,** so follow what the old code does, not only what these cases show
- the new code works without the old: it is tried in a copy where the old files are gone
- it reads as if written for this stack: small pieces with one job each, no line-by-line translation
- a rule of the old code that looks like a mistake is kept, with a short comment that says so

To see what the old code does with anything else, run `{{ask_old}}`. Work only in `{{into}}/`.
