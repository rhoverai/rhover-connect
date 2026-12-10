import json
import shutil
import struct
import tomllib
import zipfile
from pathlib import Path

import pytest
from rhover_connect_tools import openai_submission as submission
from rhover_connect_tools.openai_listing import (
    check_agents_marketplace,
    check_image,
    contrast,
    raster_size,
)
from rhover_connect_tools.release import main as release_main
from rhover_connect_tools.validate import check_mcp, load_schemas, validate_plugin

REPO = Path(__file__).resolve().parents[2]
# The package takes the plugin's version, whatever it is now.
ZIP = f"rhover-{json.loads((REPO / 'plugin/plugin.json').read_text())['version']}.zip"
SCHEMAS = REPO / "schemas" / "agent-plugins"


def errors(findings):
    return [f for f in findings if f.level == "error"]


def messages(findings):
    return "\n".join(str(f) for f in findings)


@pytest.fixture
def plugin(tmp_path):
    root = tmp_path / "plugin"
    shutil.copytree(REPO / "plugin", root)
    return root


def edit_listing(plugin, change):
    path = plugin / "plugin.json"
    data = json.loads(path.read_text())
    change(data["extensions"]["com.openai"])
    path.write_text(json.dumps(data))


def iface(**fields):
    return lambda ext: ext["interface"].update(fields)


# --- listing rules in rc-validate --------------------------------------------------------------


def test_repository_listing_meets_directory_limits():
    assert errors(validate_plugin(REPO / "plugin", SCHEMAS, REPO)) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (iface(displayName="R" * 31), "interface.displayName is 31 characters; the limit is 30"),
        (iface(shortDescription="x" * 31), "interface.shortDescription is 31 characters"),
        (iface(shortDescription="two\nlines"), "interface.shortDescription must fit on one line"),
        (iface(shortDescription="   "), "interface.shortDescription is empty"),
        (iface(displayName="Rho​ver"), "unsupported character U+200B"),
        (iface(longDescription="x" * 4001), "interface.longDescription is 4001 characters"),
        (iface(developerName="d" * 81), "interface.developerName is 81 characters"),
        (iface(category="Legal"), "interface.category must be one of"),
        (iface(capabilities=["c"] * 21), "interface.capabilities has 21"),
        (iface(capabilities=["c" * 121]), "interface.capabilities[0] is 121 characters"),
        (iface(websiteURL="http://rhover.ai"), "interface.websiteURL must be an HTTPS URL"),
        (iface(supportURL="https://user:pw@rhover.ai/support"), "must not contain credentials"),
        (iface(privacyPolicyURL="https://rhover.ai/" + "p" * 1024), "interface.privacyPolicyURL is 1042 characters"),
        (lambda ext: ext["interface"].pop("termsOfServiceURL"), "interface.termsOfServiceURL is required"),
        (iface(defaultPrompt=["a", "b", "c", "d"]), "has 4 prompts; at most 3"),
        (iface(defaultPrompt=["p" * 129]), "interface.defaultPrompt[0] is 129 characters"),
        (iface(defaultPrompt=["Ask @rhover for a lawyer"]), "must not contain an @mention"),
        (iface(defaultPrompt=["Find a lawyer", "Find  a lawyer "]), "repeats an earlier prompt"),
        (iface(brandColor="#FFFF00"), "interface.brandColor #FFFF00 has 1.07:1 against #FFFFFF"),
        (iface(brandColorDark="#333333"), "interface.brandColorDark #333333 has"),
        (iface(brandColor="teal"), "six-digit hex color"),
        (lambda ext: ext["interface"].pop("logo"), "interface.logo is required"),
        (lambda ext: ext["interface"].pop("composerIcon"), "interface.composerIcon is required"),
        (iface(logo="com.openai/logo.svg"), "interface.logo must start with ./"),
        (iface(logo="./../plugin.json"), "must not contain empty, '.' or '..' segments"),
        (iface(logo="./com.openai/missing.svg"), "references a missing file"),
        (iface(logoDark="./skills"), "must reference a regular file"),
        (iface(composerIcon="./LICENSE"), "must end in .png"),
        (lambda ext: ext.update(apps="./.app.json"), "apps cannot be submitted"),
        (lambda ext: ext.update(hooks="./hooks/hooks.json"), "hooks cannot be submitted"),
        (lambda ext: ext.update(onboardingSkill="./README.md"), "must name the SKILL.md of a skill"),
        (lambda ext: ext.update(onboardingSkill="./skills/missing/SKILL.md"), "references a missing file"),
    ],
)
def test_listing_rules(plugin, change, expected):
    edit_listing(plugin, change)
    assert expected in messages(errors(validate_plugin(plugin, SCHEMAS)))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda d: d.update(description="d" * 1025), "description is 1025 characters; the limit is 1024"),
        (lambda d: d.pop("author"), "author.name is required"),
        (lambda d: d.update(homepage="http://example.com"), "homepage must be an HTTPS URL"),
        (lambda d: d.update(keywords=["k"] * 26), "26 keywords"),
        (lambda d: d.update(name="rhover.plugin"), "name must be 1-64 ASCII letters"),
    ],
)
def test_identity_rules_apply_with_a_listing(plugin, change, expected):
    path = plugin / "plugin.json"
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))
    assert expected in messages(errors(validate_plugin(plugin, SCHEMAS)))


@pytest.mark.parametrize(
    ("extensions", "expected"),
    [([], "is not of type 'object'"), ({"com.openai": "x"}, 'extensions["com.openai"] must be an object')],
)
def test_misshapen_extensions_are_findings(plugin, tmp_path, extensions, expected):
    path = plugin / "plugin.json"
    data = json.loads(path.read_text())
    data["extensions"] = extensions
    path.write_text(json.dumps(data))
    assert expected in messages(errors(validate_plugin(plugin, SCHEMAS)))
    repo = tmp_path
    (repo / ".agents" / "plugins").mkdir(parents=True)
    shutil.copy(REPO / ".agents" / "plugins" / "marketplace.json", repo / ".agents" / "plugins")
    assert errors(check_agents_marketplace(repo, plugin)) == []


def test_a_package_without_the_openai_namespace_has_no_listing_rules(plugin):
    path = plugin / "plugin.json"
    data = json.loads(path.read_text())
    data.pop("extensions")
    data.pop("author")
    path.write_text(json.dumps(data))
    shutil.rmtree(plugin / "com.openai")
    assert errors(validate_plugin(plugin, SCHEMAS)) == []


def test_contrast_matches_wcag():
    assert contrast("#FFFFFF", "#000000") == pytest.approx(21)
    assert contrast("#0B6B66", "#FFFFFF") >= 2
    assert contrast("#5CC0B8", "#212121") >= 2


# --- images ------------------------------------------------------------------------------------


def svg(attrs):
    return f'<svg xmlns="http://www.w3.org/2000/svg" {attrs}><rect width="1" height="1"/></svg>'.encode()


def png(width, height):
    header = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height)
    return header + b"\x08\x06\x00\x00\x00" + b"\x00" * 4


def jpeg(width, height):
    sof = b"\xff\xc0" + struct.pack(">HBHH", 17, 8, height, width) + b"\x03" + b"\x00" * 9
    return b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 4) + b"\x00\x00" + sof + b"\xff\xd9"


def webp_lossless(width, height):
    bits = (width - 1) | ((height - 1) << 14)
    body = b"VP8L" + struct.pack("<I", 5) + b"\x2f" + bits.to_bytes(4, "little")
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body


@pytest.mark.parametrize(
    ("name", "data", "expected"),
    [
        ("ok.svg", svg('viewBox="0 0 64 64"'), None),
        ("ok-size.svg", svg('width="48" height="48"'), None),
        ("ok.png", png(48, 48), None),
        ("ok.jpg", jpeg(512, 512), None),
        ("ok.webp", webp_lossless(256, 256), None),
        ("wide.svg", svg('viewBox="0 0 64 32"'), "not square"),
        ("small.svg", svg('viewBox="0 0 24 24"'), "smaller than 48x48"),
        ("units.svg", svg('width="64px" height="64px"'), "without units"),
        ("none.svg", svg(""), "must define a numeric viewBox"),
        ("root.svg", b"<html/>", "root element must be <svg>"),
        ("broken.svg", b"<svg", "not valid UTF-8 XML"),
        ("wide.png", png(96, 48), "not square"),
        ("tiny.png", png(32, 32), "smaller than 48x48"),
        ("huge.png", png(5000, 5000), "larger than 4096x4096"),
        ("mislabeled.jpg", png(64, 64), "does not match the PNG content"),
        ("noise.png", b"not an image", "not a decodable"),
        ("logo.gif", b"GIF89a", "must end in"),
    ],
)
def test_image_rules(tmp_path, name, data, expected):
    path = tmp_path / name
    path.write_bytes(data)
    problems = "\n".join(check_image(path))
    if expected is None:
        assert problems == ""
    else:
        assert expected in problems


def test_repository_icons_are_square_svgs_of_at_least_48():
    for icon in sorted(p for p in (REPO / "plugin" / "com.openai").iterdir() if not p.name.startswith(".")):
        assert icon.suffix == ".svg" and check_image(icon) == [], icon


def test_raster_size_reads_each_format():
    assert raster_size(png(48, 64)) == ("png", (48, 64))
    assert raster_size(jpeg(300, 200)) == ("jpeg", (300, 200))
    assert raster_size(webp_lossless(100, 50)) == ("webp", (100, 50))


# --- the repository marketplace for ChatGPT desktop and Codex ------------------------------------


@pytest.fixture
def repo_copy(tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(REPO / "plugin", repo / "plugin")
    (repo / ".agents" / "plugins").mkdir(parents=True)
    shutil.copy(REPO / ".agents" / "plugins" / "marketplace.json", repo / ".agents" / "plugins")
    return repo


def edit_market(repo, change):
    path = repo / ".agents" / "plugins" / "marketplace.json"
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


def test_repository_agents_marketplace_matches_plugin():
    assert check_agents_marketplace(REPO, REPO / "plugin") == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda d: d["plugins"][0]["source"].update(path="./plugins/rhover"), "exactly one plugin entry"),
        (lambda d: d["plugins"][0]["source"].update(source="url"), 'source.source must be "local"'),
        (lambda d: d["plugins"][0].update(name="other"), "differs from plugin.json"),
        (lambda d: d["plugins"][0].pop("policy"), "policy with installation and authentication"),
        (lambda d: d["plugins"][0]["policy"].update(installation="ALWAYS"), "policy.installation must be one of"),
        (lambda d: d["plugins"][0]["policy"].update(authentication="LATER"), "policy.authentication must be one of"),
        (lambda d: d["plugins"][0].update(category="Legal"), "category must be one of"),
        (lambda d: d["plugins"][0].update(category="Productivity"), "differs from the listing's"),
        (lambda d: d.update(name="Rhover Plugins"), "kebab-case marketplace name"),
        (lambda d: d.pop("interface"), "interface with displayName is required"),
        (lambda d: d.update(interface="Rhover"), "interface with displayName is required"),
    ],
)
def test_agents_marketplace_rules(repo_copy, change, expected):
    edit_market(repo_copy, change)
    assert expected in messages(check_agents_marketplace(repo_copy, repo_copy / "plugin"))


def test_agents_marketplace_rejects_a_string_source(repo_copy):
    edit_market(repo_copy, lambda d: d["plugins"][0].update(source="./plugin"))
    assert "exactly one plugin entry" in messages(check_agents_marketplace(repo_copy, repo_copy / "plugin"))


# --- the submission ZIP --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return submission.build(REPO, tmp_path_factory.mktemp("openai"))


def read_zip(path):
    with zipfile.ZipFile(path) as archive:
        return {i.filename: archive.read(i) for i in archive.infolist()}


def test_build_is_deterministic(built, tmp_path):
    again = submission.build(REPO, tmp_path)
    assert built.name == ZIP
    assert again.read_bytes() == built.read_bytes()


def test_hidden_files_stay_out_of_the_package(tmp_path):
    repo = tmp_path / "repo"
    for rel in ("plugin", "evals/scenarios", "submission"):
        shutil.copytree(REPO / rel, repo / rel)
    (repo / "plugin" / "com.openai" / ".DS_Store").write_bytes(b"\0")
    assert not any("DS_Store" in name for name in read_zip(submission.build(repo, tmp_path / "out")))


def test_built_package_passes_every_offline_rule(built):
    findings = submission.check_zip(built, SCHEMAS)
    assert errors(findings) == [], messages(findings)
    assert [f.message for f in findings] == [
        'extensions["com.openai"].review.demo_recording_url is empty: record the walkthrough before submitting'
    ]


def test_package_is_the_portable_plugin_plus_only_openai_data(built):
    files = read_zip(built)
    plugin = REPO / "plugin"
    portable = {
        rel.as_posix()
        for rel in (p.relative_to(plugin) for p in plugin.rglob("*") if p.is_file())
        if not any(part.startswith(".") for part in rel.parts)
    }
    assert set(files) == portable
    for name in portable - {"plugin.json", "mcp.json"}:
        assert files[name] == (plugin / name).read_bytes(), name
    manifest = json.loads(files["plugin.json"])
    extension = manifest["extensions"]["com.openai"]
    assert set(extension) == {"interface", "onboardingSkill", "review", "publication"}
    del extension["review"], extension["publication"]
    assert manifest == json.loads((plugin / "plugin.json").read_text())
    config = json.loads(files["mcp.json"])
    block = config["mcpServers"]["rhover"].pop("extensions")
    assert config == json.loads((plugin / "mcp.json").read_text())
    auth = {"type": "oauth", "client": {"mode": "cimd"}, "defaultScopes": ["openid", "email", "offline_access"]}
    assert block == {"com.openai": {"auth": auth}}


def test_portable_mcp_json_carries_no_openai_fields():
    config = json.loads((REPO / "plugin" / "mcp.json").read_text())
    assert config["mcpServers"]
    assert all("extensions" not in server for server in config["mcpServers"].values())
    manifest = json.loads((REPO / "plugin" / "plugin.json").read_text())
    assert errors(check_mcp(REPO / "plugin", load_schemas(SCHEMAS), manifest)) == []


def test_sign_in_scopes_are_one_setting(tmp_path):
    repo = tmp_path / "repo"
    for rel in ("plugin", "evals/scenarios", "schemas", "submission"):
        shutil.copytree(REPO / rel, repo / rel)
    settings = repo / "submission" / "openai.toml"
    text = settings.read_text()
    default = ["openid", "email", "offline_access"]
    assert tomllib.loads(text)["auth"] == {"sign_in_scopes": default}
    settings.write_text(text.replace(f"sign_in_scopes = {json.dumps(default)}", 'sign_in_scopes = ["x"]'))
    assert tomllib.loads(settings.read_text())["auth"] == {"sign_in_scopes": ["x"]}
    config = json.loads(read_zip(submission.build(repo, tmp_path / "out"))["mcp.json"])
    assert config["mcpServers"]["rhover"]["extensions"]["com.openai"]["auth"]["defaultScopes"] == ["x"]


def test_review_prompts_come_from_the_evaluation_scenarios(built):
    review = json.loads(read_zip(built)["plugin.json"])["extensions"]["com.openai"]["review"]
    prompts: dict[str, list[str]] = {}
    for path in (REPO / "evals" / "scenarios").glob("*.toml"):
        for scenario in tomllib.loads(path.read_text())["scenario"]:
            prompts.setdefault(scenario["id"], []).append(scenario["prompt"].strip())
    settings = tomllib.loads((REPO / "submission" / "openai.toml").read_text())["review"]
    for kind in ("positive", "negative"):
        expected = []
        for entry in settings[kind]:
            [prompt] = prompts[entry["scenario"]]
            expected.append(prompt)
        assert [c["prompt"] for c in review["test_cases"][kind]] == expected


def test_checker_reports_an_unreadable_mcp_json(built, tmp_path):
    for data in (b"{not json", b"\xff\xfe"):
        findings = errors(variant(built, tmp_path, lambda f, data=data: f.update({"mcp.json": data})))
        assert any(f.path == "mcp.json" and "is not valid UTF-8 JSON" in f.message for f in findings)


def write_zip(path, files, mutate=None):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o100644 << 16
            info.create_system = 3
            if mutate:
                mutate(name, info)
            archive.writestr(info, data)
    return path


def variant(built, tmp_path, change, mutate=None):
    files = read_zip(built)
    change(files)
    return submission.check_zip(write_zip(tmp_path / "variant.zip", files, mutate), SCHEMAS)


def edit(name, change):
    def apply(files):
        data = json.loads(files[name])
        change(data)
        files[name] = json.dumps(data).encode()

    return apply


def ext(change):
    return edit("plugin.json", lambda d: change(d["extensions"]["com.openai"]))


def server(change):
    return edit("mcp.json", lambda d: change(d["mcpServers"]["rhover"]))


def auth(change):
    return edit("mcp.json", lambda d: change(d["mcpServers"]["rhover"]["extensions"]["com.openai"]["auth"]))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda f: f.update({"../escape.txt": b"x"}), "has a '.' or '..' segment"),
        (lambda f: f.update({"skills\\x.md": b"x"}), "uses a backslash"),
        (lambda f: f.update({"/abs.txt": b"x"}), "is absolute"),
        (lambda f: f.update({"a//b.txt": b"x"}), "has an empty segment"),
        (lambda f: f.update({" lead.txt": b"x"}), "whitespace"),
        (lambda f: f.update({"/".join(["d"] * 21): b"x"}), "more than 20 segments"),
        (lambda f: f.update({"readme.md": b"x"}), "collides with 'README.md'"),
        (lambda f: f.update({"README.md/inner.txt": b"x"}), "is both a file and a directory"),
        (lambda f: f.update({"hooks/hooks.json": b"{}"}), "rejects registered-app references and lifecycle hooks"),
        (lambda f: f.update({".app.json": b"{}"}), "rejects registered-app references"),
        (lambda f: f.update({"notes.txt": b"token ghp_" + b"a" * 36}), "looks like it contains a credential"),
        (lambda f: f.pop("plugin.json"), "has no plugin.json"),
        (ext(lambda e: e["review"]["test_cases"]["positive"].pop()), "positive needs exactly 5 cases, has 4"),
        (ext(lambda e: e["review"]["test_cases"]["negative"].append({})), "negative needs exactly 3 cases, has 4"),
        (ext(lambda e: e["review"]["test_cases"]["positive"][0].pop("tools_triggered")), "tools_triggered is required"),
        (ext(lambda e: e["review"]["test_cases"]["negative"][0].update(prompt="")), "prompt is empty"),
        (ext(lambda e: e["review"].update(test_credentials={"user": "x"})), "must not contain 'test_credentials'"),
        (ext(lambda e: e["review"].update(reviewer_instructions="x")), "must not contain 'reviewer_instructions'"),
        (ext(lambda e: e["review"].update(demo_recording_url="http://example.com/v")), "demo_recording_url must be"),
        (ext(lambda e: e.pop("review")), "review with the review cases is required"),
        (ext(lambda e: e["publication"].update(release_notes="")), "release_notes is empty"),
        (ext(lambda e: e["publication"].update(countries=["us"])), "uppercase two-letter country codes"),
        (ext(lambda e: e["publication"].update(commerce=False)), "belongs in review, not publication"),
        (ext(lambda e: e["publication"].update(translations={"fr-FR": {"subtitle": "x" * 31}})), "subtitle is 31"),
        (ext(lambda e: e["interface"].update(shortDescription="x" * 31)), "shortDescription is 31 characters"),
        (ext(lambda e: e.update(hooks="./hooks/hooks.json")), "hooks cannot be submitted"),
        (auth(lambda a: a.update(clientSecret="x")), "must not contain 'clientSecret'"),
        (auth(lambda a: a.update(type="api_key")), "type must be oauth"),
        (auth(lambda a: a.update(type="bearer")), "type must be one of"),
        (auth(lambda a: a.pop("client")), 'client must be exactly {"mode": "cimd"}'),
        (auth(lambda a: a.update(client="cimd")), 'client must be exactly {"mode": "cimd"}'),
        (auth(lambda a: a.update(client={"mode": "provided", "clientId": "x"})), 'client must be exactly {"mode"'),
        (auth(lambda a: a.update(client={"mode": "dcr"})), 'client must be exactly {"mode": "cimd"}'),
        (auth(lambda a: a.update(client={"mode": "cimd", "clientId": "x"})), 'client must be exactly {"mode"'),
        (auth(lambda a: a.pop("defaultScopes")), "defaultScopes must name the sign-in scopes"),
        (auth(lambda a: a.update(defaultScopes=["openid", "openid"])), "repeats a scope"),
        (auth(lambda a: a.update(tokenUrl="http://example.com/token")), "tokenUrl must be an HTTPS URL"),
        (auth(lambda a: a.update(oauth_client_id="x")), "is not a field OpenAI documents"),
        (server(lambda s: s.pop("extensions")), "auth is required"),
        (server(lambda s: s.update(extensions=["com.openai"])), "auth is required"),
        (server(lambda s: s.update(extensions={"com.openai": "oauth"})), "auth is required"),
        (
            ext(lambda e: e["review"]["test_cases"]["positive"][0].update(file_attachment_urls="https://a.example/f")),
            "file_attachment_urls must be a list of URLs",
        ),
        (
            ext(lambda e: e["review"]["test_cases"]["positive"][0].update(file_attachment_urls=[3])),
            "file_attachment_urls is required and must be a non-empty string",
        ),
        (edit("plugin.json", lambda d: d["extensions"].update({"com.openai": "x"})), 'extensions["com.openai"] must'),
        (edit("plugin.json", lambda d: d.update(extensions=[])), "is not of type 'object'"),
        (server(lambda s: s.update(headers={"X-Plan": "a"})), "non-empty server headers"),
        (server(lambda s: s.update(url="http://example.com/mcp")), "HTTPS"),
        (server(lambda s: s.update(oauth={})), "not valid under any of the given schemas"),
        (
            edit("mcp.json", lambda d: d["mcpServers"].update(other=dict(d["mcpServers"]["rhover"]))),
            "declares 2 servers",
        ),
    ],
)
def test_checker_rules(built, tmp_path, change, expected):
    assert expected in messages(errors(variant(built, tmp_path, change)))


def test_checker_reports_one_error_for_two_servers(built, tmp_path):
    change = edit("mcp.json", lambda d: d["mcpServers"].update(other=dict(d["mcpServers"]["rhover"])))
    found = [f.message for f in errors(variant(built, tmp_path, change)) if "server" in f.message]
    assert found == ["declares 2 servers; plugin-level review cases need exactly one"]


def test_checker_does_not_call_a_misshapen_extension_missing(built, tmp_path):
    change = edit("plugin.json", lambda d: d["extensions"].update({"com.openai": "x"}))
    found = messages(errors(variant(built, tmp_path, change)))
    assert 'extensions["com.openai"] must be an object' in found
    assert "is required for submission" not in found


def test_checker_requires_the_extension(built, tmp_path):
    change = edit("plugin.json", lambda d: d["extensions"].pop("com.openai"))
    found = [f.message for f in errors(variant(built, tmp_path, change)) if "com.openai" in f.message]
    assert found == ['extensions["com.openai"] is required for submission']


def test_checker_refuses_symlinks_and_encryption(built, tmp_path):
    def symlink(name, info):
        if name == "README.md":
            info.external_attr = 0o120777 << 16

    assert "not a regular file" in messages(variant(built, tmp_path, lambda f: None, symlink))
    # zipfile clears the encryption flag when it writes, so set it on the read entry.
    with zipfile.ZipFile(built) as archive:
        archive.getinfo("README.md").flag_bits |= 0x1
        assert "encrypted" in messages(submission.check_archive(archive, built.stat().st_size))


def test_checker_accepts_one_top_level_plugin_directory(built, tmp_path):
    files = {f"rhover/{name}": data for name, data in read_zip(built).items()}
    assert errors(submission.check_zip(write_zip(tmp_path / "nested.zip", files), SCHEMAS)) == []
    files["stray.txt"] = b"x"
    assert "exactly one plugin root" in messages(submission.check_zip(write_zip(tmp_path / "s.zip", files), SCHEMAS))


def test_checker_rejects_what_is_not_a_zip(tmp_path):
    path = tmp_path / "x.zip"
    path.write_bytes(b"not a zip")
    assert "is not a valid ZIP file" in messages(submission.check_zip(path, SCHEMAS))
    write_zip(path, {})
    assert "is empty" in messages(submission.check_zip(path, SCHEMAS))


def test_release_cli_builds_and_checks_offline(tmp_path, capsys):
    assert release_main(["--repo", str(REPO), "--target", "openai", "build", "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert f"OK: {ZIP}" in out and "Nothing was uploaded." in out
    assert (tmp_path / ZIP).is_file()
    assert release_main(["--repo", str(REPO), "--target", "openai", "check", str(tmp_path / ZIP)]) == 0
    assert release_main(["--repo", str(REPO), "--target", "openai", "check"]) == 0
    assert "built in a temporary directory" in capsys.readouterr().out


def test_release_cli_keeps_targets_apart(capsys):
    assert release_main(["--repo", str(REPO), "--target", "openai", "bump", "patch"]) == 1
    assert "use --target plugin" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        release_main(["--repo", str(REPO), "build"])
