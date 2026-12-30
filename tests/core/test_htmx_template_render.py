"""The htmx web frontend, in a project that has it and in one that does not.

Flet is core: the pages are served beside it, and the one thing their gate
must never do is gate Flet. How the pages behave is tested in the generated
project (``tests/web``, ``tests/components/test_web_frontend.py``), where the
code can be imported.
"""

import ast
import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from aegis.core.component_files import (
    get_component_cleanup_paths,
    get_template_path,
)
from aegis.core.components import COMPONENTS
from aegis.core.post_gen_tasks import cleanup_components
from aegis.core.services import SERVICES
from tests.core._compose import load, render

PROJECT = get_template_path() / "{{ project_slug }}"
WEB = "app/components/web_frontend"
TREE = PROJECT / WEB
AUTH_PAGES = TREE / "templates/pages/auth"
PAGES = f"{WEB}/routes/pages.py.jinja"
MAIN = "app/integrations/main.py.jinja"
STARTUP = "app/components/backend/startup"
DEV_COMPOSE = "docker-compose.dev.yml.jinja"


def _source(path: str) -> str:
    return (TREE / path).read_text()


def _missing(texts: list[str], text: str | list[str]) -> list[str]:
    return [each for each in texts if each not in text]


@pytest.mark.parametrize(
    ("path", "always", "added", "traces"),
    [
        (
            MAIN,
            [
                # Flet owns /dashboard.
                "app.mount(DASHBOARD_PATH, DashboardScriptsMiddleware(flet_app))",
                "await flet_fastapi.app_manager.start()",
                "create_frontend_app()",
            ],
            ["app.include_router(create_web_frontend_app())", '"/static"'],
            ["web_frontend", "htmx"],
        ),
        (
            "pyproject.toml.jinja",
            ['"flet[all]', '"python-multipart=='],
            # The last three: the page tests' DOM, and the asset watcher.
            ['"jinja2>=', '"lxml>=', '"cssselect>=', '"watchdog=='],
            ["jinja2", "lxml", "cssselect"],
        ),
        (
            "app/core/config.py.jinja",
            ["FLET_ASSETS_DIR:"],
            ["WEB_TEMPLATES_DIR", "WEB_STATIC_DIR"],
            [],
        ),
        (
            f"{STARTUP}/component_health.py.jinja",
            [],
            [
                "register_health_check(ComponentName.WEB_FRONTEND, "
                "web_frontend_component_health)"
            ],
            ["web_frontend"],
        ),
        (
            f"{STARTUP}/health_components.py.jinja",
            ["async def frontend_component_health("],
            ['"manifest.json"', "settings.WEB_TEMPLATES_DIR"],
            ["web_frontend"],
        ),
        (
            "Makefile.jinja",
            [],
            ["\nbuild-static:", "\nlint-frontend:", "\nformat-frontend:"],
            ["biome", "djlint"],
        ),
        (
            ".gitignore.jinja",
            [],
            ["\nnode_modules/\n", f"\n{WEB}/static/dist/"],
            ["node_modules"],
        ),
        (
            "scripts/entrypoint.sh.jinja",
            [],
            ['"$run_command" = "build-watch"', f"{WEB}.build_watch".replace("/", ".")],
            ["build-watch"],
        ),
        (
            "Dockerfile.jinja",
            [],
            ["FROM node:22-alpine AS css-build\n"],
            ["css-build", "node", "web_frontend"],
        ),
        (
            DEV_COMPOSE,
            [],
            ["\n  tailwind:\n", "\n  build-static-watcher:\n"],
            ["tailwind", "build-static-watcher", "chokidar"],
        ),
    ],
)
def test_a_file_says_so_only_with_htmx(
    path: str, always: list[str], added: list[str], traces: list[str]
) -> None:
    off, on = render(path), render(path, include_htmx=True)
    assert _missing(always, off) == []
    assert _missing([*always, *added], on) == []
    assert _missing(added, off) == added
    assert _missing(traces, off.lower()) == traces
    if path.endswith(".py.jinja"):
        ast.parse(off)
        ast.parse(on)


def test_the_frontend_is_labelled_by_what_the_project_has() -> None:
    path = "app/services/system/ui.py.jinja"
    off, on = render(path), render(path, include_htmx=True)
    assert 'ComponentName.FRONTEND: "Flet",' in off
    assert "htmx" not in off.lower()
    assert 'ComponentName.FRONTEND: "Flet + htmx",' in on
    ast.parse(off)
    ast.parse(on)


@pytest.mark.parametrize("htmx", [False, True])
def test_the_gated_import_leaves_no_blank_line(htmx: bool) -> None:
    """One would show as a change in every project generated before."""
    main = render(MAIN, include_htmx=htmx)
    after = main.split("import create_frontend_app", 1)[1]
    between = after.split("from app.core.config import", 1)[0]
    assert "\n\n" not in between
    assert ("from app.components.web_frontend" in between) is htmx


@pytest.mark.parametrize(
    ("package", "parts"),
    [
        ("python-multipart", ["htmx"]),
        ("python-multipart", ["htmx", "auth"]),
        ("watchdog", ["worker"]),
        ("watchdog", ["htmx", "worker"]),
    ],
)
def test_a_package_two_parts_need_is_pinned_once(
    package: str, parts: list[str]
) -> None:
    """uv does not resolve a project that names it twice."""
    chosen = {f"include_{part}": True for part in parts}
    assert render("pyproject.toml.jinja", **chosen).count(f'"{package}==') == 1


def test_the_projects_own_tests_of_it_come_with_it() -> None:
    path = "tests/components/test_web_frontend.py.jinja"
    assert render(path).strip() == ""
    ast.parse(render(path, include_htmx=True))


def test_the_pages_are_valid_python() -> None:
    """Shipped as they are, so nothing else reads them before a project does."""
    for source in TREE.rglob("*.py"):
        ast.parse(source.read_text(), filename=str(source))


@pytest.mark.parametrize("htmx", [False, True])
def test_only_a_project_without_it_loses_its_files(tmp_path: Path, htmx: bool) -> None:
    for folder in (WEB, "app/components/frontend"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "main.py").write_text(folder)

    cleanup_components(tmp_path, {"include_htmx": htmx})

    assert (tmp_path / WEB).exists() is htmx
    left = {file.read_text() for file in tmp_path.rglob("main.py")}
    assert left == {"app/components/frontend", *([WEB] if htmx else [])}


def test_what_it_owns() -> None:
    """None of these is gated in itself: the list is what keeps them out of
    a project without it."""
    owned = COMPONENTS["htmx"].files.primary
    assert {WEB, "tests/web", "package.json", "tailwind.config.js"} <= set(owned)
    assert [p for p in owned if p.startswith("app/components/frontend")] == []


@pytest.mark.parametrize(
    ("folder", "files"),
    [
        (
            WEB,
            "__init__.py main.py assets.py filters.py rendering.py build.py "
            "build_watch.py",
        ),
        # The package of fragments is there before there is one to put in it.
        (f"{WEB}/routes", "__init__.py landing.py pages.py.jinja partials/__init__.py"),
        (
            f"{WEB}/static",
            "css/app.css js/app.js js/charts.js js/auth.js favicon.png",
        ),
        (
            f"{WEB}/templates",
            "base.html layouts/page.html layouts/fragment.html pages/landing.html",
        ),
        (
            f"{WEB}/templates/components/landing",
            "navbar.html hero.html features.html footer.html",
        ),
        (
            f"{WEB}/templates/pages/auth",
            "_layout.html login.html register.html forgot_password.html "
            "reset_password.html verify_email.html verify_pending.html",
        ),
        (
            "tests/web",
            "__init__.py conftest.py dom.py test_helpers.py test_render.py "
            "test_feedback.py test_filters.py test_htmx_config.py "
            "test_fragment_layout.py",
        ),
    ],
)
def test_what_ships(folder: str, files: str) -> None:
    assert [f for f in files.split() if not (PROJECT / folder / f).is_file()] == []


@pytest.mark.parametrize(
    ("file", "macros"),
    [
        # Inputs, buttons and the controls that post as form fields.
        (
            "form.html",
            "action button_classes cancel_button check_option checkbox checklist "
            "control date_input field file_button filter_input form_footer "
            "form_section hidden_fields honeypot human_check money_input "
            "no_autofill number_input or_divider password_input primary_button "
            "range_chips range_form search_input select select_field slider "
            "submit_button text_input textarea wizard wizard_step",
        ),
        # What holds content, not what collects it.
        (
            "layout.html",
            "appearance_head avatar badge card chart chart_data chart_dot "
            "chart_panel chat_scripts chip code_block command confirm copy_button "
            "copy_icon dialog dialog_back dialog_title drawer drawer_sync dropdown "
            "facts figures fold fold_mark goto health_badge highlighted hint_panel "
            "hover_hint info_tooltip interactive_body interactive_head lazy "
            "menu_heading menu_item modal_scrim page_header pick_item pick_menu "
            "popover_panel progress progress_said ranked_rows resource_bar "
            "section_tabs segment_bar sidebar_icon sparkline stat_row stat_tile stats_strip "
            "status_dot tab_bar tab_button tab_item tab_panel tabbed theme_toggle timeline",
        ),
        (
            "table.html",
            "_cell _code _sorts _sub _tone data_table dense_cell dense_head "
            "dense_heading pager sort_arrows table_row",
        ),
        # Telling the user what happened, in the page or out of band.
        (
            "feedback.html",
            "empty_state error_banner loading_note oob page_progress toast_region",
        ),
    ],
)
def test_a_macro_is_in_the_file_of_its_concern(file: str, macros: str) -> None:
    source = _source(f"templates/components/macros/{file}")
    assert sorted(re.findall(r"{%-?\s*macro\s+(\w+)\(", source)) == macros.split()
    assert not (TREE / "templates/components/macros.html").exists()


def _layout_macro(name: str) -> str:
    """One macro of the kit every layout shares."""
    kit = _source("templates/components/macros/layout.html")
    return kit.split(f"{{% macro {name}(", 1)[1].split("{% endmacro %}", 1)[0]


def test_the_base_layout() -> None:
    base = _source("templates/base.html")
    assert set(re.findall(r"{% block (\w+) %}", base)) == {
        "title",
        "favicon",
        "head_extra",
        "body_class",
        "navbar",
        "page_body",
        "content",
        "footer",
        "scripts",
    }
    assert "theme_toggle()" in base
    # A theme Tailwind generates (below).
    assert '<html lang="en" data-theme="{{ default_theme.name }}-dark">' in base
    assert "{% if auth_enabled %}<script src=\"{{ static('js/auth.js') }}\">" in base

    # Through static(): the fingerprinted URL, once there is a build.
    assert "static('favicon.png')" in base
    for call, assets in {
        # In this order, and at once: the reader's theme is set before the
        # first paint, with no flash of the other.
        "appearance_head(default_theme)": ["js/theme.js", "dist/app.css"],
        "interactive_head()": ["css/app.css"],
        "interactive_body()": ["js/app.js"],
    }.items():
        assert call in base
        macro = _layout_macro(call.split("(")[0])
        at = [macro.index(f"static('{asset}')") for asset in assets]
        assert at == sorted(at)


def test_the_landing_page_reads_as_the_project() -> None:
    landing = _source("templates/pages/landing.html")
    assert '{% extends "base.html" %}' in landing
    parts = re.findall(r'{% include "components/landing/(\w+).html" %}', landing)
    assert parts == ["navbar", "hero", "features", "footer"]
    hero = _source("templates/components/landing/hero.html")
    assert _missing(["{{ project_name }}", "{{ project_description }}"], hero) == []


def test_a_project_site_mounts_last_and_the_landing_steps_aside() -> None:
    """A project's ``routes/site.py`` owns the root, in front of no route of
    the framework's; the landing is mounted only where there is no site."""
    main = _source("main.py")
    order = [
        main.index("find_spec(SITE) is None"),
        main.index("include_router(pages_router"),
        main.index("find_spec(SITE) is not None"),
    ]
    assert order == sorted(order)
    # A router of its own, so it can step aside.
    assert 'name="pages/landing.html"' in _source("routes/landing.py")
    assert '@router.get("/"' not in render(PAGES, include_htmx=True)


def test_nothing_of_the_app_it_was_ported_from_came_along() -> None:
    # The last needs a user, so it is behind the auth gate.
    names = "docs_url markdown nh3 stack_meta country_flag chip_label localdt"
    words = ["plausible", "onboarding", "genesis", *names.split()]
    assert _missing(words, _source("main.py").lower()) == words
    for page in AUTH_PAGES.glob("*.html"):
        text = page.read_text().lower()
        assert _missing(["pulse", "four sources"], text) == ["pulse", "four sources"]


def test_package_json_builds_the_css_and_no_more() -> None:
    package = json.loads(render("package.json.jinja", include_htmx=True))
    assert package["name"] == "demo-css"
    assert package["private"] is True
    assert "dependencies" not in package  # a build tool, not a JS app
    # DaisyUI 4 goes with Tailwind 3; Tailwind 4 has another config format.
    assert package["devDependencies"]["tailwindcss"].startswith("3.")
    assert package["devDependencies"]["daisyui"].startswith("4.")
    # From and to where the pages look for it.
    files = f"-i ./{WEB}/static/input.css -o ./{WEB}/static/dist/app.css"
    assert package["scripts"]["build"] == f"tailwindcss {files} --minify"
    assert package["scripts"]["watch"] == f"tailwindcss {files} --watch"


def test_biome_is_pointed_at_the_pages_js() -> None:
    """With no path it rewrites every .js of the project, and generation runs
    ``make fix``."""
    package = json.loads(render("package.json.jinja", include_htmx=True))
    scripts = [s for s in package["scripts"].values() if "biome" in s]
    assert scripts
    assert [s for s in scripts if f"{WEB}/static/js" not in s] == []
    makefile = render("Makefile.jinja", include_htmx=True).splitlines()
    lines = [line for line in makefile if "biome" in line]
    assert lines
    assert [line for line in lines if "$(WEB_JS_DIR)" not in line] == []


def _lint(pin: str, *command: str) -> None:
    """Run the linter ``make check`` runs, at the version the project pins."""
    found = re.search(pin, render("Makefile.jinja", include_htmx=True))
    assert found, f"the Makefile does not pin {pin}"
    run = [each.replace("PINNED", found.group()) for each in command]
    done = subprocess.run(run, capture_output=True, text=True)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]


@pytest.mark.skipif(shutil.which("npx") is None, reason="npx not installed")
def test_the_js_passes_the_projects_biome() -> None:
    js = str(TREE / "static/js")
    _lint(r"@biomejs/biome@[\w.]+", "npx", "--yes", "PINNED", "lint", js)


@pytest.mark.skipif(shutil.which("uvx") is None, reason="uvx not installed")
def test_the_templates_pass_the_projects_djlint() -> None:
    pyproject = tomllib.loads(render("pyproject.toml.jinja", include_htmx=True))
    config = pyproject["tool"]["djlint"]
    rules = [f"--profile={config['profile']}", f"--ignore={config['ignore']}"]
    _lint(r"djlint@[\w.]+", "uvx", "PINNED", *rules, str(TREE / "templates"))


def test_tailwind_reads_every_file_with_a_class_in_it() -> None:
    """A class it cannot see is one it does not emit."""
    config = (PROJECT / "tailwind.config.js").read_text()
    globs = [f"./{WEB}/templates/**/*.html", f"./{WEB}/static/js/**/*.js"]
    assert _missing(globs, config) == []


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_theme_is_a_set_of_tokens() -> None:
    """The config makes the themes as it loads, so node reads it, its DaisyUI
    plugin stubbed."""
    script = (
        "const Module = require('module'); const load = Module._load;"
        "Module._load = (r, ...a) => r === 'daisyui' ? {} : load(r, ...a);"
        f"const c = require({json.dumps(str(PROJECT / 'tailwind.config.js'))});"
        "console.log(JSON.stringify([c.theme.extend.colors.aegis, c.daisyui.themes]));"
    )
    done = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    colors, listed = json.loads(done.stdout)
    # Every color is a variable of the theme's: a theme is config, not new classes.
    for name in ("bg", "card", "border", "text", "muted", "teal", "amber", "error"):
        assert colors[name].startswith("oklch(var(--"), name
    # Every theme, each in light and dark, sets the same ones.
    themes = {name: set(theme) for entry in listed for name, theme in entry.items()}
    assert {"aegis-dark", "aegis-light"} <= set(themes)
    tokens = themes["aegis-dark"]
    assert {"--aegis-scale", "--aegis-label-case"} <= tokens
    assert [name for name, theme in themes.items() if theme != tokens] == []


def test_no_color_is_written_outside_the_tokens() -> None:
    """No hex, and no class that is one color in every theme."""
    literal = re.compile(
        r"\b(?:[\w-]+:)?(?:text|bg|border|ring|divide)-"
        r"(?:white|black|gray-\d+|red-\d+)\b|#[0-9A-Fa-f]{6}\b"
    )
    files = [*TREE.glob("templates/**/*.html"), *TREE.glob("static/js/*.js")]
    found = {file.name: literal.findall(file.read_text()) for file in files}
    assert {name: colors for name, colors in found.items() if colors} == {}


def test_the_stylesheet_tailwind_starts_from() -> None:
    source = _source("static/input.css")
    layers = [f"@tailwind {name};" for name in ("base", "components", "utilities")]
    assert _missing([*layers, "@layer components"], source) == []
    # DaisyUI 4 outlines a control in focus outside its border, which reads as
    # a second border. The house's own turn teal instead.
    rules = re.findall(
        r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    )
    plain = ",".join(names for names, rule in rules if "outline-none" in rule)
    controls = [".input:focus", ".select:focus", ".textarea:focus"]
    assert _missing(controls, [name.strip() for name in plain.split(",")]) == []


def test_every_file_picker_is_a_button() -> None:
    """The ``file_button`` macro, not DaisyUI's grey ``file-input``."""
    pages = (TREE / "templates").rglob("*.html")
    assert [page.name for page in pages if "file-input" in page.read_text()] == []


def test_build_static_fingerprints_what_it_compiled() -> None:
    """The other way round, it would hash the stylesheet before."""
    makefile = render("Makefile.jinja", include_htmx=True)
    target = makefile.split("\nbuild-static:", 1)[1].split("\n\n", 1)[0]
    fingerprint = target.index("python -m app.components.web_frontend.build")
    assert target.index("npm run build") < fingerprint


def test_the_image_compiles_its_css_in_a_stage_of_its_own() -> None:
    """So no Node reaches the image that ships."""
    assert render("Dockerfile.jinja").count("FROM ") == 1
    stage, runtime = render("Dockerfile.jinja", include_htmx=True).split(
        "FROM python:", 1
    )
    assert _missing(["RUN npx tailwindcss", "--minify"], stage) == []
    # All the config reads: a theme or a page it does not see fails the build,
    # or drops styles from it.
    read = ["themes", "templates", "static/js", "static/input.css"]
    copied = ["package.json", "tailwind.config.js", *(f"{WEB}/{f}" for f in read)]
    assert _missing([f"COPY {path} " for path in copied], stage) == []
    # The dev watcher rebuilds on the same folders.
    watched = [f"$WEB/{folder}" for folder in read[:3]]
    assert _missing(watched, _source("tailwind_watch.sh")) == []

    assert _missing(["npm ", "npx ", "node:"], runtime) == ["npm ", "npx ", "node:"]
    fingerprint = runtime.index("RUN python -m app.components.web_frontend.build")
    assert runtime.index("COPY --from=css-build") < fingerprint


def test_dev_rebuilds_the_css_and_its_fingerprints() -> None:
    """Tailwind rewrites app.css, and the watcher fingerprints it again."""
    text = render(DEV_COMPOSE, include_htmx=True)
    on, off = load(text), load(render(DEV_COMPOSE))
    tailwind = on["services"].pop("tailwind")
    watcher = on["services"].pop("build-static-watcher")
    assert on["services"] == off["services"]

    assert "tailwind_watch.sh" in tailwind["command"][-1]
    assert watcher["command"] == ["build-watch"]
    for service in (tailwind, watcher):
        assert service["profiles"] == ["dev"]
        # The webserver serves the pages: another port could be taken.
        assert "ports" not in service
    # A bind mount on macOS or Windows sends no file events.
    assert tailwind["environment"]["CHOKIDAR_USEPOLLING"] == "true"
    assert tailwind["environment"]["CHOKIDAR_INTERVAL"] == "1000"
    # Off the host, which cannot run the container's Linux binaries.
    assert "tailwind-node-modules:/code/node_modules" in tailwind["volumes"]
    assert on["volumes"] == {"tailwind-node-modules": None}

    # A comment written for one stack misleads in another.
    assert not re.search(r"^\s*#", text.split("  tailwind:", 1)[1], re.M)


def test_prod_rebuilds_nothing() -> None:
    prod = render("docker-compose.prod.yml.jinja", include_htmx=True)
    watchers = ["tailwind", "build-static-watcher"]
    assert _missing(watchers, prod) == watchers


def test_the_auth_pages_come_with_auth() -> None:
    off = render(PAGES)
    traces = ["/login", "api_login", "app.services.auth", "overseer_auth"]
    assert _missing(traces, off) == traces
    ast.parse(off)

    on = render(PAGES, include_auth=True)
    ast.parse(on)
    has = [
        *('"/login"', '"/register"', '"/logout"'),
        # The API's own sign-in, which locks out, audits and mints the tokens.
        *("await api_login(", "await api_register("),
        # Called as a function it is not limited, so the page is.
        *("Depends(login_rate_limit)", "Depends(register_rate_limit)"),
        # Only a path of this site is gone back to (its cases: test_formatting).
        "from app.core.formatting import site_path",
        'site_path(next, "/overseer")',
        # A page asks for a signed-in user itself, as an API route does.
        "def _current_user_or_redirect(",
    ]
    assert _missing(has, on) == []
    second_copies = ["verify_password", "create_access_token", "record_failed_login"]
    lacks = [*second_copies, "Middleware"]
    assert _missing(lacks, on) == lacks


def test_a_page_waits_for_the_email_only_where_it_is_verified() -> None:
    basic = render(PAGES, include_auth=True, auth_level="basic")
    rbac = render(PAGES, include_auth=True, auth_level="rbac", include_auth_rbac=True)
    assert '"/verify-pending"' not in basic
    assert '"/verify-pending"' in rbac


@pytest.mark.parametrize(
    ("page", "autocomplete"),
    [("login", "current-password"), ("register", "new-password")],
)
def test_a_password_is_posted_by_the_form_itself(page: str, autocomplete: str) -> None:
    """The browser offers to save it on a real post, not on a fetch()."""
    source = _source(f"templates/pages/auth/{page}.html")
    forms = re.findall(r"<form[^>]*>", source)
    [form] = [form for form in forms if f'action="/{page}"' in form]
    assert 'method="post"' in form
    assert "@submit.prevent" not in form
    assert f'autocomplete="{autocomplete}"' in source


def test_auth_js() -> None:
    source = _source("static/js/auth.js")
    # Requests refused together share one refresh: a second would replay the
    # token the first replaced, which signs the person out everywhere.
    assert "_refreshInFlight" in source
    assert source.count("fetch('/api/v1/auth/refresh'") == 1
    # What the pages do is here, so they need no script of their own and a
    # content security policy stays possible.
    pages = "loginForm registerForm forgotForm resetForm verifyEmail verifyPending"
    assert _missing([f"Alpine.data('{p}'" for p in pages.split()], source) == []
    inline = [p.name for p in AUTH_PAGES.glob("*.html") if "<script" in p.read_text()]
    assert inline == []


def test_a_crawler_keeps_no_url_with_a_token() -> None:
    layout = _source("templates/pages/auth/_layout.html")
    assert 'content="noindex, nofollow"' in layout


def test_the_auth_pages_are_auths_to_add_and_to_remove() -> None:
    """Added only beside the htmx frontend, and always removed."""
    pages = {f"{WEB}/templates/pages/auth", f"{WEB}/static/js/auth.js"}
    assert pages <= set(SERVICES["auth"].files.extras["include_htmx"])
    assert pages <= set(get_component_cleanup_paths("auth"))


def test_the_chat_surface_ships_with_ai_not_with_the_overseer() -> None:
    """An app mounts the chat on its own pages, with or without auth, and so
    does Overseer. Listed under auth, an app without auth lost its whole chat
    on ``aegis update``."""
    names = (
        "chat_surface.py chat_models.py overseer_ai_chat.py "
        "routes/partials/chat_surface.py routes/partials/chat_cards.py "
        "routes/partials/chat_pastes.py static/js/chat.js static/js/voice.js "
        "templates/components/macros/chat.html templates/partials/chat"
    )
    surface = {f"{WEB}/{name}" for name in names.split()}
    assert surface.isdisjoint(SERVICES["auth"].files.extras["include_htmx"])
    assert surface <= set(SERVICES["ai"].files.extras["include_htmx"])


def test_tab_button_and_tab_panel_keep_tabbed_compatible_and_allow_custom_layouts() -> (
    None
):
    """``tabbed`` keeps its exact markup via ``tab_button``, while pages can
    lay tabs out as cards with ``tab_button`` and ``tab_panel(classes=...)``."""
    from jinja2 import Environment, FileSystemLoader

    env = Environment(loader=FileSystemLoader(str(TREE / "templates")))
    for flt in (
        "health_tone",
        "highlight",
        "code",
        "markdown",
        "figure",
        "pct",
        "button_attrs",
        "money",
        "exactly",
        "dollars",
        "cents_to_input",
        "short_date",
        "docstring",
        "message",
        "answer_tone",
        "counted",
        "color_tone",
    ):
        env.filters[flt] = lambda v, *_a, **_k: v

    # Backwards-compatible default rendering through tabbed() and tab_panel().
    default_html = env.from_string(
        '{% from "components/macros/layout.html" import tabbed, tab_panel %}'
        '{% call tabbed("example", [("notes", "Notes"), ("transcript", "Transcript")]) %}'
        '{% call tab_panel("notes", "notes") %}<p>The notes.</p>{% endcall %}'
        '{% call tab_panel("transcript", "notes") %}<p>The transcript.</p>{% endcall %}'
        "{% endcall %}"
    ).render()
    assert (
        '<button type="button" role="tab" data-tab="notes" aria-selected="true" '
        'class="tab">Notes</button>' in default_html
    )
    assert (
        '<button type="button" role="tab" data-tab="transcript" aria-selected="false" '
        'class="tab">Transcript</button>' in default_html
    )
    assert (
        '<div role="tabpanel" data-tab-panel="notes" class="space-y-6">'
        "<p>The notes.</p></div>" in default_html
    )
    assert (
        '<div role="tabpanel" data-tab-panel="transcript" class="space-y-6" hidden>'
        "<p>The transcript.</p></div>" in default_html
    )

    # Card-style tabs built from tab_button and tab_panel alone.
    card_html = env.from_string(
        '{% from "components/macros/layout.html" import tab_button, tab_panel %}'
        '<div data-tabs="cards">'
        '  <div role="tablist" class="grid grid-cols-2 gap-3">'
        '    {% call tab_button("a", "b", classes="card-tab") %}<strong>Alpha</strong>{% endcall %}'
        '    {% call tab_button("b", "b", classes="card-tab") %}<strong>Beta</strong>{% endcall %}'
        "  </div>"
        '  {% call tab_panel("a", "b", classes="grid grid-cols-2 gap-4") %}A{% endcall %}'
        '  {% call tab_panel("b", "b", classes="grid grid-cols-2 gap-4") %}B{% endcall %}'
        "</div>"
    ).render()
    assert (
        '<button type="button" role="tab" data-tab="a" aria-selected="false" '
        'class="card-tab"><strong>Alpha</strong></button>' in card_html
    )
    assert (
        '<button type="button" role="tab" data-tab="b" aria-selected="true" '
        'class="card-tab"><strong>Beta</strong></button>' in card_html
    )
    assert (
        '<div role="tabpanel" data-tab-panel="a" class="grid grid-cols-2 gap-4" hidden>'
        "A</div>" in card_html
    )
    assert (
        '<div role="tabpanel" data-tab-panel="b" class="grid grid-cols-2 gap-4">'
        "B</div>" in card_html
    )

    # Macro catalog lists and renders tab_button cleanly.
    catalog_src = _source("macro_catalog.py")
    assert '"tab_button":' in catalog_src
    tree = ast.parse(catalog_src)
    examples_node = next(
        n.value
        for n in tree.body
        if isinstance(n, ast.AnnAssign)
        and isinstance(n.target, ast.Name)
        and n.target.id == "EXAMPLES"
    )
    examples = ast.literal_eval(examples_node)
    rendered_example = env.from_string(
        '{% from "components/macros/layout.html" import tab_button, tab_panel %}'
        + examples["layout"]["tab_button"]
    ).render()
    assert 'role="tab"' in rendered_example and 'data-tab="' in rendered_example
    # Tailwind reads the templates, not the catalog: what marks the picked
    # card has to be named in one of them to be in the stylesheet.
    picked = set(re.findall(r"aria-selected:[\w/-]+", rendered_example))
    assert picked
    assert picked <= set(_source("templates/components/macros/layout.html").split())
