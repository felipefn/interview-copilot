+++
title = "Git Merge, Rebase, and Branching Strategies"
source = "https://git-scm.com/docs/git-rebase"
version = "Git 2.x; check repository policy for merge and force-push permissions"
verified = "2026-12-09"
+++

# Git Merge, Rebase, and Branching Strategies

## Commit topology and integration

A fast-forward moves a branch reference to its descendant. When two histories diverge, a normal merge creates a commit with both histories as parents. Rebasing replays selected commits onto a new base, which generally gives the replayed commits new IDs. A squash merge creates one new commit containing the combined changes and does not record the source commits as merged parents. Choose topology according to whether ancestry, change granularity, or linear review history is important.

## Updating a feature branch

Use a merge when teammates depend on existing branch history. Rebase a private branch to simplify review or resolve conflicts before integration, provided the team's policy permits it. Resolve conflicts against the intended behavior, because a clean textual merge can still introduce a semantic regression.

```bash
git fetch origin
git rebase origin/main
# After resolving each conflict
git add path/to/file
git rebase --continue
```

Use `git rebase --abort` to restore the starting state if the operation goes wrong. If a reviewed branch already exists remotely and a coordinated rewrite is authorized, check the remote tip and use `--force-with-lease` per team policy.

## Branch policy and validation

Short-lived branches reduce drift and let CI run frequently against the integration branch. Release branches are useful when several supported versions require independent patches, at the cost of backports and divergence. Review graph and patch ranges after conflicts, run tests on the integrated commit, and pin the artifact to that commit ID. Test CI against merge results so green branch runs do not mask compatibility failures at integration time.

See the [Git merge manual](https://git-scm.com/docs/git-merge).
