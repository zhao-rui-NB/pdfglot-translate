"""The guide of the first start, with a stand-in for LM Studio."""

import json

import pytest

from test_desktop import wait

lmstudio = pytest.importorskip("pdfglot_desktop.lmstudio")
RECOMMENDED = lmstudio.RECOMMENDED


@pytest.fixture
def studio(server, monkeypatch):
    """The server as LM Studio, without a model until one is downloaded. Keeps the requests."""
    state = {"models": [], "loaded": [], "asked": [], "steps": ["downloading", "completed"]}
    answer = server.handler.do_POST

    def do_get(self):
        if "/status/" in self.path:
            status = state["steps"].pop(0)
            if status == "completed":
                state["models"].append(RECOMMENDED.name)
            self._send({"status": status, "job_id": "1", "downloaded_bytes": 5,
                        "total_size_bytes": 10})  # fmt: skip
        elif self.path == "/api/v1/models":
            loaded = state["loaded"]
            self._send({"models": [
                {"key": name, "loaded_instances": [name] * (name in loaded)}
                for name in state["models"]
            ]})  # fmt: skip
        else:
            self._send({"data": [{"id": name} for name in state["models"]]})

    def do_post(self):
        if "/api/v1/" not in self.path:
            answer(self)
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        state["asked"].append((self.path, body["model"]))
        if self.path.endswith("/load"):
            state["loaded"].append(body["model"])
        self._send({"status": "downloading", "job_id": "1", "total_size_bytes": 10})

    monkeypatch.setattr(server.handler, "do_GET", do_get)
    monkeypatch.setattr(server.handler, "do_POST", do_post)
    monkeypatch.setattr(lmstudio, "PAUSE", 0)
    return state


def test_the_way_to_the_first_translation(studio, app):
    assert app.guide  # nobody has used the app yet
    app.server.check()
    wait(app, lambda: app.server.connected)
    assert not app.server.model and not app.guide.start.enabled
    app.server.download()
    wait(app, lambda: app.server.model)
    assert app.server.model == RECOMMENDED.name and studio["loaded"] == [RECOMMENDED.name]
    app.guide._try_out()
    wait(app, lambda: app.server.answer)
    assert "3.6" in app.server.answer and app.guide.start.enabled
    app.guide.start.press()
    assert not app.guide and app.preferences.guided


def test_download_that_fails(studio, app):
    studio["steps"] = ["failed"]
    app.server.check()
    app.server.download()
    wait(app, lambda: app.server.download_problem)
    assert app.server.arrived is None and "LM Studio" in app.server.download_problem


def test_a_loaded_model_is_not_loaded_twice(studio, server):
    studio["models"], studio["loaded"] = [RECOMMENDED.name], [RECOMMENDED.name]
    assert list(lmstudio.download(server.settings.url, None))[-1] == 1
    assert [path for path, _ in studio["asked"]] == ["/api/v1/models/download"]


def test_the_recommended_model_is_chosen_from_several(studio, app):
    studio["models"] = ["other", RECOMMENDED.name]
    app.server.check()
    wait(app, lambda: app.server.models)
    assert app.server.model == RECOMMENDED.name
    app.server.set_model("other")
    wait(app, lambda: app.server.models)
    assert app.server.model == "other"  # the choice of the person counts


def test_refreshing_the_models(studio, app):
    app.server.check()
    wait(app, lambda: app.server.connected)
    app.toggle_panel("translation")
    studio["models"] = [f"model {number}" for number in range(40)]  # loaded in the meantime
    for refresh in (app.guide._refresh_models, app.current_panel._refresh_models):
        app.server.refreshed = ""
        refresh()
        assert app.server.models_note() == "正在讀取模型清單"
        wait(app, lambda: app.server.refreshed)
        assert "找到 40 個模型" in app.current_panel.models_note["text"]
    app.server.set_model("model 7")
    wait(app, lambda: app.server.models)
    app.current_panel._try_out()
    wait(app, lambda: app.server.answer)
    assert app.server.answer in app.current_panel.test_note["text"]


def test_a_refresh_without_a_server_says_so(app):
    app.toggle_panel("translation")
    app.server.set_url("http://127.0.0.1:9/v1")
    app.server.refresh()
    wait(app, lambda: app.server.refreshed)
    assert "讀不到模型清單" in app.current_panel.models_note["text"]


@pytest.mark.parametrize("room", [(0, 300), (-600, 300)])
def test_a_long_list_stays_on_the_screen(app, monkeypatch, room):
    """The box is near the lower end, so the list is short or opens above."""
    app.toggle_panel("translation")
    app.server.on_models(app.tab, app.server.url, [f"model {n}" for n in range(40)], None)
    app.root.update()
    box = next(
        w for w in app.current_panel.inside.winfo_children() if len(getattr(w, "choices", ())) == 40
    )
    top = box.winfo_rooty()
    first, last = (
        top + room[0] - (200 if room[0] == 0 else 0),
        top + box.winfo_height() + room[1] - 100,
    )
    monkeypatch.setattr("pdfglot_desktop.screen.room_of", lambda window: (first, last))
    box.press()
    app.root.update()
    rows = box.popup.winfo_children()[0]
    start = box.popup.winfo_rooty()
    assert first <= start and start + box.popup.winfo_height() <= last
    rows.on_wheel(100)
    assert rows.top == rows._limit() > 0  # down to the last model
    box._close()


def test_a_key_stays_with_its_server(app):
    app.server.set_url("http://127.0.0.1:9/v1")
    app.server.set_key("secret")
    app.server.set_model("m")
    app.server.set_url("http://127.0.0.1:9/v2")
    assert app.server.key == "secret"
    app.server.set_url("http://127.0.0.1:8/v1")
    assert not app.server.key and not app.preferences.model


def test_what_is_typed_stays_while_the_server_is_asked(app):
    app.guide._set_place("cloud")
    app.guide._set_service("other")
    [field] = app.guide.fields
    field.entry.insert(0, "https://exam")
    url = app.server.url
    app.server.on_models(app.tab, url, [], "no answer")
    assert app.guide.fields == [field] and field.entry.get() == "https://exam"
    app.guide._set_place("local")
    assert app.server.url == url  # looking at the services changes nothing


def test_translating_without_a_server_leads_to_the_guide(app, make_pdf):
    app.open(make_pdf("BT /F1 9 Tf 20 150 Td (Connect the board to the computer.) Tj ET"))
    assert not app.guide
    wait(app, lambda: app.tab.pages)
    app.server.on_models(app.tab, app.server.url, [], "沒有連上")
    app.start_or_pause()
    assert app.guide and "沒有連上" in app.shown[-1] and not app.tab.running
    app.close_guide()
    assert app.viewer


@pytest.mark.parametrize("moved", [False, True])
def test_finding_lm_studio(tmp_path, monkeypatch, moved):
    monkeypatch.setattr(lmstudio.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(lmstudio, "_window", lambda: None)
    assert not lmstudio.is_installed()
    assert lmstudio.local_url() == lmstudio.Settings.url
    lmstudio.start()  # nothing there to start
    home = tmp_path / ("elsewhere" if moved else ".lmstudio")
    if moved:
        (tmp_path / ".lmstudio-home-pointer").write_text(str(home), encoding="utf-8")
    (home / "bin").mkdir(parents=True)
    (home / ".internal").mkdir()
    name = "lms.exe" if lmstudio.sys.platform == "win32" else "lms"
    (home / "bin" / name).touch()
    (home / ".internal" / "http-server-config.json").write_text('{"port": 4321}')
    assert lmstudio.is_installed()
    assert lmstudio.local_url() == "http://127.0.0.1:4321/v1"
