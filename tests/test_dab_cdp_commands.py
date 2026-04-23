import importlib.util
import sys
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "src" / "automation" / "python" / "dab.py"
SPEC = importlib.util.spec_from_file_location("wizard_dab_module", SCRIPT_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("wizard_dab_module", MODULE)
SPEC.loader.exec_module(MODULE)


def _capture_json(monkeypatch):
    captured = []
    monkeypatch.setattr(MODULE, "j", lambda payload: captured.append(payload))
    return captured


def _mock_targets(monkeypatch):
    monkeypatch.setattr(
        MODULE,
        "_cdp_get_targets",
        lambda port: [
            {
                "type": "page",
                "title": "DevTools - Wizard DAB Browser Proof",
                "url": "devtools://devtools/bundled/devtools_app.html",
                "id": "devtools-1",
                "webSocketDebuggerUrl": "ws://127.0.0.1/devtools/page/devtools",
            },
            {
                "type": "page",
                "title": "Wizard DAB Browser Proof",
                "url": "file:///browser_proof.html",
                "id": "page-1",
                "webSocketDebuggerUrl": "ws://127.0.0.1/devtools/page/1",
            }
        ],
    )


def test_cdp_elements_returns_structured_dom_discovery(monkeypatch):
    captured = _capture_json(monkeypatch)
    _mock_targets(monkeypatch)

    def fake_send(ws_url, method, params=None, timeout=5):
        assert ws_url == "ws://127.0.0.1/devtools/page/1"
        assert method == "Runtime.evaluate"
        assert "querySelectorAll" in params["expression"]
        return {
            "result": {
                "result": {
                    "value": [
                        {
                            "index": 0,
                            "tag": "button",
                            "id": "primary-action",
                            "classes": ["cta"],
                            "role": "button",
                            "name": "",
                            "type": "button",
                            "href": "",
                            "aria_label": "Primary Action",
                            "text": "Primary Action",
                            "visible": True,
                            "rect": {"x": 50, "y": 80, "width": 160, "height": 44},
                        }
                    ]
                }
            }
        }

    monkeypatch.setattr(MODULE, "_cdp_send", fake_send)

    MODULE.cmd_cdp_elements("9224", "button")

    payload = captured[-1]
    assert payload["status"] == "ok"
    assert payload["count"] == 1
    assert payload["elements"][0]["text"] == "Primary Action"
    assert payload["target_title"] == "Wizard DAB Browser Proof"
    assert payload["target_url"].startswith("file:///")


def test_cdp_page_text_returns_visible_text(monkeypatch):
    captured = _capture_json(monkeypatch)
    _mock_targets(monkeypatch)

    def fake_send(ws_url, method, params=None, timeout=5):
        assert ws_url == "ws://127.0.0.1/devtools/page/1"
        return {"result": {"result": {"value": "STATE: READY ROUTE: HOME ECHO: EMPTY"}}}

    monkeypatch.setattr(MODULE, "_cdp_send", fake_send)

    MODULE.cmd_cdp_page_text("9224", "main")

    payload = captured[-1]
    assert payload["status"] == "ok"
    assert payload["selector"] == "main"
    assert "STATE: READY" in payload["text"]
    assert payload["length"] == len(payload["text"])


def test_cdp_html_returns_markup_snippet(monkeypatch):
    captured = _capture_json(monkeypatch)
    _mock_targets(monkeypatch)
    html = "<main><h1>Wizard DAB Browser Proof</h1><button id='primary-action'>Primary Action</button></main>"

    def fake_send(ws_url, method, params=None, timeout=5):
        assert ws_url == "ws://127.0.0.1/devtools/page/1"
        return {"result": {"result": {"value": html}}}

    monkeypatch.setattr(MODULE, "_cdp_send", fake_send)

    MODULE.cmd_cdp_html("9224", "main")

    payload = captured[-1]
    assert payload["status"] == "ok"
    assert payload["selector"] == "main"
    assert payload["html"] == html
    assert payload["snippet"].startswith("<main>")
    assert payload["length"] == len(html)
