"""Speech dialog style templates: save, apply in another session, update and delete."""

import json
import re
from urllib.parse import urlsplit

from playwright.sync_api import expect

from test_app_ui import browser, ui_page  # noqa: F401
from test_antd_editor_ui import open_scene, setup

SAVED = dict(
    language="en",
    tone="custom",
    custom_tone="幽默风趣",
    target_audience="investors",
    custom_audience="",
    language_complexity="advanced",
    speaking_pace="fast",
    include_transitions=False,
    custom_style_prompt="多用数据支撑观点",
)


def mock_templates(page, templates):
    calls = []

    def handle(route):
        req = route.request
        path = urlsplit(req.url).path
        body = req.post_data_json if req.post_data else None
        calls.append((req.method, path, body))
        match = re.search(r"/(\d+)$", path)
        if req.method == "GET":
            route.fulfill(json=dict(success=True, templates=templates))
        elif req.method == "POST":
            template = dict(id=len(calls) + 100, name=body["name"], settings=body["settings"])
            templates.insert(0, template)
            route.fulfill(json=dict(success=True, template=template))
        elif req.method == "PUT":
            template = next(t for t in templates if t["id"] == int(match.group(1)))
            template["settings"] = body["settings"]
            route.fulfill(json=dict(success=True, template=template))
        else:
            templates[:] = [t for t in templates if t["id"] != int(match.group(1))]
            route.fulfill(json=dict(success=True))

    page.route("**/api/speech-style-templates**", handle)
    return calls


def native(page, selector):
    return page.locator(selector).evaluate(
        "node => node.type === 'checkbox' ? node.checked : node.value"
    )


def choose_template(page, template_id):
    page.locator("#speechStyleTemplate").evaluate(
        "(node, id) => { node.value = String(id); node.dispatchEvent(new Event('change', {bubbles: true})); }",
        template_id,
    )


def test_saved_template_is_reapplied_when_dialog_reopens(ui_page):
    page, load = ui_page
    page.set_viewport_size(dict(width=1440, height=900))
    state = setup(page, load)
    templates = []
    calls = mock_templates(page, templates)

    dialog = open_scene(page, "speech")
    expect(dialog.get_by_role("button", name="另存为模板", exact=True)).to_be_visible()
    expect(dialog.get_by_role("button", name="保存修改", exact=True)).to_be_disabled()

    page.locator("#customStylePrompt").evaluate(
        "node => { node.value = '多用数据支撑观点'; node.dispatchEvent(new Event('input', {bubbles: true})); }"
    )
    dialog.get_by_role("button", name="另存为模板", exact=True).click()
    page.get_by_role("dialog").last.get_by_role("textbox").fill("路演说服型")
    page.get_by_role("dialog").last.get_by_role("button", name="确定").click()
    expect(page.get_by_text("已保存风格模板「路演说服型」")).to_be_visible()
    method, path, body = calls[-1]
    assert (method, path) == ("POST", "/api/speech-style-templates")
    assert body["name"] == "路演说服型"
    assert body["settings"]["custom_style_prompt"] == "多用数据支撑观点"
    assert body["settings"]["tone"] == "conversational"
    expect(dialog.get_by_role("button", name="保存修改", exact=True)).to_be_enabled()

    # Another project / session: the remembered template fills every option.
    templates[0]["settings"] = dict(SAVED)
    page.evaluate("closeSpeechScriptDialog()")
    dialog = open_scene(page, "speech")
    page.wait_for_function("document.getElementById('speechTone')?.value === 'custom'")
    assert native(page, "#speechLanguage") == "en"
    assert native(page, "#customTone") == "幽默风趣"
    assert native(page, "#targetAudience") == "investors"
    assert native(page, "#languageComplexity") == "advanced"
    assert native(page, "#speakingPace") == "fast"
    assert native(page, "#includeTransitions") is False
    assert native(page, "#customStylePrompt") == "多用数据支撑观点"
    # The antd mirror shows the applied values, and the custom tone box is visible.
    expect(dialog.get_by_role("textbox", name=re.compile("语调")).first).to_have_value("幽默风趣")
    expect(dialog.locator(".ant-select", has_text="投资者")).to_be_visible()

    # Edit and save back into the same template.
    page.locator("#speakingPace").evaluate(
        "node => { node.value = 'slow'; node.dispatchEvent(new Event('change', {bubbles: true})); }"
    )
    dialog.get_by_role("button", name="保存修改", exact=True).click()
    expect(page.get_by_text("已更新风格模板「路演说服型」")).to_be_visible()
    method, path, body = calls[-1]
    assert method == "PUT" and path.endswith(f"/{templates[0]['id']}")
    assert body["settings"]["speaking_pace"] == "slow"
    assert body["settings"]["custom_tone"] == "幽默风趣"

    dialog.get_by_role("button", name="删除", exact=True).click()
    page.locator(".ant-modal-confirm").get_by_role("button").last.click()
    expect(page.get_by_text("已删除风格模板「路演说服型」")).to_be_visible()
    assert calls[-1][0] == "DELETE" and templates == []
    assert native(page, "#speechStyleTemplate") == ""
    assert page.evaluate("localStorage.getItem('landppt.speechStyleTemplateId')") is None
    assert not state["errors"]


def test_choosing_no_template_keeps_current_options(ui_page):
    page, load = ui_page
    page.set_viewport_size(dict(width=1440, height=900))
    setup(page, load)
    mock_templates(page, [dict(id=7, name="课堂讲解", settings=dict(SAVED, tone="educational"))])
    open_scene(page, "speech")
    page.wait_for_function("document.querySelectorAll('#speechStyleTemplate option').length === 2")
    choose_template(page, 7)
    assert native(page, "#speechTone") == "educational"
    choose_template(page, "")
    assert native(page, "#speechTone") == "educational"
    assert page.evaluate("localStorage.getItem('landppt.speechStyleTemplateId')") is None
