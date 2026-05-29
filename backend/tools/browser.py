"""
Playwright browser tool functions + Anthropic tool definitions.

All functions take a Playwright `Page` as their first argument.
Agents bind the page via closures at initialisation time — Claude
only passes the logical parameters shown in the tool schemas.
"""
import asyncio
import base64
import logging
import os
import time

from playwright.async_api import Page

logger = logging.getLogger(__name__)


# ── Tool functions ────────────────────────────────────────────────────────────

async def pw_goto(page: Page, url: str, wait_until: str = "domcontentloaded") -> dict:
    try:
        await page.goto(url, wait_until=wait_until, timeout=30000)
        await asyncio.sleep(1.5)
        return {"ok": True, "url": page.url, "title": await page.title()}
    except Exception as e:
        logger.warning("[pw_goto] %s  error=%s", url, e)
        return {"error": str(e)}


async def pw_screenshot(page: Page, screenshots_dir: str = "data/screenshots") -> dict:
    """Take a screenshot. Returns base64 PNG and saves to disk."""
    try:
        data = await page.screenshot(type="png", full_page=False)
        b64 = base64.b64encode(data).decode()
        os.makedirs(screenshots_dir, exist_ok=True)
        path = f"{screenshots_dir}/step_{int(time.time())}.png"
        with open(path, "wb") as f:
            f.write(data)
        return {"screenshot_b64": b64, "media_type": "image/png", "saved_path": path}
    except Exception as e:
        return {"error": str(e)}


async def pw_click(page: Page, selector: str) -> dict:
    try:
        await page.click(selector, timeout=8000)
        await asyncio.sleep(1)
        return {"ok": True}
    except Exception as e:
        logger.warning("[pw_click] selector=%r  %s", selector, e)
        return {"error": str(e), "selector": selector}


async def pw_fill_batch(page: Page, fields: list) -> dict:
    """
    Fill multiple text/textarea inputs in a single call.

    fields: [{"selector": "<css>", "value": "<text>"}, ...]

    Returns per-field results so the LLM knows which (if any) failed
    and can retry only those with pw_fill.
    """
    results = []
    for f in fields:
        selector = f.get("selector", "")
        value = str(f.get("value", ""))
        try:
            await page.fill(selector, value, timeout=8000)
            results.append({"selector": selector, "ok": True})
        except Exception as e:
            logger.warning("[pw_fill_batch] selector=%r  %s", selector, e)
            results.append({"selector": selector, "ok": False, "error": str(e)})
    filled = sum(1 for r in results if r["ok"])
    failed = sum(1 for r in results if not r["ok"])
    logger.info("[pw_fill_batch] filled=%d  failed=%d", filled, failed)
    return {"results": results, "filled": filled, "failed": failed}


async def pw_fill(page: Page, selector: str, value: str) -> dict:
    try:
        await page.fill(selector, value, timeout=8000)
        return {"ok": True}
    except Exception as e:
        logger.warning("[pw_fill] selector=%r  %s", selector, e)
        return {"error": str(e)}


async def pw_select(page: Page, selector: str, value: str) -> dict:
    try:
        await page.select_option(selector, label=value, timeout=8000)
        return {"ok": True}
    except Exception as e:
        return {"error": str(e)}


async def pw_upload(page: Page, selector: str, file_path: str) -> dict:
    """
    Upload a file to a raw <input type="file"> element.
    If the element is a styled button (not a direct input), use pw_upload_with_dialog instead.
    """
    try:
        await page.set_input_files(selector, file_path, timeout=8000)
        return {"ok": True, "file": file_path}
    except Exception as e:
        logger.warning("[pw_upload] selector=%r  file=%r  %s", selector, file_path, e)
        return {"error": str(e)}


async def pw_upload_with_dialog(page: Page, selector: str, file_path: str) -> dict:
    """
    Click a styled upload button that opens a native file-picker dialog,
    then set the file without any OS interaction.

    Use this when the upload button is NOT a raw <input type="file"> —
    e.g. a <button> or <div> that triggers the file chooser when clicked.
    Playwright intercepts the dialog before it appears, so no OS dialog opens.
    """
    try:
        async with page.expect_file_chooser(timeout=8000) as fc_info:
            await page.click(selector, timeout=8000)
        file_chooser = await fc_info.value
        await file_chooser.set_files(file_path)
        await asyncio.sleep(1)
        logger.info("[pw_upload_with_dialog] uploaded %s via %r", file_path, selector)
        return {"ok": True, "file": file_path}
    except Exception as e:
        logger.warning("[pw_upload_with_dialog] selector=%r  file=%r  %s", selector, file_path, e)
        return {"error": str(e)}


async def pw_scroll(page: Page, direction: str = "down", pixels: int = 500) -> dict:
    delta = pixels if direction == "down" else -pixels
    await page.evaluate(f"window.scrollBy(0, {delta})")
    await asyncio.sleep(0.4)
    return {"ok": True}


async def pw_wait_for(page: Page, selector: str, timeout_ms: int = 10000) -> dict:
    try:
        await page.wait_for_selector(selector, timeout=timeout_ms)
        return {"ok": True}
    except Exception as e:
        return {"error": str(e)}


async def pw_get_text(page: Page, selector: str) -> dict:
    try:
        el = await page.query_selector(selector)
        if el:
            return {"text": (await el.inner_text()).strip()}
        return {"error": f"Selector not found: {selector}"}
    except Exception as e:
        return {"error": str(e)}


async def pw_get_url(page: Page) -> dict:
    return {"url": page.url}


async def pw_switch_to_new_tab(page: Page) -> dict:
    """
    If a link click opened a new tab, close it and navigate the CURRENT page
    to that URL instead — keeps everything in one tab so the agent never loses context.
    """
    pages = page.context.pages
    if len(pages) <= 1:
        return {"ok": False, "message": "No new tab detected — still on original page"}

    new_page = pages[-1]
    # Give the new tab a moment to load its URL if it's still about:blank
    if not new_page.url or new_page.url == "about:blank":
        await asyncio.sleep(2)

    new_url = new_page.url
    await new_page.close()

    if new_url and new_url != "about:blank":
        await page.goto(new_url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(1)
        logger.info("[pw_switch_to_new_tab] navigated to %s", new_url[:80])
        return {"ok": True, "navigated_to": new_url}

    return {"ok": False, "message": "New tab URL was blank — staying on current page"}


async def pw_get_page_text(page: Page) -> dict:
    """
    Return the full visible text of the current page (no images, no HTML tags).
    Much cheaper than a screenshot for reading form labels, error messages, and content.
    """
    try:
        text = await page.inner_text("body", timeout=8000)
        return {"text": text[:12000]}   # cap at 12k chars to stay within token budget
    except Exception as e:
        return {"error": str(e)}


async def pw_get_dom_snapshot(page: Page) -> dict:
    """
    Return a compact JSON snapshot of every interactive element on the page:
    inputs, textareas, selects, buttons, checkboxes, radios.
    Each entry includes tag, type, name, id, placeholder, current value,
    and visible label text so the LLM can fill the form without a screenshot.
    """
    try:
        elements = await page.evaluate("""() => {
            const fields = [];
            const seen = new Set();

            function label(el) {
                // <label for=id>
                if (el.id) {
                    const lbl = document.querySelector('label[for="' + el.id + '"]');
                    if (lbl) return lbl.innerText.trim();
                }
                // parent <label>
                const p = el.closest('label');
                if (p) return p.innerText.trim();
                // aria-label
                if (el.getAttribute('aria-label')) return el.getAttribute('aria-label').trim();
                // placeholder fallback
                return el.placeholder || '';
            }

            function rec(el) {
                if (seen.has(el)) return; seen.add(el);
                const tag = el.tagName.toLowerCase();
                if (['input','textarea','select'].includes(tag)) {
                    fields.push({
                        tag, type: el.type || tag,
                        name: el.name || '', id: el.id || '',
                        placeholder: el.placeholder || '',
                        label: label(el),
                        value: el.value || '',
                        checked: el.checked !== undefined ? el.checked : undefined,
                        options: tag === 'select'
                            ? Array.from(el.options).map(o => o.text.trim())
                            : undefined,
                        selector: el.id ? '#' + el.id
                                  : el.name ? '[name="' + el.name + '"]'
                                  : null,
                        visible: el.offsetParent !== null,
                    });
                }
                if (tag === 'button' || el.getAttribute('role') === 'button') {
                    fields.push({
                        tag: 'button', type: 'button',
                        label: el.innerText.trim() || el.getAttribute('aria-label') || '',
                        id: el.id || '', name: el.name || '',
                        selector: el.id ? '#' + el.id : null,
                        visible: el.offsetParent !== null,
                    });
                }
            }

            document.querySelectorAll('input,textarea,select,button,[role="button"]')
                .forEach(rec);
            return fields;
        }""")
        return {"elements": elements, "count": len(elements)}
    except Exception as e:
        return {"error": str(e)}


async def pw_extract_href(page: Page, selector: str) -> dict:
    """
    Extract the href / data-href / src attribute from an element WITHOUT clicking it.
    Useful for getting a URL from a button or link that would otherwise open a new tab.
    """
    try:
        el = await page.query_selector(selector)
        if not el:
            return {"error": f"Element not found: {selector}"}
        href = await el.get_attribute("href") or ""
        data_href = await el.get_attribute("data-href") or ""
        return {"href": href or data_href, "selector": selector}
    except Exception as e:
        return {"error": str(e)}


# ── Anthropic tool definitions ────────────────────────────────────────────────

TOOL_DEFS = [
    {
        "name": "pw_goto",
        "description": "Navigate the browser to a URL and wait for it to load.",
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "wait_until": {
                    "type": "string",
                    "enum": ["domcontentloaded", "networkidle", "load"],
                    "default": "domcontentloaded",
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "pw_get_page_text",
        "description": (
            "PRIMARY reading tool. Returns the full visible text of the current page — no HTML, no images. "
            "Use this FIRST after any navigation to read page content, form labels, "
            "error messages, headings, and job descriptions. "
            "Always prefer this over pw_screenshot — it is faster, cheaper, and works without vision."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "pw_get_dom_snapshot",
        "description": (
            "PRIMARY form-reading tool. Returns a JSON list of every interactive element on the page: "
            "inputs, textareas, selects, buttons, checkboxes. "
            "Each entry includes tag, type, label, placeholder, current value, "
            "and a CSS selector you can pass directly to pw_fill / pw_click / pw_select. "
            "Call this FIRST before filling any form — you can fill all fields in one batch without screenshots."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "pw_fill_batch",
        "description": (
            "PRIMARY form-filling tool. Fill multiple text inputs and textareas in ONE API call. "
            "After pw_get_dom_snapshot gives you all selectors, pass ALL text fields here at once — "
            "this collapses what would otherwise be N separate pw_fill calls (N API round-trips) into 1. "
            "Returns per-field ok/error so you can retry only failed fields with pw_fill. "
            "Use pw_fill only for single-field corrections after a batch attempt."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "fields": {
                    "type": "array",
                    "description": "All text/textarea fields to fill at once",
                    "items": {
                        "type": "object",
                        "properties": {
                            "selector": {"type": "string", "description": "CSS selector of the input or textarea"},
                            "value":    {"type": "string", "description": "Value to fill in"},
                        },
                        "required": ["selector", "value"],
                    },
                },
            },
            "required": ["fields"],
        },
    },
    {
        "name": "pw_screenshot",
        "description": (
            "LAST RESORT ONLY. Take a visual screenshot. "
            "Only call this when pw_get_page_text AND pw_get_dom_snapshot both fail to give enough information "
            "(e.g. page text is empty, CAPTCHA detected, or visually rendered content that is not in the DOM). "
            "Do NOT call this for routine navigation, form reading, or field filling — use pw_get_page_text and pw_get_dom_snapshot instead."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "pw_click",
        "description": "Click an element identified by a CSS selector.",
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS selector of element to click"},
            },
            "required": ["selector"],
        },
    },
    {
        "name": "pw_fill",
        "description": "Clear and fill a text input or textarea field.",
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string"},
                "value": {"type": "string"},
            },
            "required": ["selector", "value"],
        },
    },
    {
        "name": "pw_select",
        "description": "Select an option from a <select> dropdown by its visible label text.",
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string"},
                "value": {"type": "string", "description": "Visible label of the option to select"},
            },
            "required": ["selector", "value"],
        },
    },
    {
        "name": "pw_upload",
        "description": (
            "Upload a file to a raw <input type='file'> element. "
            "Use when you can directly target the hidden file input. "
            "If the upload button is a styled <button> or <div> (not a file input), use pw_upload_with_dialog instead."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS selector of the <input type='file'> element"},
                "file_path": {"type": "string", "description": "Absolute path to the file to upload"},
            },
            "required": ["selector", "file_path"],
        },
    },
    {
        "name": "pw_upload_with_dialog",
        "description": (
            "Click a styled upload button that opens a native file-picker dialog, then set the file automatically. "
            "Use this when the upload trigger is a <button>, <div>, or any element that is NOT a raw file input. "
            "Playwright intercepts the file-picker before the OS dialog appears — no manual interaction needed. "
            "Try this if pw_upload fails or the selector is not an <input type='file'>."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS selector of the button/element that opens the file picker"},
                "file_path": {"type": "string", "description": "Absolute path to the file to upload"},
            },
            "required": ["selector", "file_path"],
        },
    },
    {
        "name": "pw_scroll",
        "description": "Scroll the page up or down to reveal more content.",
        "input_schema": {
            "type": "object",
            "properties": {
                "direction": {"type": "string", "enum": ["down", "up"], "default": "down"},
                "pixels": {"type": "integer", "default": 500},
            },
            "required": [],
        },
    },
    {
        "name": "pw_wait_for",
        "description": "Wait for an element to appear in the DOM. Use before interacting with dynamically loaded content.",
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string"},
                "timeout_ms": {"type": "integer", "default": 10000},
            },
            "required": ["selector"],
        },
    },
    {
        "name": "pw_get_text",
        "description": "Get the visible text content of a DOM element.",
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string"},
            },
            "required": ["selector"],
        },
    },
    {
        "name": "pw_get_url",
        "description": "Get the current browser URL.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "pw_switch_to_new_tab",
        "description": (
            "If a click opened a new tab, call this immediately after. "
            "It closes the new tab and navigates the current page to that URL, "
            "keeping everything in one tab. Always call this after any click that may have opened a new tab."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "pw_extract_href",
        "description": (
            "Extract the href URL from a button or link WITHOUT clicking it. "
            "Use this instead of clicking when you want the URL but clicking would open a new tab. "
            "Then use pw_goto with the extracted URL."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS selector of the element"},
            },
            "required": ["selector"],
        },
    },
]
