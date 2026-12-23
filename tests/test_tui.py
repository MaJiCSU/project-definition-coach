import asyncio

from textual.widgets import DataTable, Input, OptionList, TextArea

from project_coach import FRAMEWORKS, ProjectDefinition
from project_coach.tui import PAGES, Choice, CoachApp, FormScreen, OpenScreen, WizardScreen


def drive(path, script, size=(100, 34)):
    async def go():
        app = CoachApp(path)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await script(app, pilot)

    asyncio.run(go())


async def settle(app, pilot):
    await pilot.pause()
    await pilot.pause()


def test_every_page_draws(demo):
    async def script(app, pilot):
        nav = app.query_one("#nav", OptionList)
        for page in PAGES:
            nav.highlighted = nav.get_option_index(page)
            await settle(app, pilot)
            assert app.page == page and app.query("#page > *")

    drive(demo, script)
    drive("new.json", script, size=(80, 24))


def test_add_edit_delete_with_the_keyboard(demo):
    async def script(app, pilot):
        await app.show_page("parameters")
        await pilot.press("a")
        await settle(app, pilot)
        assert isinstance(app.screen, FormScreen)
        assert app.screen.query_one("VerticalScroll").scroll_y == 0, "the first label must be visible"
        await pilot.press(*"wing span", "ctrl+s")
        await settle(app, pilot)
        assert isinstance(app.screen, FormScreen), "missing bounds must not be accepted"
        low, high = app.screen.query_one(".low", Input), app.screen.query_one(".high", Input)
        low.value, high.value = "1", "2"
        await pilot.press("ctrl+s")
        await settle(app, pilot)
        assert app.project.get("parameters", "wing_span").bounds == (1, 2)

        app.query_one("#page DataTable", DataTable).move_cursor(row=4)
        await pilot.press("e")
        await settle(app, pilot)
        app.screen.query_one(".high", Input).value = "9"
        await pilot.press("ctrl+s")
        await settle(app, pilot)
        assert ProjectDefinition.load(demo).get("parameters", "wing_span").bounds == (1, 9)

        await pilot.press("d")
        await settle(app, pilot)
        assert isinstance(app.screen, Choice)
        await pilot.click("#yes")
        await settle(app, pilot)
        assert "wing_span" not in ProjectDefinition.load(demo).names("parameters")

    drive(demo, script, size=(80, 24))


def test_guided_session_back_and_save(demo):
    async def script(app, pilot):
        app.run_framework("ladder")
        await settle(app, pilot)
        await pilot.press("enter")
        await settle(app, pilot)
        await pilot.press("down", "enter")  # wider only
        await settle(app, pilot)
        await pilot.press(*"wins", "enter")
        await settle(app, pilot)
        await pilot.press("ctrl+b")
        await settle(app, pilot)
        assert app.screen.query_one("#answer", TextArea).text == "wins"
        await pilot.press("enter")
        await settle(app, pilot)
        await pilot.press("enter")
        await settle(app, pilot)
        app.screen.query_one("#answer", TextArea).text = "A new impact"
        await pilot.press("enter")
        await settle(app, pilot)
        assert app.screen.session.done
        await pilot.press("ctrl+s")
        await settle(app, pilot)
        saved = ProjectDefinition.load(demo)
        assert saved.intent.impact == "A new impact"
        assert saved.refinements[-1].framework == FRAMEWORKS["ladder"].name

    drive(demo, script)


def test_leaving_a_session_can_keep_the_answers(demo):
    async def script(app, pilot):
        n = len(app.project.refinements)
        app.run_framework("smart")
        await settle(app, pilot)
        await pilot.press("down", "enter")
        await settle(app, pilot)
        await pilot.press(*"half typed", "ctrl+q")
        await settle(app, pilot)
        await pilot.click("#save")
        await settle(app, pilot)
        assert not isinstance(app.screen, WizardScreen)
        saved = ProjectDefinition.load(demo).refinements
        assert len(saved) == n + 1 and saved[-1].qa[-1].answer == "half typed"

    drive(demo, script)


def test_form_inside_a_session(demo):
    async def script(app, pilot):
        app.run_framework("premortem")
        await settle(app, pilot)
        app.screen.query_one("#answer", TextArea).text = "Cold weather [icy]\nLate parts"
        await pilot.press("ctrl+s")
        await settle(app, pilot)
        await pilot.press("home", "enter")  # an uncertainty
        await settle(app, pilot)
        assert app.screen.session.question.kind == "form"
        await pilot.press("ctrl+s")
        await settle(app, pilot)
        await pilot.press("end", "enter")  # skip the second
        await settle(app, pilot)
        await pilot.press("ctrl+s")
        await settle(app, pilot)
        assert "cold_weather_icy" in ProjectDefinition.load(demo).names("uncertainties")

    drive(demo, script)


def test_start_without_a_file(demo):
    async def script(app, pilot):
        await settle(app, pilot)
        assert isinstance(app.screen, OpenScreen)
        app.screen.query_one("#path", Input).focus()
        await pilot.press(*"fresh", "enter")
        await settle(app, pilot)
        assert app.ws.path.name == "fresh.json" and not app.ws.path.exists()
        await pilot.press("n")
        await settle(app, pilot)
        assert app.page == "intent"

    drive(None, script)
