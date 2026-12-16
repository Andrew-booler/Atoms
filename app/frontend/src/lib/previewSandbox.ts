/**
 * srcDoc 预览的存储兼容垫片。
 *
 * iframe 使用 `sandbox="allow-scripts ..."` 而没有 `allow-same-origin`，文档
 * 处于不透明源，直接访问 `localStorage`/`sessionStorage` 会抛 SecurityError。
 * 这里在页面脚本之前注入一个仅作用于该预览文档的内存实现：原生存储可用时
 * 原样保留；不可用时捕获 SecurityError 并替换为内存存储。
 *
 * 取舍：内存存储不跨刷新持久化，父页面也拿不到这些数据；换来的是预览页面
 * 仍能正常运行依赖 localStorage 的应用，同时不扩大预览对父页面的权限。
 */
const SHIM_MARKER = '<!-- atoms:preview-storage-shim -->';

export const PREVIEW_STORAGE_SHIM = `(function () {
  function createStorage() {
    var data = {};
    return {
      get length() { return Object.keys(data).length; },
      key: function (index) {
        var keys = Object.keys(data);
        var i = Number(index);
        return i >= 0 && i < keys.length ? keys[i] : null;
      },
      getItem: function (key) {
        key = String(key);
        return Object.prototype.hasOwnProperty.call(data, key) ? data[key] : null;
      },
      setItem: function (key, value) { data[String(key)] = String(value); },
      removeItem: function (key) { delete data[String(key)]; },
      clear: function () { data = {}; }
    };
  }
  function install(name) {
    var usable = false;
    try {
      var native = window[name];
      if (native) {
        native.getItem('__atoms_probe__');
        usable = true;
      }
    } catch (error) {
      usable = false;
    }
    if (usable) { return; }
    var storage = createStorage();
    try {
      Object.defineProperty(window, name, {
        configurable: true,
        enumerable: true,
        value: storage
      });
      return;
    } catch (error) {
      // 少数环境不允许覆盖实例属性，退而修改当前预览 realm 的原型。
    }
    try {
      Object.defineProperty(Object.getPrototypeOf(window), name, {
        configurable: true,
        enumerable: true,
        value: storage
      });
    } catch (error) {
      // 无法安装时保持浏览器原行为，页面自身的 try/catch 仍可降级。
    }
  }
  install('localStorage');
  install('sessionStorage');
})();`;

export function injectPreviewStorageShim(html: string): string {
  if (!html || html.includes(SHIM_MARKER)) return html;
  const script = `${SHIM_MARKER}<script>${PREVIEW_STORAGE_SHIM}</script>`;
  const head = /<head\b[^>]*>/i.exec(html);
  if (head) {
    const end = head.index + head[0].length;
    return html.slice(0, end) + script + html.slice(end);
  }
  const root = /<html\b[^>]*>/i.exec(html);
  if (root) {
    const end = root.index + root[0].length;
    return html.slice(0, end) + script + html.slice(end);
  }
  return script + html;
}
