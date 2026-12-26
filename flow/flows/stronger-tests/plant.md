Read `{{file}}` and the tests of it. Think up at most {{most}} small bugs that somebody could really make in `{{file}}` and that you expect the tests to miss. Change no file; `{{run}}` runs the tests.

- Good ones: a limit off by one, `<` for `<=`, a condition turned round, a case or an argument forgotten, a wrong default, a wrong value at an edge.
- Each one has to change what the code does for some input a caller could give. No change of a comment, a message, a name or the speed.
- Each one breaks something different.
- **What the code does today has to be right there,** by its documentation, its names, a comment, a test or a caller, because the new test will ask for exactly that. When today's result looks wrong itself, do not use the place: put it into `suspects`, one sentence with the input, what comes out and what should.

For each: `old`, the piece of code copied exactly, whitespace included, long enough to stand only once in the file; `new`, the same piece with the bug; `why`, an input for which the result is now wrong, with both results; `today`, what says that today's result is the right one (quote it, and where it stands).
