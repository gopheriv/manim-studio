# Manim Studio invite-only pilot: creator guide

Manim Studio turns a block graph into a ManimCE animation and exports a verified MP4. During the pilot, accounts are
by invitation only. There is no sign-up page. AI features are switched off.

## Before you start

- The operator sends you a username and a one-time setup link or password through a separate channel. Use the exact
  address in that message, and only a current desktop browser.
- Your work is private to your account. Other pilot creators cannot see your projects, uploads, templates or videos,
  even if they know their IDs.
- You can store up to the quota the operator set; the default is 2 GiB of uploads and published MP4s. The
  **History** tab shows how much you use and lets you delete MP4s you no longer need.

## Your first video: about ten minutes

1. Sign in, then choose **Examples › Algebra · Shift a parabola**. A three-step lesson panel opens.
2. **Step 1: edit.** Press **Select Shift block**, then change **Shift y** in the inspector, for example to 3.
3. **Step 2: save and check.** Press **Save project**, then **Preview frame** to see one frame rendered by Manim.
   Reload the page to confirm your change was saved.
4. **Step 3: export.** Press **Render scene**. The status moves through queued, preparing, rendering, encoding and
   verifying. When it shows **Download MP4**, download your video. **Manifest** shows the checks the MP4 passed.

Every render runs in an isolated sandbox with fixed time and memory limits. You can render one video at a time and
queue up to four.

## Working on your own

- **Examples** opens an editable copy of any of the 20 lessons. **Open project** returns to saved work.
- Drag blocks from **Components** and connect matching ports. Use **Timeline** for start, duration and easing, and
  **Check layout** to find framing and overlap problems before you render.
- **History** reopens earlier renders with their logs and MP4s. Delete old renders there to free storage.
- **Sign out** ends your session on the server. Sessions also expire after 12 hours.
- Every night from 03:30 UTC, Manim Studio closes for a short backup window, usually a few minutes and at most
  about 20. Running renders finish first. Save your work before then.
- **Account** lets you change your password, download all of your data as a ZIP, sign out everywhere, or delete your
  account and everything in it. A forgotten password is reset with a one-time link from the operator.

## If something goes wrong

| You see | What to do |
| --- | --- |
| "Your account storage is full" | Delete old MP4s or uploads in **History** or **Assets**, then try again. |
| "Your queue already has 4 renders" or "render slots are busy" | Wait for a render to finish, or cancel one. |
| "Too many requests" | Wait a minute and retry. |
| "Your session changed. Reload Manim Studio and retry." | Reload the page and sign in again if asked. |
| A render fails | Open **Logs** in **History**. If the reason is unclear, contact support with the time and project name. |

## Support

<!-- Operator: replace before inviting anyone. -->
- Support contact: **[operator to fill in: support email or channel]**
- Response time during the pilot: **[operator to fill in]**
- Please include the time, your username, the project name and what you expected. Never send your password.

See the [privacy notice](PRIVACY_NOTICE.md) for what is stored, for how long, and how to export or delete your data.
