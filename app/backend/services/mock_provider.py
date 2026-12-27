"""mock 产物提供者：不调用真实 AI，返回确定性的单文件 HTML。

用于 N0 最小闭环（建项目 → 生成 → 提交 → 预览），满足开发规范 §2 的替换原则：
与真实输出提供者同形状（输入需求，输出 HTML 字符串），失败语义一致。
"""

import html as _html


def build_mock_artifact_html(requirement: str, *, title: str = "原型") -> str:
    """根据需求文本生成一个确定性的、可直接运行的单文件 HTML 页面。"""
    safe_requirement = _html.escape((requirement or "").strip() or "未命名原型")
    safe_title = _html.escape(title.strip() or "原型")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>
  :root {{ --accent: #2563eb; --bg: #f8fafc; --text: #0f172a; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
         background: var(--bg); color: var(--text); line-height: 1.6; }}
  main {{ max-width: 720px; margin: 48px auto; padding: 0 20px; }}
  h1 {{ font-size: 28px; margin: 0 0 8px; }}
  p {{ color: #475569; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 12px;
           padding: 20px 24px; margin-top: 16px; }}
  button {{ background: var(--accent); color: #fff; border: 0; border-radius: 8px;
            padding: 10px 18px; font-size: 14px; cursor: pointer; }}
  button:hover {{ filter: brightness(1.05); }}
  ul {{ padding-left: 20px; }}
</style>
</head>
<body>
<main>
  <h1>{safe_title}</h1>
  <p>这是一个由 mock 提供者生成的单文件原型，未调用真实 AI。</p>
  <div class="card">
    <h2>需求</h2>
    <p>{safe_requirement}</p>
  </div>
  <div class="card">
    <h2>计数示例</h2>
    <p>当前计数：<strong id="count">0</strong></p>
    <button id="increment" type="button">+1</button>
  </div>
</main>
<script>
  var count = 0;
  var el = document.getElementById('count');
  document.getElementById('increment').addEventListener('click', function () {{
    count += 1;
    el.textContent = String(count);
  }});
</script>
</body>
</html>
"""


class MockArtifactProvider:
    """mock 输出提供者：同步形状地替代真实 AI 产物生成。"""

    async def artifact(self, requirement: str, *, title: str = "原型") -> str:
        return build_mock_artifact_html(requirement, title=title)
