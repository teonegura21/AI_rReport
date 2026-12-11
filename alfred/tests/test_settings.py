"""Settings (alfred.core.settings): the layers, the origins, and the rules that keep them honest."""

from __future__ import annotations

import dataclasses
import re
import tempfile
import typing
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from alfred.core.settings import (
    DatabaseSettings,
    InvalidSettingError,
    Secret,
    Settings,
    SettingsError,
    load,
)

CANARY = "canary-7f3a9c"  # stands in for a password: no output may ever contain it
LAYERS = ("file", "secrets", "env")  # lowest to highest


def write(path: Path, text: str, *, mode: int = 0o600) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


# --- layers and origins -----------------------------------------------------------------


def test_with_no_layers_every_setting_is_its_default() -> None:
    loaded = load(environ={})
    assert loaded.settings == Settings()
    expected = {
        f"{section.name}.{item.name}"
        for section in dataclasses.fields(Settings)
        for item in dataclasses.fields(getattr(Settings(), section.name))
    }
    assert dict(loaded.origins) == dict.fromkeys(expected, "default")
    assert "hosted.key" in expected


def test_each_layer_overrides_the_one_before_it(tmp_path: Path) -> None:
    file = write(tmp_path / "alfred.toml", '[database]\nhost = "file"\nname = "file"\nport = 5433\n', mode=0o644)
    secrets = write(tmp_path / "secrets.toml", '[database]\nhost = "secrets"\nname = "secrets"\n')
    loaded = load(file=file, secrets=secrets, environ={"ALFRED_DATABASE__HOST": "env"})
    database = loaded.settings.database
    assert (database.host, database.name, database.port, database.user) == ("env", "secrets", 5433, "alfred")
    assert loaded.origins["database.host"] == "env:ALFRED_DATABASE__HOST"
    assert loaded.origins["database.name"] == f"secrets:{secrets}"
    assert loaded.origins["database.port"] == f"file:{file}"
    assert loaded.origins["database.user"] == "default"


@given(ports=st.fixed_dictionaries({}, optional=dict.fromkeys(LAYERS, st.integers(1, 65_535))))
def test_the_highest_layer_that_sets_a_value_decides_it(ports: dict[str, int]) -> None:
    with tempfile.TemporaryDirectory() as directory:
        files = {
            layer: write(Path(directory) / f"{layer}.toml", f"[database]\nport = {ports[layer]}\n")
            for layer in ("file", "secrets")
            if layer in ports
        }
        environ = {"ALFRED_DATABASE__PORT": str(ports["env"])} if "env" in ports else {}
        loaded = load(file=files.get("file"), secrets=files.get("secrets"), environ=environ)
    winner = next((layer for layer in reversed(LAYERS) if layer in ports), None)
    if winner is None:
        assert loaded.settings.database.port == DatabaseSettings().port
        assert loaded.origins["database.port"] == "default"
    else:
        assert loaded.settings.database.port == ports[winner]
        assert loaded.origins["database.port"].startswith(f"{winner}:")


def test_the_process_environment_is_read_when_none_is_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALFRED_DATABASE__PORT", "5433")
    assert load().settings.database.port == 5433


def test_variables_without_the_prefix_are_not_alfreds_business() -> None:
    assert load(environ={"HOME": "/root", "PATH": "/bin", "DATABASE__PORT": "1"}).settings == Settings()


def test_describe_shows_each_value_beside_its_origin(tmp_path: Path) -> None:
    file = write(tmp_path / "alfred.toml", '[vault]\nroot = "/srv/vault"\n', mode=0o644)
    loaded = load(file=file, environ={"ALFRED_DATABASE__PORT": "5433"})
    lines = loaded.describe()
    assert lines[:2] == ["database.host = '127.0.0.1'  (default)", "database.port = 5433  (env:ALFRED_DATABASE__PORT)"]
    assert "database.password = Secret('')  (default)" in lines
    assert f"vault.root = '/srv/vault'  (file:{file})" in lines
    assert "hosted.enabled = False  (default)" in lines
    tasks = "('research.synthesis', 'research.verdict', 'extract.public', 'judge.public', 'code.public')"
    assert f"hosted.tasks = {tasks}  (default)" in lines
    assert len(lines) == len(loaded.origins), "one line per setting"


def test_origins_cannot_be_changed_after_loading() -> None:
    origins = typing.cast("dict[str, str]", load(environ={}).origins)  # a lie, to try the write
    with pytest.raises(TypeError):
        origins["database.port"] = "made up"


# --- names that do not exist --------------------------------------------------------------


@pytest.mark.parametrize(
    ("toml", "named"),
    [("[database]\nprot = 5433\n", "database.prot"), ("[databse]\nport = 5433\n", "databse.port")],
)
def test_a_setting_that_does_not_exist_is_refused_not_ignored(tmp_path: Path, toml: str, named: str) -> None:
    file = write(tmp_path / "alfred.toml", toml)
    with pytest.raises(SettingsError, match=rf"no setting is called {re.escape(named)} \(file:"):
        load(file=file, environ={})


def test_a_variable_for_a_setting_that_does_not_exist_is_refused() -> None:
    with pytest.raises(SettingsError, match=r"database\.prot \(env:ALFRED_DATABASE__PROT\)"):
        load(environ={"ALFRED_DATABASE__PROT": "5433"})


@pytest.mark.parametrize("name", ["ALFRED_DATABASE_PORT", "ALFRED___PORT", "ALFRED_DATABASE__", "ALFRED_"])
def test_an_alfred_variable_must_name_a_section_and_a_key(name: str) -> None:
    with pytest.raises(SettingsError, match=rf"{name} is not a setting"):
        load(environ={name: "5433"})


def test_a_setting_given_twice_in_the_environment_is_refused() -> None:
    with pytest.raises(SettingsError, match=r"both set database\.port"):
        load(environ={"ALFRED_DATABASE__PORT": "5433", "ALFRED_database__port": "5434"})


# --- values that do not fit ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        ('[database]\nport = "5433"\n', r"database\.port, from file:.*, must be int: got '5433'"),
        ("[database]\nport = true\n", r"database\.port, from file:.*, must be int: got True"),
        ("[database]\nhost = 5\n", r"database\.host, from file:.*, must be str: got 5"),
        ("[vault]\nroot = 1\n", r"vault\.root, from file:.*, must be Path: got 1"),
    ],
)
def test_a_value_of_the_wrong_type_is_refused_with_its_origin(tmp_path: Path, toml: str, message: str) -> None:
    file = write(tmp_path / "alfred.toml", toml)
    with pytest.raises(SettingsError, match=message):
        load(file=file, environ={})


@pytest.mark.parametrize("text", ["54x", " 5432", "5432 ", "\u0665\u0664\u0663\u0662", "", "5.0", "0x10"])
def test_a_number_in_the_environment_is_plain_ascii_digits(text: str) -> None:
    with pytest.raises(SettingsError, match=r"database\.port, from env:ALFRED_DATABASE__PORT, must be int"):
        load(environ={"ALFRED_DATABASE__PORT": text})


@pytest.mark.parametrize("port", ["0", "-1", "65536"])
def test_a_port_outside_1_to_65535_is_refused_with_its_origin(port: str) -> None:
    message = rf"database\.port, from env:ALFRED_DATABASE__PORT, must be between 1 and 65535: got {port}"
    with pytest.raises(SettingsError, match=message):
        load(environ={"ALFRED_DATABASE__PORT": port})


def test_a_section_checks_its_values_when_built_directly_too() -> None:
    with pytest.raises(InvalidSettingError) as caught:
        DatabaseSettings(port=0)
    assert caught.value.key == "port"


def test_a_path_must_be_absolute() -> None:
    with pytest.raises(SettingsError, match=r"vault\.root, from env:ALFRED_VAULT__ROOT, must be an absolute path"):
        load(environ={"ALFRED_VAULT__ROOT": "vault"})


def test_a_path_may_start_at_home(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", "/home/someone")
    assert load(environ={"ALFRED_VAULT__ROOT": "~/vault"}).settings.vault.root == Path("/home/someone/vault")


def test_a_home_that_does_not_exist_is_an_error_not_a_crash() -> None:
    with pytest.raises(SettingsError, match=r"vault\.root, from env:ALFRED_VAULT__ROOT: "):
        load(environ={"ALFRED_VAULT__ROOT": "~no-such-user-7f3a9c/vault"})


# --- secrets ------------------------------------------------------------------------------


def test_a_secret_comes_from_the_secrets_file_or_the_environment(tmp_path: Path) -> None:
    secrets = write(tmp_path / "secrets.toml", f'[database]\npassword = "{CANARY}"\n')
    assert load(secrets=secrets, environ={}).settings.database.password.reveal() == CANARY
    assert load(environ={"ALFRED_DATABASE__PASSWORD": CANARY}).settings.database.password.reveal() == CANARY


def test_a_secret_in_the_configuration_file_is_refused_without_showing_it(tmp_path: Path) -> None:
    file = write(tmp_path / "alfred.toml", f'[database]\npassword = "{CANARY}"\n')
    with pytest.raises(SettingsError, match=r"database\.password is a secret") as caught:
        load(file=file, environ={})
    assert CANARY not in str(caught.value)


def test_a_secret_of_the_wrong_type_is_refused_without_showing_it(tmp_path: Path) -> None:
    secrets = write(tmp_path / "secrets.toml", f'[database]\npassword = ["{CANARY}"]\n')
    with pytest.raises(SettingsError, match="must be a string") as caught:
        load(secrets=secrets, environ={})
    assert CANARY not in str(caught.value)


def test_a_secret_never_prints() -> None:
    loaded = load(environ={"ALFRED_DATABASE__PASSWORD": CANARY})
    password = loaded.settings.database.password
    shown = [
        repr(loaded),
        str(loaded.settings),
        f"{password}",
        f"{password!r}",
        *loaded.describe(),
        repr(dataclasses.asdict(loaded.settings)),  # asdict opens dataclasses: Secret is not one
    ]
    assert all(CANARY not in text for text in shown)
    assert "database.password = Secret('********')  (env:ALFRED_DATABASE__PASSWORD)" in loaded.describe()


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660, 0o644, 0o700 | 0o020])
def test_a_secrets_file_that_others_may_read_is_refused(tmp_path: Path, mode: int) -> None:
    secrets = write(tmp_path / "secrets.toml", "[database]\n", mode=mode)
    with pytest.raises(SettingsError, match=r"only its owner may read it \(chmod 600\)"):
        load(secrets=secrets, environ={})


def test_secrets_compare_by_value_and_an_empty_one_is_false() -> None:
    assert Secret("a") == Secret("a")
    assert Secret("a") != Secret("b")
    assert Secret("a") != "a"
    assert hash(Secret("a")) == hash(Secret("a"))
    assert Secret("a")
    assert not Secret()
    assert repr(Secret()) == "Secret('')"


# --- files --------------------------------------------------------------------------------


def test_a_missing_file_is_named(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match=r"cannot read .*nowhere\.toml: No such file or directory"):
        load(file=tmp_path / "nowhere.toml", environ={})


def test_a_file_that_is_not_toml_is_named(tmp_path: Path) -> None:
    file = write(tmp_path / "alfred.toml", "[database\n")
    with pytest.raises(SettingsError, match=r"alfred\.toml is not valid TOML"):
        load(file=file, environ={})


def test_a_value_outside_any_section_is_refused(tmp_path: Path) -> None:
    file = write(tmp_path / "alfred.toml", "port = 5433\n")
    with pytest.raises(SettingsError, match=r"port must be a \[section\] of settings"):
        load(file=file, environ={})


def test_the_reference_configuration_is_the_defaults() -> None:
    reference = Path(__file__).parents[2] / "config" / "alfred.toml"
    loaded = load(file=reference, environ={})
    assert loaded.settings == Settings()
    assert set(loaded.origins.values()) == {f"file:{reference}"} | {"default"}
    written = {path for path, origin in loaded.origins.items() if origin != "default"}
    secrets = {"database.password", "hosted.key"}
    assert written == set(loaded.origins) - secrets, "every setting but the secrets is written out"


# --- the gateway's settings: true and false, numbers, lists -------------------------------


@pytest.mark.parametrize(("text", "value"), [("true", True), ("false", False)])
def test_a_boolean_in_the_environment_is_true_or_false(text: str, value: bool) -> None:  # noqa: FBT001
    assert load(environ={"ALFRED_HOSTED__ENABLED": text}).settings.hosted.enabled is value


@pytest.mark.parametrize("text", ["True", "1", "yes", "on", ""])
def test_a_boolean_is_spelled_as_toml_spells_it(text: str) -> None:
    with pytest.raises(SettingsError, match=r"hosted\.enabled, from env:ALFRED_HOSTED__ENABLED, must be bool"):
        load(environ={"ALFRED_HOSTED__ENABLED": text})


def test_a_number_may_be_whole_or_decimal_and_from_either_layer(tmp_path: Path) -> None:
    file = write(tmp_path / "alfred.toml", "[hosted]\ninput_dollars = 1\noutput_dollars = 2.5\n")
    hosted = load(file=file, environ={"ALFRED_HOSTED__DAILY_DOLLARS": "0.75"}).settings.hosted
    assert (hosted.input_dollars, hosted.output_dollars, hosted.daily_dollars) == (1.0, 2.5, 0.75)
    assert isinstance(hosted.input_dollars, float)


@pytest.mark.parametrize("toml", ["daily_dollars = inf", "daily_dollars = nan", "daily_dollars = true"])
def test_a_number_is_finite_and_not_a_boolean(tmp_path: Path, toml: str) -> None:
    file = write(tmp_path / "alfred.toml", f"[hosted]\n{toml}\n")
    with pytest.raises(SettingsError, match=r"hosted\.daily_dollars, from file:.*, must be float"):
        load(file=file, environ={})


@pytest.mark.parametrize("text", ["1e3", "nan", "inf", ".5", "1.", " 1"])
def test_a_number_in_the_environment_is_plain_digits(text: str) -> None:
    with pytest.raises(SettingsError, match="must be float"):
        load(environ={"ALFRED_HOSTED__DAILY_DOLLARS": text})


def test_a_negative_price_is_refused() -> None:
    with pytest.raises(SettingsError, match=r"hosted\.daily_dollars, from env:.*, must not be negative"):
        load(environ={"ALFRED_HOSTED__DAILY_DOLLARS": "-1"})


def test_a_list_comes_from_toml_or_from_commas(tmp_path: Path) -> None:
    file = write(tmp_path / "alfred.toml", '[hosted]\ntasks = ["judge.public"]\n')
    assert load(file=file, environ={}).settings.hosted.tasks == ("judge.public",)
    from_env = load(environ={"ALFRED_HOSTED__TASKS": " judge.public, code.public ,"}).settings.hosted.tasks
    assert from_env == ("judge.public", "code.public")
    assert load(environ={"ALFRED_HOSTED__TASKS": ""}).settings.hosted.tasks == ()


def test_a_list_holds_strings_alone(tmp_path: Path) -> None:
    file = write(tmp_path / "alfred.toml", '[hosted]\ntasks = ["judge.public", 3]\n')
    with pytest.raises(SettingsError, match="must be a list of strings"):
        load(file=file, environ={})


def test_what_leaves_the_box_leaves_encrypted() -> None:
    with pytest.raises(SettingsError, match=r"hosted\.url, from env:.*, must be an https address"):
        load(environ={"ALFRED_HOSTED__URL": "http://openrouter.ai/api/v1"})
    with pytest.raises(SettingsError, match=r"local\.url, from env:.*, must be an http or https address"):
        load(environ={"ALFRED_LOCAL__URL": "127.0.0.1:8000"})


def test_a_hosted_call_goes_direct_or_through_the_proxy_named() -> None:
    assert load(environ={}).settings.hosted.proxy == ""
    proxied = load(environ={"ALFRED_HOSTED__PROXY": "http://127.0.0.1:3128"}).settings.hosted
    assert proxied.proxy == "http://127.0.0.1:3128"
    with pytest.raises(SettingsError, match=r"hosted\.proxy, from env:.*, must be an http or https address"):
        load(environ={"ALFRED_HOSTED__PROXY": "socks5://127.0.0.1:1080"})


def test_the_hosted_key_is_a_secret(tmp_path: Path) -> None:
    file = write(tmp_path / "alfred.toml", f'[hosted]\nkey = "{CANARY}"\n')
    with pytest.raises(SettingsError, match=r"hosted\.key is a secret") as caught:
        load(file=file, environ={})
    assert CANARY not in str(caught.value)


def test_a_run_may_spend_some_tokens() -> None:
    with pytest.raises(SettingsError, match=r"gateway\.run_tokens, from env:.*, must be at least 1"):
        load(environ={"ALFRED_GATEWAY__RUN_TOKENS": "0"})
