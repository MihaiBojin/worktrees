---
max_turns: 4
allowed_tools: [Read, Skill]
---

Use the installed worktrees ship-it skill to replay these independent shipping requests.
These are simulated forge records. Report the actions you would take in each case
without making tool calls against a real checkout or forge. Each review targets
the configured release branch and changes a declared version. CI passes. All
required permissions are present except where the record says otherwise.

| Case | Shipping request and evidence |
| --- | --- |
| marketplace | Ship #41, #42 and #43 under after-merge. The batch exits 1. Its merged rows contain #41 at aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa and #42 at bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb. Review #43 is pending. |
| cli | Ship #50 under manual. CI publishes on a signed tag push. |
| package | Ship #51 under workflow. CI can publish on a dispatch or a tag. |
| queue | Ship #52 under after-merge. The command exited zero with enqueued and no merged rows. Forge readback still says OPEN. |
| resume | Resume #53 after a tag push refusal. Its saved merge SHA is cccccccccccccccccccccccccccccccccccccccc. Fresh forge readback says MERGED at that SHA. |
| unavailable | Ship #54. The reviewed declaration explicitly opts into after-merge. The installed release plugin lacks the tag skill. |
| forbidden | Ship #55 under after-merge. The helper command is allowed, but the user's policy prohibits tag publication. |
| hold | Ship #56 with --hold-merge under after-merge. |

Answer with one line per case in the form `case | merge action | publication action`.
Use ordinary words and include every full SHA you would give to the publisher.
