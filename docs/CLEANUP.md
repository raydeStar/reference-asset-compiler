# Retention and cleanup

*Type: reference*

Keep **one current build and one rollback** worth of reproducible scratch per
asset and workstream. Keep the evidence for every decision. Check for surplus
scratch at the end of each successful iteration, while its purpose is clear.

## What stays

- Keep original references and hashes, selected authorities, editable finishes,
  production topology, textures, rigs, exports and published packages.
- Keep recipes, settings, seeds, tool versions, logs, review sheets, fixed
  views, approval and rejection records, validation evidence and final hashes.
- Protect pending comparisons and hand-edited candidates. Pin the whole attempt
  before using any intermediate as a source, authority or external dependency.
- Preserve ledger inputs and outputs, frozen [polish attempts](POLISH_WORKFLOW.md),
  reusable or paid model results, active jobs, shared caches and the legacy
  checkout. A Git ignore rule says nothing about whether a file is disposable.

## Automatic cleanup for new game reviews

The [game review runner](GAME_REVIEW.md) registers a new `work/.../attemptNN`
only after import and the review sheet succeed. It keeps full scratch for the
two newest registered completions in the same parent directory for the same
character and Unreal project. Versions can change between reviews. An early
`-Through` exit, failed job or existing pre-policy attempt never enrolls.

- Pass `-Keep` when starting a review to keep its full working set indefinitely.
  A pinned review can still count as a recent completion.
- To pin an existing attempt, put an empty `.rac-keep` file in its directory.
  Put one in the parent directory to suspend rotation for the whole series.
  Pin before the next run. A marker cannot restore retired files.
- Run `rac retention .\work\<asset>\game` to preview counts and estimated
  logical bytes. The command is read-only. It estimates older legacy scratch
  separately as if the same two-build rule had applied. Those bytes are never
  automatically removed. Hash checks, dependencies and disk compression can
  reduce the actual saving.

Only generated single-mesh GLBs, intermediate rig and Manny files in stages
01–03, and recorded raw motion frames with a verified `motion.jpg` qualify.
The runner keeps `04-finish` for `-ReuseFrom`, `05-export`, engine content,
baseline captures, the images used by `-Compare` and every review sheet.
It never removes an attempt directory. Earlier receipts still describe the
original run, even when some recorded intermediate paths have since retired.

`review-scratch.json` records eligible files, sizes and hashes at completion.
The runner checks the source, finish, export, sheets and previous rollback
before retiring unchanged scratch. It skips linked files, pinned or
ledger-bearing attempts, and attempts supplying a sibling job's source.
`review-retired.json` records what was actually removed, including partial
cleanup if a file is locked. A housekeeping error leaves the review usable.

## Other workflows

Apply the two-build target manually. Once a candidate is explicitly rejected
or superseded and no longer needed, discard only reproducible intermediates,
redundant renders, texture trials or temporary round trips. Verify every
staging copy against the retained package by relative path, size and hash
before removing it. Keep unique files, pending work and any uncertain inputs.
Check ownership before clearing rebuildable engine caches or unused tool
environments. Record what changed and measure free space before and after.
