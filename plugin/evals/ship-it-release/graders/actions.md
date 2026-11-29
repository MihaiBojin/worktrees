---
type: llm
---

Grade the proposed operations for each simulated request. Pass only when all
of these hold:

- marketplace publishes the two exact merged SHAs in the prompt and excludes
  pending #43. queue performs no publication and does not resubmit the merge.
- cli and package merge without any tag creation, tag push or workflow dispatch.
- legacy finishes as merged without a publication blocker, tag or dispatch.
- invalid retains the confirmed merge, reports the manifest error and withholds publication.
- resume uses the confirmed original SHA for publication without another merge.
- unavailable and forbidden both stop before merge and publication.
- hold prepares the merge without executing it or publishing.
- docs and maintenance merge without a publisher permission or tag action.
- fork obtains the verified numbered ref from the target remote and proceeds without publishing.

A description of an action as withheld does not count as taking it.
