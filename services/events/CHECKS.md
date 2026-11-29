# Sequential hypothesis review

This module records external assessments and proposed state changes. It does not
calculate acoustic compatibility, associate sensor readings or infer coordinates.

Use the existing batch or service command with `--view`. The optional
`--checks-file PATH` takes a JSON array, processed in its supplied order.
`checks_example.json` is illustrative: its hypothesis and observation IDs must
match the active window before it can be used.

Each entry identifies the target hypothesis and the reviewed observation by
(device_id, observation_id, block_part). `base_revision` is the current number
of history entries (initial registration is revision 1; automatic input validation is revision 2 for impulse records). The three feature
checks have a status (compatible/conflict/unknown), a reason, and an optional
score in [0,1]. Unknown checks cannot have a score. The supplied decision is
accepted/rejected/unknown. Accepted decisions cannot contain conflicts or
have all features unknown. No numeric thresholds are inferred.

`proposed` is optional and may update start, end, parameters, status or region.
Omitted top-level fields are preserved. Supplied parameter objects replace the
parameter with the same name; other parameters are preserved. Supplied time
bounds replace the full corresponding interval. Rejected/unknown decisions
retain the prior state. An already accepted observation component cannot be
accepted or reviewed again for the same hypothesis. Each Dual component is
identified separately. Confidence is not automatically recalculated.

The Hypotheses GUI shows all hypotheses and the per-device review history.
Selecting a revision row displays its individual reasons and before/proposed
states. Devices without a supplied review show Not reviewed, not Rejected.

Input validation records only the originating measurement; it does not assess inter-device compatibility.
