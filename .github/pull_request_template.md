## Summary
<!-- Briefly describe what changed and why. -->

## Verification
- [ ] `npm run lint:all` & `npm run typecheck` pass with 0 errors and 0 warnings
- [ ] `npm run test:web` passes
- [ ] Backend tests pass (`npm run test:api:fast` locally, or full `pytest` with TeX / Colab / CI)
- [ ] `npm run build` & `npm run dompurify:check` pass (if `apps/web` or `package.json` changed)
- [ ] `npm run test:deploy` & `npm run compose:validate` pass (if Docker/Compose/Nginx/deploy files changed)

## Production Safety Checklist
- [ ] No secrets, tokens, `.env` values, or personal host URLs added
- [ ] Alembic migration upgrade & downgrade tested (if database models changed)
- [ ] `.env.example`, `docker-compose*.yml`, and docs updated for any new configuration keys
