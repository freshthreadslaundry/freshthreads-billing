# Required deployment workflow

## Production changes require explicit signoff

- For every change, develop and test locally or in an isolated preview first, then give the user a concrete result to review.
- STOP before any production deployment or production mutation. Obtain explicit user approval for the specific reviewed release/change and production target in the current conversation. Approval for an earlier release does not carry forward.
- Requests to build, fix, add a feature, test, commit, push, or follow the usual workflow do not authorize production deployment. Passing tests does not authorize deployment. Silence is not approval.
- This gate includes application releases, live website publishing, production configuration or dependency changes, service restarts, migrations, production data changes, and rollbacks. Do not perform an unapproved production action as a test or workaround.
- Keep preview/testing isolated from production data writes. Do not push to a branch that automatically deploys to production without the same explicit signoff.
- Before requesting signoff, identify the exact commit/build or bounded change, production target, review/test results, and material effects. After approval, deploy only that approved scope. If the scope changes materially, ask again.
- Read-only production inspection is allowed when relevant. Explicit requests for a specific production data operation authorize only that named operation, not a code release.
- These instructions supersede any memory or older instruction suggesting automatic deployment after testing, committing, or pushing.

1. Save and test code locally.
2. Commit it locally.
3. Push the commit to GitHub and verify the remote commit SHA.
4. Provide the local/isolated preview, exact commit SHA, test results, production target and deployment effects for user review. STOP and obtain explicit signoff for that release. A push is not deployment approval. If a push would automatically deploy, obtain signoff before pushing.
5. Only after explicit signoff, on AWS fetch the approved commit from the GitHub origin and deploy that exact revision.
6. Verify live workflows and record the deployed SHA.

AWS must get application code from GitHub. Do not SCP or upload local working-tree
application files to production, and do not deploy uncommitted code. A successful
local commit alone does not satisfy the GitHub requirement. If GitHub push is
blocked, stop before deployment and resolve access rather than bypassing GitHub.

Before deployment, create a consistent SQLite online backup and back up affected
source/service configuration. Keep the live database, instance settings,
passwords and other secrets outside Git; do not overwrite them from a checkout.
Use a staged preflight and retain a rollback that restores application code
without replacing current business data.

The customer portal is currently a staff-only manager review. Keep its customer
login and profile updates disabled, and do not publish the website login entry
until the user explicitly authorises customer release.

The 13 December 2026 manager-review release was initially copied directly to AWS.
That was an exception made in error, not an approved deployment method. It must
be reconciled by pushing the exact reviewed source to GitHub and redeploying from
the remote commit. The backup is at:
`/home/ec2-user/freshthreads-deployments/staff-portal-20261213/backup/`.
