#!/usr/bin/env node
// Fallback resolver: drive the real mobile download page in Chromium and intercept the
// appVersion JSON response (no signature reimplementation needed; survives secret rotation).
// Requires: npm i playwright && npx playwright install --with-deps chromium
//
// Output: JSON on stdout; if GITHUB_OUTPUT is set writes exactly three validated single-line
// outputs (apk_version / apk_url / app_id) through the shared whitelist helpers in
// resolve-download.mjs. Invalid fields are rejected without writing GITHUB_OUTPUT.
import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import {
  validateAppId,
  validateVersion,
  validateApkUrl,
  writeGithubOutputs,
} from './resolve-download.mjs';

const UA = 'Mozilla/5.0 (Linux; Android 14; V2364A) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36';
const PAGE_URL = 'https://m.zeekrlife.com/download';
const EVIDENCE_DIR = process.env.EVIDENCE_DIR || '';
const VERSION_IN_URL = /\/com\.zeekrlife\.mobile-zeekrlife-release-v\.([0-9]+(?:\.[0-9]+){1,3})-[0-9]+-[0-9]+\.apk$/;

function normalizePayload(payload) {
  if (!payload || payload.code !== '000000' || !payload.data) {
    throw new Error(`unexpected appVersion payload: ${JSON.stringify(payload).slice(0, 300)}`);
  }
  const d = payload.data;
  if (d.appType !== 2 || d.appSource !== 1) {
    throw new Error(`unexpected appType/appSource: ${d.appType}/${d.appSource}`);
  }
  return {
    id: validateAppId(d.id),
    version: validateVersion(d.appVersion),
    appType: d.appType,
    appSource: d.appSource,
    url: validateApkUrl(d.appDownloadUrl),
    updatedAt: d.updatedAt,
    createdAt: d.createdAt,
    resolvedAt: new Date().toISOString(),
  };
}

const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH || undefined,
  args: ['--no-sandbox'],
});
try {
  const context = await browser.newContext({
    userAgent: UA, viewport: { width: 412, height: 915 }, deviceScaleFactor: 2.625,
    isMobile: true, hasTouch: true, locale: 'zh-CN',
  });
  const page = await context.newPage();
  const matchUrl = (u) => u.includes('/zeekrlife-app-user/v1/pub/appVersion')
    && u.includes('appType=2') && u.includes('appSource=1');

  // The page calls appVersion on mount; intercept the response before navigation completes.
  const respPromise = page.waitForResponse(r => matchUrl(r.url()) && r.status() === 200, { timeout: 45000 });
  await page.goto(PAGE_URL, { waitUntil: 'domcontentloaded', timeout: 60000 });

  let payload;
  try {
    const resp = await respPromise;
    payload = await resp.json();
  } catch (e) {
    // Second chance: click the Android download button (page handler -> location.href = apk url).
    // This path has no response body, so recover version from the official APK filename.
    const apkReq = page.waitForRequest(r => /\.apk$/i.test(r.url()), { timeout: 30000 });
    await page.locator('.download-wrapper').first().click();
    const req = await apkReq;
    const clickedUrl = validateApkUrl(req.url());
    const versionMatch = clickedUrl.match(VERSION_IN_URL);
    if (!versionMatch) throw new Error(`cannot derive app version from clicked APK URL: ${clickedUrl}`);
    payload = {
      code: '000000',
      data: {
        id: 'unknown', appVersion: versionMatch[1], appType: 2, appSource: 1,
        appDownloadUrl: clickedUrl,
      },
    };
  }

  const out = normalizePayload(payload);
  if (EVIDENCE_DIR) {
    mkdirSync(EVIDENCE_DIR, { recursive: true });
    await page.screenshot({ path: `${EVIDENCE_DIR}/mobile-download.png`, fullPage: false }).catch(() => {});
  }
  writeGithubOutputs(out);
  console.log(JSON.stringify(out));
} finally {
  await browser.close();
}
