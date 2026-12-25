"""静态前端契约：本地资源、无内联脚本/样式、关键控件与文案。"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, {name: value or "" for name, value in attrs}))

    def handle_data(self, data: str) -> None:
        self.text_parts.append(data)


def _parse_html() -> tuple[HTMLParser, str, list[tuple[str, dict[str, str]]], str]:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    parser = _Collector()
    parser.feed(html)
    return parser, html, parser.tags, "".join(parser.text_parts)


def test_no_external_resources_or_inline_code() -> None:
    _, html, tags, _ = _parse_html()
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    # 无外部资源（SVG 的 xmlns 不算请求，index 中本来也没有）。
    for content in (html, css, js):
        assert not re.search(r"https?://", content), "发现外部 URL"
        assert "@import" not in content
        assert "url(http" not in content

    # CSP 要求：无内联脚本、无内联样式、无事件属性。
    assert not any(tag == "style" for tag, _ in tags)
    for tag, attrs in tags:
        assert "style" not in attrs, f"<{tag}> 含 style 属性"
        assert not any(name.lower().startswith("on") for name in attrs), f"<{tag}> 含内联事件"
        if tag == "script":
            assert attrs.get("src") == "/static/app.js"
        if tag == "link":
            assert attrs.get("href", "").startswith("/static/")

    assert "javascript:" not in html
    assert "innerHTML" not in js
    assert "document.write" not in js
    assert "eval(" not in js
    assert "localStorage" not in js
    assert "sessionStorage" not in js


def test_required_views_controls_and_copy() -> None:
    _, _, tags, visible_text = _parse_html()
    by_id = {attrs["id"]: (tag, attrs) for tag, attrs in tags if "id" in attrs}

    assert "步数助手" in visible_text
    assert "个人版" in visible_text
    assert "Zepp Life 步数修改" in visible_text
    assert "仅供个人学习使用，非官方服务，存在账号风控风险" in visible_text
    assert "密码不会保存" in visible_text

    # 登录表单
    assert by_id["account"][1]["autocomplete"] == "username"
    assert by_id["password"][1]["type"] == "password"
    assert by_id["password"][1]["autocomplete"] == "current-password"
    assert by_id["login-form"][0] == "form"
    assert by_id["login-btn"][1]["type"] == "submit"
    labels = [attrs.get("for") for tag, attrs in tags if tag == "label"]
    assert "account" in labels and "password" in labels

    # 步数控件
    slider = by_id["step-slider"][1]
    assert slider["type"] == "range"
    assert (slider["min"], slider["max"], slider["step"], slider["value"]) == (
        "1000",
        "98000",
        "1000",
        "20000",
    )
    number = by_id["step-number"][1]
    assert number["type"] == "number"
    assert (number["min"], number["max"], number["value"]) == ("1", "98000", "20000")

    presets = {attrs["data-step"]: attrs for tag, attrs in tags if "data-step" in attrs}
    assert list(presets) == ["5000", "10000", "20000", "30000", "50000", "68000", "80000"]
    assert by_id["logout-btn"][1]["type"] == "button"
    assert by_id["submit-btn"][1]["type"] == "button"


def test_no_misleading_or_payment_copy() -> None:
    _, html, _, _ = _parse_html()
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    text = (html + css + js).lower()
    for forbidden in ("支付宝", "微信", "vip", "支付"):
        assert forbidden not in text, forbidden


def test_frontend_uses_relative_api_and_same_origin_credentials() -> None:
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for path in ("/api/me", "/api/login", "/api/step", "/api/logout"):
        assert f'"{path}"' in js or f"'{path}'" in js
    assert 'credentials: "same-origin"' in js
    assert "fetch(" in js
    assert "response.ok" in js or "status" in js


def test_green_mobile_style_tokens() -> None:
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert "--primary: #10b981" in css
    assert "--bg: #f0fdf4" in css
    assert "max-width: 480px" in css
    assert "@media" in css
