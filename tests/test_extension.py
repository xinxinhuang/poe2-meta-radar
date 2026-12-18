"""The unpacked Chrome extension stays a manual, two-page tool: builds list or character, localhost only."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_manifest_keeps_only_manual_active_tab_and_configured_server_access():
    manifest = json.loads((ROOT / "chrome-extension" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3 and manifest["version"] == "2.5"
    assert set(manifest["permissions"]) == {"activeTab", "scripting", "storage"}
    assert manifest["host_permissions"] == ["http://localhost:8810/*", "https://*.trycloudflare.com/*", "https://buildrival.com/*", "https://www.buildrival.com/*"]
    assert "content_scripts" not in manifest
    assert manifest["options_ui"] == {"page": "options.html", "open_in_tab": False}
    assert manifest["action"] == {"default_title": "Save this character or builds table in Meta Radar", "default_icon": "icon.png"}


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed to run the extension's pure classifier")
def test_extension_only_treats_poe2_builds_lists_as_snapshots_and_keeps_characters_separate():
    script = r"""
global.chrome = { action: { onClicked: { addListener() {} } } };
const { pageKind } = require('./chrome-extension/background.js');
const cases = [
  ['https://poe.ninja/poe2/builds/conquerorsofwraeclast', 'builds'],
  ['https://poe.ninja/poe2/builds/conquerorsofwraeclast/', 'builds'],
  ['https://poe.ninja/poe2/builds/conquerorsofwraeclast?class=Master+at+Arms', 'builds'],
  ['https://poe.ninja/poe2/builds/conquerorsofwraeclast?class=Titan#i=2', 'builds'],
  ['https://poe.ninja/poe2/builds/conquerorsofwraeclast/character/acc/name', 'character'],
  ['https://poe.ninja/poe2/builds/conquerorsofwraeclast/character/acc/name?x=1', 'character'],
  ['https://poe.ninja/poe2/builds', ''],
  ['https://poe.ninja/poe2/economy/conquerorsofwraeclast', ''],
  ['http://poe.ninja/poe2/builds/conquerorsofwraeclast', ''],
  ['https://evil.test/poe2/builds/conquerorsofwraeclast', ''],
  ['not a url', '']
];
for (const [url, expected] of cases) {
  if (pageKind(url) !== expected) throw new Error(url + ' => ' + pageKind(url) + ', expected ' + expected);
}
console.log('ok');
"""
    result = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed to run the extension's config test")
def test_extension_uses_the_account_token_bundled_in_its_zip():
    script = r"""
global.chrome = {
  action: { onClicked: { addListener() {} } },
  storage: { sync: { get: async () => ({ server: "https://old.example", password: "old-shared-password" }) } },
  runtime: { getURL: path => "chrome-extension://test/" + path },
};
let captured;
global.fetch = async (url, options) => {
  if (String(url).includes("config.json")) return { ok: true, json: async () => ({ server: "https://radar.example", token: "account-token" }) };
  captured = { url, options };
  return { ok: true, status: 200, json: async () => ({ id: "c1", name: "X", level: 80 }) };
};
const { getConfig, post } = require('./chrome-extension/background.js');
(async () => {
  const config = await getConfig();
  if (config.server !== "https://radar.example" || config.token !== "account-token" || config.password !== "") throw new Error("config: " + JSON.stringify(config));
  await post(config, "/api/characters", { name: "X" }, "fallback");
  if (captured.url !== "https://radar.example/api/characters") throw new Error("url: " + captured.url);
  if (captured.options.headers.Authorization !== "Bearer account-token") throw new Error("auth: " + JSON.stringify(captured.options.headers));
  console.log("ok");
})().catch(error => { console.error(error.message); process.exit(1); });
"""
    result = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed to run the extension's page reader")
def test_extension_captures_the_original_poe_ninja_character_address():
    script = r"""
global.chrome = { action: { onClicked: { addListener() {} } } };
const code = "e" + "A" + "x".repeat(600);
global.document = { querySelectorAll: () => [{ value: code }], querySelector: () => null };
global.location = new URL("https://poe.ninja/poe2/builds/conquerorsofwraeclast/character/Indauwu-2096/Ninjanorbert?tab=skills#top");
const { readCharacter } = require('./chrome-extension/background.js');
const fromList = readCharacter();
if (fromList.code !== code || fromList.name !== "Ninjanorbert") throw new Error("list capture: " + JSON.stringify(fromList));
if (fromList.url !== "https://poe.ninja/poe2/builds/conquerorsofwraeclast/character/Indauwu-2096/Ninjanorbert") throw new Error("list url: " + fromList.url);
global.location = new URL("https://poe.ninja/poe2/builds/conquerorsofwraeclast/character/Ninjanorbert");
const fromProfile = readCharacter();
if (fromProfile.name !== "Ninjanorbert" || fromProfile.url !== global.location.origin + global.location.pathname) throw new Error("profile capture: " + JSON.stringify(fromProfile));
console.log("ok");
"""
    result = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
