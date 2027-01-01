# FreshThreads billing agent instructions

## Production changes require explicit signoff

- For every change, develop and test locally or in an isolated preview first, then give the user a concrete result to review.
- STOP before any production deployment or production mutation. Obtain explicit user approval for the specific reviewed release/change and production target in the current conversation. Approval for an earlier release does not carry forward.
- Requests to build, fix, add a feature, test, commit, push, or follow the usual workflow do not authorize production deployment. Passing tests does not authorize deployment. Silence is not approval.
- This gate includes application releases, live website publishing, production configuration or dependency changes, service restarts, migrations, production data changes, and rollbacks. Do not perform an unapproved production action as a test or workaround.
- Keep preview/testing isolated from production data writes. Do not push to a branch that automatically deploys to production without the same explicit signoff.
- Before requesting signoff, identify the exact commit/build or bounded change, production target, review/test results, and material effects. After approval, deploy only that approved scope. If the scope changes materially, ask again.
- Read-only production inspection is allowed when relevant. Explicit requests for a specific production data operation authorize only that named operation, not a code release.
- These instructions supersede any memory or older instruction suggesting automatic deployment after testing, committing, or pushing.

Follow DEPLOYMENT.md after the user approves a production release.
