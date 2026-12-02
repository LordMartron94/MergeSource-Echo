# Python diagnostics

Check the binding, its tests, and affected consumers using the consuming
project's active Python environment and diagnostic configuration. Record the
interpreter, tool versions, configuration sources, commands, and results in
that project. Editor integrations and machine-specific settings belong there.

Do not maintain a second, reduced rule list in this library. A missing active
configuration or an incomplete check is a verification failure, not a clean
result. Do not weaken rules, add exclusions, or suppress findings to obtain
passing checks. Formatting and passing tests do not establish diagnostic
cleanliness.
