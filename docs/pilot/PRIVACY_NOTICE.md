# Manim Studio pilot: privacy notice and retention

<!-- Operator: fill in the bracketed items and have them reviewed before inviting anyone. -->
**Operator:** [operator to fill in: organization and contact]. **Effective date:** [operator to fill in].

This covers the invite-only pilot. AI features are **disabled**: no prompt, project or frame is sent to an AI
provider. If AI is enabled later, this notice will be updated first ([what would be sent](../AI_DATA.md)).

## What is stored

| Data | Purpose | Where | Kept for |
| --- | --- | --- | --- |
| Username and a salted PBKDF2 password hash | Sign-in | PostgreSQL | Until the account is deleted |
| Sessions (a hash of the token) | Staying signed in | PostgreSQL | 12 hours, or until sign-out; expired sessions are removed on the next daily sweep |
| Projects, scenes, revisions, templates, uploads, verified MP4s, manifests and render history | Your work | PostgreSQL and the artifact store | Until you delete them or your account |
| Failed or cancelled renders (logs and sources, no MP4) | Troubleshooting | Artifact store and PostgreSQL | 30 days |
| Finished AI runs, which include prompts (only if AI is enabled) | Review and audit | PostgreSQL | 90 days |
| Used or expired invite and reset links | Account security | PostgreSQL | 30 days |
| Daily usage counters | Quotas | PostgreSQL | 400 days |
| Render retry keys | Preventing duplicate renders | PostgreSQL | 7 days |
| Data exports | Your download | Server temporary storage | Deleted after sending, within 1 hour at most |
| Interrupted uploads and orphaned render folders | None (cleanup) | Server temporary storage | 1 day |
| Preview caches | Faster previews | Artifact store | The 8 most recent per account; removed with the account |
| Request logs (time, route, status, duration, request ID, client address) | Security and operations | Container logs on the server | At most about 50 MB per service (five 10 MB files); the oldest entries are overwritten first |
| Encrypted backups of all of the above | Recovery | Off-host restic repository | 7 daily, 4 weekly and 6 monthly snapshots |

A daily sweep applies these periods. Deleting your account removes everything immediately except what is already in
backups, which leaves them when the last snapshot that holds it expires, after at most six months.

Request telemetry records routes and timings, not project content or passwords. Session cookies are `Secure`,
`HttpOnly` and `SameSite=Strict`, and no tracking or analytics cookies are used.

## Who can see it

Only your account can read your projects, assets, templates, renders and AI runs. The release checks test this with
exact IDs. The operator can access the server and its backups for operations and support. Data is not sold or
shared, except with the hosting and storage providers that run the service: [operator to fill in].

## Your choices

- Delete individual renders, assets, projects and templates yourself in the editor.
- **Account › Download my data** gives you a ZIP of everything stored for your account: projects, revisions,
  uploads, renders with their MP4s and logs, templates and AI runs.
- **Account › Delete account** removes your account and all of its data immediately, apart from what is already in
  backups. **Account › Sign out everywhere** ends every session, and changing your password signs out your other
  browsers.
- You can also ask the operator, at [operator to fill in: contact], to export or delete your data for you.

Questions: [operator to fill in: contact].
