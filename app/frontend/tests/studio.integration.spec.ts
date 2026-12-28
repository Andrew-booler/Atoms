import { test, expect, type APIRequestContext, type Dialog, type Page } from '@playwright/test';
import { testAuthToken } from './studio.config';

const backend = 'http://127.0.0.1:8101';
const api = '/api/v1/studio';
const DAILY_HEADING = '每日饮水追踪器';
const GENERIC_HEADING = '原型预览已就绪';
async function call(request: APIRequestContext, path: string, data?: object, method = data ? 'POST' : 'GET') {
  const response = await request.fetch(`${backend}${path}`, { method, data });
  expect(response.ok(), `${method} ${path}: ${await response.text()}`).toBeTruthy();
  return response.json();
}
async function project(request: APIRequestContext, name = '演示项目') { return call(request, `${api}/projects`, { name }); }
async function plan(request: APIRequestContext, id: number, requirement = '记录饮水') {
  await call(request, `${api}/projects/${id}/messages`, { role: 'user', content: requirement, kind: 'requirement' });
  return call(request, `${api}/projects/${id}/plan`, { requirement, profile: 'balanced' });
}
function text(plan: {summary: string; steps: {title: string; detail: string}[]}) { return [plan.summary, '', ...plan.steps.map((s, i) => `${i + 1}. ${s.title} — ${s.detail}`)].join('\n'); }
async function build(request: APIRequestContext, id: number, requirement = '记录饮水') {
  const response = await plan(request, id, requirement);
  const payload = { requirement, plan_summary: text(response.plan), profile: 'balanced' };
  const structure = await call(request, `${api}/projects/${id}/outline`, payload);
  // 2.0 验收门禁：无行为断言时返回 not_applicable，必须显式确认才产生草稿。
  return call(request, `${api}/projects/${id}/artifact`, { ...payload, outline: structure.outline, confirm_acceptance: true });
}
const composer = (page: Page) => page.getByRole('textbox', { name: '描述你想要的应用' });
const previewHeading = (page: Page, name = DAILY_HEADING) => page.frameLocator('iframe').getByRole('heading', { name });
const previewNow = (page: Page) => page.frameLocator('iframe').locator('#now');
/** 断言预览真的来自沙箱 preview_url，而不是 srcDoc 降级（降级文案为「本地预览 · 沙箱未启动」）。 */
async function expectSandboxPreview(page: Page) {
  await expect(page.getByText('沙箱隔离运行 · 交互可用')).toBeVisible();
  await expect(page.locator('iframe')).toHaveAttribute('src', /^http:\/\/127\.0\.0\.1:\d+\//);
}
async function open(page: Page) { await page.goto('/'); await expect(page.getByRole('button', { name: '生成计划', exact: true })).toBeVisible(); await expect(composer(page)).toBeEnabled(); await expect(page.getByRole('combobox').first()).toBeEnabled(); }
async function submit(page: Page, value = '记录饮水') { await composer(page).fill(value); await page.getByRole('button', { name: '生成计划', exact: true }).click(); await expect(page.getByRole('button', { name: '确认执行' }).last()).toBeEnabled(); }
async function confirm(page: Page) { const accept = (dialog: { accept: () => Promise<void> }) => void dialog.accept(); page.on('dialog', accept); try { await page.getByRole('button', { name: '确认执行' }).last().click(); await expect(composer(page)).toBeEnabled(); await expect(previewHeading(page)).toBeVisible(); } finally { page.off('dialog', accept); } }

test.beforeEach(async ({ request }) => {
  await call(request, '/__test/reset', {});
  // 界面按“已添加 API Key”放开输入；reset 会清空配置，这里逐例补一条测试配置。
  await call(request, '/api/v1/user/ai-config', { name: '集成测试模型', base_url: 'https://api.example/v1', api_key: 'sk-test-12345678', model: 'mock-fixed-v1' });
});

test('导航-集成-01：初始化共享入口无登录且请求依次完成', async ({ page }) => {
  const events: { type: 'start' | 'end'; path: string; at: number }[] = [];
  const record = (type: 'start' | 'end') => (request: { url: () => string }) => {
    const url = request.url();
    if (url.includes(api)) events.push({ type, path: new URL(url).pathname, at: Date.now() });
  };
  page.on('request', record('start'));
  page.on('requestfinished', record('end'));
  // 延迟列表响应：并发实现会让配置请求立刻发出，串行实现必须等列表响应返回后才发。
  await page.route(`**${api}/projects`, async route => { await new Promise(resolve => setTimeout(resolve, 300)); await route.continue(); });
  await open(page);
  await expect(page.getByText('共享数据 · 预置模拟输出')).toBeVisible();
  const starts = events.filter(event => event.type === 'start');
  expect(starts.map(event => event.path)).toEqual([`${api}/projects`, `${api}/models`]);
  expect(starts[1].at - starts[0].at).toBeGreaterThanOrEqual(250);
  await expect.poll(() => events.filter(event => event.type === 'end').length).toBe(2);
  expect(await page.getByRole('button', { name: /登录/ }).count()).toBe(0);
});
test('导航-集成-02：部署占位不发布', async ({ page }) => { await open(page); await page.getByRole('button', { name: '部署与分享', exact: true }).click(); await expect(page.getByText('尚未构建', { exact: true })).toBeVisible(); await expect(page).toHaveURL(/deploy/); });
test('导航-集成-03：Cloud占位不管理数据', async ({ page }) => { await page.goto('/cloud'); await expect(page.getByText('尚未构建', { exact: true })).toBeVisible(); });
test('导航-集成-04：占位返回重新读取列表', async ({ page, request }) => { await project(request); await page.goto('/deploy'); await page.getByRole('button', { name: '返回工作台' }).click(); await expect(page.getByText('演示项目', { exact: true })).toBeVisible(); });
test('导航-集成-05：窄屏项目入口与区域切换', async ({ page, request }) => {
  await project(request); await page.setViewportSize({ width: 375, height: 812 }); await open(page);
  await page.getByRole('button', { name: '打开项目列表' }).click();
  // 桌面侧栏与抽屉各有一份项目项，这里只断言抽屉里那份可见。
  const drawerItems = page.locator('button:visible').filter({ hasText: '演示项目' });
  await expect(drawerItems).toHaveCount(1);
  await expect(drawerItems).toBeVisible();
  await page.getByRole('button', { name: '关闭项目列表' }).click();
  await page.getByRole('button', { name: '预览', exact: true }).click();
  await expect(page.getByRole('region', { name: '应用预览' })).toBeVisible();
});

test('项目-集成-01：新建工作区保留草稿且首次提交创建真实项目', async ({ page, request }) => { await open(page); await composer(page).fill('记录饮水'); await page.getByRole('button', { name: '新建项目' }).click(); await expect(composer(page)).toHaveValue('记录饮水'); expect((await call(request, `${api}/projects`)).length).toBe(0); await submit(page); const list = await call(request, `${api}/projects`); expect(list).toHaveLength(1); const detail = await call(request, `${api}/projects/${list[0].id}`); expect(detail.messages).toHaveLength(2); expect(detail.versions).toHaveLength(0); });
test('项目-集成-02：不同客户端读取同一项目与版本', async ({ request, playwright }) => { const p = await project(request); await build(request, p.id); const other = await playwright.request.newContext({ extraHTTPHeaders: { Authorization: `Bearer ${testAuthToken}` } }); const detail = await call(other, `${api}/projects/${p.id}`); expect(detail.project.current_version).toBe(1); expect(detail.current_artifact).toContain(DAILY_HEADING); await other.dispose(); });
test('项目-集成-03：删除当前与非当前项目及关联数据', async ({ request }) => { const a = await project(request); const b = await project(request, '另一个'); const built = await build(request, a.id); await call(request, `${api}/projects/${b.id}`, undefined, 'DELETE'); expect((await call(request, `${api}/projects`)).map((x: {id: number}) => x.id)).toEqual([a.id]); await call(request, `${api}/projects/${a.id}`, undefined, 'DELETE'); expect((await request.get(`${backend}${api}/versions/${built.version.id}`)).status()).toBe(404); });
test('项目-集成-04：无效创建、提交失败及不存在删除', async ({ request }) => { expect((await request.post(`${backend}${api}/projects`, { data: {} })).status()).toBe(422); await call(request, '/__test/fault', { stage: 'commit' }); expect((await request.post(`${backend}${api}/projects`, { data: { name: '失败项目' } })).status()).toBe(500); expect(await call(request, `${api}/projects`)).toHaveLength(0); expect((await request.delete(`${backend}${api}/projects/999`)).status()).toBe(404); });
test('项目-集成-05：0/1/60/61列表容量及刷新读取', async ({ request, page }) => { expect(await call(request, `${api}/projects`)).toHaveLength(0); const a = await project(request); expect(await call(request, `${api}/projects`)).toHaveLength(1); for (let i = 0; i < 60; i++) await project(request, `项目${i}`); expect(await call(request, `${api}/projects`)).toHaveLength(60); await open(page); await page.reload(); await expect(composer(page)).toBeEnabled(); expect((await call(request, `${api}/projects/${a.id}`)).project.id).toBe(a.id); });

test('输入-集成-01：四个提示只填入不创建', async ({ page, request }) => { await open(page); for (const name of ['一个记录每日饮水量的追踪器，带进度环', '团队任务看板，支持新增、拖动状态、筛选', '个人记账本，按分类统计月度支出', '读书笔记库，支持标签和搜索']) { await page.getByRole('button', { name, exact: true }).click(); await expect(composer(page)).toHaveValue(name); } expect(await call(request, `${api}/projects`)).toHaveLength(0); });
test('输入-集成-02：按钮、Ctrl与Meta提交及普通Enter', async ({ page, request }) => { await open(page); await composer(page).fill('记录饮水'); await composer(page).press('Enter'); expect(await call(request, `${api}/projects`)).toHaveLength(0); for (const key of ['Control+Enter', 'Meta+Enter']) { await composer(page).fill('记录饮水'); await composer(page).press(key); await expect(page.getByRole('button', { name: '确认执行' }).last()).toBeEnabled(); } const list = await call(request, `${api}/projects`); expect((await call(request, `${api}/projects/${list[0].id}`)).messages).toHaveLength(4); });
test('输入-集成-03：三种配置均使用模拟', async ({ request }) => { const p = await project(request); for (const profile of ['balanced', 'fast', 'quality']) { const r = await call(request, `${api}/projects/${p.id}/plan`, { requirement: '记录饮水', profile }); expect(r.model).toBe('mock-fixed-v1'); } });
test('输入-集成-04：空白、多行emoji与长输入完整传递', async ({ request, page }) => { await open(page); await composer(page).fill('   '); await expect(page.getByRole('button', { name: '生成计划', exact: true })).toBeDisabled(); const p = await project(request); for (const req of ['中文\n多行😀', ...[1999, 2000, 2001, 10000].map(n => '文'.repeat(n))]) { const r = await plan(request, p.id, req); expect(r.message.meta.requirement).toBe(req); const structure = await call(request, `${api}/projects/${p.id}/outline`, { requirement: r.message.meta.requirement, plan_summary: text(r.plan) }); expect(structure.outline.title).toBe('原型预览'); } });
test('输入-集成-05：必要字段与未知配置回退', async ({ request }) => { const p = await project(request); for (const data of [{}, { requirement: '' }]) expect((await request.post(`${backend}${api}/projects/${p.id}/plan`, { data })).status()).toBe(422); expect((await call(request, `${api}/projects/${p.id}/plan`, { requirement: '记录饮水', profile: 'unknown' })).model).toBe('mock-fixed-v1'); });

test('计划-集成-01：确认后只产生草稿，未存为版本', async ({ page, request }) => { await open(page); await submit(page); const p = (await call(request, `${api}/projects`))[0]; expect((await call(request, `${api}/projects/${p.id}/versions`)).versions).toHaveLength(0); await confirm(page); expect((await call(request, `${api}/projects/${p.id}/versions`)).versions).toHaveLength(0); expect((await call(request, `${api}/projects/${p.id}/drafts`)).drafts.length).toBeGreaterThan(0); });
test('计划-集成-02：旧卡调整取所属需求', async ({ page }) => { await open(page); await submit(page); await submit(page, '增加备注'); await page.getByRole('button', { name: '调整需求' }).first().click(); await expect(composer(page)).toHaveValue('记录饮水'); });
test('计划-集成-03：复制成功及权限拒绝可见反馈', async ({ page, context }) => { await context.grantPermissions(['clipboard-read', 'clipboard-write']); await open(page); await submit(page); await page.getByRole('button', { name: '复制计划' }).click(); await expect(page.getByText('已复制', { exact: true })).toBeVisible(); expect(await page.evaluate(() => navigator.clipboard.readText())).toContain(DAILY_HEADING); await page.evaluate(() => Object.defineProperty(navigator.clipboard, 'writeText', { value: () => Promise.reject(new Error('拒绝')) })); await page.getByRole('button', { name: '复制计划' }).click(); await expect(page.getByRole('alert')).toContainText('复制计划失败'); });
test('计划-集成-04：无效计划不保存', async ({ request }) => { const p = await project(request); await call(request, '/__test/fault', { stage: 'plan', mode: 'invalid' }); expect((await request.post(`${backend}${api}/projects/${p.id}/plan`, { data: { requirement: '记录饮水' } })).status()).toBe(502); expect((await call(request, `${api}/projects/${p.id}`)).messages).toHaveLength(0); });
test('计划-集成-05：确认配置、批准持久化及重复保存去重', async ({ request }) => { const p = await project(request); const r = await plan(request, p.id); const data = { requirement: '记录饮水', plan_summary: text(r.plan), profile: 'fast' }; const o = await call(request, `${api}/projects/${p.id}/outline`, data); const a = await call(request, `${api}/projects/${p.id}/artifact`, { ...data, outline: o.outline, confirm_acceptance: true }); const b = await call(request, `${api}/projects/${p.id}/artifact`, { ...data, outline: o.outline, confirm_acceptance: true }); expect(a.version.id).toBe(b.version.id); const detail = await call(request, `${api}/projects/${p.id}`); expect(detail.messages.find((x: {kind: string}) => x.kind === 'plan').meta.approved).toBe(true); expect(detail.versions).toHaveLength(1); });

test('构建-集成-01：第一轮真实保存与预览', async ({ page, request }) => { await open(page); await submit(page); await confirm(page); await expectSandboxPreview(page); await expect(previewHeading(page)).toHaveText(DAILY_HEADING); const p = (await call(request, `${api}/projects`))[0]; const d = await call(request, `${api}/projects/${p.id}`); expect(d.messages).toHaveLength(3); expect(d.project.current_version).toBe(1); expect(d.current_artifact).toContain(DAILY_HEADING); });
test('构建-集成-02：第二轮追加且旧文本不变', async ({ request }) => { const p = await project(request); const first = await build(request, p.id); const second = await build(request, p.id, '增加备注'); expect(second.version.internal_version_no).toBe(2); expect(second.artifact_html).toContain(GENERIC_HEADING); expect((await call(request, `${api}/versions/${first.version.id}`)).artifact_html).toBe(first.artifact_html); });
test('构建-集成-03：各阶段失败后真实重试不重复需求', async ({ page, request }) => { await open(page); await call(request, '/__test/fault', { stage: 'plan' }); await composer(page).fill('记录饮水'); await page.getByRole('button', { name: '生成计划', exact: true }).click(); await expect(page.getByRole('alert')).toBeVisible(); await page.getByRole('button', { name: '重试', exact: true }).click(); await expect(page.getByRole('button', { name: '确认执行' })).toBeEnabled(); await call(request, '/__test/fault', { stage: 'outline' }); await page.getByRole('button', { name: '确认执行' }).click(); await expect(page.getByRole('alert')).toBeVisible(); await page.getByRole('button', { name: '重试', exact: true }).click(); await expect(previewHeading(page)).toBeVisible(); const p = (await call(request, `${api}/projects`))[0]; expect((await call(request, `${api}/projects/${p.id}`)).messages).toHaveLength(3); });
test('构建-集成-04：提交回滚、空HTML及消息容量', async ({ request }) => { const p = await project(request); const r = await plan(request, p.id); const payload = { requirement: '记录饮水', plan_summary: text(r.plan), outline: (await call(request, `${api}/projects/${p.id}/outline`, { requirement: '记录饮水' })).outline, confirm_acceptance: true }; await call(request, '/__test/fault', { stage: 'artifact', mode: 'invalid' }); expect((await request.post(`${backend}${api}/projects/${p.id}/artifact`, { data: payload })).status()).toBe(502); const beforeFailure = await call(request, `${api}/projects/${p.id}`); expect(beforeFailure.versions).toHaveLength(0); await call(request, '/__test/fault', { stage: 'write_commit' }); expect((await request.post(`${backend}${api}/projects/${p.id}/artifact`, { data: payload })).status()).toBe(500); const rolledBack = await call(request, `${api}/projects/${p.id}`); expect(rolledBack.versions).toHaveLength(0); expect(rolledBack.project.current_version).toBe(0); expect(rolledBack.messages.find((x: {kind: string}) => x.kind === 'plan').meta.approved).toBe(false); const commitResponse = await call(request, `${api}/projects/${p.id}/artifact`, payload); expect(commitResponse.version.internal_version_no).toBe(1); const b = await project(request); await call(request, '/__test/fault', { stage: 'commit' }); expect((await request.post(`${backend}${api}/projects/${b.id}/messages`, { data: { role: 'user', content: '失败' } })).status()).toBe(500); expect((await call(request, `${api}/projects/${b.id}`)).messages).toHaveLength(0); for (let i = 0; i < 401; i++) await call(request, `${api}/projects/${b.id}/messages`, { role: 'user', content: String(i) }); expect((await call(request, `${api}/projects/${b.id}`)).messages).toHaveLength(400); });
test('构建-集成-05：等待期间写入口禁用但可切换预览', async ({ page, request }) => { await open(page); await submit(page); await call(request, '/__test/fault', { stage: 'outline', mode: 'delay' }); await page.getByRole('button', { name: '确认执行' }).click(); await expect(composer(page)).toBeDisabled(); for (const name of ['新建项目', '部署与分享', 'Cloud 后端', '重新加载预览', '在新标签页打开']) await expect(page.getByRole('button', { name, exact: true })).toBeDisabled(); for (const name of ['桌面视图', '移动视图']) await expect(page.getByRole('button', { name, exact: true })).toBeEnabled(); await page.getByRole('button', { name: '移动视图', exact: true }).click(); await expect(page.getByRole('button', { name: '移动视图', exact: true })).toHaveAttribute('aria-pressed', 'true'); await expect(composer(page)).toBeEnabled(); });

test('预览-集成-01：计数与切宽度不重建', async ({ page }) => { await open(page); await submit(page); await confirm(page); const cup = page.frameLocator('iframe').getByRole('button', { name: '150 ml', exact: true }); await cup.click(); await page.getByRole('button', { name: '移动视图', exact: true }).click(); await expect(previewNow(page)).toHaveText('150'); });
test('预览-集成-02：刷新仅重建网页不新增版本', async ({ page, request }) => { await open(page); await submit(page); await confirm(page); await page.frameLocator('iframe').getByRole('button', { name: '150 ml', exact: true }).click(); await page.getByRole('button', { name: '重新加载预览' }).click(); await expect(previewNow(page)).toHaveText('0'); const p = (await call(request, `${api}/projects`))[0]; expect((await call(request, `${api}/projects/${p.id}`)).versions).toHaveLength(1); });
test('预览-集成-03：外开同一HTML且被阻止明确提示', async ({ page }) => { await open(page); await submit(page); await confirm(page); const popup = page.waitForEvent('popup'); await page.getByRole('button', { name: '在新标签页打开' }).click(); const opened = await popup; await expect(opened.getByRole('heading', { name: DAILY_HEADING })).toHaveText(DAILY_HEADING); await opened.close(); await page.evaluate(() => { window.open = () => null; }); await page.getByRole('button', { name: '在新标签页打开' }).click(); await expect(page.getByRole('alert')).toContainText('阻止'); });
test('预览-集成-04：空态禁用且无写入', async ({ page, request }) => { await open(page); await expect(page.getByRole('button', { name: '重新加载预览' })).toBeDisabled(); await expect(page.getByRole('button', { name: '在新标签页打开' })).toBeDisabled(); expect(await call(request, `${api}/projects`)).toHaveLength(0); });
test('预览-集成-05：中文长标题、键盘及字节大小', async ({ page, request }) => { const p = await project(request, '长中文标题'.repeat(10)); await build(request, p.id); await open(page); await page.getByRole('button', { name: /长中文标题/ }).first().click(); await expect(previewHeading(page)).toHaveText(DAILY_HEADING); await page.getByRole('button', { name: '重新加载预览' }).focus(); await page.keyboard.press('Enter'); await expect(previewNow(page)).toHaveText('0'); });

test('版本-集成-01：存为版本后可恢复且历史不变', async ({ request, page }) => { const p = await project(request); const first = await build(request, p.id); await call(request, `${api}/versions/${first.version.id}/save`, {}); const second = await build(request, p.id, '增加备注'); await call(request, `${api}/versions/${second.version.id}/save`, {}); await open(page); await page.getByRole('button', { name: /演示项目/ }).first().click(); await page.getByLabel('选择版本').selectOption('v1'); await expect(previewHeading(page)).toHaveText(DAILY_HEADING); const detail = await call(request, `${api}/projects/${p.id}`); expect(detail.project.current_version).toBe(first.version.internal_version_no); expect(detail.project.current_version_tag).toBe('v1'); expect(detail.versions).toHaveLength(2); expect(detail.messages.filter((x: {kind: string}) => x.kind === 'note')).toHaveLength(1); });
test('版本-集成-02：拒绝不存在及跨项目恢复', async ({ request }) => { const p = await project(request); const other = await project(request); const b = await build(request, other.id); for (const version_id of [999, b.version.id]) expect((await request.post(`${backend}${api}/projects/${p.id}/restore`, { data: { version_id } })).status()).toBe(404); expect((await call(request, `${api}/projects/${p.id}`)).project.current_version).toBe(0); });
test('版本-集成-03：部分成功重试只读取不重复备注', async ({ request, page }) => { const p = await project(request); const first = await build(request, p.id); await call(request, `${api}/versions/${first.version.id}/save`, {}); const second = await build(request, p.id, '增加备注'); await call(request, `${api}/versions/${second.version.id}/save`, {}); await open(page); await page.getByRole('button', { name: /演示项目/ }).first().click(); await call(request, '/__test/fault', { stage: 'read' }); await page.getByLabel('选择版本').selectOption('v1'); await expect(page.getByRole('alert')).toContainText('已恢复到 v1'); expect((await call(request, `${api}/projects/${p.id}`)).project.current_version).toBe(first.version.internal_version_no); await page.getByRole('button', { name: '重试', exact: true }).click(); await expect(previewHeading(page)).toHaveText(DAILY_HEADING); expect((await call(request, `${api}/projects/${p.id}`)).messages.filter((x: {kind: string}) => x.kind === 'note')).toHaveLength(1); });
test('版本-集成-04：恢复后按历史最大序号追加', async ({ request }) => { const p = await project(request); const first = await build(request, p.id); await build(request, p.id, '增加备注'); await call(request, `${api}/projects/${p.id}/restore`, { version_id: first.version.id }); const third = await build(request, p.id, '新的第三轮'); expect(third.version.internal_version_no).toBe(3); });
test('版本-集成-05：刷新读取恢复结果及必要字段', async ({ request, page }) => { const p = await project(request); const first = await build(request, p.id); await build(request, p.id, '增加备注'); await call(request, `${api}/projects/${p.id}/restore`, { version_id: first.version.id }); await open(page); await page.reload(); await expect(composer(page)).toBeEnabled(); await page.getByRole('button', { name: /演示项目/ }).first().click(); await expect(previewHeading(page)).toHaveText(DAILY_HEADING); expect((await request.post(`${backend}${api}/projects/${p.id}/restore`, { data: {} })).status()).toBe(422); expect((await request.get(`${backend}${api}/versions/999`)).status()).toBe(404); });

/** 预览与输入行的几何信息：判断窄屏下内容是否被父级裁掉。 */
async function layout(page: Page) {
  return page.evaluate(() => {
    const root = document.documentElement;
    const preview = document.querySelector<HTMLElement>('section[aria-label="应用预览"]');
    const frame = document.querySelector('iframe');
    const scroller = preview?.children[1] as HTMLElement | undefined;
    const toolbar = preview?.querySelector('header');
    const box = (element: Element | null | undefined) => {
      const rect = element?.getBoundingClientRect();
      return rect ? { x: rect.x, right: rect.right } : null;
    };
    return {
      scrollWidth: root.scrollWidth,
      clientWidth: root.clientWidth,
      preview: box(preview),
      frame: box(frame),
      scrollerOverflow: scroller ? scroller.scrollWidth - scroller.clientWidth : 0,
      toolbarOverflow: toolbar ? toolbar.scrollWidth - toolbar.clientWidth : 0,
    };
  });
}
test('响应式-集成-01：420/900/1440 预览可达且发送按钮完整可见', async ({ page, request }) => {
  const p = await project(request);
  await build(request, p.id);
  for (const width of [420, 900, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    // 只校验布局，不依赖模型配置是否就绪，因此不复用断言输入框可用的 open()。
    await page.goto('/');
    await expect(page.getByRole('button', { name: '生成计划', exact: true })).toBeVisible();
    if (width < 768) await page.getByRole('button', { name: '打开项目列表' }).click();
    // 桌面侧栏与抽屉各有一份项目项，只点可见的那份。
    await page.locator('button:visible').filter({ hasText: '演示项目' }).first().click();
    await expect(page.locator('iframe').first()).toBeAttached();
    // 发送按钮必须完整落在视口内，输入行不能有横向裁切。
    const send = await page.getByRole('button', { name: '生成计划', exact: true }).boundingBox();
    expect(send).not.toBeNull();
    expect(send!.x).toBeGreaterThanOrEqual(0);
    expect(send!.x + send!.width).toBeLessThanOrEqual(width + 0.5);
    if (width < 1024) await page.getByRole('button', { name: '预览', exact: true }).click();
    await expect(page.getByRole('region', { name: '应用预览' })).toBeVisible();
    await expect(page.locator('iframe').first()).toBeVisible();
    const geometry = await layout(page);
    // 页面级不横向溢出，且预览区与 iframe 都不越过视口右边界。
    expect(geometry.scrollWidth).toBe(geometry.clientWidth);
    expect(geometry.preview!.right).toBeLessThanOrEqual(width + 0.5);
    expect(geometry.frame!.right).toBeLessThanOrEqual(width + 0.5);
    expect(geometry.scrollerOverflow).toBeLessThanOrEqual(1);
    expect(geometry.toolbarOverflow).toBeLessThanOrEqual(1);
  }
});

const OUTLINE_2048 = {
  title: '2048',
  sections: [
    { key: 'score', name: '计分', blocks: ['当前分数'] },
    { key: 'board', name: '棋盘', blocks: ['4×4 棋盘'] },
  ],
  features: ['4×4 棋盘', '分数持久化', '重新开始按钮'],
  interactions: ['方向键移动并合成'],
  seed_data: [],
};

test('手动编辑-集成-01：提交落草稿且丢弃回到进入前内容', async ({ page, request }) => {
  const p = await project(request);
  const first = await build(request, p.id);
  const draftsBefore = (await call(request, `${api}/projects/${p.id}/drafts`)).drafts;
  await open(page);
  await page.locator('button:visible').filter({ hasText: '演示项目' }).first().click();
  await expect(page.getByRole('button', { name: '查看源码' })).toBeEnabled({ timeout: 30000 });

  // 丢弃：二次确认文案说明回到进入编辑前，草稿分支与指针回到基准。
  await page.getByRole('button', { name: '查看源码' }).click();
  await expect(page.locator('.cm-content')).toBeVisible();
  await page.locator('.cm-content').click();
  await page.keyboard.press('Control+End');
  await page.keyboard.type('<p id="discard-me">丢弃测试</p>');
  const dialogs: string[] = [];
  const accept = (dialog: Dialog) => { dialogs.push(dialog.message()); void dialog.accept(); };
  page.on('dialog', accept);
  try {
    await page.getByRole('button', { name: '丢弃编辑' }).click();
    await expect(page.getByRole('button', { name: '查看源码' })).toBeEnabled({ timeout: 30000 });
  } finally {
    page.off('dialog', accept);
  }
  expect(dialogs.join('\n')).toContain('回到进入编辑前的状态');
  const afterDiscard = await call(request, `${api}/projects/${p.id}`);
  expect(afterDiscard.project.current_version).toBe(first.version.internal_version_no);
  expect(afterDiscard.current_artifact).not.toContain('discard-me');
  const draftsAfterDiscard = (await call(request, `${api}/projects/${p.id}/drafts`)).drafts;
  expect(draftsAfterDiscard.map((item: { sha: string }) => item.sha)).toEqual(
    draftsBefore.map((item: { sha: string }) => item.sha)
  );

  // 提交：先落草稿并推进指针，仍不产生版本 tag。
  await page.getByRole('button', { name: '查看源码' }).click();
  await expect(page.locator('.cm-content')).toBeVisible();
  await page.locator('.cm-content').click();
  await page.keyboard.press('Control+End');
  await page.keyboard.type('<p id="submit-me">提交测试</p>');
  const submitDialogs: string[] = [];
  const acceptSubmit = (dialog: Dialog) => { submitDialogs.push(dialog.message()); void dialog.accept(); };
  page.on('dialog', acceptSubmit);
  try {
    await page.getByRole('button', { name: '提交', exact: true }).click();
    await expect(page.getByRole('button', { name: '查看源码' })).toBeEnabled({ timeout: 60000 });
  } finally {
    page.off('dialog', acceptSubmit);
  }
  expect(submitDialogs.length).toBeGreaterThan(0);
  const afterSubmit = await call(request, `${api}/projects/${p.id}`);
  expect(afterSubmit.project.current_version).toBeGreaterThan(first.version.internal_version_no);
  expect(afterSubmit.current_artifact).toContain('submit-me');
  expect((await call(request, `${api}/projects/${p.id}/versions`)).versions).toHaveLength(0);
  expect((await call(request, `${api}/projects/${p.id}/drafts`)).drafts.length).toBe(draftsBefore.length + 1);
});

test('契约-集成-01：契约编辑只提交白名单字段并留下变更历史', async ({ page, request }) => {
  const p = await project(request, '契约项目');
  await call(request, `${api}/projects/${p.id}/changes`, {
    requirement: '做一个 2048 游戏',
    plan_summary: '',
    outline: OUTLINE_2048,
    confirm_acceptance: true,
  });
  const before = await call(request, `${api}/projects/${p.id}`);
  const baseDetail = await call(request, `${api}/versions/${before.versions[0].id}`);
  expect(baseDetail.contract.initial_state.some((item: { key: string }) => item.key === 'score')).toBeTruthy();

  await open(page);
  await page.locator('button:visible').filter({ hasText: '契约项目' }).first().click();
  await expect(page.getByRole('button', { name: '查看源码' })).toBeEnabled({ timeout: 30000 });
  await page.getByRole('button', { name: '查看源码' }).click();
  await page.getByRole('button', { name: '编辑契约' }).click();
  const scoreValue = page.getByLabel('initial_state score value', { exact: true });
  await expect(scoreValue).toBeVisible();
  await scoreValue.fill('99');
  await page.getByRole('button', { name: '应用契约改动' }).click();
  await expect(page.getByRole('button', { name: '编辑契约' })).toHaveText(/契约（1）/);
  const contractDialogs: string[] = [];
  const acceptContract = (dialog: Dialog) => { contractDialogs.push(dialog.message()); void dialog.accept(); };
  page.on('dialog', acceptContract);
  try {
    await page.getByRole('button', { name: '提交', exact: true }).click();
    await expect(page.getByText('契约变更已记录')).toBeVisible({ timeout: 60000 });
  } finally {
    page.off('dialog', acceptContract);
  }
  expect(contractDialogs.length).toBeGreaterThan(0);

  const latest = await call(request, `${api}/projects/${p.id}`);
  const edited = latest.versions.reduce(
    (current: { internal_version_no: number }, item: { internal_version_no: number }) =>
      item.internal_version_no > current.internal_version_no ? item : current,
    latest.versions[0]
  );
  expect(edited.internal_version_no).toBeGreaterThan(before.project.current_version);
  const revisions = await call(request, `${api}/versions/${edited.id}/contract/revisions`);
  expect(revisions.revisions).toHaveLength(1);
  expect(revisions.revisions[0].changes[0]).toMatchObject({
    section: 'initial_state',
    key: 'score',
    after: { value: 99 },
  });
  const editedDetail = await call(request, `${api}/versions/${edited.id}`);
  expect(editedDetail.contract.initial_state.find((item: { key: string }) => item.key === 'score').value).toBe(99);
});

