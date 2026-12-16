"""验收-执行器-01：真实 Playwright 冒烟（静态 HTML fixture，不调用 AI）。"""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from schemas.acceptance import AcceptanceAssertion
from services.acceptance_runner import PlaywrightRunner


def _playwright_ready() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            return Path(playwright.chromium.executable_path).exists()
    except Exception:  # noqa: BLE001 - 依赖或浏览器缺失时跳过
        return False


pytestmark = pytest.mark.skipif(
    not _playwright_ready(), reason="Playwright/Chromium 未安装，跳过真实浏览器冒烟"
)

FIXTURE_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body { margin: 0; font-family: sans-serif; }
.board { position: relative; width: 400px; height: 400px; border: 1px solid #333; }
.tile { position: absolute; width: 80px; height: 80px; background: #ccc; text-align: center; line-height: 80px; }
</style></head><body>
<div class="board" id="board">
  <div class="tile" id="t0" style="left:0;top:0">2</div>
  <div class="tile" id="t1" style="left:80px;top:0">2</div>
</div>
<p>分数 <span id="score">0</span></p>
<button id="restart">重新开始</button>
<script>
let score = Number(localStorage.getItem('score') || 0);
const tiles = [{ x: 0, y: 0 }, { x: 1, y: 0 }];
function render() {
  document.getElementById('score').textContent = String(score);
  const board = document.getElementById('board');
  board.querySelectorAll('.tile').forEach((node) => node.remove());
  tiles.forEach((tile, index) => {
    const node = document.createElement('div');
    node.className = 'tile';
    node.id = 't' + index;
    node.textContent = '2';
    node.style.left = (tile.x * 80) + 'px';
    node.style.top = (tile.y * 80) + 'px';
    board.appendChild(node);
  });
}
function reset() {
  score = 0;
  tiles.length = 0;
  tiles.push({ x: 0, y: 0 }, { x: 1, y: 0 });
  localStorage.setItem('score', String(score));
  render();
}
window.addEventListener('keydown', (event) => {
  if (!event.key.startsWith('Arrow')) return;
  score += 2;
  localStorage.setItem('score', String(score));
  tiles.forEach((tile) => {
    tile.x = Math.max(0, Math.min(3, tile.x + (event.key === 'ArrowLeft' ? -1 : 1)));
  });
  render();
});
document.getElementById('restart').addEventListener('click', reset);
render();
</script>
</body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server 约定
        body = FIXTURE_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        return


@pytest.fixture(scope="module")
def fixture_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()


def _assertion(assertion_id, primitive, target, expectation, *, quote="棋子"):
    return AcceptanceAssertion.model_validate(
        {
            "id": assertion_id,
            "source_quote": quote,
            "primitive": primitive,
            "target": target,
            "expectation": expectation,
        }
    )


ASSERTIONS = [
    _assertion(
        "tiles_initial",
        "initial_state",
        ".tile",
        {"checks": [{"kind": "count", "selector": ".tile", "equals": 2}]},
    ),
    _assertion(
        "score_initial",
        "initial_state",
        "#score",
        {"checks": [{"kind": "number", "selector": "#score", "equals": 0}]},
    ),
    _assertion(
        "tiles_move_within_board",
        "post_interaction",
        ".tile",
        {
            "steps": [
                {"type": "key", "key": "ArrowLeft"},
                {"type": "wait", "millis": 100},
                {"type": "key", "key": "ArrowUp"},
                {"type": "wait", "millis": 100},
                {"type": "key", "key": "ArrowRight"},
                {"type": "wait", "millis": 100},
                {"type": "key", "key": "ArrowDown"},
            ],
            "checks": [
                {"kind": "count", "selector": ".tile", "minimum": 1},
                {"kind": "geometry", "selector": ".tile", "container": ".board", "relation": "inside"},
            ],
        },
    ),
    _assertion(
        "restart_resets",
        "post_interaction",
        "#restart",
        {
            "steps": [{"type": "click", "selector": "#restart"}, {"type": "wait", "millis": 100}],
            "checks": [
                {"kind": "count", "selector": ".tile", "equals": 2},
                {"kind": "number", "selector": "#score", "equals": 0},
            ],
        },
    ),
    _assertion(
        "score_persists",
        "persistence",
        "#score",
        {
            "steps": [{"type": "key", "key": "ArrowLeft"}, {"type": "wait", "millis": 100}],
            "reload": True,
            "checks": [{"kind": "number", "selector": "#score", "minimum": 2}],
        },
    ),
    _assertion("no_errors", "no_errors", "", {"checks": [{"kind": "no_errors"}]}),
]


def test_real_playwright_executes_closed_set_primitives(fixture_url):
    outcome = PlaywrightRunner().run(
        fixture_url,
        ASSERTIONS,
        total_timeout_ms=30_000,
        assertion_timeout_ms=8_000,
    )

    assert outcome.status == "ok", outcome.reason
    failed = [
        (item.assertion_id, item.error, item.expected, item.actual)
        for item in outcome.results
        if not item.passed
    ]
    assert failed == []


def test_real_playwright_reports_wrong_expectation_as_failure(fixture_url):
    wrong = _assertion(
        "tiles_wrong",
        "initial_state",
        ".tile",
        {"checks": [{"kind": "count", "selector": ".tile", "equals": 3}]},
    )
    outcome = PlaywrightRunner().run(
        fixture_url, [wrong], total_timeout_ms=20_000, assertion_timeout_ms=8_000
    )

    assert outcome.status == "ok"
    assert outcome.results[0].passed is False
    assert outcome.results[0].error == "count_mismatch"
