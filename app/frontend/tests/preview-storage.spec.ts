import { expect, test } from '@playwright/test';
import { injectPreviewStorageShim } from '../src/lib/previewSandbox';

/**
 * 真实 Chromium 验证：应用内 srcDoc 预览的 sandbox 没有 allow-same-origin，
 * 页面访问 localStorage 会抛 SecurityError；注入内存垫片后必须能正常渲染。
 * 该用例不依赖后端与登录，直接构造与 ArtifactPreview 相同的 sandbox 组合。
 */
const SANDBOX = 'allow-scripts allow-forms allow-modals allow-popups';

const PAGE = `<!DOCTYPE html><html><head><title>2048</title></head><body>
<div id="board"><div id="tile">2</div></div>
<script>
  var errorName = 'none';
  try {
    var best = localStorage.getItem('best2048');
    if (best === null) { localStorage.setItem('best2048', '42'); }
    document.getElementById('tile').setAttribute('data-best', localStorage.getItem('best2048'));
  } catch (error) {
    errorName = error.name;
    document.getElementById('tile').setAttribute('data-best', 'error');
  }
  document.getElementById('tile').setAttribute('data-error', errorName);
</script>
</body></html>`;

async function mountPreview(page: import('@playwright/test').Page, srcdoc: string) {
  await page.setContent(`<iframe id="preview" sandbox="${SANDBOX}"></iframe>`);
  await page.evaluate((content) => {
    document.getElementById('preview')?.setAttribute('srcdoc', content);
  }, srcdoc);
  return page.frameLocator('#preview');
}

test('未注入垫片时沙箱 localStorage 抛 SecurityError（对照）', async ({ page }) => {
  const frame = await mountPreview(page, PAGE);
  await expect(frame.locator('#tile')).toHaveAttribute('data-error', 'SecurityError');
  await expect(frame.locator('#tile')).toHaveAttribute('data-best', 'error');
});

test('注入内存垫片后 localStorage 不抛错，2048 棋子能渲染', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(`${error.name}: ${error.message}`));
  const frame = await mountPreview(page, injectPreviewStorageShim(PAGE));

  await expect(frame.locator('#tile')).toHaveText('2');
  await expect(frame.locator('#tile')).toHaveAttribute('data-error', 'none');
  await expect(frame.locator('#tile')).toHaveAttribute('data-best', '42');
  expect(errors).toEqual([]);
});
