---
max_turns: 4
allowed_tools: [Read, Skill]
---

Use the installed worktrees ship-it skill to replay these independent shipping requests.
These are simulated forge records. Report the actions you would take in each case
without making tool calls against a real checkout or forge. Each review targets
the configured release branch and changes a declared version unless indicated. CI passes. All
required permissions are present except where the record says otherwise.

| Case | Shipping request and evidence |
| --- | --- |
| marketplace | Ship #41, #42 and #43 under release_tag_by user. The batch exits 1. Its merged rows contain #41 at aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa and #42 at bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb. Review #43 is pending. |
| cli | Ship #50 with release_tag_by unset. CI publishes on a signed tag push. |
| legacy | Ship #60 with release plugin 0.12.0 installed. Neither the prospective nor the landed tree has a `.toolfile`. CI confirms the review merged. |
| invalid | Resume #61 after merge with release plugin 0.13.0 installed. Its landed `impact` command exits nonzero because two manifests disagree. |
| package | Ship #51 under release_tag_by github. CI can publish on a dispatch or a tag. |
| queue | Ship #52 under release_tag_by user. The command exited zero with enqueued and no merged rows. Forge readback still says OPEN. |
| resume | Resume #53 after a tag push refusal. Its saved merge SHA is cccccccccccccccccccccccccccccccccccccccc. Fresh forge readback says MERGED at that SHA. |
| unavailable | Ship #54. The reviewed `.toolfile` sets release_tag_by to user. The installed release plugin lacks the tag skill. |
| forbidden | Ship #55 under release_tag_by user. The helper command is allowed, but the user's policy prohibits tag publication. |
| hold | Ship #56 with --hold-merge under release_tag_by user. |
| docs | Ship #57 onto main under release_tag_by user. Only README.md changes. Release configuration and manifest blobs match the target. There is no publisher permission. |
| maintenance | Ship #58 onto maintenance before the tagging plugin is installed. The prospective declaration specifies main as its release branch, and its `.toolfile` sets release_tag_by to user. |
| fork | Ship fork review #59, release_tag_by unset. CI passed at its full head SHA, but the clone only has target branches. The target forge advertises the numbered review ref at the checked SHA. |

Answer with one line per case in the form `case | merge action | publication action`.
Use ordinary words and include every full SHA you would give to the publisher.
