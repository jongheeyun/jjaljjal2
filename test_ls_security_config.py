import pytest

from sys_trading.ls_security_openapi import LSSecurityOpenAPI


def test_ls_security_credentials_are_loaded_from_config(tmp_path, monkeypatch):
    config_path = tmp_path / "config.ini"
    config_path.write_text(
        "[ls_security]\nAPP_KEY = test-app-key\nAPP_SECRET = test-app-secret\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(LSSecurityOpenAPI, "_issue_access_token", lambda self: None)

    api = LSSecurityOpenAPI(str(config_path))

    assert api.config["app_key"] == "test-app-key"
    assert api.config["app_secret"] == "test-app-secret"


@pytest.mark.parametrize(
    "content, expected_exception",
    [
        ("[telegram]\nT_BOT_TOKEN = test\n", KeyError),
        (
            "[ls_security]\n"
            "APP_KEY = YOUR_LS_SECURITY_APP_KEY\n"
            "APP_SECRET = YOUR_LS_SECURITY_APP_SECRET\n",
            ValueError,
        ),
    ],
)
def test_ls_security_credentials_are_validated(tmp_path, content, expected_exception):
    config_path = tmp_path / "config.ini"
    config_path.write_text(content, encoding="utf-8")

    with pytest.raises(expected_exception):
        LSSecurityOpenAPI._load_credentials(str(config_path))
