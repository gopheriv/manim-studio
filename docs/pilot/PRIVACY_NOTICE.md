# Manim Studio pilot: privacy notice and retention

<!-- Operator: fill in the bracketed items and have them reviewed before inviting anyone. -->
**Operator:** [operator to fill in: organization and contact]. **Effective date:** [operator to fill in].

This covers the invite-only pilot. AI features are **disabled**: no prompt, project or frame is sent to an AI
provider. If AI is enabled later, this notice will be updated first ([what would be sent](../AI_DATA.md)).

## What is stored

| Data | Purpose | Where | Kept for |
| --- | --- | --- | --- |
| Username and a salted PBKDF2 password hash | Sign-in | PostgreSQL | Until the account is deleted |
| Session record (a hash of the token) | Staying signed in | PostgreSQL | 12 hours, or until sign-out |
| Projects, scenes, revisions and templates | Your work | PostgreSQL | Until you or the operator delete them |
| Uploaded assets | Your work | Artifact store | Until deleted; counts toward your quota |
| Rendered MP4s, manifests and render logs | Your exports | Artifact store and PostgreSQL | Until you delete the render; MP4s count toward your quota |
| Daily usage counters | Quotas | PostgreSQL | Per UTC day |
| Request logs (time, route, status, duration, request ID, client address) | Security and operations | Container logs on the server | At most about 50 MB per service (five 10 MB files); the oldest entries are overwritten first, so the period depends on traffic |
| Encrypted backups of all of the above | Recovery | Off-host restic repository | 7 daily, 4 weekly and 6 monthly snapshots |

Request telemetry records routes and timings, not project content or passwords. Session cookies are `Secure`,
`HttpOnly` and `SameSite=Strict`, and no tracking or analytics cookies are used.

## Who can see it

Only your account can read your projects, assets, templates, renders and AI runs. The release checks test this with
exact IDs. The operator can access the server and its backups for operations and support. Data is not sold or
shared, except with the hosting and storage providers that run the service: [operator to fill in].

## Your choices

- Delete individual renders, assets, projects and templates yourself in the editor.
- To export or delete all of your data, or to close your account, contact [operator to fill in]. Self-service export
  and deletion will be listed here once available. Deleted data leaves the backups when its last snapshot expires,
  after at most six months.

Questions: [operator to fill in: contact].
