# Required deployment workflow

1. Save and test code locally.
2. Commit it locally.
3. Push the commit to GitHub and verify the remote commit SHA.
4. On AWS, fetch that commit from the GitHub origin and deploy that exact revision.
5. Verify live workflows and record the deployed SHA.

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
