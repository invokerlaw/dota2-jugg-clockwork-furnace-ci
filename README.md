# Clockwork Furnace Blademaster — Public CI & QA Workbench

Static industrial acceptance workbench for the **Dota 2 Workshop Juggernaut: Clockwork Furnace Blademaster** 6-slot CAD/QA pipeline (`01_Head`, `02_Back`, `03_Arms`, `04_Legs`, `05_Weapon`, `06_Ability2`).

## Structure

- `site/index.html`, `site/styles.css`, `site/app.js`: Zero-dependency static HTML/CSS/ES6 acceptance dashboard with KPI overview, 6-slot card matrix, comparative metrics table, lightbox inspection, and QA gate log.
- `site/data/status.json`: Normalized structured QA telemetry for all 6 slots.
- `site/previews/`: Compressed WebP audit boards (`<= 180 KB` per image, `< 1.5 MB` total).
- `scripts/sync_workbench_data.py`: Local sync and validation CLI for refreshing metrics and compressed previews on each inspection cycle.
- `.github/workflows/deploy-pages.yml`: Automated validation + GitHub Pages deployment workflow.

## Refreshing Data Locally

```bash
python3 scripts/sync_workbench_data.py
python3 scripts/sync_workbench_data.py --validate-only
```
