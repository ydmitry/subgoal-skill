Read `{{file}}` and the tests of it. Think up at most {{most}} small bugs that somebody could really make in `{{file}}` and that you expect the tests to miss. Change no file.

- Good ones: a limit off by one, `<` for `<=`, a condition turned round, a case or an argument forgotten, a wrong default, a wrong value at an edge.
- Each one has to change what the code does for some input a caller could give. No change of a comment, a message, a name or the speed.
- Each one breaks something different.

For each: `old`, the piece of code copied exactly, whitespace included, long enough to stand only once in the file; `new`, the same piece with the bug; `why`, an input for which the result is now wrong, with both results.
