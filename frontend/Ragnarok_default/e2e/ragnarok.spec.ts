import fs from 'node:fs';
import { expect, test, type Locator, type Page } from '@playwright/test';

const IGNORED_CONSOLE_PATTERNS = [
  // Browser-initiated favicon or external map tile/CDN failures are non-app noise in headless/offline mode.
  /favicon\.ico/i,
  /tile\.openstreetmap\.org/i,
  /cartocdn\.com/i,
  /unpkg\.com\/leaflet/i,
];

const EXTERNAL_NOISE_HOSTS = [
  'tile.openstreetmap.org',
  'cartocdn.com',
  'unpkg.com',
];

function isExternalResourceError(url: string, text: string): boolean {
  if (/net::ERR_/i.test(text) && EXTERNAL_NOISE_HOSTS.some((host) => url.includes(host))) {
    return true;
  }
  return false;
}

function attachErrorCollectors(page: Page): { pageErrors: string[]; consoleErrors: string[] } {
  const pageErrors: string[] = [];
  const consoleErrors: string[] = [];

  page.on('pageerror', (err) => {
    pageErrors.push(err.message || String(err));
  });

  page.on('console', (msg) => {
    if (msg.type() !== 'error') return;
    const text = msg.text();
    const url = msg.location()?.url ?? '';
    if (IGNORED_CONSOLE_PATTERNS.some((re) => re.test(text) || re.test(url))) return;
    if (isExternalResourceError(url, text)) return;
    consoleErrors.push(url ? `${text} (${url})` : text);
  });

  return { pageErrors, consoleErrors };
}

async function waitForAppBoot(page: Page): Promise<void> {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('header.topbar')).toBeVisible({ timeout: 30_000 });
}

async function openMenuEntry(
  page: Page,
  groupId: string,
  itemLabel: RegExp | string,
  partId?: string,
): Promise<void> {
  const groupBtn = page.locator(`[data-tour="area-${groupId}"]`);
  await groupBtn.click();
  const menu = page.locator('[role="menu"]').last();
  await expect(menu).toBeVisible();
  if (partId) {
    const partBtn = menu.locator(`[data-unfolds="${partId}"]`);
    if (await partBtn.isVisible()) {
      const expanded = await partBtn.getAttribute('aria-expanded');
      if (expanded !== 'true') {
        await partBtn.click();
      }
    }
  }
  await menu.getByRole('menuitem', { name: itemLabel }).first().click();
}

async function loadThreeBusExample(page: Page): Promise<void> {
  await page.locator('button.topbar-brand--button').click();
  await expect(page.locator('.welcome-view')).toBeVisible();
  await page.getByRole('button', { name: /Start with an example/i }).click();
  const exampleCard = page.locator('.welcome-example-card').filter({ hasText: /Three-bus|three_bus/i }).first();
  await expect(exampleCard).toBeVisible({ timeout: 15_000 });
  await exampleCard.click();
  // Loading an example navigates into the workspace (Model/Build) and replaces the Welcome view.
  await expect(page.locator('.welcome-view')).toBeHidden({ timeout: 20_000 });
}

async function waitForVisible(locator: Locator, timeout = 20_000): Promise<void> {
  await expect(locator).toBeVisible({ timeout });
}

test.describe.serial('Ragnarok real-browser E2E flows', () => {
  let activeErrors: { pageErrors: string[]; consoleErrors: string[] } = {
    pageErrors: [],
    consoleErrors: [],
  };

  test.beforeEach(async ({ page }) => {
    activeErrors = attachErrorCollectors(page);
    await waitForAppBoot(page);
  });

  test.afterEach(async () => {
    expect(activeErrors.pageErrors, `Unexpected page errors: ${activeErrors.pageErrors.join(' | ')}`).toEqual([]);
    expect(
      activeErrors.consoleErrors,
      `Unexpected console errors: ${activeErrors.consoleErrors.join(' | ')}`,
    ).toEqual([]);
  });

  test('Flow 1: Welcome screen and Guided Model Wizard navigation', async ({ page }) => {
    await page.locator('button.topbar-brand--button').click();
    await expect(page.locator('.welcome-view')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Ragnarok', exact: true })).toBeVisible();

    await page.getByRole('button', { name: /Guided Model Wizard/i }).click();
    const wizard = page.getByTestId('guided-model-wizard');
    await expect(wizard).toBeVisible();
    await expect(wizard.locator('.guided-wizard__step-heading')).toContainText('Step 1 of 6');

    // Step through all 6 wizard steps.
    for (let step = 2; step <= 6; step += 1) {
      await wizard.getByRole('button', { name: 'Next', exact: true }).click();
      await expect(wizard.locator('.guided-wizard__step-heading')).toContainText(`Step ${step} of 6`);
    }

    // Step 6 (Review) shows the provenance table and build button.
    await expect(wizard.locator('.guided-wizard__provenance-table')).toBeVisible();
    await expect(wizard.getByRole('button', { name: /Build Runnable Model/i })).toBeVisible();

    // Navigate back one step, then close/reset back to the Welcome choices.
    await wizard.getByRole('button', { name: 'Back', exact: true }).click();
    await expect(wizard.locator('.guided-wizard__step-heading')).toContainText('Step 5 of 6');

    await wizard.getByRole('button', { name: 'Back to start' }).click();
    await expect(wizard).toBeHidden();
    await expect(page.getByRole('button', { name: /Guided Model Wizard/i })).toBeVisible();
  });

  test('Flow 2: Load three_bus example, inspect Model/Build sheets, edit setting, and persist across reload', async ({ page }) => {
    await loadThreeBusExample(page);

    // Loading an example opens Model -> Build; confirm Build steps are rendered.
    await expect(page.getByRole('navigation', { name: 'Build steps' })).toBeVisible({ timeout: 15_000 });

    // Open Model -> Editor and inspect sheets tree + grid.
    await openMenuEntry(page, 'model', /^Editor\b/i);
    await waitForVisible(page.locator('.model-view'));
    await expect(page.locator('.model-column-tree')).toContainText(/Bus/);
    await expect(page.locator('.model-column-tree')).toContainText(/Generator/);
    await expect(page.locator('[data-tour="model-table"]')).toBeVisible();

    // Edit a project setting (discount rate) and verify persistence across reload.
    await page.locator('[data-tour="nav-settings"]').click();
    const discountInput = page.locator('#set-discount-rate');
    await waitForVisible(discountInput);
    const updatedRate = '0.073';
    await discountInput.fill(updatedRate);
    await discountInput.blur();
    await expect(discountInput).toHaveValue(updatedRate);

    // Also allow the debounced app-state sync to reach the backend project.db.
    await page.waitForTimeout(800);

    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.locator('header.topbar')).toBeVisible({ timeout: 30_000 });
    await page.locator('[data-tour="nav-settings"]').click();
    const reloadedInput = page.locator('#set-discount-rate');
    await waitForVisible(reloadedInput);
    await expect(reloadedInput).toHaveValue(updatedRate);
  });

  test('Flow 3: Run Queue single-line layout, selection bar height stability, and three_bus solve completion', async ({ page }) => {
    // Open Run dialog and submit a solve on the loaded three_bus session.
    await page.locator('[data-tour="run-button"]').click();
    await waitForVisible(page.locator('.modal-card.run-config'));
    await page.locator('[data-tour="run-submit"]').click();

    // Navigate to Run -> Queue.
    await openMenuEntry(page, 'run', /^Queue\b/i);
    const queueRow = page.locator('[data-queue-row]').first();
    await waitForVisible(queueRow, 20_000);

    // Assert single-line row layout: all visible direct items inside .queue-row-main share the same midline.
    const rowMetrics = await queueRow.locator('.queue-row-main').evaluate((el) => {
      const children = Array.from(el.children)
        .filter((child) => {
          const style = window.getComputedStyle(child);
          const rect = child.getBoundingClientRect();
          return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
        })
        .map((child) => {
          const r = child.getBoundingClientRect();
          return { midY: r.top + r.height / 2, height: r.height };
        });
      const mids = children.map((c) => c.midY);
      const maxMidSpread = mids.length > 0 ? Math.max(...mids) - Math.min(...mids) : 0;
      return {
        rowHeight: el.getBoundingClientRect().height,
        maxMidSpread,
        childCount: children.length,
      };
    });
    expect(rowMetrics.childCount).toBeGreaterThanOrEqual(3);
    expect(rowMetrics.rowHeight).toBeLessThanOrEqual(48);
    expect(rowMetrics.maxMidSpread).toBeLessThanOrEqual(6);

    // Assert zero vertical height jump on the selection bar when checking a row checkbox.
    const selectionBar = page.locator('.queue-selection-bar');
    await waitForVisible(selectionBar);
    const heightBefore = (await selectionBar.boundingBox())!.height;
    const checkbox = queueRow.locator('input.queue-row-check');
    await checkbox.click();
    await expect(selectionBar).toContainText('1 selected');
    const heightAfter = (await selectionBar.boundingBox())!.height;
    expect(Math.abs(heightAfter - heightBefore)).toBeLessThanOrEqual(1);

    // Clear selection and wait for solve completion.
    await selectionBar.getByRole('button', { name: 'Clear' }).click();
    await expect(queueRow.locator('.queue-status')).toHaveText(/Done/i, { timeout: 45_000 });
  });

  test('Flow 4: Results view renders numeric KPI strip and non-zero ECharts canvas/SVG', async ({ page }) => {
    // Open the stored run from Results -> History (since each test gets a fresh browser context).
    await openMenuEntry(page, 'results', /^History\b/i, 'results');
    const historyRow = page.locator('.history-row').first();
    await waitForVisible(historyRow, 20_000);
    await historyRow.dblclick();

    // Ensure we are on the Result dashboard if History opened Analytics directly.
    const kpiStrip = page.locator('.kpi-strip').first();
    if (!(await kpiStrip.isVisible().catch(() => false))) {
      const resultTab = page.getByRole('button', { name: 'Result', exact: true });
      if (await resultTab.isVisible().catch(() => false)) {
        await resultTab.click();
      }
    }
    await waitForVisible(kpiStrip, 25_000);

    const kpiValues = await kpiStrip.locator('.kpi-card .kpi-value').allTextContents();
    expect(kpiValues.length).toBeGreaterThan(0);
    const numericValues = kpiValues
      .map((t) => t.trim())
      .filter((t) => t.length > 0 && t !== '—' && !/nan/i.test(t) && /\d/.test(t));
    expect(numericValues.length, `Expected numeric KPI values, got: ${JSON.stringify(kpiValues)}`).toBeGreaterThan(0);

    // Verify at least one ECharts canvas or SVG chart renders with non-zero bounding box.
    const chartBox = await page.evaluate(() => {
      const candidates = Array.from(
        document.querySelectorAll<HTMLElement>(
          'canvas, [_echarts_instance_] svg, .echarts-for-react svg, .analytics-chart svg',
        ),
      );
      for (const el of candidates) {
        const rect = el.getBoundingClientRect();
        if (rect.width > 50 && rect.height > 50) {
          return { width: rect.width, height: rect.height, tag: el.tagName };
        }
      }
      return null;
    });
    expect(chartBox, 'Expected at least one rendered ECharts canvas/SVG with non-zero dimensions').not.toBeNull();
  });

  test('Flow 5: Settings showExperimental enables Flow view with left rail, bands, 90° orthogonal connectors, and adding a branch', async ({ page }) => {
    await page.locator('[data-tour="nav-settings"]').click();
    const enableBtn = page.locator('[data-experimental-toggle="true"]');
    await waitForVisible(enableBtn);
    await enableBtn.click();
    await expect(enableBtn).not.toHaveClass(/tb-btn--muted/);

    // Open Run -> Flow (only visible once showExperimental is enabled).
    await openMenuEntry(page, 'run', /^Flow\b/i);
    await waitForVisible(page.locator('.flow-left-pane'), 15_000);
    await expect(page.locator('.flow-group-card').first()).toBeVisible();

    // Switch to "All groups" so cross-group connectors render between bands.
    await page.locator('[data-flow-view-mode="all"]').click();
    const bands = page.locator('[data-flow-band]');
    await expect(bands.first()).toBeVisible();
    expect(await bands.count()).toBeGreaterThanOrEqual(2);

    // Verify SVG connectors exist and use 90° orthogonal segments (L commands, zero cubic C commands).
    // Note: Playwright treats a strictly vertical SVG <path> (x1 === x2) as 0-width "hidden",
    // so verify the parent SVG is visible with non-zero bounds and paths are attached.
    const connectorSvg = page.locator('svg.flow-connectors-svg');
    await waitForVisible(connectorSvg, 15_000);
    const svgBox = await connectorSvg.boundingBox();
    expect(svgBox && svgBox.width > 0 && svgBox.height > 0, `Expected non-zero SVG bounds, got ${JSON.stringify(svgBox)}`).toBe(true);

    const connectorPaths = connectorSvg.locator('g > path');
    await expect(connectorPaths.first()).toBeAttached({ timeout: 15_000 });
    const pathDs = await connectorPaths.evaluateAll((els) =>
      els.map((el) => el.getAttribute('d') || '').filter(Boolean),
    );
    expect(pathDs.length).toBeGreaterThan(0);
    for (const d of pathDs) {
      expect(d, `Connector path should use orthogonal L segment: ${d}`).toMatch(/L/);
      expect(d, `Connector path must not use cubic Bezier C command: ${d}`).not.toMatch(/C/);
    }

    // Add a branch in the first non-loop group band and confirm a new flow node appears.
    const nodesBefore = await page.locator('[data-flow-node]').count();
    await page.locator('[data-flow-add-branch]').first().click();
    await expect(page.locator('[data-flow-node]')).toHaveCount(nodesBefore + 1);
  });

  test('Flow 6: Project .db export downloads a valid SQLite format 3 file', async ({ page }) => {
    await openMenuEntry(page, 'model', /^Editor\b/i);
    await waitForVisible(page.locator('.model-view'));

    const [download] = await Promise.all([
      page.waitForEvent('download', { timeout: 20_000 }),
      page.getByRole('button', { name: 'Save Project File' }).click(),
    ]);

    expect(download.suggestedFilename()).toMatch(/\.db$/i);
    const filePath = await download.path();
    expect(filePath, 'Download path should exist').toBeTruthy();

    const header = fs.readFileSync(filePath!).subarray(0, 16);
    expect(header.subarray(0, 15).toString('ascii')).toBe('SQLite format 3');
    expect(header[15]).toBe(0);
  });
});
