import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { accountsFile, hostedAccounts, origin, required, sha256, signIn } from './hosted-helpers';
import { openProject } from './catalog-helpers';

/*
 * Reopens a restored hosted stack in the browser. Run it after
 * services/api/scripts/rehearse_hosted_restore.py, which leaves the restored stack running.
 *
 * MANIM_STUDIO_E2E_RESTORE_EVIDENCE  path to the rehearsal's evidence/restore.json
 */

type RestoreEvidence = {
  projects: Record<'a' | 'b', string[]>;
  verifiedMp4s: { account: 'a' | 'b'; render: string; sha256: string }[];
};

const evidenceFile = process.env.MANIM_STUDIO_E2E_RESTORE_EVIDENCE;

test.skip(!(origin && accountsFile && evidenceFile) && !required,
  'Requires a restored hosted stack, its accounts file and the rehearsal restore evidence.');

test('restored accounts reopen every restored project and download its verified MP4 from History', async ({ browser }, info) => {
  test.setTimeout(300_000);
  if (!evidenceFile) throw new Error('Hosted release configuration is missing: MANIM_STUDIO_E2E_RESTORE_EVIDENCE');
  const accounts = hostedAccounts();
  const evidence = JSON.parse(readFileSync(evidenceFile, 'utf8')) as RestoreEvidence;
  expect(evidence.verifiedMp4s.length, 'the rehearsal verified at least one restored MP4').toBeGreaterThan(0);
  for (const key of ['a', 'b'] as const) {
    const context = await browser.newContext({ baseURL: origin, ignoreHTTPSErrors: info.project.use.ignoreHTTPSErrors });
    try {
      const page = await context.newPage();
      await signIn(page, accounts[key]);
      const listed = (await (await page.request.get('/api/projects')).json()).map((item: { id: string }) => item.id).sort();
      expect(listed, `account ${key} sees exactly its restored projects`).toEqual([...evidence.projects[key]].sort());
      const other = key === 'a' ? 'b' : 'a';
      for (const id of evidence.projects[other]) {
        expect((await page.request.get(`/api/projects/${id}`)).status(), 'restored isolation').toBe(404);
      }
      for (const id of evidence.projects[key]) {
        const project = await (await page.request.get(`/api/projects/${id}`)).json();
        await openProject(page, id);
        await expect(page.getByLabel('Project name')).toHaveValue(project.name);
        const history = await (await page.request.get(`/api/projects/${id}/renders`)).json();
        for (const job of history.filter((item: { status: string }) => item.status === 'succeeded')) {
          const expected = evidence.verifiedMp4s.find((item) => item.render === job.id);
          expect(expected, `restored render ${job.id} was verified by the rehearsal`).toBeDefined();
          await page.getByRole('button', { name: 'History', exact: true }).click();
          // The Storage panel on the same tab links the same MP4; use the render history row.
          const link = page.locator('.render-history-list').locator(`a[href="${job.artifactUrl}"]`);
          await expect(link).toBeVisible({ timeout: 30_000 });
          const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
          const file = info.outputPath(`${key}-${job.id}.mp4`);
          await download.saveAs(file);
          const digest = sha256(readFileSync(file));
          const manifest = await (await page.request.get(job.manifestUrl)).json();
          expect(digest, 'browser download matches the restored manifest').toBe(manifest.verification.sha256);
          expect(digest, 'browser download matches the backup-time digest').toBe(expected!.sha256);
        }
      }
    } finally {
      await context.close();
    }
  }
});
