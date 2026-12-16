import { describe, expect, it } from 'vitest';
import { injectPreviewStorageShim, PREVIEW_STORAGE_SHIM } from '@/lib/previewSandbox';

type StorageScope = {
  localStorage?: Storage;
  sessionStorage?: Storage;
};

function scopeWithBlockedStorage(): StorageScope {
  const scope: StorageScope = {};
  for (const name of ['localStorage', 'sessionStorage'] as const) {
    Object.defineProperty(scope, name, {
      configurable: true,
      get() {
        throw new Error('SecurityError: sandboxed and lacks allow-same-origin');
      },
    });
  }
  return scope;
}

function runShim(scope: StorageScope): void {
  new Function('window', PREVIEW_STORAGE_SHIM)(scope);
}

describe('预览存储垫片', () => {
  it('存储访问被沙箱拒绝时安装内存实现且不抛错', () => {
    const scope = scopeWithBlockedStorage();
    expect(() => runShim(scope)).not.toThrow();

    const storage = scope.localStorage as Storage;
    expect(storage.getItem('best2048')).toBeNull();
    storage.setItem('best2048', '42');
    expect(storage.getItem('best2048')).toBe('42');
    expect(storage.length).toBe(1);
    expect(storage.key(0)).toBe('best2048');
    storage.removeItem('best2048');
    expect(storage.getItem('best2048')).toBeNull();

    scope.sessionStorage?.setItem('score', '128');
    expect(scope.sessionStorage?.getItem('score')).toBe('128');
    scope.sessionStorage?.clear();
    expect(scope.sessionStorage?.length).toBe(0);
  });

  it('原生存储可用时保持原对象，不替换浏览器实现', () => {
    const native = {
      length: 0,
      clear: () => undefined,
      getItem: () => null,
      key: () => null,
      removeItem: () => undefined,
      setItem: () => undefined,
    } as unknown as Storage;
    const scope = { localStorage: native, sessionStorage: native } as StorageScope;

    runShim(scope);
    expect(scope.localStorage).toBe(native);
    expect(scope.sessionStorage).toBe(native);
  });

  it('把垫片插到页面脚本之前，并保持幂等', () => {
    const html =
      '<!DOCTYPE html><html><head><script>localStorage.setItem("x", "1")</script></head>' +
      '<body><div id="tile">2</div></body></html>';
    const injected = injectPreviewStorageShim(html);
    const shimIndex = injected.indexOf('atoms:preview-storage-shim');
    const pageScriptIndex = injected.indexOf('localStorage.setItem("x", "1")');
    expect(shimIndex).toBeGreaterThan(-1);
    expect(shimIndex).toBeLessThan(pageScriptIndex);
    expect(injectPreviewStorageShim(injected)).toBe(injected);
  });

  it('没有 head 时仍把垫片放在页面内容之前', () => {
    const injected = injectPreviewStorageShim('<html><body><p>页面</p></body></html>');
    expect(injected.indexOf('atoms:preview-storage-shim')).toBeGreaterThan(injected.indexOf('<html>'));
    expect(injected.indexOf('atoms:preview-storage-shim')).toBeLessThan(injected.indexOf('<body>'));
    expect(injectPreviewStorageShim('')).toBe('');
  });
});
