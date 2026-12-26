We move one part of a program to another language or stack. Before anything is rebuilt, write down what it does today, as a list of cases. A script then records what the old code answers to each, and the new code must answer the same.

The part: {{part}}. The old code:
{{files}}

Write `{{cases}}`: a JSON array with at least {{least}} cases, each

    {"name": "short and unique", "why": "the branch or the rule of the old code it shows", "input": ...}

- `input` is what this command gets on stdin, a string as it is and anything else as JSON: `{{ask_old}}`. Its output is the answer. Run it to see.
- **Read the code first, then cover every branch of it:** each option, each error, each way a value is cleaned or changed; values that are missing, empty, very long, of the wrong kind, in another alphabet; options that work against each other.
- **What looks like a mistake is a case too.** People may rely on it.
- Two cases that go the same way through the code are one too many.
- Leave out what changes from run to run, such as the time, and what the part does not do itself.

Change no other file. The check says whether each case gets the same answer twice.
