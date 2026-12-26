Fix this bug in `{{file}}`:

{{claim}}
It goes wrong when: {{fails_when}}

`{{test}}` fails now because of it. Make it pass by fixing the code, for every such input and not only the one in the test. Do not change that test or any other.

The whole suite passed before that test came, and has to pass with your fix: run `{{run}}`. Only these new tests may fail, they are other bugs: {{others}}. When a test that was there before asks for the very result that is called a bug here, leave the code as it is and record `skip` with the name of that test.

{{fix_note}}
