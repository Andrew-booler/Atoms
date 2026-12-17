"""Playwright 验收子进程入口：读取 JSON、执行断言、输出 JSON。

由 ``services.acceptance_runner`` 以独立进程启动；不得在 stdout 输出
除最终 JSON 之外的任何内容。所有异常都收敛为 unavailable/failed，
不打印堆栈与页面正文。
"""
from __future__ import annotations

import json
import re
import sys
import time
from typing import Any, Dict, List, Optional

_MAX_EVIDENCE = 240
_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _truncate(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    return text[:_MAX_EVIDENCE]


def _emit(payload: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _number(text: str) -> Optional[float]:
    match = _NUMBER_RE.search(text or "")
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _inside(target: Dict[str, float], container: Dict[str, float], tolerance: float) -> bool:
    return (
        target["x"] >= container["x"] - tolerance
        and target["y"] >= container["y"] - tolerance
        and target["x"] + target["width"] <= container["x"] + container["width"] + tolerance
        and target["y"] + target["height"] <= container["y"] + container["height"] + tolerance
    )


def _overlap(first: Dict[str, float], second: Dict[str, float]) -> bool:
    return not (
        first["x"] + first["width"] <= second["x"]
        or second["x"] + second["width"] <= first["x"]
        or first["y"] + first["height"] <= second["y"]
        or second["y"] + second["height"] <= first["y"]
    )


def _check(page: Any, check: Dict[str, Any], errors: List[str]) -> Dict[str, Any]:
    """执行一条判定，返回 {passed, selector, expected, actual, error}。"""
    kind = check.get("kind")
    selector = check.get("selector")
    tolerance = float(check.get("tolerance") or 0)
    expected = check.get("equals")
    if check.get("minimum") is not None or check.get("maximum") is not None:
        expected = {"equals": expected, "minimum": check.get("minimum"), "maximum": check.get("maximum")}

    if kind == "no_errors":
        return {
            "passed": not errors,
            "selector": None,
            "expected": "无未捕获异常与控制台错误",
            "actual": errors[:3],
            "error": None if not errors else "console_or_page_error",
        }

    locator = page.locator(selector)
    if kind == "count":
        actual = locator.count()
        passed = True
        if check.get("equals") is not None:
            passed = passed and actual == int(check["equals"])
        if check.get("minimum") is not None:
            passed = passed and actual >= float(check["minimum"])
        if check.get("maximum") is not None:
            passed = passed and actual <= float(check["maximum"])
        return {
            "passed": passed,
            "selector": selector,
            "expected": expected,
            "actual": actual,
            "error": None if passed else "count_mismatch",
        }

    if kind in {"text", "number"}:
        actual_text = locator.first.inner_text(timeout=8000).strip()
        if kind == "text":
            passed = actual_text == str(expected)
            return {
                "passed": passed,
                "selector": selector,
                "expected": expected,
                "actual": actual_text,
                "error": None if passed else "text_mismatch",
            }
        actual_number = _number(actual_text)
        passed = actual_number is not None
        if passed and check.get("equals") is not None:
            passed = abs(actual_number - float(check["equals"])) <= tolerance
        if passed and check.get("minimum") is not None:
            passed = actual_number >= float(check["minimum"]) - tolerance
        if passed and check.get("maximum") is not None:
            passed = actual_number <= float(check["maximum"]) + tolerance
        return {
            "passed": passed,
            "selector": selector,
            "expected": expected,
            "actual": actual_text,
            "error": None if passed else "number_mismatch",
        }

    if kind == "attribute":
        actual = locator.first.get_attribute(str(check.get("attribute")))
        passed = actual == str(expected)
        return {
            "passed": passed,
            "selector": selector,
            "expected": expected,
            "actual": actual,
            "error": None if passed else "attribute_mismatch",
        }

    if kind == "geometry":
        container_box = page.locator(str(check.get("container"))).first.bounding_box()
        if container_box is None:
            return {
                "passed": False,
                "selector": selector,
                "expected": check.get("relation"),
                "actual": "container_not_visible",
                "error": "geometry_container_missing",
            }
        targets = page.locator(selector)
        boxes = []
        for index in range(targets.count()):
            box = targets.nth(index).bounding_box()
            if box is None:
                return {
                    "passed": False,
                    "selector": selector,
                    "expected": check.get("relation"),
                    "actual": f"element_{index}_not_visible",
                    "error": "geometry_target_missing",
                }
            boxes.append(box)
        if not boxes:
            return {
                "passed": False,
                "selector": selector,
                "expected": check.get("relation"),
                "actual": 0,
                "error": "geometry_target_missing",
            }
        relation = check.get("relation")
        if relation == "inside":
            passed = all(_inside(box, container_box, tolerance) for box in boxes)
            actual = [round(box["x"] + box["width"] / 2) for box in boxes]
        else:
            passed = True
            for left in range(len(boxes)):
                for right in range(left + 1, len(boxes)):
                    if _overlap(boxes[left], boxes[right]):
                        passed = False
                        break
                if not passed:
                    break
            actual = len(boxes)
        return {
            "passed": passed,
            "selector": selector,
            "expected": relation,
            "actual": actual,
            "error": None if passed else "geometry_mismatch",
        }

    return {
        "passed": False,
        "selector": selector,
        "expected": expected,
        "actual": None,
        "error": "unsupported_check",
    }


def _run_assertion(browser: Any, url: str, assertion: Dict[str, Any], timeout_ms: int) -> Dict[str, Any]:
    started = time.monotonic()
    assertion_id = assertion.get("id")
    primitive = assertion.get("primitive")
    origin = assertion.get("origin") or "new"
    expectation = assertion.get("expectation") or {}
    checks = expectation.get("checks") or []
    target = assertion.get("target") or ""
    errors: List[str] = []
    context = None
    result: Dict[str, Any] = {
        "assertion_id": assertion_id,
        "passed": False,
        "not_applicable": False,
        "selector": target or None,
        "expected": None,
        "actual": None,
        "error": None,
    }

    def on_page_error(exc: Exception) -> None:
        errors.append(type(exc).__name__)

    def on_console(message: Any) -> None:
        try:
            if message.type == "error":
                errors.append(str(message.text)[:200])
        except Exception:  # noqa: BLE001 - 控制台对象不可读时忽略
            pass

    try:
        context = browser.new_context(ignore_https_errors=True)
        page = context.new_page()
        page.set_default_timeout(timeout_ms)
        page.on("pageerror", on_page_error)
        page.on("console", on_console)
        page.goto(url, wait_until="load", timeout=timeout_ms)
        page.wait_for_timeout(120)

        if (
            assertion.get("missing_target") == "not_applicable"
            and target
            and page.locator(target).count() == 0
        ):
            result["not_applicable"] = True
            result["error"] = "not_applicable:target_missing"
            return result

        for step in expectation.get("steps") or []:
            action = step.get("type")
            if action == "click":
                page.locator(str(step.get("selector"))).first.click(timeout=timeout_ms)
            elif action == "key":
                page.keyboard.press(str(step.get("key")))
            elif action == "wait":
                page.wait_for_timeout(int(step.get("millis") or 0))

        if expectation.get("reload"):
            page.reload(wait_until="load", timeout=timeout_ms)
            page.wait_for_timeout(120)

        failures = []
        first_expected = None
        first_actual = None
        for check in checks:
            outcome = _check(page, check, errors)
            if first_expected is None:
                first_expected = outcome.get("expected")
                first_actual = outcome.get("actual")
            if not outcome.get("passed"):
                failures.append(outcome)
        if failures:
            result["expected"] = failures[0].get("expected")
            result["actual"] = failures[0].get("actual")
            result["error"] = failures[0].get("error") or "assertion_failed"
        else:
            result["passed"] = True
            result["expected"] = first_expected
            result["actual"] = first_actual
    except Exception as exc:  # noqa: BLE001 - 任何浏览器异常都按单条失败记录
        name = type(exc).__name__
        result["error"] = "timeout" if "Timeout" in name else f"execution_failed:{name}"
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:  # noqa: BLE001
                pass

    result["primitive"] = primitive
    result["origin"] = origin
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    return result


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        _emit({"status": "unavailable", "reason": "invalid_payload"})
        return

    url = str(payload.get("url") or "")
    assertions = payload.get("assertions") or []
    total_timeout_ms = int(payload.get("total_timeout_ms") or 30000)
    assertion_timeout_ms = int(payload.get("assertion_timeout_ms") or 8000)
    deadline = time.monotonic() + total_timeout_ms / 1000

    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001 - 依赖缺失按不可用处理
        _emit({"status": "unavailable", "reason": "playwright_not_installed"})
        return

    try:
        with sync_playwright() as playwright:
            # 容器/CI 内以 root 运行时 Chromium 需要关闭内核沙箱；浏览器只访问
            # 本机沙箱 preview_url，公网访问由父进程 URL 白名单阻断。
            browser = playwright.chromium.launch(
                headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"]
            )
            try:
                results = []
                for index, assertion in enumerate(assertions):
                    remaining_ms = int((deadline - time.monotonic()) * 1000)
                    if remaining_ms <= 0:
                        results.extend(
                            {
                                "assertion_id": item.get("id"),
                                "primitive": item.get("primitive"),
                                "origin": item.get("origin") or "new",
                                "passed": False,
                                "selector": item.get("target") or None,
                                "expected": None,
                                "actual": None,
                                "duration_ms": 0,
                                "error": "acceptance_timeout",
                            }
                            for item in assertions[index:]
                        )
                        break
                    results.append(
                        _run_assertion(
                            browser,
                            url,
                            assertion,
                            min(assertion_timeout_ms, remaining_ms),
                        )
                    )
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001 - 启动失败按不可用处理
        _emit({"status": "unavailable", "reason": f"browser_launch_failed:{type(exc).__name__}"})
        return

    _emit({"status": "ok", "results": results})


if __name__ == "__main__":
    main()
