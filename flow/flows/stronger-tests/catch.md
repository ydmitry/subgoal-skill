The tests of `{{file}}` miss a bug that somebody could make. With this change every test still passes:

```
{{old}}
```

would become

```
{{new}}
```

What goes wrong then: {{why}}

Add one test to `{{test}}` (make the file if it is not there; every test in it stays as it is) that passes on the code as it is and would fail with that change.

- Change no other file. The bug is not in the code now: a command puts it into a copy and runs `{{test}}` there.
- Test what a caller sees, the result for an input, and not how the code is written. The name of the test says what should happen.
- If no input gives a different result, write no test and say why.
