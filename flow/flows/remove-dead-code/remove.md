A tool says that nothing uses this:

    {{id}}

First look for a use that the tool cannot see: its name in a string, in configuration, a template, a script or the documentation, a call by name, a plugin, or a public name that other projects import. **If it may be in use, change nothing and record `skip` with where you saw it.**

If nothing uses it, remove it, and with it only what was there for it alone: its imports, its helpers, its documentation, and the tests that test nothing else. Change nothing besides. This has to pass afterwards:

    {{test}}

{{remove_note}}
