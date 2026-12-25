# Manim Studio

## UI standard

All UI work in this project follows the UI method in `docs/ui-method/SKILL.md`. Read it before designing, building, changing or reviewing any screen.

- New screens and redesigns start with a `DESIGN.md` that the owner has approved (section 1 of the method). Until it exists, small fixes keep using the values in `apps/web/src/styles/tokens.css`.
- Run the check from the project root with the app running: `node docs/ui-method/check-ui.mjs http://localhost:5173 --fill / --theme-storage manim-studio.workbench:theme --out test-results/ui`
