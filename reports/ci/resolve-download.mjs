#!/usr/bin/env node
// Resolve the latest ZEEKR Android APK URL directly from the mobile download page backend.
// Node >= 18 (global fetch). No npm dependencies, no browser, no cookies required.
//
// Mechanism (reverse engineered from https://m.zeekrlife.com/download H5 bundle, 2026-12-15):
//   GET https://api-gw-toc.zeekrlife.com/zeekrlife-app-user/v1/pub/appVersion?appSource=1&appType=2&t=<ms>
//   required headers include a gateway signature:
//     x_ca_sign = SHA1( sort([SIGN_SECRET, x_ca_nonce, x_ca_timestamp]).join('') )
//   where SIGN_SECRET is the plaintext extracted from the H5 bundle's AES-GCM encrypted prod config.
//
// Output: JSON on stdout; if GITHUB_OUTPUT is set also writes exactly three single-line outputs:
//   apk_version=<whitelisted version>
//   apk_url=<https://zeekrlife-oss.zeekrlife.com/...apk>
//   app_id=<whitelisted id>
// Every value is format-checked (and explicitly rejected if it contains CR/LF) before any write.
// The output buffer is rendered in full first, so a rejected field writes nothing.
import crypto from 'node:crypto';
import { appendFileSync } from 'node:fs';
import { resolve as resolvePath } from 'node:path';
import { fileURLToPath } from 'node:url';

const DEFAULT_ENDPOINT = 'https://api-gw-toc.zeekrlife.com/zeekrlife-app-user/v1/pub/appVersion';
const TEST_ENDPOINT = process.env.ZEEKR_RESOLVE_TEST_ENDPOINT || '';
if (TEST_ENDPOINT && !/^http:\/\/127\.0\.0\.1:\d{2,5}\/appVersion$/.test(TEST_ENDPOINT)) {
  throw new Error('ZEEKR_RESOLVE_TEST_ENDPOINT must be a loopback http://127.0.0.1:PORT/appVersion URL');
}
const ENDPOINT = TEST_ENDPOINT || DEFAULT_ENDPOINT;

const APP_ID = 'ONEX97FB91F061405';
const WORKSPACE = 'prod';
const APP_CODE = 'toc_h5_office_zeekrapp';
// Decrypted from vr.prod (AES-256-GCM key "R6iYIt4AkYr02rcmM7jbMt8nk4jDf1wT" + ROR3/SHA256-XOR postprocessing).
const SIGN_SECRET = 'MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCz09z6e9WOcNq+nUMX8Vq1Xe2EmJxuR3XbturefioF)E(Fl';
const UA = 'Mozilla/5.0 (Linux; Android 14; V2364A) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36';

// Output/input whitelists: all three are single-line-only character classes.
export const APP_ID_RE = /^[0-9A-Za-z._-]{1,32}$/;
export const VERSION_RE = /^[0-9]+(?:\.[0-9]+){1,3}(?:[._-][0-9A-Za-z]+)*$/;
export const APK_URL_RE = /^https:\/\/zeekrlife-oss\.zeekrlife\.com\/[A-Za-z0-9._~/%+@=,!-]+\.apk$/;

export class ValidationError extends Error {}

export function validateAppId(value) {
  if (typeof value === 'number' && (!Number.isSafeInteger(value) || value < 0)) {
    throw new ValidationError('unexpected app id: non-integer number');
  }
  if (typeof value !== 'string' && typeof value !== 'number') {
    throw new ValidationError(`unexpected app id type: ${typeof value}`);
  }
  const id = String(value);
  if (!APP_ID_RE.test(id)) {
    throw new ValidationError(`unexpected app id (allowed [0-9A-Za-z._-]{1,32}): ${JSON.stringify(id).slice(0, 96)}`);
  }
  return id;
}

export function validateVersion(value) {
  if (typeof value !== 'string' || !VERSION_RE.test(value)) {
    throw new ValidationError(`unexpected app version: ${JSON.stringify(value).slice(0, 96)}`);
  }
  return value;
}

export function validateApkUrl(value) {
  if (typeof value !== 'string' || !APK_URL_RE.test(value)) {
    throw new ValidationError(`unexpected APK URL (require https://zeekrlife-oss.zeekrlife.com/...apk): ${JSON.stringify(value).slice(0, 160)}`);
  }
  return value;
}

/** Render one canonical single-line GitHub output; reject CR/LF and any format mismatch. */
export function renderGithubOutput(name, value, pattern) {
  if (typeof value !== 'string' || /[\r\n]/.test(value) || !pattern.test(value)) {
    throw new ValidationError(`refusing unsafe GITHUB_OUTPUT value for ${name}`);
  }
  return `${name}=${value}\n`;
}

/** Build all three lines before writing anything, so an invalid field cannot leave partial output. */
export function writeGithubOutputs(out) {
  const payload = [
    renderGithubOutput('apk_version', out.version, VERSION_RE),
    renderGithubOutput('apk_url', out.url, APK_URL_RE),
    renderGithubOutput('app_id', out.id, APP_ID_RE),
  ].join('');
  if (process.env.GITHUB_OUTPUT) {
    appendFileSync(process.env.GITHUB_OUTPUT, payload);
  }
}

const randNonce = () => crypto.randomBytes(24).toString('base64').replace(/[^A-Za-z0-9]/g, '').slice(0, 15);
const randDevice = () => Array.from({ length: 20 }, () => Math.floor(Math.random() * 10)).join('');

function signedHeaders() {
  const nonce = randNonce();
  const ts = String(Date.now());
  const sign = crypto.createHash('sha1').update([SIGN_SECRET, nonce, ts].sort().join('')).digest('hex');
  return {
    'AppId': APP_ID,
    'WorkspaceId': WORKSPACE,
    'app_code': APP_CODE,
    'x_ca_key': 'H5-SIGN-SECRET-KEY',
    'x_ca_nonce': nonce,
    'x_ca_timestamp': ts,
    'x_ca_sign': sign,
    'platform': 'WEB_MOBILE',
    'platform_h5': '',
    'risk_platform': '',
    'riskTimeStamp': ts,
    'app_type': 'h5',
    'Version': '2',
    'device_id': randDevice(),
    'X-CORS-ONEX97FB91F061405-prod': '1',
    'Cache-Control': 'no-cache',
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'zh-CN,zh;q=0.9',
    'Origin': 'https://m.zeekrlife.com',
    'Referer': 'https://m.zeekrlife.com/',
    'User-Agent': UA,
  };
}

async function resolveOnce() {
  const url = `${ENDPOINT}?appSource=1&appType=2&t=${Date.now()}`;
  const res = await fetch(url, { headers: signedHeaders(), signal: AbortSignal.timeout(30000) });
  const text = await res.text();
  if (!res.ok) throw new Error(`appVersion HTTP ${res.status} code=${res.headers.get('x-resp-error-code') || '?'} body=${text.slice(0, 200)}`);
  let json;
  try { json = JSON.parse(text); } catch { throw new Error(`appVersion non-JSON: ${text.slice(0, 200)}`); }
  if (json.code !== '000000' || !json.data) throw new Error(`appVersion code=${json.code} msg=${json.msg}`);
  const d = json.data;
  if (d.appType !== 2 || d.appSource !== 1) throw new ValidationError(`unexpected appType/appSource: ${d.appType}/${d.appSource}`);
  const id = validateAppId(d.id);
  const version = validateVersion(d.appVersion);
  const apkUrl = validateApkUrl(d.appDownloadUrl);
  return {
    id, version, appType: d.appType, appSource: d.appSource,
    url: apkUrl, updatedAt: d.updatedAt, createdAt: d.createdAt, resolvedAt: new Date().toISOString(),
  };
}

async function main() {
  let out = null;
  let lastErr;
  for (let attempt = 1; attempt <= 4; attempt++) {
    try {
      out = await resolveOnce();
      break;
    } catch (e) {
      lastErr = e;
      console.error(`attempt ${attempt} failed: ${e.message}`);
      if (e instanceof ValidationError) break;
      if (attempt < 4) await new Promise(r => setTimeout(r, 2000 * attempt));
    }
  }
  if (!out) {
    console.error(`resolve failed: ${lastErr?.message}`);
    process.exitCode = 1;
    return;
  }
  try {
    writeGithubOutputs(out);
  } catch (e) {
    console.error(`GITHUB_OUTPUT write refused: ${e.message}`);
    process.exitCode = 1;
    return;
  }
  console.log(JSON.stringify(out));
}

const invokedDirectly = Boolean(process.argv[1]) && resolvePath(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  await main();
}
