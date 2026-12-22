# Identify systems by handle

Two instances of one library can register the same label under one parent.
Rejecting the second registration left callers that ignored the error with
a null system and a crash on the next call. Echo now identifies each system
by its handle and uses parent links to apply level changes to its subtree.

## Considered Options

Reporting duplicate labels through every library’s runtime constructor
would break callers and require unique parents or labels. Adding suffixes
such as `Ordo#2` would change the labels that filters expect.

## Consequences

- `echo_runtime_system_register` accepts duplicate labels and
  `ECHO_ERROR_SYSTEM_DUPLICATE` is removed. Records still carry the joined
  label, so filters match all siblings with that label. Give instances
  distinct labels or parent paths to distinguish their output.
- `echo_system_level_set` follows ancestry, so a change leaves same-named
  siblings alone. Unregistering a system moves its children to its parent.
