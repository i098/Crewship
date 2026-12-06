import json
import shutil
import subprocess

import pytest
from test_imessage import ROOT, bun

pytestmark = pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
MODULE = json.dumps(str(ROOT / "apps/imessage/dispatch-policy.ts"))
SOURCE = f"""
import {{ dispatchModels, dispatchSelection, loadDispatchModels }} from {MODULE};
const catalog = [
  {{ provider: "anthropic", id: "claude-haiku-5-5", reasoning: ["low", "medium", "high", "xhigh", "max"], apiKeyEnv: "ANTHROPIC_API_KEY" }},
  {{ provider: "anthropic", id: "claude-opus-5-5", reasoning: ["low", "medium", "high", "xhigh", "max"], apiKeyEnv: "ANTHROPIC_API_KEY" }},
  {{ provider: "anthropic", id: "claude-fable-5-1", reasoning: ["low", "medium", "high"], apiKeyEnv: "ANTHROPIC_API_KEY" }},
  {{ provider: "deepseek", id: "deepseek-flash", reasoning: ["low", "medium", "high"], apiKeyEnv: null }},
  {{ provider: "openai-codex", id: "gpt-6-luna", reasoning: ["low", "medium", "high", "xhigh"], apiKeyEnv: null }},
];
const policy = {{ rules: [{{ use: catalog.map((model) => ({{ harness: "omp", model: `${{model.provider}}/${{model.id}}` }})) }}] }};

async function loadCatalog(home, agentDir, cwd = home, purpose = "general") {{
  const {{ dirname }} = await import("node:path");
  const {{ realpathSync }} = await import("node:fs");
  const {{ Database }} = await import("bun:sqlite");
  const base = dirname(realpathSync(Bun.which("omp")));
  const {{ AuthStorage, SqliteAuthCredentialStore }} = await import(Bun.resolveSync("@oh-my-pi/pi-ai/auth-storage", base));
  const auth = new AuthStorage(new SqliteAuthCredentialStore(new Database(":memory:")));
  try {{ return await loadDispatchModels(home, agentDir, auth.keys, cwd, purpose); }}
  finally {{ auth.close(); }}
}}
"""


def test_enabled_direct_openai_model_does_not_need_a_primary_recommendation():
    result = bun(SOURCE + """
policy.rules[0].use = [{ harness: "omp", model: "anthropic/claude-haiku-5-5" }];
catalog.push({ provider: "openai", id: "gpt-6.1-sol", reasoning: ["low", "high"], apiKeyEnv: "OPENAI_API_KEY" });
console.log(JSON.stringify(dispatchModels(catalog, policy).map((model) => model.id)));
""")
    assert result == [
        "anthropic/claude-haiku-5-5", "anthropic/claude-opus-5-5", "openai-codex/gpt-6-luna", "openai/gpt-6.1-sol",
    ]


def test_fable_remains_fallback_only_even_if_listed():
    result = bun(SOURCE + "console.log(JSON.stringify(dispatchModels(catalog, policy).map((model) => model.id)));")
    assert "anthropic/claude-fable-5-1" not in result


def test_opus_has_a_high_ceiling_without_a_fixed_profile_effort():
    result = bun(SOURCE + "console.log(JSON.stringify(dispatchModels(catalog, policy).find((model) => model.id.includes('opus')).reasoning));")
    assert result == ["low", "medium", "high"]


@pytest.mark.parametrize("model", ["deepseek/deepseek-flash", "anthropic/claude-opus-5-5"])
def test_explicit_profile_effort_is_fixed_not_a_ceiling(model):
    result = bun(SOURCE + f"""
policy.rules[0].use = [{{ harness: "omp", model: {json.dumps(model)}, effort: "high" }}];
console.log(JSON.stringify(dispatchModels(catalog, policy, "simple-coding").find((choice) => choice.id === {json.dumps(model)}).reasoning));
""")
    assert result == ["high"]


def test_unknown_profiles_and_other_harness_efforts_do_not_change_enabled_choices():
    result = bun(SOURCE + """
policy.rules[0].use = [{ harness: "omp", model: "unknown/model" }, { harness: "claude", model: "anthropic/claude-haiku-5-5", effort: "high" }];
console.log(JSON.stringify(dispatchModels(catalog, policy).find((choice) => choice.id === "anthropic/claude-haiku-5-5").reasoning));
""")
    assert result == ["low", "medium", "high", "xhigh", "max"]


def test_default_profile_and_duplicate_profiles_keep_one_choice():
    result = bun(SOURCE + """
policy.rules[0].use = { harness: "omp", model: "deepseek/deepseek-flash", effort: "high" };
policy.default = { harness: "omp", model: "deepseek/deepseek-flash", effort: "high" };
console.log(JSON.stringify(dispatchModels(catalog, policy, "simple-coding").filter((choice) => choice.id === "deepseek/deepseek-flash")));
""")
    assert len(result) == 1
    assert result[0]["reasoning"] == ["high"]


def test_matching_fixed_effort_is_not_broadened_by_an_unrestricted_default():
    result = bun(SOURCE + """
policy.rules[0].use = { harness: "omp", model: "anthropic/claude-haiku-5-5", effort: "medium" };
policy.default = { harness: "omp", model: "anthropic/claude-haiku-5-5" };
console.log(JSON.stringify(dispatchModels(catalog, policy).find((choice) => choice.id === "anthropic/claude-haiku-5-5").reasoning));
""")
    assert result == ["medium"]


def test_selection_uses_only_trusted_execution_and_credential_fields():
    result = bun(SOURCE + """
const models = dispatchModels(catalog, policy, "simple-coding");
console.log(JSON.stringify(dispatchSelection({ model: "deepseek/deepseek-flash", reasoning: "high",
  provider: "forged", apiKeyEnv: "FORGED_SECRET", home: "/forged" }, models, "simple-coding")));
""")
    assert result == {"provider": "omp", "model": "deepseek/deepseek-flash", "reasoning": "high", "apiKeyEnv": None}


def test_oauth_selection_keeps_full_model_id_and_no_environment_key():
    result = bun(SOURCE + """
console.log(JSON.stringify(dispatchSelection({ model: "openai-codex/gpt-6-luna", reasoning: "low" }, dispatchModels(catalog, policy))));
""")
    assert result == {"provider": "omp", "model": "openai-codex/gpt-6-luna", "reasoning": "low", "apiKeyEnv": None}


def test_general_dispatch_keeps_claude_and_openai_but_excludes_deepseek_flash():
    result = bun(SOURCE + "console.log(JSON.stringify(dispatchModels(catalog, policy).map((model) => model.id)));")
    assert result == ["anthropic/claude-haiku-5-5", "anthropic/claude-opus-5-5", "openai-codex/gpt-6-luna"]


@pytest.mark.parametrize("forged", [{}, {"purpose": "simple-coding"}, {"category": "simple-coding"}])
def test_general_selection_rejects_deepseek_flash_even_with_a_coding_catalog(forged):
    result = bun(SOURCE + f"""
const models = dispatchModels(catalog, policy, "simple-coding");
const value = {{ model: "deepseek/deepseek-flash", reasoning: "high", ...{json.dumps(forged)} }};
console.log(JSON.stringify(dispatchSelection(value, models) ?? null));
""")
    assert result is None


@pytest.mark.parametrize("supported", [["low", "medium", "high"], ["low", "medium"]])
def test_trusted_simple_coding_allows_only_supported_flash_high(supported):
    result = bun(SOURCE + f"""
catalog.find((model) => model.id === "deepseek-flash").reasoning = {json.dumps(supported)};
const models = dispatchModels(catalog, policy, "simple-coding");
console.log(JSON.stringify(models.find((model) => model.id === "deepseek/deepseek-flash")?.reasoning ?? []));
""")
    assert result == (["high"] if "high" in supported else [])


@pytest.mark.parametrize("selection", [
    None, {}, {"model": "unknown/model", "reasoning": "high"},
    {"model": "anthropic/claude-opus-5-5", "reasoning": "xhigh"},
    {"model": "anthropic/claude-fable-5-1", "reasoning": "high"},
    {"model": "deepseek/deepseek-flash", "reasoning": "auto"},
    {"model": "deepseek/deepseek-flash", "reasoning": "unsupported"},
])
def test_unsupported_selection_is_rejected_without_fallback(selection):
    result = bun(SOURCE + f"console.log(JSON.stringify(dispatchSelection({json.dumps(selection)}, dispatchModels(catalog, policy)) ?? null));")
    assert result is None


@pytest.mark.parametrize("policy", [None, {}, {"rules": [None]}, {"rules": [{"use": {"harness": "omp"}}]}])
def test_malformed_policy_fails_closed(policy):
    result = bun(SOURCE + f"""
let failed = false;
try {{ dispatchModels(catalog, {json.dumps(policy)}); }} catch {{ failed = true; }}
console.log(JSON.stringify(failed));
""")
    assert result is True


def test_advertised_catalog_efforts_are_accepted_by_the_installed_cli(tmp_path):
    omp = shutil.which("omp")
    if not omp:
        pytest.skip("needs the installed omp catalog")
    result = bun(SOURCE + """
const { realpathSync } = await import("node:fs");
const { dirname } = await import("node:path");
const base = dirname(realpathSync(Bun.which("omp")));
const { getBundledModels } = await import(Bun.resolveSync("@oh-my-pi/pi-catalog/models", base));
const { getSupportedEfforts } = await import(Bun.resolveSync("@oh-my-pi/pi-catalog/model-thinking", base));
const entries = ["anthropic", "openai-codex"].flatMap((provider) => getBundledModels(provider))
  .map((model) => ({ provider: model.provider, id: model.id, reasoning: getSupportedEfforts(model), apiKeyEnv: null }));
const choices = dispatchModels(entries, policy);
console.log(JSON.stringify({
  levels: [...new Set(choices.flatMap((model) => model.reasoning))],
  hasMax: choices.some((model) => model.reasoning.includes("max")),
  opus: choices.find((model) => model.id === "anthropic/claude-opus-5-5").reasoning,
}));
""")

    def rejected(level):
        # The desk passes a level as --thinking=<level>; --export makes the CLI judge its flags and exit.
        run = subprocess.run(
            [omp, f"--thinking={level}", "--export", str(tmp_path / "missing.jsonl")],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
        )
        return "Invalid --thinking value" in run.stderr

    # A refused value proves that the probe can see a refusal.
    assert rejected("bogus"), f"{omp} did not report a refused --thinking value"
    assert [level for level in result["levels"] if rejected(level)] == [], f"{omp} refuses an advertised effort"
    assert (result["hasMax"], result["opus"]) == (True, ["low", "medium", "high"])


@pytest.mark.parametrize("purpose", ["general", "simple-coding"])
def test_loader_uses_static_catalog_and_read_only_host_configuration(tmp_path, purpose):
    if not shutil.which("omp"):
        pytest.skip("needs the installed omp catalog")
    home = tmp_path / "firstmate"
    agent = tmp_path / "agent"
    (home / "config").mkdir(parents=True)
    agent.mkdir()
    (home / "config/crew-dispatch.json").write_bytes((ROOT / "blueprint/config/crew-dispatch.json").read_bytes())
    (agent / "config.yml").write_text(json.dumps({
        "enabledModels": ["anthropic/claude-haiku-5-5", "anthropic/claude-opus-5-5", "deepseek/deepseek-flash"],
        "disabledProviders": ["anthropic"],
    }))
    (agent / "models.yml").write_text(
        "providers:\n  deepseek:\n    baseUrl: https://example.invalid/v1\n    api: openai-completions\n    auth: none\n"
        "    models:\n      - id: deepseek-flash\n        reasoning: true\n        input: [text]\n        contextWindow: 1000000\n"
    )
    before = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    result = bun(SOURCE + f"""
process.env.PI_CODING_AGENT_DIR = {json.dumps(str(agent))};
globalThis.fetch = () => {{ throw new Error("network forbidden"); }};
const models = await loadCatalog({json.dumps(str(home))}, {json.dumps(str(agent))}, {json.dumps(str(home))}, {json.dumps(purpose)});
console.log(JSON.stringify(models.map(({{ id, reasoning, apiKeyEnv }}) => ({{ id, reasoning, apiKeyEnv }}))));
""")
    assert result == ([{"id": "deepseek/deepseek-flash", "reasoning": ["high"], "apiKeyEnv": "DEEPSEEK_API_KEY"}]
                      if purpose == "simple-coding" else [])
    assert {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before


@pytest.mark.parametrize("enabled", ["openai/gpt-6.1-sol", "gpt-6.1-sol"])
def test_loader_allows_only_enabled_direct_openai_models(tmp_path, enabled):
    if not shutil.which("omp"):
        pytest.skip("needs the installed omp catalog")
    home = tmp_path / "home"
    agent = tmp_path / "agent"
    (home / "config").mkdir(parents=True)
    agent.mkdir()
    (home / "config/crew-dispatch.json").write_bytes((ROOT / "blueprint/config/crew-dispatch.json").read_bytes())
    (agent / "config.yml").write_text(json.dumps({"enabledModels": [enabled]}))
    before = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    result = bun(SOURCE + f"""
const path = process.env.PATH;
for (const name of Object.keys(process.env)) delete process.env[name];
Object.assign(process.env, {{ PATH: path, HOME: {json.dumps(str(home))},
  PI_CODING_AGENT_DIR: {json.dumps(str(agent))}, OPENAI_API_KEY: "test-openai-key" }});
globalThis.fetch = () => {{ throw new Error("network forbidden"); }};
const models = await loadCatalog({json.dumps(str(home))}, {json.dumps(str(agent))});
const selected = dispatchSelection({{ model: "openai/gpt-6.1-sol", reasoning: "high" }}, models);
console.log(JSON.stringify({{ models: models.map((model) => model.id), selected }}));
""")
    assert result == {
        "models": ["openai/gpt-6.1-sol"],
        "selected": {"provider": "omp", "model": "openai/gpt-6.1-sol",
                     "reasoning": "high", "apiKeyEnv": "OPENAI_API_KEY"},
    }
    assert {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before


@pytest.mark.parametrize("environment,expected", [
    ({}, None),
    ({"ANTHROPIC_API_KEY": "test-key"}, "ANTHROPIC_API_KEY"),
    ({"ANTHROPIC_OAUTH_TOKEN": "test-token"}, "ANTHROPIC_OAUTH_TOKEN"),
    ({"ANTHROPIC_API_KEY": "test-key", "ANTHROPIC_OAUTH_TOKEN": "test-token"}, "ANTHROPIC_OAUTH_TOKEN"),
    ({"ANTHROPIC_API_KEY": "test-key", "ANTHROPIC_OAUTH_TOKEN": "  "}, "ANTHROPIC_API_KEY"),
    ({"ANTHROPIC_API_KEY": " \t "}, None),
    ({"ANTHROPIC_API_KEY": " ", "ANTHROPIC_OAUTH_TOKEN": "\t"}, None),
    ({"CLAUDE_CODE_USE_FOUNDRY": "true", "ANTHROPIC_FOUNDRY_API_KEY": " ", "ANTHROPIC_OAUTH_TOKEN": "test-token"}, "ANTHROPIC_OAUTH_TOKEN"),
    ({"CLAUDE_CODE_USE_FOUNDRY": "true", "ANTHROPIC_FOUNDRY_API_KEY": "test-foundry", "ANTHROPIC_OAUTH_TOKEN": "test-token"}, "ANTHROPIC_FOUNDRY_API_KEY"),
    ({"CLAUDE_CODE_USE_FOUNDRY": "false", "ANTHROPIC_FOUNDRY_API_KEY": "test-foundry", "ANTHROPIC_API_KEY": "test-key"}, "ANTHROPIC_API_KEY"),
    ({"CLAUDE_CODE_USE_FOUNDRY": " ON ", "ANTHROPIC_OAUTH_TOKEN": "test-token", "ANTHROPIC_API_KEY": "test-key"}, "ANTHROPIC_OAUTH_TOKEN"),
    ({"ANTHROPIC_FOUNDRY_API_KEY": "test-foundry"}, None),
])
def test_anthropic_credential_name_matches_canonical_environment_precedence(tmp_path, environment, expected):
    if not shutil.which("omp"):
        pytest.skip("needs the installed omp catalog")
    home = tmp_path / "home"
    agent = tmp_path / "agent"
    (home / "config").mkdir(parents=True)
    agent.mkdir()
    (home / "config/crew-dispatch.json").write_bytes((ROOT / "blueprint/config/crew-dispatch.json").read_bytes())
    (agent / "config.yml").write_text(json.dumps({"enabledModels": ["anthropic/claude-haiku-5-5"]}))
    result = bun(SOURCE + f"""
const path = process.env.PATH;
for (const name of Object.keys(process.env)) delete process.env[name];
Object.assign(process.env, {{ PATH: path, HOME: {json.dumps(str(home))}, LANG: "C.UTF-8", ...{json.dumps(environment)} }});
globalThis.fetch = () => {{ throw new Error("network forbidden"); }};
const models = await loadCatalog({json.dumps(str(home))}, {json.dumps(str(agent))});
console.log(JSON.stringify(models.map((model) => model.apiKeyEnv)));
""")
    assert result == ([expected] if expected is not None else [])


@pytest.fixture
def host_catalog(tmp_path):
    if not shutil.which("omp"):
        pytest.skip("needs the installed omp catalog")
    home = tmp_path / "home"
    agent = tmp_path / "agent"
    (home / "config").mkdir(parents=True)
    agent.mkdir()
    (home / "config/crew-dispatch.json").write_bytes((ROOT / "blueprint/config/crew-dispatch.json").read_bytes())
    return home, agent


@pytest.mark.parametrize("custom", [False, True])
def test_loader_normalizes_legacy_thinking_levels(host_catalog, custom):
    home, agent = host_catalog
    model = "claude-haiku-5-5"
    thinking = {"mode": "anthropic-adaptive", "levels": ["low", "high"]}
    provider = {
        "baseUrl": "https://api.anthropic.com",
        "api": "anthropic-messages",
        "apiKey": "!printenv ANTHROPIC_API_KEY",
        **({"models": [{"id": model, "thinking": thinking}]} if custom
           else {"modelOverrides": {model: {"thinking": thinking}}}),
    }
    (agent / "config.yml").write_text(json.dumps({"enabledModels": [f"anthropic/{model}"]}))
    (agent / "models.yml").write_text(json.dumps({"providers": {"anthropic": provider}}))
    before = {path: path.read_bytes() for path in agent.iterdir()}
    result = bun(SOURCE + f"""
globalThis.fetch = () => {{ throw new Error("network forbidden"); }};
console.log(JSON.stringify((await loadCatalog({json.dumps(str(home))}, {json.dumps(str(agent))}))
  .map((model) => model.reasoning)));
""")
    assert result == [["low", "high"]]
    assert {path: path.read_bytes() for path in agent.iterdir()} == before


@pytest.mark.parametrize("model_override", [False, True])
def test_loader_applies_provider_compat_before_model_overrides(host_catalog, model_override):
    home, agent = host_catalog
    provider = {"compat": {"supportsReasoningEffort": False}}
    if model_override:
        provider["modelOverrides"] = {"gpt-6.1-sol": {"compat": {"supportsReasoningEffort": True}}}
    (agent / "config.yml").write_text(json.dumps({"enabledModels": ["openai/gpt-6.1-sol"]}))
    (agent / "models.yml").write_text(json.dumps({"providers": {"openai": provider}}))
    result = bun(SOURCE + f"""
process.env.OPENAI_API_KEY = "test-openai-key";
globalThis.fetch = () => {{ throw new Error("network forbidden"); }};
console.log(JSON.stringify((await loadCatalog({json.dumps(str(home))}, {json.dumps(str(agent))}))
  .map((model) => model.id)));
""")
    assert result == (["openai/gpt-6.1-sol"] if model_override else [])


@pytest.mark.parametrize("api_key", ["!printenv CUSTOM_OPENAI_API_KEY", "CUSTOM_OPENAI_API_KEY"])
def test_loader_selects_the_configured_credential_variable(host_catalog, api_key):
    home, agent = host_catalog
    (agent / "config.yml").write_text(json.dumps({"enabledModels": ["openai/gpt-6.1-sol"]}))
    (agent / "models.yml").write_text(json.dumps({"providers": {"openai": {"apiKey": api_key}}}))
    result = bun(SOURCE + f"""
process.env.CUSTOM_OPENAI_API_KEY = "custom-test-key";
process.env.OPENAI_API_KEY = "default-test-key";
globalThis.fetch = () => {{ throw new Error("network forbidden"); }};
console.log(JSON.stringify((await loadCatalog({json.dumps(str(home))}, {json.dumps(str(agent))}))
  .map((model) => model.apiKeyEnv)));
""")
    assert result == ["CUSTOM_OPENAI_API_KEY"]


@pytest.mark.parametrize("api_key", [
    "!printenv CUSTOM_OPENAI_API_KEY OTHER_API_KEY",
    "!printf secret",
    "literal-test-key",
    "UNSET_CUSTOM_OPENAI_API_KEY",
])
def test_loader_keeps_native_owned_credentials_without_defaulting(host_catalog, api_key):
    home, agent = host_catalog
    (agent / "config.yml").write_text(json.dumps({"enabledModels": ["openai/gpt-6.1-sol"]}))
    (agent / "models.yml").write_text(json.dumps({"providers": {"openai": {"apiKey": api_key}}}))
    result = bun(SOURCE + f"""
delete process.env.UNSET_CUSTOM_OPENAI_API_KEY;
process.env.OPENAI_API_KEY = "default-test-key";
globalThis.fetch = () => {{ throw new Error("network forbidden"); }};
console.log(JSON.stringify((await loadCatalog({json.dumps(str(home))}, {json.dumps(str(agent))}))
  .map((model) => ({{ id: model.id, apiKeyEnv: model.apiKeyEnv }}))));
""")
    assert result == [{"id": "openai/gpt-6.1-sol", "apiKeyEnv": None}]


def test_loader_does_not_execute_configured_credential_commands(host_catalog):
    home, agent = host_catalog
    marker = home / "command-ran"
    (agent / "config.yml").write_text(json.dumps({"enabledModels": ["openai/gpt-6.1-sol"]}))
    (agent / "models.yml").write_text(json.dumps({
        "providers": {"openai": {"apiKey": f"!touch {marker}; printenv CUSTOM_OPENAI_API_KEY"}},
    }))
    result = bun(SOURCE + f"""
globalThis.fetch = () => {{ throw new Error("network forbidden"); }};
console.log(JSON.stringify((await loadCatalog({json.dumps(str(home))}, {json.dumps(str(agent))}))
  .map((model) => ({{ id: model.id, apiKeyEnv: model.apiKeyEnv }}))));
""")
    assert result == [{"id": "openai/gpt-6.1-sol", "apiKeyEnv": None}]
    assert not marker.exists()


@pytest.mark.parametrize("credential,disabled,expected", [
    ({"type": "oauth", "access": "expired-test-access", "refresh": "test-refresh", "expires": 0},
     False, "openai-codex/gpt-6.1-sol"),
    ({"type": "api_key", "key": "test-stored-key"}, False, "openai-codex/gpt-6.1-sol"),
    ({"type": "oauth", "access": "expired-test-access", "refresh": "test-refresh", "expires": 0},
     True, "openai/gpt-6.1-sol"),
])
def test_stored_credential_availability_is_read_only(host_catalog, credential, disabled, expected):
    home, agent = host_catalog
    (agent / "config.yml").write_text(json.dumps({"enabledModels": ["gpt-6.1-sol"]}))
    result = bun(SOURCE + f"""
const path = process.env.PATH;
for (const name of Object.keys(process.env)) delete process.env[name];
Object.assign(process.env, {{ PATH: path, HOME: {json.dumps(str(home))},
  PI_CODING_AGENT_DIR: {json.dumps(str(agent))}, OPENAI_API_KEY: "test-openai-key" }});
const {{ dirname }} = await import("node:path");
const {{ Database }} = await import("bun:sqlite");
const {{ realpathSync, readFileSync, readdirSync }} = await import("node:fs");
const base = dirname(realpathSync(Bun.which("omp")));
const {{ getAgentDbPath }} = await import(Bun.resolveSync("@oh-my-pi/pi-utils", base));
const {{ AuthStorage, SqliteAuthCredentialStore }} = await import(Bun.resolveSync("@oh-my-pi/pi-ai/auth-storage", base));
const databasePath = getAgentDbPath({json.dumps(str(agent))});
const store = new SqliteAuthCredentialStore(new Database(databasePath));
await store.upsertAuthCredential("openai-codex", {json.dumps(credential)});
if ({json.dumps(disabled)}) await store.deleteAuthCredentials("openai-codex", "disabled for test");
const auth = new AuthStorage(store);
await auth.credentials.reload();
const files = readdirSync(dirname(databasePath)).sort();
const before = files.map((name) => readFileSync(`${{dirname(databasePath)}}/${{name}}`));
globalThis.fetch = () => {{ throw new Error("network and refresh forbidden"); }};
Bun.spawn = Bun.spawnSync = () => {{ throw new Error("command execution forbidden"); }};
const models = await loadDispatchModels({json.dumps(str(home))}, {json.dumps(str(agent))}, auth.keys);
const selected = dispatchSelection({{ model: {json.dumps(expected)}, reasoning: "high" }}, models);
const unchanged = JSON.stringify(files) === JSON.stringify(readdirSync(dirname(databasePath)).sort()) &&
  files.every((name, index) => before[index].equals(readFileSync(`${{dirname(databasePath)}}/${{name}}`)));
auth.close();
console.log(JSON.stringify({{
  models: models.map((model) => model.id), selected: selected?.model, unchanged,
}}));
""")
    assert result == {"models": [expected], "selected": expected, "unchanged": True}


def test_keyless_configuration_remains_available_without_credentials(host_catalog):
    home, agent = host_catalog
    (agent / "config.yml").write_text(json.dumps({"enabledModels": ["gpt-6.1-sol"]}))
    (agent / "models.yml").write_text(json.dumps({"providers": {"openai": {"auth": "none"}}}))
    result = bun(SOURCE + f"""
const path = process.env.PATH;
for (const name of Object.keys(process.env)) delete process.env[name];
Object.assign(process.env, {{ PATH: path, HOME: {json.dumps(str(home))}, PI_CODING_AGENT_DIR: {json.dumps(str(agent))} }});
globalThis.fetch = () => {{ throw new Error("network forbidden"); }};
console.log(JSON.stringify((await loadCatalog({json.dumps(str(home))}, {json.dumps(str(agent))})).map((model) => model.id)));
""")
    assert result == ["openai/gpt-6.1-sol"]
